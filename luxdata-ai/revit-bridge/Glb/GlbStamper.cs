using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace BimTwin.RevitBridge.Glb;

/// <summary>
/// Write Revit identity, and optionally chosen BIM parameters, into a GLB.
///
/// A port of `tools/glb_stamp.py` plus `tools/glb_element_ids.py`. The Python
/// pair still drives the batch pipeline; this one lets the add-in finish a
/// single-GLB export in process.
///
/// One difference, and it is the reason the C# version is worth having: Python
/// reads the `elementId -> uniqueId` map out of a `bimtwin_export_model` extract
/// file, so the extract and the FBX can come from different document revisions
/// and the whole revision-guard machinery exists to catch that. The add-in reads
/// both from the same open Document in the same session, so they cannot
/// disagree. The guard is still written into the stamp - the importer reads it
/// and would refuse the pairing without it - it just always passes here.
///
/// No Revit types are referenced: the caller supplies an already-built map, so
/// this stays testable against the Python implementation without Revit.
/// </summary>
public static class GlbStamper
{
    /// <summary>
    /// Keys the stamper owns. A BIM parameter that happens to share one of these
    /// names must not be allowed to overwrite the identity the whole pipeline
    /// joins on.
    /// </summary>
    private static readonly HashSet<string> ReservedExtras =
        new(StringComparer.Ordinal) { "elementId", "uniqueId" };

    public sealed class ElementIdentity
    {
        public string? UniqueId { get; init; }

        /// <summary>Chosen BIM parameters, already stringified. Key = Revit display name.</summary>
        public IReadOnlyDictionary<string, string?>? Parameters { get; init; }
    }

    public sealed class Options
    {
        public required IReadOnlyDictionary<int, ElementIdentity> Identities { get; init; }

        /// <summary>Contents of the `.stamp.json` written beside the FBX.</summary>
        public JsonObject? GeometryStamp { get; init; }

        /// <summary>Document stamp of whatever supplied the identities.</summary>
        public JsonObject? DataStamp { get; init; }

        /// <summary>Parameter names the caller asked to bake, for the manifest.</summary>
        public IReadOnlyList<string> BakedParameters { get; init; } = [];

        public bool DryRun { get; init; }
    }

    public sealed class Summary
    {
        public required string File { get; init; }
        public required int Nodes { get; init; }
        public required int DistinctElementIds { get; init; }
        public required int NodesStamped { get; init; }
        public required int NodesWithoutId { get; init; }
        public required int ElementsWithoutAsset { get; init; }
        public required bool? RevisionMatch { get; init; }
        public required List<string> Notes { get; init; }
        public required int ParameterValuesWritten { get; init; }
        public long? Bytes { get; set; }
        public List<string> SampleWithoutId { get; init; } = [];
    }

