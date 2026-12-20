using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace BimTwin.RevitBridge.Worker;

/// <summary>
/// The blender-worker side of the pipeline: FBX in, GLB out.
///
/// Mirrors what `tools/convert_floor.ps1` does over HTTP, with one deliberate
/// change: progress comes from the job's SSE stream rather than a 3-second
/// poll. A conversion takes ~12 s for this model and a poll that coarse makes a
/// progress bar that only ever shows three positions. Polling stays as the
/// fallback, because SSE through a corporate proxy is not guaranteed.
///
/// No Revit types here either - this runs off the UI thread while Revit stays
/// responsive, and touching the Revit API from here would be a crash.
/// </summary>
public sealed class WorkerClient : IDisposable
{
    /// <summary>A job is over when it reaches one of these. Matches `models.py` TERMINAL_STATUSES.</summary>
    private static readonly HashSet<string> Terminal = new(StringComparer.OrdinalIgnoreCase)
        { "succeeded", "failed", "cancelled", "timeout", "interrupted" };

    private readonly HttpClient _http;
    private readonly bool _ownsClient;

    public WorkerClient(string baseUrl, string? token, HttpClient? http = null)
    {
        _ownsClient = http is null;
        _http = http ?? new HttpClient();
        _http.BaseAddress = new Uri(baseUrl.TrimEnd('/') + "/");
        // The worker accepts Bearer or X-API-Key; Bearer is what convert_floor.ps1
        // sends, so staying with it keeps one thing to debug.
        if (!string.IsNullOrWhiteSpace(token))
        {
            _http.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", token);
        }
        // The convert itself is bounded by the job's own timeout_sec; this is
        // only the per-request ceiling.
        _http.Timeout = TimeSpan.FromMinutes(5);
    }

    public sealed record Progress(double? Fraction, string? Message, string? Stage);

    public sealed class JobFailed(string message) : Exception(message);

    /// <summary>
    /// Is the worker up, and does it answer? `/healthz` is the one unauthenticated
    /// route, so this also distinguishes "not running" from "bad token".
    /// </summary>
    public async Task<string?> ProbeAsync(CancellationToken cancel = default)
    {
        try
        {
            using var response = await _http.GetAsync("healthz", cancel).ConfigureAwait(false);
            return response.IsSuccessStatusCode
                ? null
                : $"worker answered /healthz with {(int)response.StatusCode} {response.ReasonPhrase}";
        }
        catch (Exception error)
        {
            return $"cannot reach the worker at {_http.BaseAddress}: {error.Message}";
        }
    }

    /// <summary>
    /// Convert one file and wait for it. Returns the job's `result` object.
    ///
    /// `timeoutSeconds` is the worker-side job timeout, not a client deadline:
    /// the worker kills its own Blender subprocess at that point, which is the
    /// only way to stop a wedged conversion.
    /// </summary>
    public async Task<JsonObject> ConvertAsync(
        string source,
        string target,
        string label,
        int timeoutSeconds = 1800,
        IProgress<Progress>? progress = null,
        CancellationToken cancel = default)
    {
        var body = new JsonObject
        {
            ["type"] = "convert",
            ["label"] = label,
            ["timeout_sec"] = timeoutSeconds,
            ["params"] = new JsonObject
            {
                ["source"] = source,
                ["target"] = target,
                ["export_materials"] = true,
            },
        };

        var jobId = await SubmitAsync(body, cancel).ConfigureAwait(false);
        return await WaitAsync(jobId, progress, cancel).ConfigureAwait(false);
    }

    private async Task<string> SubmitAsync(JsonObject body, CancellationToken cancel)
    {
        using var response = await _http.PostAsJsonAsync("jobs", body, cancel).ConfigureAwait(false);
        var text = await response.Content.ReadAsStringAsync(cancel).ConfigureAwait(false);

        if (!response.IsSuccessStatusCode)
        {
            // 403 means the path is outside BW_ALLOWED_ROOTS, and the worker says
            // exactly which field. Passing its own words through is far more
            // useful than a generic failure.
            throw new JobFailed(
                $"worker refused the job ({(int)response.StatusCode} {response.ReasonPhrase}): {text}");
        }

        var job = JsonNode.Parse(text) as JsonObject
            ?? throw new JobFailed($"worker returned a non-object job row: {text}");
        return job["id"]?.GetValue<string>()
            ?? throw new JobFailed($"worker returned a job with no id: {text}");
    }

