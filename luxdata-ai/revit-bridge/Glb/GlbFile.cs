using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace BimTwin.RevitBridge.Glb;

/// <summary>
/// GLB container read/write, plus Revit identity resolution over its nodes.
///
/// A deliberate port of `tools/glb.py`, kept line-for-line comparable so the two
/// cannot drift silently. The Python one still drives the batch pipeline (split
/// across ten floor sets); this one lets the Revit add-in finish the job in
/// process, without requiring a Python install on the Revit host.
///
/// A GLB is a 12-byte header followed by length-prefixed chunks, and every chunk
/// is padded to a 4-byte boundary - JSON with spaces, BIN with zeros. Getting
/// that padding wrong produces a file most viewers load anyway and three.js
/// rejects, so it is worth having in one place.
///
/// No Revit types are referenced anywhere in this namespace on purpose: it makes
/// the risky part (rewriting a 29 MB binary someone waited 20 minutes for)
/// testable without launching Revit.
/// </summary>
public sealed class GlbFile
{
    public const uint GlbMagic = 0x46546C67;
    public const uint ChunkJson = 0x4E4F534A;
    public const uint ChunkBin = 0x004E4942;

    /// <summary>Bumped when the shape of `asset.extras.bimtwin` changes incompatibly.</summary>
    public const int StampVersion = 2;

    /// <summary>
    /// Revit writes the ElementId bracketed into the FBX and it survives the
    /// Blender glTF export intact (`011_エルボ Common [17293320]`). three.js
    /// rewrites it on load - GLTFLoader strips `[`, `]`, `.`, `/` and turns
    /// spaces into underscores - so a name read back out of three.js reads
    /// `..._17293320`. Both spellings are accepted. The 5-digit floor keeps
    /// family names that merely end in a number (`..._9` for 9.0 kW) from being
    /// mistaken for ids.
    /// </summary>
    private static readonly Regex[] IdPatterns =
    [
        new(@"\[(\d+)\]", RegexOptions.Compiled),
        new(@"[_\s](\d{5,})$", RegexOptions.Compiled),
    ];

