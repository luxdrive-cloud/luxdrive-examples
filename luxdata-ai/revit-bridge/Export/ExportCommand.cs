using Autodesk.Revit.Attributes;
using Autodesk.Revit.DB;
using Autodesk.Revit.UI;
using BimTwin.RevitBridge.UI;

namespace BimTwin.RevitBridge.Export;

/// <summary>
/// The ribbon button: open the export dialog.
///
/// Note what this class does NOT do. It never goes through `RevitTask` or the
/// JSON-RPC commands, even though they do the same export. A ribbon handler is
/// already running on Revit's UI thread, and `RevitTask.Run` enqueues work that
/// only that same thread can drain - so awaiting it from here would deadlock
/// until the timeout fires. It calls <see cref="ExportPipeline"/> directly
/// instead.
///
/// Deliberately no `using System.Windows.Forms` either: it would make
/// `View` ambiguous against `Autodesk.Revit.DB.View`. The dialog is shown
/// through a static helper so WinForms stays inside UI/.
/// </summary>
[Transaction(TransactionMode.ReadOnly)]
public sealed class ExportCommand : IExternalCommand
{
    public Result Execute(ExternalCommandData commandData, ref string message, ElementSet elements)
    {
        var uiApp = commandData.Application;
        var uiDoc = uiApp.ActiveUIDocument;
        if (uiDoc is null)
        {
            message = "열린 문서가 없습니다.";
            return Result.Failed;
        }
        var doc = uiDoc.Document;

        var views = GeometryExport.ListView3D(doc);
        if (views.Count == 0)
        {
            TaskDialog.Show("BimTwin 내보내기",
                "이 문서에 내보낼 수 있는 3D 뷰가 없습니다. 3D 뷰를 하나 만든 뒤 다시 시도하십시오.");
            return Result.Cancelled;
        }

        // Keyed per document: BaseName decides the output filenames, so one
        // shared record meant the second model exported silently overwrote the
        // first model's artefacts. Project Information is one element per
        // document, so its UniqueId is the stable key (RevitFacts.DocumentStamp
        // explains why element UniqueId prefixes are not).
        string? documentKey = null;
        try { documentKey = doc.ProjectInformation?.UniqueId; }
        catch { /* Never block an export over a settings key. */ }

        var settings = ExportSettings.Load(documentKey, doc.Title);
        settings.OutputFolder ??= DefaultFolder(doc);
        settings.BaseName ??= GeometryExport.SanitiseFileName(doc.Title);

        var model = new ExportDialog.Model
        {
            DocumentTitle = doc.Title,
            ViewNames = views.Select(v => v.Name).ToList(),
            CategoryScopes = ExportScope.Names,
            Settings = settings,

            // Runs on the UI thread from the dialog's own event handler, which
            // is where Revit API access is legal.
            ParametersForView = viewName =>
            {
                var view = GeometryExport.ResolveView3D(doc, viewName);
                return ParameterCatalog.Collect(doc, view.Id)
                    .Select(c => new ExportDialog.ParameterOption(c.Name, c.SampleHits, c.Example))
                    .ToList();
            },

            // How the list was gathered belongs with the code that gathers it,
            // not in the dialog - which is also what keeps UI/ free of Revit.
            ParameterNote = count =>
                $"이 뷰에서 카테고리당 최대 {ParameterCatalog.DefaultSamplePerCategory}개 요소를 "
                + $"표본으로 수집한 {count}개입니다. 표본 기반이라 드물게 쓰이는 파라미터는 "
                + "빠질 수 있습니다.",

            Run = async (request, log, cancel) =>
            {
                // Phase A - Revit API, UI thread, Revit frozen. We are already
                // on that thread here, so it runs inline. The yield first lets
                // the warning actually paint before everything stops.
                await Task.Yield();
                var handoff = ExportPipeline.RunRevitPhase(
                    doc,
                    request.ViewName,
                    request.OutputFolder,
                    request.BaseName,
                    request.Parameters,
                    request.AlsoExportModel,
                    request.CategoryScope,
                    request.ExportRooms,
                    log);

                // Phase B - no Revit API. Off the UI thread so Revit and the
                // TCP bridge both stay alive while a 29 MB GLB is rewritten.
                return await Task.Run(
                    () => ExportPipeline.RunConversionPhaseAsync(
                        handoff, request.WorkerUrl, request.WorkerToken, log, cancel),
                    cancel).ConfigureAwait(true);
            },
        };

        ExportDialog.ShowFor(uiApp.MainWindowHandle, model);
        return Result.Succeeded;
    }

    /// <summary>Next to the model if it has been saved, else the user's documents.</summary>
    private static string DefaultFolder(Document doc)
    {
        try
        {
            if (!string.IsNullOrWhiteSpace(doc.PathName))
            {
                return Path.GetDirectoryName(doc.PathName)!;
            }
        }
        catch
        {
            // Never saved, or a path we cannot read.
        }
        return Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
    }
}
