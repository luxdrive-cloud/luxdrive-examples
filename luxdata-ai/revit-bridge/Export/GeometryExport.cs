using System.Text;
using System.Text.Json;
using Autodesk.Revit.DB;
using Autodesk.Revit.UI;
using BimTwin.RevitBridge.Commands;

namespace BimTwin.RevitBridge.Export;

/// <summary>
/// The FBX export itself, with no transport attached.
///
/// Extracted from <see cref="ExportGeometryCommand"/> because there are now two
/// callers that must behave identically: the JSON-RPC command, and the ribbon
/// dialog. The dialog cannot go through the command, because a ribbon handler is
/// *already on Revit's UI thread* - routing it through <c>RevitTask</c> would
/// enqueue work that only that same thread can drain, and deadlock until the
/// timeout. So both callers land here instead, and this class touches no
/// transport, no ExternalEvent and no UI.
///
/// Everything here needs the Revit API and therefore the UI thread. Nothing here
/// does file conversion or network I/O - that is deliberately left to the caller
/// so it can be run off-thread while Revit stays responsive.
/// </summary>
public static class GeometryExport
{
    /// <summary>What to export. Defaults match the RPC command's historical ones.</summary>
    public sealed class Options
    {
        /// <summary>Absolute path on the Revit host. Required.</summary>
        public required string Folder { get; init; }

        /// <summary>Base file name without extension. Null means the document title.</summary>
        public string? BaseName { get; init; }

        /// <summary>Null means the active 3D view, else the first non-template one.</summary>
        public string? ViewName { get; init; }

        public bool StopOnError { get; init; } = true;
        public bool WithoutBoundaryEdges { get; init; } = true;
        public bool UseLevelsOfDetail { get; init; }
        public int LevelsOfDetailValue { get; init; } = 8;

        /// <summary>
        /// The categories the extract will collect, so the view can be checked
        /// against them. Null skips the check.
        /// </summary>
        public IReadOnlyList<BuiltInCategory>? ScopeCategories { get; init; }

        /// <summary>
        /// Refuse the export when the chosen view shows less than this fraction
        /// of the scope's elements. See <see cref="MeasureCoverage"/> for why
        /// this is the signal and not the view's type or name.
        /// </summary>
        public double MinViewCoverage { get; init; } = 0.25;

        /// <summary>Export anyway. For a deliberately partial view.</summary>
        public bool AllowPartialView { get; init; }
    }

    /// <summary>
    /// How much of the model a view actually shows.
    /// </summary>
    /// <remarks>
    /// This exists because the obvious guards do not work. "Is it a 3D view?"
    /// catches nothing - Revit's FBX exporter only accepts 3D views, so the
    /// bad one is a 3D view too. "Is the name {3D}?" is a naming convention,
    /// not a fact. What actually separates a good export from a useless one is
    /// how many elements the view puts in front of the exporter.
    ///
    /// Measured on 2_サンプル意匠, same document, same moment:
    ///   view {3D}  -> 5,024 of 6,327 scope elements, FBX 22.5 MB
    ///   view AW1   -> 286 of 6,327 (4.5%),           FBX  0.4 MB
    ///
    /// The export dialog remembers the last view per document, so AW1 was
    /// picked twice by default and produced a 0.4 MB file twice. Nothing
    /// downstream complained: the GLB converted, the stamp matched, the
    /// importer verified the revision. It was simply a building with almost
    /// nothing in it, which is exactly the kind of wrong this codebase refuses
    /// to pass on silently.
    /// </remarks>
    public sealed class Coverage
    {
        public required int InView { get; init; }
        public required int InDocument { get; init; }
        /// <summary>0 when the document holds nothing in scope.</summary>
        public double Ratio => InDocument == 0 ? 0 : (double)InView / InDocument;

        public Dictionary<string, object?> ToDictionary() => new()
        {
            ["elementsInView"] = InView,
            ["elementsInDocument"] = InDocument,
            ["ratio"] = Math.Round(Ratio, 4),
        };
    }

    /// <summary>
    /// Count the scope's elements in the view, and in the whole document.
    /// Returns null when there is no scope to measure against.
    /// </summary>
    public static Coverage? MeasureCoverage(
        Document doc, View view, IReadOnlyList<BuiltInCategory>? categories)
    {
        if (categories is null || categories.Count == 0) return null;

        var filter = new LogicalOrFilter(
            categories.Distinct()
                .Select(c => (ElementFilter)new ElementCategoryFilter(c))
                .ToList());

        var inView = new FilteredElementCollector(doc, view.Id)
            .WhereElementIsNotElementType().WherePasses(filter).GetElementCount();
        var inDoc = new FilteredElementCollector(doc)
            .WhereElementIsNotElementType().WherePasses(filter).GetElementCount();

        return new Coverage { InView = inView, InDocument = inDoc };
    }

