using System.Text.Json;
using System.Text.Json.Nodes;
using BimTwin.RevitBridge.Glb;
using BimTwin.RevitBridge.Worker;

// Two modes:
//   roundtrip <in.glb> [out.glb]                     - container safety
//   stamp <in.glb> <extract.json> <geometry.stamp.json> [sidecar.json]
//                                                    - run the C# stamper, as
//                                                      close to glb_stamp.py as
//                                                      the inputs allow
//
// The stamp mode deliberately feeds the C# stamper from the SAME extract file
// Python uses, so the only thing being compared is the stamping logic.

if (args.Length < 2)
{
    Console.Error.WriteLine("usage: GlbTest roundtrip <in.glb> [out.glb]");
    Console.Error.WriteLine("       GlbTest stamp <in.glb> <extract.json> <geometry.stamp.json> [sidecar.json]");
    Console.Error.WriteLine("       GlbTest convert <source> <target> [workerUrl] [token]");
    return 2;
}

return args[0] switch
{
    "roundtrip" => RoundTrip(args[1], args.Length > 2 ? args[2] : args[1] + ".rt.glb"),
    "stamp" => Stamp(args[1], args[2], args.Length > 3 ? args[3] : null, args.Length > 4 ? args[4] : null),
    "convert" => ConvertJob(args[1], args[2], args.Length > 3 ? args[3] : "http://127.0.0.1:8777",
                         args.Length > 4 ? args[4] : "bimtwin").GetAwaiter().GetResult(),
    _ => Fail($"unknown mode '{args[0]}'"),
};

static int Fail(string message)
{
    Console.Error.WriteLine(message);
    return 2;
}

static int RoundTrip(string input, string output)
{
    var original = GlbFile.Read(input);
    var originalJson = original.Gltf.ToJsonString();
    var originalTriangles = GlbFile.TriangleCount(original.Gltf);
    var originalBin = original.Chunks.Where(c => c.Type != GlbFile.ChunkJson)
        .Select(c => Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(c.Data))).ToList();

    Console.WriteLine($"read    : {Path.GetFileName(input)}  nodes={original.Nodes.Count}  triangles={originalTriangles:N0}");

    File.Copy(input, output, overwrite: true);
    var written = GlbFile.Read(output).Write(output);
    var reread = GlbFile.Read(output);

    var problems = new List<string>();
    if (reread.Gltf.ToJsonString() != originalJson) problems.Add("glTF JSON differs after round-trip");
    if (GlbFile.TriangleCount(reread.Gltf) != originalTriangles) problems.Add("triangle count changed");
    if (!originalBin.SequenceEqual(reread.Chunks.Where(c => c.Type != GlbFile.ChunkJson)
        .Select(c => Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(c.Data)))))
        problems.Add("BIN chunk bytes changed - geometry would be corrupted");
    if (new FileInfo(output).Length != written) problems.Add("size header disagrees with file size");

    Console.WriteLine($"wrote   : {written:N0} bytes (input {new FileInfo(input).Length:N0})");
    return Report(problems, "ROUND-TRIP CLEAN");
}

