using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using BimTwin.RevitBridge.Commands;

namespace BimTwin.RevitBridge.Server;

/// <summary>
/// TCP listener that speaks the JSON-RPC dialect in <see cref="JsonRpc"/>.
/// Bound to loopback only - this socket can read the open model and, through
/// future write commands, change it.
/// </summary>
public sealed class BridgeServer : IAsyncDisposable
{
    public const int DefaultPort = 8080;

    private readonly int _port;
    private readonly CommandRegistry _commands;
    private readonly Action<string> _log;
    private TcpListener? _listener;
    private CancellationTokenSource? _cts;
    private Task? _acceptLoop;

    public BridgeServer(CommandRegistry commands, Action<string> log, int port = DefaultPort)
    {
        _commands = commands;
        _log = log;
        _port = port;
    }

    /// <summary>
    /// The port to listen on: the number in `port.txt` beside the add-in (written by
    /// `install.ps1 -Port`), or <see cref="DefaultPort"/> when there is no such file.
    /// </summary>
    public static int ConfiguredPort()
    {
        var file = Path.Combine(Path.GetDirectoryName(typeof(BridgeServer).Assembly.Location)!, "port.txt");
        if (!File.Exists(file))
        {
            return DefaultPort;
        }
        return int.TryParse(File.ReadAllText(file).Trim(), out var port) && port is > 0 and <= 65535
            ? port
            : throw new InvalidDataException($"{file} does not hold a port number");
    }

    public bool IsRunning => _listener is not null;
    public int Port => _port;

    public void Start()
    {
        if (_listener is not null)
        {
            return;
        }

        // Exclusive: Windows otherwise lets this socket take over the loopback side of a port
        // that another program (a web site on *:8080, say) already serves on every address.
        var listener = new TcpListener(IPAddress.Loopback, _port) { ExclusiveAddressUse = true };
        try
        {
            listener.Start();
        }
        catch (SocketException ex)
        {
            throw new InvalidOperationException(
                $"port {_port} is not available ({ex.SocketErrorCode}). "
                + "Close Revit and run install.ps1 -Port <another port>.", ex);
        }
        _listener = listener;
        _cts = new CancellationTokenSource();
        _acceptLoop = Task.Run(() => AcceptLoopAsync(_cts.Token));
        _log($"listening on 127.0.0.1:{_port}");
    }

    public async Task StopAsync()
    {
        if (_listener is null)
        {
            return;
        }

        _cts!.Cancel();
        _listener.Stop();
        _listener = null;

        if (_acceptLoop is not null)
        {
            try
            {
                await _acceptLoop.ConfigureAwait(false);
            }
            catch (OperationCanceledException)
            {
                // expected
            }
        }

        _cts.Dispose();
        _cts = null;
        _acceptLoop = null;
        _log("stopped");
    }

    private async Task AcceptLoopAsync(CancellationToken token)
    {
        while (!token.IsCancellationRequested)
        {
            TcpClient client;
            try
            {
                client = await _listener!.AcceptTcpClientAsync(token).ConfigureAwait(false);
            }
            catch (OperationCanceledException)
            {
                return;
            }
            catch (ObjectDisposedException)
            {
                return;
            }
            catch (SocketException ex)
            {
                _log($"accept failed: {ex.Message}");
                continue;
            }

            // One connection per request; handle them independently so a slow
            // command cannot stall the listener.
            _ = Task.Run(() => HandleClientAsync(client, token), CancellationToken.None);
        }
    }

