using Autodesk.Revit.UI;
using BimTwin.RevitBridge.Export;

namespace BimTwin.RevitBridge.Commands;

/// <summary>
/// Export a 3D view's geometry to FBX, which is the hand-off point into
/// blender-worker (FBX -> glTF -> three.js).
///
/// FBX rather than glTF because Revit has no glTF exporter, and blender-worker
/// already converts FBX reliably on this machine (verified: Revit 5.2.1-era
/// Blender resolves FBX import at `wm.fbx_import` and glTF export at
/// `export_scene.gltf`).
///
/// What gets exported is whatever is visible in the chosen 3D view. That is a
/// deliberate separation of concerns: deciding which systems and levels belong
/// in the twin is a modelling decision, made in Revit with view filters, not a
/// parameter buried in this command. Building a filtered view here would
/// require a Transaction, which this bridge never opens.
///
/// Revit's FBX exporter writes `[ElementId]` into every object name and offers
/// no hook for anything else, so the FBX cannot carry UniqueId. A `.stamp.json`
/// sidecar is written next to it instead, naming the document revision these
/// ElementIds belong to. ElementIds are only unique within a revision, so that
/// stamp is what lets the GLB stamper safely turn them into UniqueIds
/// downstream - and what lets the importer refuse a stale pairing.
///
/// The work itself lives in <see cref="GeometryExport"/>: the ribbon dialog runs
/// the same export without going through JSON-RPC, and two copies of it would
/// eventually disagree. This class is only the transport adapter.
/// </summary>
public sealed class ExportGeometryCommand : RevitCommand
{
    public override string Method => "bimtwin_export_geometry";

    // A 100 m building's worth of MEP takes a while to tessellate.
    protected override TimeSpan Timeout => TimeSpan.FromMinutes(15);

    protected override object? Execute(UIApplication app, Params parameters)
    {
        var folder = parameters.String("folder")
            ?? throw new ArgumentException("'folder' is required (absolute path on the Revit host)");

        var options = new GeometryExport.Options
        {
            Folder = folder,
            BaseName = parameters.String("name"),
            ViewName = parameters.String("viewName"),
            // Same guard as the dialog. `categoryScope` names the bundle to
            // measure against; omitting it falls back to the MEP scope, which
            // is what this command has always defaulted to.
            ScopeCategories = ExportScope.Categories(parameters.String("categoryScope")),
            AllowPartialView = parameters.Bool("allowPartialView", false),
            StopOnError = parameters.Bool("stopOnError", true),
            WithoutBoundaryEdges = parameters.Bool("withoutBoundaryEdges", true),
            UseLevelsOfDetail = parameters.Bool("useLevelsOfDetail", false),
            LevelsOfDetailValue = parameters.Int("levelsOfDetailValue", 8),
        };

        return GeometryExport.Run(app, options).ToRpcResult();
    }
}