    /// <summary>
    /// Do the geometry export and the id map come from the same revision?
    ///
    /// Null means unknowable - the geometry stamp is missing (any GLB produced
    /// before this tool existed) or the document was never saved, so there is no
    /// versionGuid to compare. That is reported as unknown rather than as a
    /// pass: a check that silently succeeds when it cannot run is worse than no
    /// check.
    /// </summary>
    public static (bool? Match, List<string> Notes) RevisionMatch(JsonObject? geometry, JsonObject? data)
    {
        var notes = new List<string>();
        if (geometry is null || data is null)
        {
            notes.Add(
                "no geometry stamp supplied, so the geometry revision is unknown. "
                + "Pass --geometry-stamp <name>.stamp.json from the Revit export to "
                + "make this verifiable.");
            return (null, notes);
        }

        string? Text(JsonObject o, string key) => o[key]?.GetValue<string>();
        string? Number(JsonObject o, string key) => o[key]?.ToJsonString();

        var projectGeometry = Text(geometry, "projectInfoUniqueId");
        var projectData = Text(data, "projectInfoUniqueId");
        if (!string.IsNullOrEmpty(projectGeometry) && !string.IsNullOrEmpty(projectData)
            && projectGeometry != projectData)
        {
            notes.Add(
                $"DIFFERENT DOCUMENTS: geometry is from '{Text(geometry, "title")}' and the "
                + $"id map from '{Text(data, "title")}'. The ElementIds mean different things "
                + "in each; this stamping is not meaningful.");
            return (false, notes);
        }

        var versionGeometry = Text(geometry, "versionGuid");
        var versionData = Text(data, "versionGuid");
        if (string.IsNullOrEmpty(versionGeometry) || string.IsNullOrEmpty(versionData))
        {
            notes.Add("one side has no versionGuid (unsaved document), so the revision "
                      + "cannot be compared.");
            return (null, notes);
        }

        if (versionGeometry != versionData)
        {
            notes.Add(
                "REVISION MISMATCH: geometry was exported from revision "
                + $"{versionGeometry} (save #{Number(geometry, "numberOfSaves")}) and the id map "
                + $"from {versionData} (save #{Number(data, "numberOfSaves")}). ElementIds are "
                + "only unique within a revision, so some uniqueIds written here may be "
                + "wrong. Re-export both from one revision.");
            return (false, notes);
        }

        foreach (var (side, stamp) in new[] { ("geometry export", geometry), ("id map", data) })
        {
            if (stamp["isModified"]?.GetValue<bool>() == true)
            {
                notes.Add(
                    $"the {side} was taken with unsaved edits in the model, so its "
                    + "versionGuid names the previous save. The match above is only as "
                    + "good as those edits were harmless.");
            }
        }
        return (true, notes);
    }

    public static Summary Stamp(GlbFile container, string path, Options options)
    {
        var nodes = container.Nodes;
        var ids = GlbFile.ElementIds(nodes);

        var stamped = 0;
        var parameterValues = 0;
        var unmatched = new HashSet<int>();
        var withoutId = new List<string>();

        for (var index = 0; index < nodes.Count; index++)
        {
            var node = nodes[index] as JsonObject;
            if (node is null)
            {
                continue;
            }
            var elementId = ids[index];
            if (elementId is null)
            {
                var name = node["name"]?.GetValue<string>();
                withoutId.Add(string.IsNullOrEmpty(name) ? "(unnamed)" : name);
                continue;
            }

            var extras = node["extras"] as JsonObject;
            if (extras is null)
            {
                extras = [];
                node["extras"] = extras;
            }
            extras["elementId"] = elementId.Value;

            options.Identities.TryGetValue(elementId.Value, out var identity);

            if (!string.IsNullOrEmpty(identity?.UniqueId))
            {
                extras["uniqueId"] = identity!.UniqueId;
                stamped++;
            }
            else
            {
                // Architectural context (walls, slabs) is in the geometry but
                // outside the extract's MEP categories, so it legitimately has
                // no asset. Leave uniqueId absent rather than inventing one.
                extras.Remove("uniqueId");
                unmatched.Add(elementId.Value);
            }

            if (identity?.Parameters is { Count: > 0 } parameters)
            {
                foreach (var (key, value) in parameters)
                {
                    if (string.IsNullOrWhiteSpace(key) || ReservedExtras.Contains(key) || value is null)
                    {
                        continue;
                    }
                    extras[key] = value;
                    parameterValues++;
                }
            }
        }

        var (match, notes) = RevisionMatch(options.GeometryStamp, options.DataStamp);
        var distinct = ids.Where(i => i is not null).Distinct().Count();

        var asset = container.Gltf["asset"] as JsonObject;
        if (asset is null)
        {
            asset = [];
            container.Gltf["asset"] = asset;
        }
        var assetExtras = asset["extras"] as JsonObject;
        if (assetExtras is null)
        {
            assetExtras = [];
            asset["extras"] = assetExtras;
        }

        var counts = new JsonObject
        {
            ["nodes"] = nodes.Count,
            ["distinctElementIds"] = distinct,
            ["nodesWithUniqueId"] = stamped,
            ["nodesWithoutElementId"] = withoutId.Count,
            ["elementIdsWithoutAsset"] = unmatched.Count,
        };

        var notesArray = new JsonArray();
        foreach (var note in notes)
        {
            notesArray.Add(note);
        }

        var baked = new JsonArray();
        foreach (var name in options.BakedParameters)
        {
            baked.Add(name);
        }

        // A GLB stamped before the FabTwin -> BimTwin rename carries the stamp
        // under the old key. Leaving it would put two stamps in one file, and
        // the stale one looks every bit as authoritative as the live one.
        assetExtras.Remove("fabtwin");

        assetExtras["bimtwin"] = new JsonObject
        {
            ["stampVersion"] = GlbFile.StampVersion,
            // Which revision the geometry came from, and which the id map came
            // from. Kept separate on purpose: they are two different exports and
            // the whole point of the stamp is that they can disagree.
            ["geometry"] = options.GeometryStamp?.DeepClone(),
            ["data"] = options.DataStamp?.DeepClone(),
            ["revisionMatch"] = match,
            ["notes"] = notesArray,
            ["counts"] = counts,
            // New in stampVersion 2: which BIM parameters were baked into the
            // node extras. Without this, a consumer cannot tell an absent
            // parameter from one that was never requested.
            ["bakedParameters"] = baked,
            ["note"] = "extras.uniqueId on each node is the persistent asset id "
                     + "(Revit Element.UniqueId). extras.elementId is valid only "
                     + "within the revision named above.",
        };

        var summary = new Summary
        {
            File = Path.GetFileName(path),
            Nodes = nodes.Count,
            DistinctElementIds = distinct,
            NodesStamped = stamped,
            NodesWithoutId = withoutId.Count,
            ElementsWithoutAsset = unmatched.Count,
            RevisionMatch = match,
            Notes = notes,
            ParameterValuesWritten = parameterValues,
            SampleWithoutId = withoutId.Take(3).ToList(),
        };

        if (!options.DryRun)
        {
            summary.Bytes = container.Write(path);
        }
        return summary;
    }

