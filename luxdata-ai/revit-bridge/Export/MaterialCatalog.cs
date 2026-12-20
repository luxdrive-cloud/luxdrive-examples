using Autodesk.Revit.DB;
using BimTwin.RevitBridge.Commands;

namespace BimTwin.RevitBridge.Export;

/// <summary>
/// Which materials each element is made of, and what those materials look like.
///
/// <para>
/// Why this exists: the viewer had no way to know that a curtain panel is glass.
/// Revit's FBX export writes 4,500 <c>LayerElementMaterial</c> index arrays and
/// <b>zero material objects</b> - measured on all three documents, from three
/// different views - so the GLB arrives with an empty <c>materials</c> array and
/// there is nothing to read. Until this, glazing was inferred from the Japanese
/// family name, which works on this model and is a guess everywhere else.
/// </para>
///
/// <para>
/// Read-only. <see cref="Element.GetMaterialIds(bool)"/> and the
/// <see cref="Material"/> properties below open no transaction, so the
/// guarantee in PRD §4.3 is untouched.
/// </para>
///
/// <para>
/// <b>Why ask the ELEMENT and not the parameter.</b> The obvious route is the
/// instance's material parameter, and it is a dead end here: every
/// <c>マテリアル-*</c> parameter in this model reads <c>&lt;카테고리별&gt;</c>
/// ("By Category"), and a wall has no material parameter at all because its
/// material lives in the type's CompoundStructure. <c>GetMaterialIds</c>
/// resolves all of that - it answers with the materials the element's geometry
/// actually uses.
/// </para>
/// </summary>
public sealed class MaterialCatalog
{
    private readonly Document _doc;
    private readonly Dictionary<long, Dictionary<string, object?>> _seen = new();

    public MaterialCatalog(Document doc) => _doc = doc;

    /// <summary>Elements whose material lookup threw. Reported, not swallowed.</summary>
    public int Failed { get; private set; }

    /// <summary>
    /// Material ids for one element, registering each in the table.
    /// Returns null when the element has none, so the field can be omitted
    /// rather than written as an empty list on thousands of assets.
    /// </summary>
    public List<long>? IdsFor(Element element)
    {
        ICollection<ElementId> ids;
        try
        {
            ids = element.GetMaterialIds(false);
        }
        catch
        {
            Failed++;
            return null;
        }

        if (ids is null || ids.Count == 0)
        {
            return null;
        }

        var result = new List<long>(ids.Count);
        foreach (var id in ids)
        {
            var value = RevitFacts.IdValue(id);
            if (value <= 0)
            {
                continue;
            }

            result.Add(value);
            if (!_seen.ContainsKey(value))
            {
                _seen[value] = Describe(value, id);
            }
        }

        return result.Count == 0 ? null : result;
    }

    private Dictionary<string, object?> Describe(long value, ElementId id)
    {
        var entry = new Dictionary<string, object?> { ["id"] = value };
        if (_doc.GetElement(id) is not Material material)
        {
            // An id that does not resolve to a Material is worth keeping as a
            // row rather than dropping: it says the element references
            // something this catalog could not read.
            entry["name"] = null;
            entry["resolved"] = false;
            return entry;
        }

        entry["uniqueId"] = RevitFacts.Try(() => material.UniqueId);
        entry["name"] = RevitFacts.Try(() => material.Name);
        entry["class"] = RevitFacts.Try(() => material.MaterialClass);
        entry["category"] = RevitFacts.Try(() => material.MaterialCategory);
        // 0 = opaque, 100 = fully transparent. THIS is the field the viewer
        // wants: it is what "is this glass" means, stated by the model rather
        // than inferred from a family name.
        entry["transparency"] = RevitFacts.TryValue(() => material.Transparency);
        entry["shininess"] = RevitFacts.TryValue(() => material.Shininess);
        entry["smoothness"] = RevitFacts.TryValue(() => material.Smoothness);
        entry["color"] = RevitFacts.TryValue(() =>
        {
            var colour = material.Color;
            if (colour is null || !colour.IsValid)
            {
                return null;
            }

            return new Dictionary<string, object?>
            {
                ["r"] = (int)colour.Red,
                ["g"] = (int)colour.Green,
                ["b"] = (int)colour.Blue,
            };
        });
        // Not read here, but recorded so a later pass knows whether a richer
        // appearance (the rendering asset) exists to go and fetch.
        entry["hasAppearanceAsset"] = RevitFacts.TryValue(
            () => RevitFacts.IdValue(material.AppearanceAssetId) > 0);
        entry["resolved"] = true;
        return entry;
    }

    /// <summary>The distinct materials actually referenced, id order.</summary>
    public List<Dictionary<string, object?>> ToTable() =>
        [.. _seen.OrderBy(pair => pair.Key).Select(pair => pair.Value)];

    public int Count => _seen.Count;
}