    private async Task HandleClientAsync(TcpClient client, CancellationToken token)
    {
        using (client)
        {
            JsonNode? id = null;
            string response;

            try
            {
                client.NoDelay = true;
                var stream = client.GetStream();
                var raw = await ReadOneJsonValueAsync(stream, token).ConfigureAwait(false);

                if (raw is null)
                {
                    return; // client hung up without sending anything
                }

                JsonRpcRequest? request;
                try
                {
                    request = JsonSerializer.Deserialize<JsonRpcRequest>(raw, JsonRpc.Options);
                }
                catch (JsonException ex)
                {
                    await WriteAsync(stream, JsonRpc.Failure(null, JsonRpc.ParseError,
                        "request was not valid JSON", ex.Message), token).ConfigureAwait(false);
                    return;
                }

                if (request is null || string.IsNullOrWhiteSpace(request.Method))
                {
                    await WriteAsync(stream, JsonRpc.Failure(request?.Id, JsonRpc.InvalidRequest,
                        "request had no 'method'"), token).ConfigureAwait(false);
                    return;
                }

                id = request.Id;
                response = await DispatchAsync(request).ConfigureAwait(false);
                await WriteAsync(stream, response, token).ConfigureAwait(false);
            }
            catch (Exception ex)
            {
                _log($"connection error: {ex.GetType().Name}: {ex.Message}");
                try
                {
                    await WriteAsync(client.GetStream(),
                        JsonRpc.Failure(id, JsonRpc.InternalError, ex.Message),
                        CancellationToken.None).ConfigureAwait(false);
                }
                catch
                {
                    // The socket is already gone; nothing useful left to do.
                }
            }
        }
    }

    private async Task<string> DispatchAsync(JsonRpcRequest request)
    {
        var handler = _commands.Find(request.Method);
        if (handler is null)
        {
            return JsonRpc.Failure(request.Id, JsonRpc.MethodNotFound,
                $"'{request.Method}' is not implemented by this bridge",
                "Implemented: " + string.Join(", ", _commands.Names));
        }

        _log($"-> {request.Method}");
        try
        {
            var result = await handler.InvokeAsync(request.Params).ConfigureAwait(false);
            return JsonRpc.Success(request.Id, result);
        }
        catch (ArgumentException ex)
        {
            return JsonRpc.Failure(request.Id, JsonRpc.InvalidParams, ex.Message);
        }
        catch (Exception ex)
        {
            _log($"!! {request.Method}: {ex}");
            return JsonRpc.Failure(request.Id, JsonRpc.RevitError,
                $"{ex.GetType().Name}: {ex.Message}", ex.StackTrace);
        }
    }

    /// <summary>
    /// Read bytes until they parse as one complete JSON value.
    ///
    /// The client sends no length prefix and no delimiter, so "complete" can
    /// only be discovered by trying to parse. Mirrors what the client itself
    /// does on the way back.
    /// </summary>
    private static async Task<string?> ReadOneJsonValueAsync(
        NetworkStream stream, CancellationToken token)
    {
        var buffer = new byte[16 * 1024];
        var accumulated = new MemoryStream();

        while (true)
        {
            var read = await stream.ReadAsync(buffer, token).ConfigureAwait(false);
            if (read == 0)
            {
                // EOF. If we have something, try it once; otherwise nothing came.
                if (accumulated.Length == 0)
                {
                    return null;
                }
                return Encoding.UTF8.GetString(accumulated.ToArray());
            }

            accumulated.Write(buffer, 0, read);
            var text = Encoding.UTF8.GetString(accumulated.ToArray());

            if (LooksComplete(text))
            {
                return text;
            }

            if (accumulated.Length > 32 * 1024 * 1024)
            {
                throw new InvalidDataException("request exceeded 32 MB without parsing");
            }
        }
    }

    private static bool LooksComplete(string text)
    {
        if (string.IsNullOrWhiteSpace(text))
        {
            return false;
        }
        try
        {
            using var _ = JsonDocument.Parse(text);
            return true;
        }
        catch (JsonException)
        {
            return false;
        }
    }

    private static async Task WriteAsync(
        NetworkStream stream, string payload, CancellationToken token)
    {
        var bytes = Encoding.UTF8.GetBytes(payload);
        await stream.WriteAsync(bytes, token).ConfigureAwait(false);
        await stream.FlushAsync(token).ConfigureAwait(false);
    }

    public async ValueTask DisposeAsync() => await StopAsync().ConfigureAwait(false);
}