    /// <summary>
    /// The `_ids.json` sidecar, as `tools/glb_element_ids.py` writes it.
    ///
    /// The importer joins geometry to assets through this file rather than
    /// re-reading the GLB, so its shape is a contract.
    /// </summary>
    public static JsonObject BuildSidecar(GlbFile container, string glbPath)
    {
        var nodes = container.Nodes;
        var resolved = GlbFile.ElementIds(nodes);

        var ids = new SortedSet<int>();
        var uniqueIds = new SortedSet<string>(StringComparer.Ordinal);

        for (var index = 0; index < nodes.Count; index++)
        {
            if (resolved[index] is int id)
            {
                ids.Add(id);
            }
            if ((nodes[index] as JsonObject)?["extras"] is JsonObject extras &&
                extras["uniqueId"]?.GetValue<string>() is { Length: > 0 } unique)
            {
                uniqueIds.Add(unique);
            }
        }

        var idArray = new JsonArray();
        foreach (var id in ids)
        {
            idArray.Add(id);
        }
        var uniqueArray = new JsonArray();
        foreach (var unique in uniqueIds)
        {
            uniqueArray.Add(unique);
        }

        return new JsonObject
        {
            ["elementIds"] = idArray,
            ["uniqueIds"] = uniqueArray,
            // Carried through so the importer can check the geometry and the
            // asset extract against each other without re-reading the GLB.
            ["stamp"] = GlbFile.StampOf(container.Gltf)?.DeepClone(),
            ["source"] = Path.GetFileName(glbPath),
            ["bytes"] = new FileInfo(glbPath).Length,
            ["triangles"] = GlbFile.TriangleCount(container.Gltf),
            ["nodes"] = nodes.Count,
        };
    }

    public static void WriteSidecar(GlbFile container, string glbPath, string outPath)
    {
        var json = BuildSidecar(container, glbPath).ToJsonString(SidecarJson);
        File.WriteAllText(outPath, json, new UTF8Encoding(false));
    }

    private static readonly JsonSerializerOptions SidecarJson = new()
    {
        WriteIndented = false,
        // Revit models here carry Japanese and Korean names; escaping them would
        // make the sidecar unreadable for no benefit in a local file.
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };
}
