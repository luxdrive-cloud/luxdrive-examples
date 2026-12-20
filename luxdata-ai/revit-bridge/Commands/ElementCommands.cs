using Autodesk.Revit.DB;
using Autodesk.Revit.UI;

namespace BimTwin.RevitBridge.Commands;

public sealed class GetCurrentViewElementsCommand : RevitCommand
{
    public override string Method => "get_current_view_elements";

    protected override object? Execute(UIApplication app, Params parameters)
    {
        var uiDoc = app.ActiveUIDocument
            ?? throw new InvalidOperationException("no document is open in Revit");
        var doc = uiDoc.Document;
        var view = doc.ActiveView
            ?? throw new InvalidOperationException("there is no active view");

        var modelCategories = parameters.StringList("modelCategoryList");
        var annotationCategories = parameters.StringList("annotationCategoryList");
        var includeHidden = parameters.Bool("includeHidden", false);
        var limit = Math.Clamp(parameters.Int("limit", 100), 1, 20000);
        var includeParameters = parameters.Bool("includeParameters", false);

        var requested = modelCategories.Concat(annotationCategories).ToList();
        var resolved = new List<BuiltInCategory>();
        var unresolved = new List<string>();
        foreach (var name in requested)
        {
            var category = RevitFacts.ResolveCategory(name, doc);
            if (category is null)
            {
                unresolved.Add(name);
            }
            else
            {
                resolved.Add(category.Value);
            }
        }

        // FilteredElementCollector scoped to the view already honours view
        // visibility, so hidden elements need an unscoped pass instead.
        var collector = includeHidden
            ? new FilteredElementCollector(doc)
            : new FilteredElementCollector(doc, view.Id);

        collector = collector.WhereElementIsNotElementType();

        if (resolved.Count == 1)
        {
            collector = collector.OfCategory(resolved[0]);
        }
        else if (resolved.Count > 1)
        {
            var filters = resolved
                .Select(c => (ElementFilter)new ElementCategoryFilter(c))
                .ToList();
            collector = collector.WherePasses(new LogicalOrFilter(filters));
        }

        var items = new List<Dictionary<string, object?>>();
        var total = 0;
        foreach (var element in collector)
        {
            total++;
            if (items.Count >= limit)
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

        var result = new Dictionary<string, object?>
        {
            ["viewName"] = RevitFacts.Try(() => view.Name),
            ["includeHidden"] = includeHidden,
            ["matched"] = total,
            ["returned"] = items.Count,
            ["truncated"] = total > items.Count,
            ["elements"] = items,
        };
        if (unresolved.Count > 0)
        {
            result["unresolvedCategories"] = unresolved;
            result["hint"] = "Category names must be a BuiltInCategory (OST_PipeCurves), "
                           + "a bare name (PipeCurves), or the display name in this model's language.";
        }
        return result;
    }
}

public sealed class GetAvailableFamilyTypesCommand : RevitCommand
{
    public override string Method => "get_available_family_types";

    protected override object? Execute(UIApplication app, Params parameters)
    {
        var doc = app.ActiveUIDocument?.Document
            ?? throw new InvalidOperationException("no document is open in Revit");

        var categoryFilter = parameters.StringList("categoryList");
        var familyFilter = parameters.String("familyNameFilter");
        var limit = Math.Clamp(parameters.Int("limit", 500), 1, 20000);

        var wanted = new HashSet<BuiltInCategory>();
        foreach (var name in categoryFilter)
        {
            var resolved = RevitFacts.ResolveCategory(name, doc);
            if (resolved is not null)
            {
                wanted.Add(resolved.Value);
            }
        }

        var symbols = new FilteredElementCollector(doc)
            .OfClass(typeof(FamilySymbol))
            .Cast<FamilySymbol>();

        var items = new List<Dictionary<string, object?>>();
        var total = 0;

        foreach (var symbol in symbols)
        {
            try
            {
                if (wanted.Count > 0)
                {
                    var bic = (BuiltInCategory)RevitFacts.IdValue(symbol.Category?.Id);
                    if (!wanted.Contains(bic))
                    {
                        continue;
                    }
                }

                var familyName = symbol.FamilyName ?? "";
                if (!string.IsNullOrWhiteSpace(familyFilter) &&
                    !familyName.Contains(familyFilter, StringComparison.OrdinalIgnoreCase) &&
                    !(symbol.Name ?? "").Contains(familyFilter, StringComparison.OrdinalIgnoreCase))
                {
                    continue;
                }

                total++;
                if (items.Count >= limit)
                {
                    continue;
                }

                items.Add(new Dictionary<string, object?>
                {
                    ["uniqueId"] = RevitFacts.Try(() => symbol.UniqueId),
                    ["elementId"] = RevitFacts.IdValue(symbol.Id),
                    ["familyName"] = familyName,
                    ["typeName"] = RevitFacts.Try(() => symbol.Name),
                    ["category"] = RevitFacts.Try(() => symbol.Category?.Name),
                    ["isActive"] = symbol.IsActive,
                });
            }
            catch
            {
                // One malformed symbol should not end the listing.
            }
        }

        return new Dictionary<string, object?>
        {
            ["matched"] = total,
            ["returned"] = items.Count,
            ["truncated"] = total > items.Count,
            ["familyTypes"] = items,
        };
    }
}

public sealed class AnalyzeModelStatisticsCommand : RevitCommand
{
    public override string Method => "analyze_model_statistics";
    protected override TimeSpan Timeout => TimeSpan.FromMinutes(3);

