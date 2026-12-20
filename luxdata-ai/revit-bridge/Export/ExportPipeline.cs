using System.Text.Json;
using System.Text.Json.Nodes;
using Autodesk.Revit.DB;
using BimTwin.RevitBridge.Commands;
using BimTwin.RevitBridge.Glb;
using BimTwin.RevitBridge.Worker;

namespace BimTwin.RevitBridge.Export;

/// <summary>
/// Revit -> FBX -> GLB -> stamped GLB + sidecar, as one operation.
///
/// Split into two phases on purpose, and the split is the whole design:
///
///   Phase A touches the Revit API, so it MUST run on Revit's UI thread and
///   Revit is frozen for its duration. Nothing can be done about that - FBX
///   export is UI-thread-only - so it is kept as short as possible and the user
///   is told it is happening.
///
///   Phase B is HTTP and file I/O with no Revit API at all, so it runs on a
///   background thread. Revit stays interactive and the TCP bridge keeps
///   answering while a 29 MB GLB is converted and rewritten.
///
/// Getting this backwards - doing Phase B on the UI thread, or Phase A off it -
/// produces either a frozen Revit for the whole run or an immediate crash.
/// </summary>
public static class ExportPipeline
{
    /// <summary>Everything Phase A produced, handed to Phase B.</summary>
    public sealed class Handoff
    {
        public required GeometryExport.Result Export { get; init; }
        public required Dictionary<int, GlbStamper.ElementIdentity> Identities { get; init; }
        public required List<string> BakedParameters { get; init; }
        public required string GlbPath { get; init; }
        public required string SidecarPath { get; init; }
        public string? ModelExtractPath { get; init; }
        public string? RoomsPath { get; init; }
    }

    /// <summary>
    /// Phase A. Revit UI thread only.
    ///
    /// Also writes the model extract when asked, and that default matters: the
    /// GLB records which document revision its uniqueIds came from, and a later
    /// twin build refuses the pairing if its extract says anything else. Taking
    /// both from this one document state is the only way to guarantee they
    /// agree - saving the model between the two exports is enough to break it.
    /// </summary>
    public static Handoff RunRevitPhase(
        Document doc,
        string viewName,
        string outputFolder,
        string baseName,
        IReadOnlyList<string> parameters,
        bool alsoExportModel,
        string? categoryScope,
        bool exportRooms,
        IProgress<string> log)
    {
        log.Report($"FBX 내보내는 중… 뷰 '{viewName}' (이 동안 Revit은 응답하지 않습니다)");

        var export = GeometryExport.Run(doc, new GeometryExport.Options
        {
            Folder = outputFolder,
            BaseName = baseName,
            ViewName = viewName,
            // The dialog remembers the last view per document, which is how
            // this model got exported from a 286-element working view twice.
            // The guard measures the view against the scope it is about to
            // extract and refuses rather than writing a 0.4 MB building.
            ScopeCategories = ExportScope.Categories(categoryScope),
        });
        log.Report($"  FBX {Megabytes(export.Bytes)} -> {export.FbxPath}");

        var view = GeometryExport.ResolveView3D(doc, viewName);
        log.Report(parameters.Count == 0
            ? "식별자 수집 중… (추가 파라미터 없음)"
            : $"식별자 + 파라미터 {parameters.Count}개 수집 중…");

        var identities = BuildIdentities(doc, view.Id, parameters, out var valuesRead);
        log.Report($"  요소 {identities.Count:N0}개, 파라미터 값 {valuesRead:N0}개");

        string? extractPath = null;
        if (alsoExportModel)
        {
            extractPath = WriteModelExtract(doc, outputFolder, baseName, categoryScope, log);
        }

        // Rooms come from the same document state as the geometry and the
        // extract, for the same reason the extract does: three artefacts from
        // one press cannot disagree about which revision they describe.
        string? roomsPath = null;
        if (exportRooms)
        {
            roomsPath = WriteRooms(doc, outputFolder, baseName, log);
        }

        return new Handoff
        {
            Export = export,
            Identities = identities,
            BakedParameters = parameters.ToList(),
            GlbPath = Path.Combine(outputFolder, baseName + ".glb"),
            SidecarPath = Path.Combine(outputFolder, baseName + "_ids.json"),
            ModelExtractPath = extractPath,
            RoomsPath = roomsPath,
        };
    }

