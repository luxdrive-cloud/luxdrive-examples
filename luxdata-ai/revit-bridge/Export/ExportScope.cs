using Autodesk.Revit.DB;

namespace BimTwin.RevitBridge.Export;

/// <summary>
/// Which categories an extract collects, named per discipline.
///
/// <para>
/// A building is normally designed as several .rvt files - architecture,
/// structure, MEP - and this one is no exception. Each carries a disjoint set
/// of categories, so running the MEP collector against the architectural model
/// returns an almost empty extract: no crash, no warning, just zeros. The
/// scope has to be chosen per document, and because it is a property of the
/// document rather than of the run, it is remembered in
/// <see cref="ExportSettings"/> alongside the view name.
/// </para>
///
/// <para>
/// Only the MEP scope feeds the twin's topology. Architecture and structure
/// are collected as inventory - geometry with identity and a name - because
/// a wall has no connectors, no system and no measurement, and folding them
/// into the MEP asset registry would change the denominator of every metric
/// the twin reports.
/// </para>
/// </summary>
public static class ExportScope
{
    public const string Mep = "설비 (MEP)";
    public const string Architecture = "건축";
    public const string Structure = "구조";

    /// <summary>Scope names in the order the dialog should offer them.</summary>
    public static IReadOnlyList<string> Names => [Mep, Architecture, Structure];

    private static readonly BuiltInCategory[] ArchitectureCategories =
    [
        BuiltInCategory.OST_Walls,
        BuiltInCategory.OST_Floors,
        BuiltInCategory.OST_Roofs,
        BuiltInCategory.OST_Ceilings,
        BuiltInCategory.OST_Doors,
        BuiltInCategory.OST_Windows,
        BuiltInCategory.OST_Stairs,
        BuiltInCategory.OST_StairsRailing,
        BuiltInCategory.OST_CurtainWallPanels,
        BuiltInCategory.OST_CurtainWallMullions,
        BuiltInCategory.OST_Columns,
        BuiltInCategory.OST_Casework,
        BuiltInCategory.OST_Furniture,
        BuiltInCategory.OST_SpecialityEquipment,
        BuiltInCategory.OST_GenericModel,

        // Everything below was missing, and the symptom was a gap nobody was
        // looking at: the FBX is exported from a VIEW, so it carries whatever
        // is visible in {3D}, while this list is a CATEGORY filter. Measured on
        // 2_サンプル意匠 before the fix - 1,531 of the 4,472 architectural
        // elements actually drawn carried an ElementId the extract had no
        // record of. They draw, they can be clicked, and the panel has nothing
        // to say about them.
        //
        // The counts are elements visible in {3D}, read from the live model.
        BuiltInCategory.OST_LightingFixtures,        // 1,040
        BuiltInCategory.OST_Cornices,                // wall sweeps
        BuiltInCategory.OST_StackedWalls,
        BuiltInCategory.OST_PlumbingFixtures,
        BuiltInCategory.OST_DuctTerminal,

        // Stairs arrive as four separate categories and only two were here.
        // OST_Stairs is the assembled stair; the runs and landings carry the
        // treads you actually see, and MultistoryStairs is the container that
        // groups one stair across levels - it has no mesh of its own, which is
        // why its absence cost no geometry, only the grouping record.
        BuiltInCategory.OST_MultistoryStairs,
        BuiltInCategory.OST_StairsRuns,
        BuiltInCategory.OST_StairsLandings,

        // Railings, likewise: OST_StairsRailing is the railing element, and
        // these are the parts of it that get their own geometry.
        BuiltInCategory.OST_StairsRailingBaluster,
        BuiltInCategory.OST_RailingTopRail,
        BuiltInCategory.OST_RailingSupport,

        // The stair stringers - Revit files them under a category whose Korean
        // name is just "지지", which is why the first pass guessed
        // OST_RailingSupport (a real category, but empty in this model) and
        // left 112 of them behind. Named from the live model, not from the
        // localized label.
        BuiltInCategory.OST_StairsStringerCarriage,

        // OST_Parts is deliberately NOT here, for the same reason as Rooms but
        // the other way round: the model holds 1,385 of them and {3D} shows
        // ZERO. Adding them would file 1,385 records that no mesh can ever be
        // joined to - widening the gap it looks like it closes.

        // OST_Rooms is deliberately NOT here. A Room carries no mesh, so it has
        // no node in the FBX and nothing to join geometry against; collecting
        // it here would file 113 undrawable entries among the drawable ones.
        // `bimtwin_export_rooms` writes them to their own file instead, with
        // the fields a room actually has - number, area, perimeter.
    ];

    private static readonly BuiltInCategory[] StructureCategories =
    [
        BuiltInCategory.OST_StructuralColumns,
        BuiltInCategory.OST_StructuralFraming,
        BuiltInCategory.OST_StructuralFoundation,
        BuiltInCategory.OST_StructuralTruss,
        BuiltInCategory.OST_StructuralStiffener,
        BuiltInCategory.OST_Floors,
        BuiltInCategory.OST_Walls,
        BuiltInCategory.OST_GenericModel,
    ];

    /// <summary>
    /// Category names for a scope, in the spelling
    /// <c>RevitFacts.ResolveCategory</c> accepts. Null for the MEP scope,
    /// which means "the collector's own defaults" - deliberately not a copy,
    /// so the default list has exactly one definition.
    /// </summary>
    public static List<string>? CategoryNames(string? scope) => scope switch
    {
        Architecture => [.. ArchitectureCategories.Select(c => c.ToString())],
        Structure => [.. StructureCategories.Select(c => c.ToString())],
        _ => null,
    };

    /// <summary>
    /// The same bundle as <see cref="CategoryNames"/>, as categories.
    ///
    /// The geometry export needs these to check how much of the model the
    /// chosen view actually shows, and it has to be the SAME list the extract
    /// will collect or the ratio compares two different populations. Unlike
    /// <see cref="CategoryNames"/> this resolves the MEP scope rather than
    /// returning null for it, because "the collector's defaults" is not an
    /// answer a coverage check can use.
    /// </summary>
    public static IReadOnlyList<BuiltInCategory> Categories(string? scope) => scope switch
    {
        Architecture => ArchitectureCategories,
        Structure => StructureCategories,
        _ => Commands.ExportMepModelCommand.MepCategories,
    };

    /// <summary>Does this scope feed the twin's topology, or is it inventory?</summary>
    public static bool IsTwin(string? scope) => scope is null || scope == Mep;
}
