using Autodesk.Revit.DB;
using BimTwin.RevitBridge.Commands;

namespace BimTwin.RevitBridge.Export;

/// <summary>
/// Which BIM parameters a model actually carries, and their values for a
/// chosen subset.
///
/// Two jobs, and they pull in opposite directions:
///
///   * offering a picker needs the *names* across many elements, which is
///     expensive if done exhaustively;
///   * baking needs the *values* of a handful of names, which must never be
///     dropped.
///
/// `RevitFacts.AllParameters` cannot do the second. It walks `element.Parameters`
/// in whatever order Revit yields and stops at a cap (120 in the MEP extract), so
/// a chosen parameter can be silently missing simply because 120 others came
/// first. Reading by name has no cap and no ordering dependency.
/// </summary>
public static class ParameterCatalog
{
    /// <summary>
    /// Elements sampled per category when collecting candidate names.
    ///
    /// Exhaustive collection over 4,600 elements costs seconds and buys almost
    /// nothing: instances of one family share a parameter set, so the tenth
    /// sample of a category almost never adds a name the first few missed. The
    /// consequence is honest and must be shown in the UI - this is a sample, so
    /// a parameter used by exactly one unusual element may not be listed.
    /// </summary>
    public const int DefaultSamplePerCategory = 8;

    public sealed class Candidate
    {
        public required string Name { get; init; }

        /// <summary>How many sampled elements carried it. Rough popularity, not a count over the model.</summary>
        public required int SampleHits { get; init; }

        /// <summary>An example value, so the user can tell `마크` from `IfcGUID` at a glance.</summary>
        public string? Example { get; init; }
    }

    /// <summary>
    /// Candidate parameter names from the elements visible in one view.
    ///
    /// Scoped to the view because that is exactly what will be exported: offering
    /// parameters from elements that are not in the FBX would promise values the
    /// GLB can never carry.
    /// </summary>
    public static List<Candidate> Collect(
        Document doc,
        ElementId viewId,
        int samplePerCategory = DefaultSamplePerCategory)
    {
        var hits = new Dictionary<string, int>(StringComparer.Ordinal);
        var examples = new Dictionary<string, string>(StringComparer.Ordinal);
        var perCategory = new Dictionary<long, int>();

        IEnumerable<Element> elements;
        try
        {
            elements = new FilteredElementCollector(doc, viewId)
                .WhereElementIsNotElementType()
                .ToElements();
        }
        catch
        {
            // A view that cannot be collected from (template, or closed) is not
            // an error here - the picker just has nothing to offer.
            return [];
        }

        foreach (var element in elements)
        {
            var categoryId = RevitFacts.IdValue(element.Category?.Id);
            perCategory.TryGetValue(categoryId, out var taken);
            if (taken >= samplePerCategory)
            {
                continue;
            }
            perCategory[categoryId] = taken + 1;

            try
            {
                foreach (Parameter p in element.Parameters)
                {
                    try
                    {
                        if (!p.HasValue)
                        {
                            continue;
                        }
                        var name = p.Definition?.Name;
                        if (string.IsNullOrWhiteSpace(name))
                        {
                            continue;
                        }
                        var text = RevitFacts.ParameterText(p);
                        if (string.IsNullOrWhiteSpace(text))
                        {
                            continue;
                        }
                        hits[name] = hits.GetValueOrDefault(name) + 1;
                        if (!examples.ContainsKey(name))
                        {
                            examples[name] = text.Length > 60 ? text[..60] + "…" : text;
                        }
                    }
                    catch
                    {
                        // Skip the one bad parameter, keep the rest.
                    }
                }
            }
            catch
            {
                // Element exposes no parameter set.
            }
        }

        return hits
            .Select(kv => new Candidate
            {
                Name = kv.Key,
                SampleHits = kv.Value,
                Example = examples.GetValueOrDefault(kv.Key),
            })
            .OrderByDescending(c => c.SampleHits)
            .ThenBy(c => c.Name, StringComparer.CurrentCulture)
            .ToList();
    }

    /// <summary>
    /// The chosen parameters for one element, by name.
    ///
    /// No cap: the caller asked for these specific names, so dropping one
    /// silently would be the worst possible outcome. Names absent from the
    /// element are simply not in the result - an element that has no `IfcGUID`
    /// should carry no `IfcGUID` key rather than an empty one.
    /// </summary>
    public static Dictionary<string, string?> Read(Element element, IReadOnlyCollection<string> names)
    {
        var result = new Dictionary<string, string?>(StringComparer.Ordinal);
        if (names.Count == 0)
        {
            return result;
        }

        var wanted = names as HashSet<string> ?? new HashSet<string>(names, StringComparer.Ordinal);
        try
        {
            foreach (Parameter p in element.Parameters)
            {
                try
                {
                    var name = p.Definition?.Name;
                    if (string.IsNullOrWhiteSpace(name)
                        || !wanted.Contains(name)
                        || result.ContainsKey(name)
                        || !p.HasValue)
                    {
                        continue;
                    }
                    var text = RevitFacts.ParameterText(p);
                    if (!string.IsNullOrWhiteSpace(text))
                    {
                        result[name] = text;
                    }
                }
                catch
                {
                    // Skip the one bad parameter, keep the rest.
                }
            }
        }
        catch
        {
            // Element exposes no parameter set.
        }
        return result;
    }
}