    /// <summary>
    /// Phase B. Background thread. No Revit API may be touched from here.
    /// </summary>
    public static async Task<string> RunConversionPhaseAsync(
        Handoff handoff,
        string workerUrl,
        string workerToken,
        IProgress<string> log,
        CancellationToken cancel)
    {
        using var worker = new WorkerClient(workerUrl, workerToken);

        var probe = await worker.ProbeAsync(cancel).ConfigureAwait(false);
        if (probe is not null)
        {
            throw new InvalidOperationException(
                probe + ". blender-worker를 먼저 띄우십시오.");
        }

        log.Report($"GLB 변환 중… ({Path.GetFileName(handoff.Export.FbxPath)})");
        var lastStage = string.Empty;
        var progress = new Progress<WorkerClient.Progress>(p =>
        {
            var stage = p.Stage ?? string.Empty;
            if (stage != lastStage || p.Fraction is 1.0)
            {
                lastStage = stage;
                var percent = p.Fraction is { } f ? $"{f,4:P0} " : "     ";
                log.Report($"  {percent}{p.Message ?? stage}");
            }
        });

        var result = await worker
            .ConvertAsync(handoff.Export.FbxPath, handoff.GlbPath,
                          $"BimTwin {Path.GetFileNameWithoutExtension(handoff.GlbPath)}",
                          progress: progress, cancel: cancel)
            .ConfigureAwait(false);

        var scene = result["scene"] as JsonObject;
        log.Report($"  객체 {scene?["objects"]} · 삼각형 {scene?["triangles"]}");

        cancel.ThrowIfCancellationRequested();

        log.Report("BIM 식별자·파라미터 주입 중…");
        var container = GlbFile.Read(handoff.GlbPath);
        var summary = GlbStamper.Stamp(container, handoff.GlbPath, new GlbStamper.Options
        {
            Identities = handoff.Identities,
            // Both sides come from the same open document in the same session,
            // so this comparison cannot fail here. It is still written because
            // the importer reads it and refuses geometry that carries no verdict.
            GeometryStamp = ToJsonObject(handoff.Export.Stamp),
            DataStamp = ToJsonObject(handoff.Export.Stamp),
            BakedParameters = handoff.BakedParameters,
        });

        log.Report($"  노드 {summary.Nodes:N0} · uniqueId {summary.NodesStamped:N0} · "
                 + $"자산 없는 요소 {summary.ElementsWithoutAsset:N0} · id 없는 노드 {summary.NodesWithoutId:N0}");
        if (summary.ParameterValuesWritten > 0)
        {
            log.Report($"  파라미터 값 {summary.ParameterValuesWritten:N0}개를 노드 extras에 기록");
        }
        foreach (var note in summary.Notes)
        {
            log.Report("  ! " + note);
        }

        GlbStamper.WriteSidecar(GlbFile.Read(handoff.GlbPath), handoff.GlbPath, handoff.SidecarPath);
        log.Report($"  사이드카 -> {handoff.SidecarPath}");

        var lines = new List<string>
        {
            "완료.",
            $"  GLB      : {handoff.GlbPath} ({Megabytes(summary.Bytes ?? 0)})",
            $"  사이드카 : {handoff.SidecarPath}",
        };
        if (handoff.RoomsPath is not null)
        {
            lines.Add($"  실 데이터: {handoff.RoomsPath}");
        }
        if (handoff.ModelExtractPath is not null)
        {
            lines.Add($"  모델 추출: {handoff.ModelExtractPath}");
        }
        if (summary.NodesStamped == 0)
        {
            lines.Add("  ! uniqueId가 하나도 기록되지 않았습니다. 이 뷰의 요소가 "
                    + "식별자 수집 범위와 다릅니다 - 트윈 빌드가 이 GLB를 쓰지 못합니다.");
        }
        return string.Join(Environment.NewLine, lines);
    }

