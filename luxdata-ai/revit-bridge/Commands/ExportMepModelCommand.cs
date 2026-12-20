using Autodesk.Revit.DB;
using Autodesk.Revit.UI;

namespace BimTwin.RevitBridge.Commands;

/// <summary>
/// The command BimTwin actually needs: assets plus the MEP connectivity graph.
///
/// Impact tracing ("chiller 2 trips - which tools lose PCW?") and isolation
/// planning ("which valves isolate this pump?") are both graph problems. The
/// graph has to come from Revit's connectors, because that is the only place
/// the real connectivity is recorded; inferring it from geometry proximity
/// produces plausible-looking nonsense.
///
/// Also reports topology quality, because an incomplete graph silently yields
/// confident wrong answers. Unconnected connectors and system-less elements are
/// normal in real models and must be visible before anyone trusts the results.
/// </summary>
public sealed class ExportMepModelCommand : RevitCommand
{
    public override string Method => "bimtwin_export_model";
    protected override TimeSpan Timeout => TimeSpan.FromMinutes(5);

    /// <summary>
    /// The MEP scope, exposed so the geometry export can check a view against
    /// the same categories the extract will collect. One definition, two
    /// readers - a second copy is how the guard starts measuring the wrong set.
    /// </summary>
    public static IReadOnlyList<BuiltInCategory> MepCategories => DefaultCategories;

    private static readonly BuiltInCategory[] DefaultCategories =
    [
        // Mechanical
        BuiltInCategory.OST_MechanicalEquipment,
        BuiltInCategory.OST_DuctCurves,
        BuiltInCategory.OST_FlexDuctCurves,
        BuiltInCategory.OST_DuctFitting,
        BuiltInCategory.OST_DuctAccessory,
        BuiltInCategory.OST_DuctTerminal,
        // Piping
        BuiltInCategory.OST_PipeCurves,
        BuiltInCategory.OST_FlexPipeCurves,
        BuiltInCategory.OST_PipeFitting,
        BuiltInCategory.OST_PipeAccessory,
        BuiltInCategory.OST_PlumbingFixtures,
        BuiltInCategory.OST_Sprinklers,
        // Electrical
        BuiltInCategory.OST_ElectricalEquipment,
        BuiltInCategory.OST_ElectricalFixtures,
        BuiltInCategory.OST_CableTray,
        BuiltInCategory.OST_CableTrayFitting,
        BuiltInCategory.OST_Conduit,
        BuiltInCategory.OST_ConduitFitting,
        // Equipment is often modelled in these two
        BuiltInCategory.OST_SpecialityEquipment,
        BuiltInCategory.OST_GenericModel,
    ];

    /// <summary>
    /// Per-system member cap. Generous on purpose - the largest system in the
    /// sample model has 30 members and the whole document totals 276 - but a
    /// real FAB air system can run to thousands, and an unbounded list would
    /// turn one response into tens of megabytes. Truncation is reported per
    /// system rather than silently applied.
    /// </summary>
    private const int MaxSystemMembers = 2000;

    protected override object? Execute(UIApplication app, Params parameters)
    {
        var doc = app.ActiveUIDocument?.Document
            ?? throw new InvalidOperationException("no document is open in Revit");
        return Collect(doc, parameters);
    }

