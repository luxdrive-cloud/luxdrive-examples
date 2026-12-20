using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.Json.Serialization;

namespace BimTwin.RevitBridge.Server;

/// <summary>
/// The wire contract expected by `mcp-server-for-revit` (npm).
///
/// Taken from that package's SocketClient.js rather than guessed:
///   - plain TCP on 127.0.0.1:8080
///   - JSON-RPC 2.0 request objects
///   - NO length framing; the client concatenates bytes and retries
///     JSON.parse on the whole buffer until it succeeds
///   - one request per connection, then the client disconnects
///
/// The no-framing part matters: the response must be exactly one JSON value.
/// Emitting two objects back to back would make the client's buffer unparsable
/// forever.
/// </summary>
public sealed class JsonRpcRequest
{
    [JsonPropertyName("jsonrpc")] public string? JsonRpc { get; set; }
    [JsonPropertyName("method")] public string Method { get; set; } = "";
    [JsonPropertyName("params")] public JsonNode? Params { get; set; }

    /// <summary>The client generates string ids, but accept anything JSON allows.</summary>
    [JsonPropertyName("id")] public JsonNode? Id { get; set; }
}

public static class JsonRpc
{
    public static readonly JsonSerializerOptions Options = new()
    {
        PropertyNamingPolicy = null,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
        WriteIndented = false,
        // Revit models here carry Japanese and Korean names; escaping them
        // non-strictly keeps the payload readable and smaller.
        Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    public static string Success(JsonNode? id, object? result)
    {
        var payload = new JsonObject
        {
            ["jsonrpc"] = "2.0",
            ["id"] = id?.DeepClone(),
            ["result"] = result is null
                ? null
                : JsonSerializer.SerializeToNode(result, Options),
        };
        return payload.ToJsonString(Options);
    }

    public static string Failure(JsonNode? id, int code, string message, string? data = null)
    {
        var error = new JsonObject
        {
            ["code"] = code,
            ["message"] = message,
        };
        if (data is not null)
        {
            error["data"] = data;
        }

        var payload = new JsonObject
        {
            ["jsonrpc"] = "2.0",
            ["id"] = id?.DeepClone(),
            ["error"] = error,
        };
        return payload.ToJsonString(Options);
    }

    // JSON-RPC reserved codes, plus one of our own for Revit-side faults.
    public const int ParseError = -32700;
    public const int InvalidRequest = -32600;
    public const int MethodNotFound = -32601;
    public const int InvalidParams = -32602;
    public const int InternalError = -32603;
    public const int RevitError = -32000;
}