    private async Task<JsonObject> WaitAsync(string jobId, IProgress<Progress>? progress, CancellationToken cancel)
    {
        // Try the event stream first; fall back to polling if it is unavailable
        // for any reason. Either way the terminal state is re-read from /jobs/{id}
        // so there is one source of truth for the outcome.
        try
        {
            await StreamAsync(jobId, progress, cancel).ConfigureAwait(false);
        }
        catch (OperationCanceledException)
        {
            throw;
        }
        catch
        {
            await PollAsync(jobId, progress, cancel).ConfigureAwait(false);
        }

        var job = await GetJobAsync(jobId, cancel).ConfigureAwait(false);
        var status = job["status"]?.GetValue<string>() ?? "unknown";
        if (!string.Equals(status, "succeeded", StringComparison.OrdinalIgnoreCase))
        {
            var error = job["error"]?.ToString() ?? "(no error text)";
            throw new JobFailed($"conversion {status}: {error}");
        }
        return job["result"] as JsonObject
            ?? throw new JobFailed("job succeeded but carried no result");
    }

    private async Task StreamAsync(string jobId, IProgress<Progress>? progress, CancellationToken cancel)
    {
        using var request = new HttpRequestMessage(HttpMethod.Get, $"jobs/{jobId}/events");
        using var response = await _http
            .SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancel)
            .ConfigureAwait(false);
        response.EnsureSuccessStatusCode();

        using var stream = await response.Content.ReadAsStreamAsync(cancel).ConfigureAwait(false);
        using var reader = new StreamReader(stream);

        string? eventName = null;
        while (!reader.EndOfStream)
        {
            cancel.ThrowIfCancellationRequested();
            var line = await reader.ReadLineAsync(cancel).ConfigureAwait(false);
            if (line is null)
            {
                break;
            }
            if (line.StartsWith("event:", StringComparison.Ordinal))
            {
                eventName = line[6..].Trim();
                continue;
            }
            if (!line.StartsWith("data:", StringComparison.Ordinal))
            {
                continue;   // blank separator line, or a keep-alive comment
            }

            var payload = JsonNode.Parse(line[5..].Trim()) as JsonObject;
            if (payload is null)
            {
                continue;
            }

            if (eventName == "progress" || payload["fraction"] is not null)
            {
                progress?.Report(new Progress(
                    payload["fraction"]?.GetValue<double>(),
                    payload["message"]?.GetValue<string>(),
                    payload["stage"]?.GetValue<string>()));
            }

            var status = payload["status"]?.GetValue<string>();
            if (eventName == "end" || (status is not null && Terminal.Contains(status)))
            {
                return;
            }
        }
    }

    private async Task PollAsync(string jobId, IProgress<Progress>? progress, CancellationToken cancel)
    {
        while (true)
        {
            cancel.ThrowIfCancellationRequested();
            var job = await GetJobAsync(jobId, cancel).ConfigureAwait(false);

            if (job["progress"] is JsonObject p)
            {
                progress?.Report(new Progress(
                    p["fraction"]?.GetValue<double>(),
                    p["message"]?.GetValue<string>(),
                    p["stage"]?.GetValue<string>()));
            }

            var status = job["status"]?.GetValue<string>();
            if (status is not null && Terminal.Contains(status))
            {
                return;
            }
            await Task.Delay(TimeSpan.FromSeconds(3), cancel).ConfigureAwait(false);
        }
    }

    private async Task<JsonObject> GetJobAsync(string jobId, CancellationToken cancel)
    {
        using var response = await _http.GetAsync($"jobs/{jobId}", cancel).ConfigureAwait(false);
        var text = await response.Content.ReadAsStringAsync(cancel).ConfigureAwait(false);
        if (!response.IsSuccessStatusCode)
        {
            throw new JobFailed($"worker returned {(int)response.StatusCode} for job {jobId}: {text}");
        }
        return JsonNode.Parse(text) as JsonObject
            ?? throw new JobFailed($"worker returned a non-object job row: {text}");
    }

    /// <summary>
    /// A `script` job's own RESULT, which the worker nests one level deeper than
    /// a convert's. Easy to miss and it returns silent nulls when you do.
    /// </summary>
    public static JsonObject? ScriptResult(JsonObject jobResult) => jobResult["result"] as JsonObject;

    public void Dispose()
    {
        if (_ownsClient)
        {
            _http.Dispose();
        }
    }
}