    /// <summary>Compact, unescaped - matches Python's `separators=(",",":")`, `ensure_ascii=False`.</summary>
    private static readonly JsonSerializerOptions ChunkJsonOptions = new()
    {
        WriteIndented = false,
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    public required JsonObject Gltf { get; init; }

    /// <summary>Every chunk's type and raw bytes, in file order.</summary>
    public required List<Chunk> Chunks { get; init; }

    public sealed record Chunk(uint Type, byte[] Data);

    public JsonArray Nodes => Gltf["nodes"] as JsonArray ?? [];

    public static GlbFile Read(string path)
    {
        using var stream = File.OpenRead(path);
        using var reader = new BinaryReader(stream);

        if (stream.Length < 12)
        {
            throw new InvalidDataException($"{path} is too short to be a GLB");
        }

        var magic = reader.ReadUInt32();
        _ = reader.ReadUInt32();               // version
        var length = reader.ReadUInt32();
        if (magic != GlbMagic)
        {
            throw new InvalidDataException($"{path} is not a GLB (bad magic)");
        }

        var chunks = new List<Chunk>();
        JsonObject? gltf = null;
        while (stream.Position < length)
        {
            if (stream.Length - stream.Position < 8)
            {
                break;
            }
            var chunkLength = reader.ReadUInt32();
            var chunkType = reader.ReadUInt32();
            var data = reader.ReadBytes((int)chunkLength);
            // Chunks are padded to 4 bytes; the padding is not part of the data.
            var padding = (int)((4 - (chunkLength % 4)) % 4);
            if (padding > 0)
            {
                reader.ReadBytes(padding);
            }
            chunks.Add(new Chunk(chunkType, data));
            if (chunkType == ChunkJson && gltf is null)
            {
                gltf = JsonNode.Parse(Encoding.UTF8.GetString(data)) as JsonObject
                    ?? throw new InvalidDataException($"{path} has a JSON chunk that is not an object");
            }
        }

        if (gltf is null)
        {
            throw new InvalidDataException($"{path} has no JSON chunk");
        }
        return new GlbFile { Gltf = gltf, Chunks = chunks };
    }

    /// <summary>
    /// Re-emit the GLB with the (possibly edited) glTF JSON.
    ///
    /// Written to a temporary file and moved into place, so an interrupted run
    /// cannot leave a half-written GLB where a valid one used to be - these
    /// files are the output of a 20-minute Revit export.
    ///
    /// Returns the byte size written.
    /// </summary>
    public long Write(string path)
    {
        using var body = new MemoryStream();
        using (var writer = new BinaryWriter(body, Encoding.UTF8, leaveOpen: true))
        {
            foreach (var chunk in Chunks)
            {
                byte[] data;
                byte padByte;
                if (chunk.Type == ChunkJson)
                {
                    data = Encoding.UTF8.GetBytes(Gltf.ToJsonString(ChunkJsonOptions));
                    padByte = 0x20;
                }
                else
                {
                    data = chunk.Data;
                    padByte = 0x00;
                }

                var padding = (4 - (data.Length % 4)) % 4;
                writer.Write((uint)(data.Length + padding));
                writer.Write(chunk.Type);
                writer.Write(data);
                for (var i = 0; i < padding; i++)
                {
                    writer.Write(padByte);
                }
            }
        }

        var total = 12 + body.Length;
        var temporary = path + ".tmp";
        using (var output = File.Create(temporary))
        using (var writer = new BinaryWriter(output))
        {
            writer.Write(GlbMagic);
            writer.Write((uint)2);
            writer.Write((uint)total);
            body.Position = 0;
            body.CopyTo(output);
        }
        File.Move(temporary, path, overwrite: true);
        return total;
    }

    public static int? ElementIdFromName(string name)
    {
        foreach (var pattern in IdPatterns)
        {
            var match = pattern.Match(name);
            if (match.Success && int.TryParse(match.Groups[1].Value, out var id))
            {
                return id;
            }
        }
        return null;
    }

    /// <summary>child index -> parent index. glTF stores only the forward direction.</summary>
    public static Dictionary<int, int> Parents(JsonArray nodes)
    {
        var result = new Dictionary<int, int>();
        for (var index = 0; index < nodes.Count; index++)
        {
            if (nodes[index] is not JsonObject node || node["children"] is not JsonArray children)
            {
                continue;
            }
            foreach (var child in children)
            {
                if (child is not null && child.GetValueKind() == JsonValueKind.Number)
                {
                    result[child.GetValue<int>()] = index;
                }
            }
        }
        return result;
    }

    /// <summary>
    /// The Revit ElementId behind each node, or null.
    ///
    /// Reads `extras.elementId` first: once the stamper has run it is
    /// authoritative, and it is immune to the name rewriting three.js and
    /// Blender both do. Falls back to the node name, then to the nearest
    /// ancestor that resolves - Blender nests the mesh under a named empty often
    /// enough that ignoring the parent chain silently loses elements.
    /// </summary>
    public static int?[] ElementIds(JsonArray nodes)
    {
        var parentOf = Parents(nodes);

        var direct = new int?[nodes.Count];
        for (var index = 0; index < nodes.Count; index++)
        {
            var node = nodes[index] as JsonObject;
            int? found = null;
            if (node?["extras"] is JsonObject extras &&
                extras["elementId"] is JsonNode raw &&
                raw.GetValueKind() == JsonValueKind.Number)
            {
                // Python checks isinstance(int); a float here is not an id.
                if (raw.AsValue().TryGetValue<int>(out var asInt))
                {
                    found = asInt;
                }
            }
            found ??= ElementIdFromName(node?["name"]?.GetValue<string>() ?? string.Empty);
            direct[index] = found;
        }

        var resolved = new int?[nodes.Count];
        for (var index = 0; index < nodes.Count; index++)
        {
            var found = direct[index];
            var seen = new HashSet<int>();
            var cursor = index;
            while (found is null && parentOf.ContainsKey(cursor) && !seen.Contains(cursor))
            {
                seen.Add(cursor);
                cursor = parentOf[cursor];
                found = direct[cursor];
            }
            resolved[index] = found;
        }
        return resolved;
    }

    /// <summary>
    /// Triangles the scene will actually draw.
    ///
    /// Counted per NODE, not per mesh. glTF lets many nodes share one mesh, and
    /// this export does: the 1F set has 1,197 nodes over 650 meshes. Summing
    /// meshes under-reports the draw cost by that ratio - measured 237k against
    /// Blender's 409k for the same file - and a budget that reads low is worse
    /// than no budget.
    /// </summary>
    public static int TriangleCount(JsonObject gltf)
    {
        var accessors = gltf["accessors"] as JsonArray ?? [];
        int AccessorCount(int index) =>
            index >= 0 && index < accessors.Count && accessors[index] is JsonObject a
                ? a["count"]?.GetValue<int>() ?? 0
                : 0;

        var perMesh = new List<int>();
        foreach (var meshNode in gltf["meshes"] as JsonArray ?? [])
        {
            var total = 0;
            foreach (var primitiveNode in (meshNode as JsonObject)?["primitives"] as JsonArray ?? [])
            {
                if (primitiveNode is not JsonObject primitive)
                {
                    continue;
                }
                // glTF mode 4 is TRIANGLES, and is the default when omitted.
                if ((primitive["mode"]?.GetValue<int>() ?? 4) != 4)
                {
                    continue;
                }
                if (primitive["indices"] is JsonNode indices)
                {
                    total += AccessorCount(indices.GetValue<int>()) / 3;
                }
                else if ((primitive["attributes"] as JsonObject)?["POSITION"] is JsonNode position)
                {
                    total += AccessorCount(position.GetValue<int>()) / 3;
                }
            }
            perMesh.Add(total);
        }

        var drawn = 0;
        foreach (var nodeItem in gltf["nodes"] as JsonArray ?? [])
        {
            if ((nodeItem as JsonObject)?["mesh"] is JsonNode meshIndex)
            {
                var index = meshIndex.GetValue<int>();
                if (index >= 0 && index < perMesh.Count)
                {
                    drawn += perMesh[index];
                }
            }
        }
        return drawn;
    }

    /// <summary>The BimTwin stamp a GLB carries, if a stamper has run on it.</summary>
    public static JsonObject? StampOf(JsonObject gltf) =>
        ((gltf["asset"] as JsonObject)?["extras"] as JsonObject)?["bimtwin"] as JsonObject;
}