    /// <summary>
    /// What the export produced. `Stamp` is the same dictionary written to the
    /// `.stamp.json` sidecar, and the GLB stamper needs it later, so it is
    /// returned rather than only persisted.
    /// </summary>
    public sealed class Result
    {
        public required string FbxPath { get; init; }
        public required long Bytes { get; init; }
        public required Dictionary<string, object?> ViewInfo { get; init; }
        public required Dictionary<string, object?> Stamp { get; init; }
        public string? StampPath { get; init; }

        /// <summary>
        /// The exact dictionary the RPC used to return. Kept as its own method so
        /// the wire shape cannot drift when the in-process callers change.
        /// </summary>
        public Dictionary<string, object?> ToRpcResult() => new()
        {
            ["path"] = FbxPath,
            ["bytes"] = Bytes,
            ["view"] = ViewInfo,
            // Was the bare title; now the full revision stamp. Downstream reads
            // `document.title`, so the old field survives as a sub-key.
            ["document"] = Stamp,
            ["stampPath"] = StampPath,
            ["note"] = "Exported the geometry visible in this 3D view. Control scope with "
                     + "Revit view filters, then re-run.",
            ["nextStep"] = "blender-worker converts it: POST /jobs "
                         + "{\"type\":\"convert\",\"params\":{\"source\":\"<path>\",\"target\":\"<out>.glb\"}}. "
                         + "Then stamp UniqueIds into the GLB: "
                         + "python tools/glb_stamp.py <out>.glb --extract <extract>.json "
                         + "--geometry-stamp <stampPath>",
        };
    }

    public static Result Run(UIApplication app, Options options)
    {
        var uiDoc = app.ActiveUIDocument
            ?? throw new InvalidOperationException("no document is open in Revit");
        return Run(uiDoc.Document, options);
    }

    public static Result Run(Document doc, Options options)
    {
        var baseName = options.BaseName ?? SanitiseFileName(doc.Title);
        var view = ResolveView3D(doc, options.ViewName);

        // Checked BEFORE the export, because the export is the slow part and a
        // view that shows nothing still takes minutes to tessellate.
        var coverage = MeasureCoverage(doc, view, options.ScopeCategories);
        if (coverage is not null
            && !options.AllowPartialView
            && coverage.Ratio < options.MinViewCoverage)
        {
            throw new InvalidOperationException(
                $"뷰 '{view.Name}'에는 범위 카테고리 요소가 {coverage.InView:N0}개만 "
                + $"보입니다. 문서 전체에는 {coverage.InDocument:N0}개가 있습니다 "
                + $"({coverage.Ratio:P1}). 이대로 내보내면 거의 빈 FBX가 나오고, "
                + "변환·스탬프·임포트는 전부 통과하므로 아무도 알려주지 않습니다.\n"
                + "전체 3D 뷰(보통 '{3D}')를 고르거나, 일부만 내보내는 것이 의도라면 "
                + "allowPartialView 를 켜십시오.");
        }

        Directory.CreateDirectory(options.Folder);

        var exportOptions = new FBXExportOptions
        {
            StopOnError = options.StopOnError,
            WithoutBoundaryEdges = options.WithoutBoundaryEdges,
            UseLevelsOfDetail = options.UseLevelsOfDetail,
            LevelsOfDetailValue = options.LevelsOfDetailValue,
        };

        // The FBX overload takes a legacy ViewSet, not ICollection<ElementId>.
        // Checked by reflection against this build's RevitAPI.dll: passing a
        // List<ElementId> silently binds to the SATExportOptions overload
        // instead and fails to compile against FBXExportOptions.
        var views = new ViewSet();
        views.Insert(view);

        // Export writes files to disk but does not touch the model, so no
        // Transaction is needed and the read-only guarantee still holds.
        var ok = doc.Export(options.Folder, baseName, views, exportOptions);

        var expected = Path.Combine(options.Folder, baseName + ".fbx");
        var written = File.Exists(expected)
            ? expected
            : Directory.EnumerateFiles(options.Folder, baseName + "*.fbx").FirstOrDefault();

        if (!ok || written is null)
        {
            throw new InvalidOperationException(
                $"Revit reported export {(ok ? "success" : "failure")} but no .fbx was found "
                + $"in '{options.Folder}' for base name '{baseName}'. "
                + "A view with nothing visible produces no file.");
        }

        var viewInfo = new Dictionary<string, object?>
        {
            ["name"] = RevitFacts.Try(() => view.Name),
            ["elementId"] = RevitFacts.IdValue(view.Id),
            ["uniqueId"] = RevitFacts.Try(() => view.UniqueId),
            ["detailLevel"] = RevitFacts.Try(() => view.DetailLevel.ToString()),
            // Recorded even when the guard passes: a later reader asking "why
            // is this set thin?" gets the answer from the stamp instead of
            // having to reopen Revit.
            ["sectionBoxActive"] = RevitFacts.TryValue(() => view.IsSectionBoxActive),
            ["cropBoxActive"] = RevitFacts.TryValue(() => view.CropBoxActive),
            ["coverage"] = coverage?.ToDictionary(),
        };

        var bytes = new FileInfo(written).Length;

        var stamp = RevitFacts.DocumentStamp(doc);
        stamp["export"] = new Dictionary<string, object?>
        {
            ["kind"] = "fbx",
            ["file"] = Path.GetFileName(written),
            ["bytes"] = bytes,
            // Round-trip safe and sortable; the local offset says which clock
            // produced it, which matters when comparing against an extract.
            ["exportedAt"] = DateTimeOffset.Now.ToString("o"),
            ["view"] = viewInfo,
        };

        return new Result
        {
            FbxPath = written,
            Bytes = bytes,
            ViewInfo = viewInfo,
            Stamp = stamp,
            StampPath = WriteStamp(options.Folder, baseName, stamp),
        };
    }