    /// <summary>
    /// The extract itself, callable without JSON-RPC.
    ///
    /// The export dialog writes this file beside the geometry so both describe
    /// the same document revision. It must be this implementation and not a
    /// second one: the twin build reads the result, and a divergent extract
    /// would be a silent fork of the data model.
    ///
    /// `new Params(null)` yields every default, which is what the dialog wants.
    /// </summary>
    public static Dictionary<string, object?> Collect(Document doc, Params parameters)
    {
        var levelFilter = parameters.String("levelName");
        var limit = Math.Clamp(parameters.Int("limit", 100000), 1, 500000);
        var includeParameters = parameters.Bool("includeParameters", true);
        var includeCurves = parameters.Bool("includeCurves", true);
        var includeMaterials = parameters.Bool("includeMaterials", true);
        var requestedCategories = parameters.StringList("categoryList");

        var categories = new List<BuiltInCategory>();
        var unresolved = new List<string>();
        if (requestedCategories.Count > 0)
        {
            foreach (var name in requestedCategories)
            {
                var resolved = RevitFacts.ResolveCategory(name, doc);
                if (resolved is null)
                {
                    unresolved.Add(name);
                }
                else
                {
                    categories.Add(resolved.Value);
                }
            }
        }
        else
        {
            categories.AddRange(DefaultCategories);
        }

        var filters = categories
            .Distinct()
            .Select(c => (ElementFilter)new ElementCategoryFilter(c))
            .ToList();

        var collected = new FilteredElementCollector(doc)
            .WhereElementIsNotElementType()
            .WherePasses(new LogicalOrFilter(filters))
            .ToElements();

        var assets = new List<Dictionary<string, object?>>();
        var assetsByElementId = new Dictionary<long, string>();   // elementId -> uniqueId
        var materials = includeMaterials ? new Export.MaterialCatalog(doc) : null;
        var connectorManagers = new List<(Element Element, ConnectorManager Manager)>();

        var skippedByLevel = 0;
        var skippedAsCurve = 0;

        foreach (var element in collected)
        {
            if (assets.Count >= limit)
            {
                break;
            }

            var isCurve = element is MEPCurve;
            if (isCurve && !includeCurves)
            {
                skippedAsCurve++;
                // Still needed for topology even when not exported as an asset.
                var cmSkip = GetConnectorManager(element);
                if (cmSkip is not null)
                {
                    connectorManagers.Add((element, cmSkip));
                }
                continue;
            }

            if (!string.IsNullOrWhiteSpace(levelFilter))
            {
                var level = RevitFacts.Try(() =>
                {
                    var id = element.LevelId;
                    return id is null || RevitFacts.IdValue(id) <= 0
                        ? null
                        : doc.GetElement(id)?.Name;
                });
                if (level is null ||
                    !level.Contains(levelFilter, StringComparison.OrdinalIgnoreCase))
                {
                    skippedByLevel++;
                    continue;
                }
            }

            var asset = RevitFacts.Describe(element, doc);
            asset["isCurve"] = isCurve;
            asset["systemName"] = RevitFacts.ParamText(element, BuiltInParameter.RBS_SYSTEM_NAME_PARAM);
            asset["systemClassification"] =
                RevitFacts.ParamText(element, BuiltInParameter.RBS_SYSTEM_CLASSIFICATION_PARAM);

            var door = RevitFacts.DoorFacts(element);
            if (door is not null)
            {
                asset["door"] = door;
            }

            if (includeParameters)
            {
                asset["parameters"] = RevitFacts.AllParameters(element, 120);
            }

            // Omitted entirely when the element has none, rather than written
            // as an empty list on every one of several thousand assets.
            var materialIds = materials?.IdsFor(element);
            if (materialIds is not null)
            {
                asset["materialIds"] = materialIds;
            }

            var uniqueId = asset["uniqueId"] as string;
            if (!string.IsNullOrEmpty(uniqueId))
            {
                assetsByElementId[RevitFacts.IdValue(element.Id)] = uniqueId;
            }
            assets.Add(asset);

            var manager = GetConnectorManager(element);
            if (manager is not null)
            {
                connectorManagers.Add((element, manager));
            }
        }

        // ---- topology ----------------------------------------------------
        var edges = new List<Dictionary<string, object?>>();
        var seenEdges = new HashSet<string>();
        var openConnectors = new List<Dictionary<string, object?>>();
        var elementsWithConnectors = new HashSet<long>();
        var connectedElements = new HashSet<long>();

        foreach (var (element, manager) in connectorManagers)
        {
            var ownerElementId = RevitFacts.IdValue(element.Id);
            elementsWithConnectors.Add(ownerElementId);

            ConnectorSet connectors;
            try
            {
                connectors = manager.Connectors;
            }
            catch
            {
                continue;
            }

            foreach (Connector connector in connectors)
            {
                try
                {
                    // Only physical ends participate in flow; logical and
                    // curve-middle references would create phantom edges.
                    if (connector.ConnectorType is not (ConnectorType.End
                        or ConnectorType.Curve or ConnectorType.Physical))
                    {
                        continue;
                    }

                    if (!connector.IsConnected)
                    {
                        openConnectors.Add(new Dictionary<string, object?>
                        {
                            ["ownerUniqueId"] = RevitFacts.Try(() => element.UniqueId),
                            ["ownerElementId"] = ownerElementId,
                            ["ownerCategory"] = RevitFacts.Try(() => element.Category?.Name),
                            ["domain"] = RevitFacts.Try(() => connector.Domain.ToString()),
                            ["origin"] = RevitFacts.Try(() => connector.Origin is null
                                ? null
                                : $"{connector.Origin.X:0.###},{connector.Origin.Y:0.###},{connector.Origin.Z:0.###}"),
                        });
                        continue;
                    }

                    foreach (Connector other in connector.AllRefs)
                    {
                        var otherOwner = other.Owner;
                        if (otherOwner is null)
                        {
                            continue;
                        }
                        var otherElementId = RevitFacts.IdValue(otherOwner.Id);
                        if (otherElementId == ownerElementId)
                        {
                            continue;
                        }

                        connectedElements.Add(ownerElementId);
                        connectedElements.Add(otherElementId);

                        // Undirected dedupe: a connection shows up from both ends.
                        var lo = Math.Min(ownerElementId, otherElementId);
                        var hi = Math.Max(ownerElementId, otherElementId);
                        var domain = RevitFacts.Try(() => connector.Domain.ToString()) ?? "Unknown";
                        var key = $"{lo}|{hi}|{domain}";
                        if (!seenEdges.Add(key))
                        {
                            continue;
                        }

                        edges.Add(new Dictionary<string, object?>
                        {
                            ["fromElementId"] = ownerElementId,
                            ["toElementId"] = otherElementId,
                            ["fromUniqueId"] = RevitFacts.Try(() => element.UniqueId),
                            ["toUniqueId"] = RevitFacts.Try(() => otherOwner.UniqueId),
                            ["domain"] = domain,
                            ["systemName"] = RevitFacts.Try(() => connector.MEPSystem?.Name),
                            ["flowDirection"] = RevitFacts.Try(() => connector.Direction.ToString()),
                        });
                    }
                }
                catch
                {
                    // One bad connector must not abort the graph.
                }
            }
        }

        // ---- close the graph ---------------------------------------------
        // Connectors happily link to elements outside the collected categories
        // (sleeves, elements in other categories, link boundaries). Measured on
        // the sample MEP model, 255 of 4178 edges (6.1%) pointed at 127 such
        // elements. Left as-is the graph is not closed under its own edges, so
        // a traversal stops mid-path and impact tracing silently under-reports.
        // Those endpoints are pulled in as assets flagged outsideFilter.
        var edgeEndpoints = new HashSet<long>();
        foreach (var edge in edges)
        {
            if (edge["fromElementId"] is long a) edgeEndpoints.Add(a);
            if (edge["toElementId"] is long b) edgeEndpoints.Add(b);
        }

        var knownAssetIds = new HashSet<long>(
            assets.Select(a => a["elementId"] is long v ? v : -1));
        var addedForClosure = 0;

        foreach (var missingId in edgeEndpoints.Except(knownAssetIds).ToList())
        {
            Element? element;
            try
            {
                element = doc.GetElement(new ElementId(missingId));
            }
            catch
            {
                continue;
            }
            if (element is null)
            {
                continue;
            }

            var asset = RevitFacts.Describe(element, doc);
            asset["isCurve"] = element is MEPCurve;
            asset["outsideFilter"] = true;
            asset["systemName"] =
                RevitFacts.ParamText(element, BuiltInParameter.RBS_SYSTEM_NAME_PARAM);
            asset["systemClassification"] =
                RevitFacts.ParamText(element, BuiltInParameter.RBS_SYSTEM_CLASSIFICATION_PARAM);
            assets.Add(asset);
            addedForClosure++;
        }

        // ---- systems -----------------------------------------------------
        //
        // Member ids, not just a count.
        //
        // Electrical connectivity is not connector-to-connector the way piping
        // and duct are: Revit records a circuit as an ElectricalSystem element
        // that OWNS its panel and its loads. ElectricalSystem derives from
        // MEPSystem, so circuits already arrived here - but recording only
        // `memberCount` threw away the one thing that makes them a graph. "This
        // circuit has 12 members" cannot become an edge; "these are the 12"
        // can.
        //
        // The same change gives piping and duct systems their declared source
        // equipment, which is a stated fact where BimTwin currently infers a
        // supply source from a mapping rule.
        var systems = new List<Dictionary<string, object?>>();
        var systemMemberTotal = 0;
        var electricalCircuits = 0;
        var electricalCircuitsWithMembers = 0;
        var electricalCircuitsWithFeeder = 0;
        try
        {
            foreach (var system in new FilteredElementCollector(doc)
                         .OfClass(typeof(MEPSystem))
                         .Cast<MEPSystem>())
            {
                var members = new List<Dictionary<string, object?>>();
                var membersTruncated = false;
                int memberCount;
                try
                {
                    var elements = system.Elements;
                    memberCount = elements?.Size ?? 0;
                    if (elements is not null)
                    {
                        foreach (Element member in elements)
                        {
                            if (members.Count >= MaxSystemMembers)
                            {
                                membersTruncated = true;
                                break;
                            }
                            members.Add(DescribeRef(member)!);
                        }
                    }
                }
                catch
                {
                    // A system whose membership cannot be read. -1 distinguishes
                    // that from an empty system, which is a real and different
                    // thing: this model has 19 systems with genuinely 0 members.
                    memberCount = -1;
                }

                if (memberCount > 0)
                {
                    systemMemberTotal += memberCount;
                }

                var record = new Dictionary<string, object?>
                {
                    ["uniqueId"] = RevitFacts.Try(() => system.UniqueId),
                    ["elementId"] = RevitFacts.IdValue(system.Id),
                    ["name"] = RevitFacts.Try(() => system.Name),
                    ["category"] = RevitFacts.Try(() => system.Category?.Name),
                    ["classification"] =
                        RevitFacts.ParamText(system, BuiltInParameter.RBS_SYSTEM_CLASSIFICATION_PARAM),
                    ["memberCount"] = memberCount,
                    ["members"] = members,
                    ["membersTruncated"] = membersTruncated,
                    // The source end, as Revit states it. On a circuit this is
                    // the panel that feeds it - the feeder relationship itself.
                    // On a piping or duct system it is the pump or air handler.
                    ["baseEquipment"] =
                        DescribeRef(RevitFacts.TryValue(() => system.BaseEquipment) as Element),
                };

                if (system is Autodesk.Revit.DB.Electrical.ElectricalSystem circuit)
                {
                    electricalCircuits++;
                    if (memberCount > 0)
                    {
                        electricalCircuitsWithMembers++;
                        // Members alone are not a feeder. Measured on the sample
                        // model: its one circuit has a member (an HRV) and no
                        // panel at all, so it links that load to nothing.
                        // Counting it as topology would be the summary line
                        // reporting good news that the data does not support.
                        if (record["baseEquipment"] is not null)
                        {
                            electricalCircuitsWithFeeder++;
                        }
                    }
                    record["electrical"] = new Dictionary<string, object?>
                    {
                        // PowerCircuit / Data / FireAlarm / ... Only power
                        // circuits are load-bearing for isolation planning; a
                        // data circuit is not an energy source.
                        ["systemType"] = RevitFacts.Try(() => circuit.SystemType.ToString()),
                        ["panelName"] = RevitFacts.Try(() => circuit.PanelName),
                        ["circuitNumber"] = RevitFacts.Try(() => circuit.CircuitNumber),
                    };
                }

                systems.Add(record);
            }
        }
        catch
        {
            // Model has no MEP systems.
        }

        // ---- quality -----------------------------------------------------
        var isolated = elementsWithConnectors.Except(connectedElements).ToList();
        var withoutSystem = assets.Count(a =>
            string.IsNullOrWhiteSpace(a.TryGetValue("systemName", out var v) ? v as string : null));

        var quality = new Dictionary<string, object?>
        {
            ["assetsExported"] = assets.Count,
            ["assetsAddedForGraphClosure"] = addedForClosure,
            ["graphIsClosed"] = edgeEndpoints.Except(
                assets.Select(a => a["elementId"] is long v ? v : -1)).Any() == false,
            ["elementsWithConnectors"] = elementsWithConnectors.Count,
            ["elementsConnectedToSomething"] = connectedElements.Count,
            ["isolatedElementCount"] = isolated.Count,
            ["isolatedElementIds"] = isolated.Take(200).ToList(),
            ["openConnectorCount"] = openConnectors.Count,
            ["openConnectors"] = openConnectors.Take(200).ToList(),
            ["assetsWithoutSystemName"] = withoutSystem,
            // Whether this model carries electrical topology at all, answered in
            // the export instead of requiring a separate investigation. A
            // circuit with no members connects nothing to anything, so the
            // count that matters is the second one.
            ["systemMemberTotal"] = systemMemberTotal,
            ["electricalCircuits"] = electricalCircuits,
            ["electricalCircuitsWithMembers"] = electricalCircuitsWithMembers,
            ["electricalCircuitsWithFeeder"] = electricalCircuitsWithFeeder,
            ["interpretation"] =
                "Open connectors and isolated elements are normal at model boundaries "
                + "(terminal units, future tie-ins) but they bound how far impact tracing "
                + "can propagate. Electrical feeders are NOT connectors: Revit records "
                + "them as ElectricalSystem elements, reported under `systems` with their "
                + "members and baseEquipment (the feeding panel). "
                + "Read electricalCircuitsWithFeeder, not the other two: a circuit needs BOTH "
                + "a baseEquipment and members before it links anything to anything. At 0 the "
                + "model declares no electrical topology and no amount of extraction will "
                + "produce one.",
        };

        var result = new Dictionary<string, object?>
        {
            // The full revision stamp, not just title+path: this extract is the
            // only place UniqueIds and ElementIds appear together, so stamping
            // it is what lets the importer prove a GLB's ElementIds were
            // translated using a map from the same document revision.
            ["document"] = RevitFacts.DocumentStamp(doc),
            ["units"] = "millimetres (Revit internal feet converted at 304.8)",
            ["filters"] = new Dictionary<string, object?>
            {
                ["levelName"] = levelFilter,
                ["categoryCount"] = categories.Distinct().Count(),
                ["includeCurves"] = includeCurves,
                ["includeMaterials"] = includeMaterials,
                ["unresolvedCategories"] = unresolved,
                ["skippedByLevel"] = skippedByLevel,
                ["skippedAsCurve"] = skippedAsCurve,
            },
            ["counts"] = new Dictionary<string, object?>
            {
                ["assets"] = assets.Count,
                ["edges"] = edges.Count,
                ["systems"] = systems.Count,
                ["materials"] = materials?.Count,
                // Elements whose material lookup threw. Non-zero means the
                // table is incomplete, which is worth knowing before anyone
                // concludes "this element has no material".
                ["materialLookupFailed"] = materials?.Failed,
            },
            ["levels"] = RevitFacts.Levels(doc),
            ["systems"] = systems,
            // Distinct materials referenced by the exported elements, with the
            // transparency that says whether a thing is glass. Null when the
            // caller asked not to collect them.
            ["materials"] = materials?.ToTable(),
            ["assets"] = assets,
            ["edges"] = edges,
            ["quality"] = quality,
        };
        return result;
    }

    /// <summary>
    /// A pointer to another element: enough to join on, not a second copy of it.
    ///
    /// UniqueId first, because that is what survives a model rework; the
    /// ElementId is carried alongside because the topology edges and the
    /// geometry are keyed on it within one revision.
    /// </summary>
    private static Dictionary<string, object?>? DescribeRef(Element? element)
    {
        if (element is null)
        {
            return null;
        }
        return new Dictionary<string, object?>
        {
            ["uniqueId"] = RevitFacts.Try(() => element.UniqueId),
            ["elementId"] = RevitFacts.IdValue(element.Id),
            ["name"] = RevitFacts.Try(() => element.Name),
            ["category"] = RevitFacts.Try(() => element.Category?.Name),
        };
    }

    private static ConnectorManager? GetConnectorManager(Element element)
    {
        try
        {
            return element switch
            {
                MEPCurve curve => curve.ConnectorManager,
                FamilyInstance instance => instance.MEPModel?.ConnectorManager,
                _ => null,
            };
        }
        catch
        {
            return null;
        }
    }
}
