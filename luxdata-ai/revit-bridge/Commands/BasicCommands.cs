using Autodesk.Revit.DB;
using Autodesk.Revit.UI;

namespace BimTwin.RevitBridge.Commands;

/// <summary>
/// Connection test.
///
/// Deviates from the npm tool's description on purpose: a modal TaskDialog
/// blocks Revit's UI thread, which is the very thread servicing this request,
/// so the caller would hang until somebody clicked OK - and every other bridge
/// request would queue behind it. Facts are returned instead, and the dialog is
/// opt-in via showDialog.
/// </summary>
public sealed class SayHelloCommand : BridgeInfoProvider, IBridgeCommand
{
    public string Method => "say_hello";

    public Task<object?> InvokeAsync(System.Text.Json.Nodes.JsonNode? parameters)
        => Execution.RevitTask.Run(app =>
        {
            var p = new Params(parameters);
            var message = p.String("message", "Hello MCP!")!;

            if (p.Bool("showDialog", false))
            {
                TaskDialog.Show("BimTwin Revit Bridge", message);
            }

            var doc = app.ActiveUIDocument?.Document;
            return (object?)new Dictionary<string, object?>
            {
                ["ok"] = true,
                ["message"] = message,
                ["dialogShown"] = p.Bool("showDialog", false),
                ["note"] = "Pass showDialog=true to pop a dialog in Revit. It is off by "
                         + "default because a modal dialog blocks the bridge until dismissed.",
                ["bridge"] = Info(),
                ["revitVersion"] = RevitFacts.Try(() => app.Application.VersionNumber),
                ["revitBuild"] = RevitFacts.Try(() => app.Application.VersionBuild),
                ["documentTitle"] = RevitFacts.Try(() => doc?.Title),
                ["documentPath"] = RevitFacts.Try(() => doc?.PathName),
            };
        }, TimeSpan.FromSeconds(30));
}

public abstract class BridgeInfoProvider
{
    protected static Dictionary<string, object?> Info() => new()
    {
        ["name"] = "BimTwin.RevitBridge",
        ["version"] = App.BridgeVersion,
        ["targetRevit"] = "2027 (.NET 10)",
    };
}

/// <summary>Everything this bridge implements, so a caller can discover the surface.</summary>
public sealed class BridgeInfoCommand(CommandRegistry registry) : BridgeInfoProvider, IBridgeCommand
{
    public string Method => "bridge_info";

    public Task<object?> InvokeAsync(System.Text.Json.Nodes.JsonNode? parameters)
        => Task.FromResult<object?>(new Dictionary<string, object?>
        {
            ["bridge"] = Info(),
            ["implementedMethods"] = registry.Names,
            ["notImplemented"] = App.KnownButUnimplemented,
        });
}

public sealed class GetCurrentViewInfoCommand : RevitCommand
{
    public override string Method => "get_current_view_info";

    protected override object? Execute(UIApplication app, Params parameters)
    {
        var uiDoc = app.ActiveUIDocument
            ?? throw new InvalidOperationException("no document is open in Revit");
        var doc = uiDoc.Document;
        var view = doc.ActiveView
            ?? throw new InvalidOperationException("there is no active view");

        var info = new Dictionary<string, object?>
        {
            ["uniqueId"] = RevitFacts.Try(() => view.UniqueId),
            ["elementId"] = RevitFacts.IdValue(view.Id),
            ["name"] = RevitFacts.Try(() => view.Name),
            ["viewType"] = RevitFacts.Try(() => view.ViewType.ToString()),
            ["scale"] = RevitFacts.Try(() => view.Scale.ToString()),
            ["detailLevel"] = RevitFacts.Try(() => view.DetailLevel.ToString()),
            ["displayStyle"] = RevitFacts.Try(() => view.DisplayStyle.ToString()),
            ["discipline"] = RevitFacts.Try(() => view.Discipline.ToString()),
            ["isTemplate"] = view.IsTemplate,
            ["cropBoxActive"] = RevitFacts.Try(() => view.CropBoxActive.ToString()),
            ["levelName"] = RevitFacts.Try(() => (doc.GetElement(view.LevelId))?.Name),
            ["document"] = new Dictionary<string, object?>
            {
                ["title"] = RevitFacts.Try(() => doc.Title),
                ["path"] = RevitFacts.Try(() => doc.PathName),
                ["isWorkshared"] = doc.IsWorkshared,
                ["isFamily"] = doc.IsFamilyDocument,
            },
        };

        return info;
    }
}

public sealed class GetSelectedElementsCommand : RevitCommand
{
    public override string Method => "get_selected_elements";

    protected override object? Execute(UIApplication app, Params parameters)
    {
        var uiDoc = app.ActiveUIDocument
            ?? throw new InvalidOperationException("no document is open in Revit");
        var doc = uiDoc.Document;
        var limit = parameters.Int("limit", 200);
        var includeParameters = parameters.Bool("includeParameters", false);

        var ids = uiDoc.Selection.GetElementIds();
        var items = new List<Dictionary<string, object?>>();

        foreach (var id in ids.Take(limit))
        {
            var element = doc.GetElement(id);
            if (element is null)
            {
                continue;
            }
            var described = RevitFacts.Describe(element, doc);
            if (includeParameters)
            {
                described["parameters"] = RevitFacts.AllParameters(element);
            }
            items.Add(described);
        }

        return new Dictionary<string, object?>
        {
            ["selectedCount"] = ids.Count,
            ["returned"] = items.Count,
            ["truncated"] = ids.Count > items.Count,
            ["elements"] = items,
        };
    }
}