    /// <summary>
    /// Persist the revision stamp beside the FBX.
    ///
    /// It has to be a file, not just the RPC result: the FBX travels on to
    /// blender-worker and Blender, neither of which knows anything about this
    /// response, and whoever stamps the GLB afterwards needs to know which
    /// revision the ElementIds inside it came from. A failure here is reported
    /// rather than thrown - the FBX is already on disk and still usable.
    /// </summary>
    private static string? WriteStamp(string folder, string baseName, Dictionary<string, object?> stamp)
    {
        try
        {
            var path = Path.Combine(folder, baseName + ".stamp.json");
            var json = JsonSerializer.Serialize(stamp, StampJson);
            File.WriteAllText(path, json, new UTF8Encoding(false));
            return path;
        }
        catch (Exception error)
        {
            return $"(not written: {error.Message})";
        }
    }

    private static readonly JsonSerializerOptions StampJson = new()
    {
        WriteIndented = true,
        // Model names are Japanese here; escaping them would make the stamp
        // unreadable for no benefit in a local file.
        Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    /// <summary>
    /// Every 3D view that can actually be exported, for a picker.
    ///
    /// Templates are excluded because `Document.Export` rejects them, so offering
    /// one would be offering a guaranteed failure.
    /// </summary>
    public static IReadOnlyList<View3D> ListView3D(Document doc) =>
        new FilteredElementCollector(doc)
            .OfClass(typeof(View3D))
            .Cast<View3D>()
            .Where(v => !v.IsTemplate)
            .OrderBy(v => RevitFacts.Try(() => v.Name) ?? string.Empty, StringComparer.OrdinalIgnoreCase)
            .ToList();

    public static View3D ResolveView3D(Document doc, string? viewName)
    {
        if (!string.IsNullOrWhiteSpace(viewName))
        {
            var match = new FilteredElementCollector(doc)
                .OfClass(typeof(View3D))
                .Cast<View3D>()
                .FirstOrDefault(v => !v.IsTemplate &&
                                     string.Equals(v.Name, viewName, StringComparison.OrdinalIgnoreCase));
            if (match is null)
            {
                var available = new FilteredElementCollector(doc)
                    .OfClass(typeof(View3D))
                    .Cast<View3D>()
                    .Where(v => !v.IsTemplate)
                    .Select(v => v.Name)
                    .Take(40)
                    .ToList();
                throw new ArgumentException(
                    $"no 3D view named '{viewName}'. Available: {string.Join(", ", available)}");
            }
            return match;
        }

        if (doc.ActiveView is View3D active && !active.IsTemplate)
        {
            return active;
        }

        // FBX export requires a 3D view; fall back to the first one rather than
        // failing, but say which was used.
        var fallback = new FilteredElementCollector(doc)
            .OfClass(typeof(View3D))
            .Cast<View3D>()
            .FirstOrDefault(v => !v.IsTemplate);

        return fallback ?? throw new InvalidOperationException(
            "FBX export needs a 3D view, and this document has none. "
            + "Open a 3D view in Revit, or pass 'viewName'.");
    }

    public static string SanitiseFileName(string name)
    {
        var invalid = Path.GetInvalidFileNameChars();
        var cleaned = new string(name.Select(c => invalid.Contains(c) ? '_' : c).ToArray());
        return string.IsNullOrWhiteSpace(cleaned) ? "export" : cleaned;
    }
}