    protected override object? Execute(UIApplication app, Params parameters)
    {
        var doc = app.ActiveUIDocument?.Document
            ?? throw new InvalidOperationException("no document is open in Revit");
        var includeDetailedTypes = parameters.Bool("includeDetailedTypes", true);

        var instances = new FilteredElementCollector(doc)
            .WhereElementIsNotElementType()
            .ToElements();

        var byCategory = new Dictionary<string, CategoryTally>();
        var byLevel = new Dictionary<string, int>();

        foreach (var element in instances)
        {
            var categoryName = RevitFacts.Try(() => element.Category?.Name) ?? "(no category)";
            if (!byCategory.TryGetValue(categoryName, out var tally))
            {
                tally = new CategoryTally();
                byCategory[categoryName] = tally;
            }
            tally.Count++;

            if (includeDetailedTypes)
            {
                var family = element is FamilyInstance fi
                    ? RevitFacts.Try(() => fi.Symbol?.FamilyName) ?? "(no family)"
                    : "(system family)";
                var typeName = element is FamilyInstance fi2
                    ? RevitFacts.Try(() => fi2.Symbol?.Name) ?? "(no type)"
                    : RevitFacts.Try(() => doc.GetElement(element.GetTypeId())?.Name) ?? "(no type)";
                var key = family + " :: " + typeName;
                tally.Types.TryGetValue(key, out var n);
                tally.Types[key] = n + 1;
            }

            var levelName = RevitFacts.Try(() =>
            {
                var id = element.LevelId;
                return id is null || RevitFacts.IdValue(id) <= 0
                    ? null
                    : doc.GetElement(id)?.Name;
            }) ?? "(no level)";
            byLevel.TryGetValue(levelName, out var levelCount);
            byLevel[levelName] = levelCount + 1;
        }

        var totalTypes = new FilteredElementCollector(doc)
            .WhereElementIsElementType().GetElementCount();
        var totalFamilies = new FilteredElementCollector(doc)
            .OfClass(typeof(Family)).GetElementCount();
        var totalViews = new FilteredElementCollector(doc)
            .OfClass(typeof(View)).GetElementCount();
        var totalSheets = new FilteredElementCollector(doc)
            .OfClass(typeof(ViewSheet)).GetElementCount();

        return new Dictionary<string, object?>
        {
            ["document"] = new Dictionary<string, object?>
            {
                ["title"] = RevitFacts.Try(() => doc.Title),
                ["path"] = RevitFacts.Try(() => doc.PathName),
                ["isWorkshared"] = doc.IsWorkshared,
            },
            ["totals"] = new Dictionary<string, object?>
            {
                ["elementInstances"] = instances.Count,
                ["elementTypes"] = totalTypes,
                ["families"] = totalFamilies,
                ["views"] = totalViews,
                ["sheets"] = totalSheets,
                ["categoriesUsed"] = byCategory.Count,
            },
            ["byCategory"] = byCategory
                .OrderByDescending(kv => kv.Value.Count)
                .ToDictionary(
                    kv => kv.Key,
                    kv => (object?)new Dictionary<string, object?>
                    {
                        ["count"] = kv.Value.Count,
                        ["types"] = includeDetailedTypes
                            ? kv.Value.Types
                                .OrderByDescending(t => t.Value)
                                .Take(40)
                                .ToDictionary(t => t.Key, t => t.Value)
                            : null,
                    }),
            ["byLevel"] = byLevel.OrderByDescending(kv => kv.Value)
                .ToDictionary(kv => kv.Key, kv => kv.Value),
        };
    }

    private sealed class CategoryTally
    {
        public int Count;
        public Dictionary<string, int> Types { get; } = new();
    }
}