static int Stamp(string input, string extractPath, string? geometryStampPath, string? sidecarPath)
{
    // Build the identity map exactly the way glb_stamp.unique_id_map does:
    // walk assets + systems, require int elementId and non-empty string uniqueId.
    var extract = JsonNode.Parse(File.ReadAllText(extractPath)) as JsonObject
        ?? throw new InvalidDataException("extract is not a JSON object");
    if (extract["error"] is not null) return Fail($"bridge reported an error: {extract["error"]}");
    var payload = extract["result"] as JsonObject ?? extract;

    var identities = new Dictionary<int, GlbStamper.ElementIdentity>();
    foreach (var group in new[] { "assets", "systems" })
    {
        foreach (var item in payload[group] as JsonArray ?? [])
        {
            if (item is not JsonObject row) continue;
            if (row["elementId"] is not JsonNode idNode || idNode.GetValueKind() != JsonValueKind.Number) continue;
            if (!idNode.AsValue().TryGetValue<int>(out var id)) continue;
            var unique = row["uniqueId"]?.GetValue<string>();
            if (string.IsNullOrEmpty(unique)) continue;
            identities[id] = new GlbStamper.ElementIdentity { UniqueId = unique };
        }
    }
    Console.WriteLine($"id map  : {identities.Count:N0} elementId -> uniqueId pairs from {Path.GetFileName(extractPath)}");

    JsonObject? geometryStamp = geometryStampPath is not null && File.Exists(geometryStampPath)
        ? JsonNode.Parse(File.ReadAllText(geometryStampPath)) as JsonObject
        : null;
    var dataStamp = payload["document"] as JsonObject;

    // Match glb_stamp.py's CLI: probe first and refuse on a mismatch rather than
    // writing a GLB whose ids may be wrong. The library itself always writes and
    // records the verdict - exactly like Python's stamp_file - so the refusal
    // belongs here, at the command layer, in both implementations.
    var probe = GlbStamper.Stamp(GlbFile.Read(input), input, new GlbStamper.Options
    {
        Identities = identities,
        GeometryStamp = geometryStamp,
        DataStamp = payload["document"] as JsonObject,
        DryRun = true,
    });
    if (probe.RevisionMatch is false)
    {
        Console.Error.WriteLine($"! {Path.GetFileName(input)}: refusing to stamp -");
        foreach (var note in probe.Notes) Console.Error.WriteLine("    " + note);
        return 1;
    }

    var container = GlbFile.Read(input);
    var summary = GlbStamper.Stamp(container, input, new GlbStamper.Options
    {
        Identities = identities,
        GeometryStamp = geometryStamp,
        DataStamp = dataStamp,
        BakedParameters = [],
    });

    var verdict = summary.RevisionMatch switch
    {
        true => "same revision",
        false => "MISMATCH",
        null => "revision unknown",
    };
    Console.WriteLine($"  {summary.File}: {summary.Nodes} nodes, {summary.NodesStamped} stamped with uniqueId, "
                    + $"{summary.ElementsWithoutAsset} elements with no asset, {summary.NodesWithoutId} with no id  [{verdict}]");
    foreach (var note in summary.Notes) Console.WriteLine("  ! " + note);

    if (sidecarPath is not null)
    {
        GlbStamper.WriteSidecar(GlbFile.Read(input), input, sidecarPath);
        Console.WriteLine($"sidecar : {sidecarPath}");
    }
    return 0;
}

static int Report(List<string> problems, string okMessage)
{
    Console.WriteLine();
    if (problems.Count == 0) { Console.WriteLine(okMessage); return 0; }
    Console.WriteLine("PROBLEMS:");
    foreach (var p in problems) Console.WriteLine("  ! " + p);
    return 1;
}


// Exercise the worker client against a live blender-worker. Any format pair
// Blender handles works, so this does not need an FBX lying around.
static async Task<int> ConvertJob(string source, string target, string workerUrl, string token)
{
    using var client = new WorkerClient(workerUrl, token);

    var probe = await client.ProbeAsync();
    if (probe is not null) { Console.Error.WriteLine("! " + probe); return 1; }
    Console.WriteLine($"worker  : {workerUrl} reachable");

    var seen = new List<string>();
    var progress = new Progress<WorkerClient.Progress>(p =>
    {
        var line = $"  {p.Fraction,6:P0}  {p.Stage,-12} {p.Message}";
        seen.Add(line);
        Console.WriteLine(line);
    });

    var started = DateTimeOffset.UtcNow;
    try
    {
        var result = await client.ConvertAsync(source, target, "conformance convert", 600, progress);
        var elapsed = (DateTimeOffset.UtcNow - started).TotalSeconds;
        var export = result["export"]?.ToJsonString() ?? "(none)";
        var scene = result["scene"]?.ToJsonString() ?? "(none)";
        Console.WriteLine($"export  : {export}");
        Console.WriteLine($"scene   : {scene}");
        Console.WriteLine($"elapsed : {elapsed:F1}s, {seen.Count} progress events");
        Console.WriteLine();
        Console.WriteLine(seen.Count > 0
            ? "CONVERT OK (progress stream delivered events)"
            : "CONVERT OK (no progress events - worker finished before the stream opened)");
        return 0;
    }
    catch (WorkerClient.JobFailed error)
    {
        Console.Error.WriteLine("! " + error.Message);
        return 1;
    }
}