    /// <summary>
    /// elementId -> uniqueId (+ chosen parameters) for everything in the view.
    ///
    /// Scoped to the view because that is what the FBX contains. Reading the
    /// whole document instead would be slower and would bake values for elements
    /// no node can ever reference.
    /// </summary>
    private static Dictionary<int, GlbStamper.ElementIdentity> BuildIdentities(
        Document doc,
        ElementId viewId,
        IReadOnlyList<string> parameters,
        out int valuesRead)
    {
        var wanted = new HashSet<string>(parameters, StringComparer.Ordinal);
        var identities = new Dictionary<int, GlbStamper.ElementIdentity>();
        valuesRead = 0;

        foreach (var element in new FilteredElementCollector(doc, viewId)
                     .WhereElementIsNotElementType()
                     .ToElements())
        {
            var id = RevitFacts.IdValue(element.Id);
            if (id <= 0 || id > int.MaxValue)
            {
                continue;
            }

            Dictionary<string, string?>? values = null;
            if (wanted.Count > 0)
            {
                values = ParameterCatalog.Read(element, wanted);
                valuesRead += values.Count;
                if (values.Count == 0)
                {
                    values = null;
                }
            }

            identities[(int)id] = new GlbStamper.ElementIdentity
            {
                UniqueId = RevitFacts.Try(() => element.UniqueId),
                Parameters = values,
            };
        }
        return identities;
    }

    /// <summary>
    /// The asset + topology extract, written beside the geometry.
    ///
    /// Reuses the RPC command's own implementation rather than a second copy:
    /// the twin build reads this file, and an extract that differed from the
    /// bridge's would be a silent fork of the data model.
    /// </summary>
    private static string? WriteModelExtract(
        Document doc, string folder, string baseName, string? scope, IProgress<string> log)
    {
        try
        {
            log.Report($"모델 추출(JSON) 생성 중… 범위 '{scope ?? ExportScope.Mep}'");
            // The scope decides which categories are collected. Null means
            // the collector's own MEP defaults - the same payload the RPC
            // produces with no params.
            var payload = ExportMepModelCommand.Collect(doc, ParamsForScope(scope));
            var path = Path.Combine(folder, baseName + ".extract.json");
            File.WriteAllText(path, JsonSerializer.Serialize(payload, ExtractJson),
                              new System.Text.UTF8Encoding(false));
            var counts = payload.TryGetValue("counts", out var c) ? c : null;
            log.Report($"  {JsonSerializer.Serialize(counts, ExtractJson)} -> {path}");
            return path;
        }
        catch (Exception error)
        {
            // The geometry is already on disk and usable; losing the extract is
            // a degraded result, not a failed export.
            log.Report($"  ! 모델 추출 실패(형상은 정상): {error.Message}");
            return null;
        }
    }

    /// <summary>
    /// Turns a scope name into the collector's `categoryList` parameter.
    ///
    /// Null params means the collector's own MEP defaults, so the default
    /// category list keeps exactly one definition.
    /// </summary>
    /// <summary>
    /// The room schedule, written beside the geometry. Same reasoning as
    /// <see cref="WriteModelExtract"/>: reuse the RPC command's own
    /// implementation so the dialog and the bridge cannot fork.
    /// </summary>
    private static string? WriteRooms(Document doc, string folder, string baseName, IProgress<string> log)
    {
        try
        {
            log.Report("실(Room) 데이터 추출 중…");
            var payload = ExportRoomsCommand.Collect(doc);
            var path = Path.Combine(folder, baseName + ".rooms.json");
            File.WriteAllText(path, JsonSerializer.Serialize(payload, ExtractJson),
                              new System.Text.UTF8Encoding(false));
            var counts = payload.TryGetValue("counts", out var c) ? c : null;
            log.Report($"  {JsonSerializer.Serialize(counts, ExtractJson)} -> {path}");
            return path;
        }
        catch (Exception error)
        {
            // Same posture as the extract: the geometry is already on disk and
            // usable, so losing the room schedule is degraded, not failed.
            log.Report($"  ! 실 데이터 추출 실패(형상은 정상): {error.Message}");
            return null;
        }
    }

    private static Params ParamsForScope(string? scope)
    {
        var names = ExportScope.CategoryNames(scope);
        if (names is null)
        {
            return new Params(null);
        }

        var list = new JsonArray();
        foreach (var name in names)
        {
            list.Add(name);
        }

        return new Params(new JsonObject { ["categoryList"] = list });
    }

    private static readonly JsonSerializerOptions ExtractJson = new()
    {
        Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    private static JsonObject? ToJsonObject(Dictionary<string, object?> source) =>
        JsonNode.Parse(JsonSerializer.Serialize(source, ExtractJson)) as JsonObject;

    private static string Megabytes(long bytes) => $"{bytes / 1024.0 / 1024.0:F1} MB";
}
