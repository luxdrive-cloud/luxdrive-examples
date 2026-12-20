using Autodesk.Revit.DB;

namespace BimTwin.RevitBridge.Commands;

/// <summary>
/// Shared readers for Revit facts.
///
/// Everything here is defensive on purpose. Revit's API moves between releases
/// (ElementId.IntegerValue gave way to ElementId.Value, parameter storage
/// differs by category, MEPModel is null on most elements), and a single
/// unguarded property on one odd element would otherwise abort an export of
/// tens of thousands of elements.
/// </summary>
public static class RevitFacts
{
    /// <summary>ElementId as a number, without depending on which accessor this release has.</summary>
    public static long IdValue(ElementId? id)
    {
        if (id is null)
        {
            return -1;
        }
        try
        {
            return id.Value;
        }
        catch
        {
            return -1;
        }
    }

    public static string? Try(Func<string?> read)
    {
        try
        {
            return read();
        }
        catch
        {
            return null;
        }
    }

    /// <summary>Like <see cref="Try"/> for anything that is not a string.</summary>
    public static object? TryValue(Func<object?> read)
    {
        try
        {
            return read();
        }
        catch
        {
            return null;
        }
    }

    /// <summary>
    /// Which revision of which document an export came from.
    ///
    /// Stamped into every export because ElementIds are only unique *within a
    /// revision*: Revit reassigns them when a model is reworked, so joining a
    /// GLB exported on Monday to an asset extract taken on Friday can bind
    /// geometry to the wrong asset without anything looking wrong. The join key
    /// downstream is UniqueId, and this stamp is what proves the two sides are
    /// describing the same document state.
    ///
    /// `isModified` is the one to read first: true means the document has
    /// unsaved edits, so `versionGuid` still names the last *saved* revision and
    /// does not describe what was just exported.
    /// </summary>
    public static Dictionary<string, object?> DocumentStamp(Document doc)
    {
        string? versionGuid = null;
        object? numberOfSaves = null;
        try
        {
            // Static on Document, and the result owns unmanaged state.
            using var version = Document.GetDocumentVersion(doc);
            versionGuid = version.VersionGUID.ToString();
            numberOfSaves = version.NumberOfSaves;
        }
        catch
        {
            // Never saved, or a document kind that keeps no version record.
        }

        return new Dictionary<string, object?>
        {
            ["title"] = Try(() => doc.Title),
            ["path"] = Try(() => doc.PathName),
            // Project Information is one element per document, so its UniqueId
            // is a stable per-document identifier. Element UniqueIds are NOT a
            // substitute: measured on the sample model, its 4,621 elements
            // carry 49 distinct UniqueId prefixes, because anything copied in
            // from another model keeps that model's episode GUID.
            ["projectInfoUniqueId"] = Try(() => doc.ProjectInformation?.UniqueId),
            ["versionGuid"] = versionGuid,
            ["numberOfSaves"] = numberOfSaves,
            ["isModified"] = TryValue(() => doc.IsModified),
            ["isWorkshared"] = TryValue(() => doc.IsWorkshared),
            ["centralPath"] = Try(() => doc.IsWorkshared
                ? ModelPathUtils.ConvertModelPathToUserVisiblePath(
                    doc.GetWorksharingCentralModelPath())
                : null),
            ["revitVersion"] = Try(() => doc.Application?.VersionNumber),
            ["revitBuild"] = Try(() => doc.Application?.VersionBuild),
            ["note"] = "versionGuid + numberOfSaves identify this revision. "
                     + "isModified=true means there are unsaved edits, so versionGuid "
                     + "names the last saved revision, not what was exported.",
        };
    }

    public static Dictionary<string, object?> Describe(Element element, Document doc)
    {
        var info = new Dictionary<string, object?>
        {
            // UniqueId, not ElementId, is the persistent key: ElementIds are
            // reassigned when a model is reworked, which would orphan every
            // telemetry binding and history record downstream.
            ["uniqueId"] = Try(() => element.UniqueId),
            ["elementId"] = IdValue(element.Id),
            ["name"] = Try(() => element.Name),
            ["category"] = Try(() => element.Category?.Name),
            ["builtInCategory"] = Try(() =>
            {
                var cat = element.Category;
                return cat is null ? null : ((BuiltInCategory)IdValue(cat.Id)).ToString();
            }),
        };

        if (element is FamilyInstance instance)
        {
            info["family"] = Try(() => instance.Symbol?.FamilyName);
            info["type"] = Try(() => instance.Symbol?.Name);
        }
        else
        {
            info["type"] = Try(() =>
            {
                var typeId = element.GetTypeId();
                if (typeId is null || IdValue(typeId) <= 0)
                {
                    return null;
                }
                return doc.GetElement(typeId)?.Name;
            });
        }

        info["level"] = Try(() =>
        {
            var levelId = element.LevelId;
            return levelId is null || IdValue(levelId) <= 0
                ? null
                : doc.GetElement(levelId)?.Name;
        });

        var box = BoundingBox(element);
        if (box is not null)
        {
            info["boundingBox"] = box;
        }

        var point = LocationPoint(element);
        if (point is not null)
        {
            info["location"] = point;
        }

        return info;
    }

    /// <summary>
    /// What a door joins, as Revit states it: the rooms on either side, its host
    /// wall and its nominal size. Null for anything that is not a door.
    ///
    /// <para>
    /// FromRoom and ToRoom are the rooms of the project's LAST phase. A null room
    /// is a fact, not a failure: that side is outside, or has no room placed, or
    /// its room is in a linked model, which Revit does not look into.
    /// </para>
    /// </summary>
    public static Dictionary<string, object?>? DoorFacts(Element element)
    {
        if (element is not FamilyInstance door
            || door.Category is null
            || IdValue(door.Category.Id) != (long)BuiltInCategory.OST_Doors)
        {
            return null;
        }

        return new Dictionary<string, object?>
        {
            ["fromRoom"] = RoomRef(() => door.FromRoom),
            ["toRoom"] = RoomRef(() => door.ToRoom),
            ["hostUniqueId"] = Try(() => door.Host?.UniqueId),
            // A width is usually a type parameter, and an instance one in some families.
            ["widthMm"] = LengthMm(door, BuiltInParameter.DOOR_WIDTH)
                ?? LengthMm(door.Symbol, BuiltInParameter.DOOR_WIDTH),
            ["heightMm"] = LengthMm(door, BuiltInParameter.DOOR_HEIGHT)
                ?? LengthMm(door.Symbol, BuiltInParameter.DOOR_HEIGHT),
        };
    }

    /// <summary>
    /// The document's levels with their height above the project origin, which is the
    /// origin the bounding boxes use. Level names differ between the documents of one
    /// building ("2F", "2FL"); the height is what matches them.
    /// </summary>
    public static List<Dictionary<string, object?>> Levels(Document doc) =>
        new FilteredElementCollector(doc)
            .OfClass(typeof(Level))
            .Cast<Level>()
            .OrderBy(level => level.ProjectElevation)
            .Select(level => new Dictionary<string, object?>
            {
                ["uniqueId"] = level.UniqueId,
                ["elementId"] = IdValue(level.Id),
                ["name"] = level.Name,
                ["elevationMm"] = FeetToMillimetres(level.ProjectElevation),
            })
            .ToList();

    private static Dictionary<string, object?>? RoomRef(Func<Element?> read)
    {
        try
        {
            var room = read();
            return room is null
                ? null
                : new Dictionary<string, object?>
                {
                    ["uniqueId"] = room.UniqueId,
                    ["elementId"] = IdValue(room.Id),
                    ["name"] = room.Name,
                };
        }
        catch
        {
            return null;
        }
    }

    private static double? LengthMm(Element? element, BuiltInParameter bip)
    {
        try
        {
            var p = element?.get_Parameter(bip);
            return p is not null && p.HasValue && p.StorageType == StorageType.Double && p.AsDouble() > 0
                ? FeetToMillimetres(p.AsDouble())
                : null;
        }
        catch
        {
            return null;
        }
    }

    public static Dictionary<string, double>? LocationPoint(Element element)
    {
        try
        {
            if (element.Location is LocationPoint lp)
            {
                return XyzToFeet(lp.Point);
            }
            if (element.Location is LocationCurve lc)
            {
                var curve = lc.Curve;
                var mid = curve.Evaluate(0.5, true);
                return XyzToFeet(mid);
            }
        }
        catch
        {
            // Some elements have no usable location; that is not an error.
        }
        return null;
    }

    public static Dictionary<string, object>? BoundingBox(Element element)
    {
        try
        {
            var box = element.get_BoundingBox(null);
            if (box is null)
            {
                return null;
            }
            return new Dictionary<string, object>
            {
                ["min"] = XyzToFeet(box.Min),
                ["max"] = XyzToFeet(box.Max),
            };
        }
        catch
        {
            return null;
        }
    }

    /// <summary>
    /// Revit's internal length unit is decimal feet. Converted to millimetres
    /// here so the whole pipeline downstream is metric - mixing units between
    /// the exporter and the viewer is a classic source of silent 304.8x errors.
    /// </summary>
    public static Dictionary<string, double> XyzToFeet(XYZ p) => new()
    {
        ["x"] = Math.Round(p.X * 304.8, 2),
        ["y"] = Math.Round(p.Y * 304.8, 2),
        ["z"] = Math.Round(p.Z * 304.8, 2),
    };

    /// <summary>
    /// Square feet to square metres, for <c>Room.Area</c> and friends.
    ///
    /// The factor is 0.3048 SQUARED, not 304.8. Reaching for the length
    /// converter above because it is the one that exists gives an answer
    /// 3,281x too large - a 640 m2 office reported as 2.1 million. That is the
    /// area version of the silent 304.8x error the comment above warns about,
    /// and it is worse, because the number is still plausible-looking in a
    /// column of other numbers.
    /// </summary>
    public static double SquareFeetToSquareMetres(double squareFeet)
        => Math.Round(squareFeet * 0.09290304, 4);

    /// <summary>Cubic feet to cubic metres - 0.3048 cubed.</summary>
    public static double CubicFeetToCubicMetres(double cubicFeet)
        => Math.Round(cubicFeet * 0.028316846592, 4);

    /// <summary>Decimal feet to millimetres, for scalar lengths (perimeter, offsets).</summary>
    public static double FeetToMillimetres(double feet) => Math.Round(feet * 304.8, 2);

    /// <summary>Read a named instance parameter as display text.</summary>
    public static string? ParamText(Element element, BuiltInParameter bip)
    {
        try
        {
            var p = element.get_Parameter(bip);
            if (p is null || !p.HasValue)
            {
                return null;
            }
            var text = p.AsValueString() ?? p.AsString();
            if (!string.IsNullOrWhiteSpace(text))
            {
                return text;
            }
            return p.StorageType switch
            {
                StorageType.Integer => p.AsInteger().ToString(),
                StorageType.Double => p.AsDouble().ToString("0.###"),
                StorageType.ElementId => IdValue(p.AsElementId()).ToString(),
                _ => null,
            };
        }
        catch
        {
            return null;
        }
    }

    /// <summary>
    /// One parameter as display text, or null if it has none.
    ///
    /// Extracted so the bulk reader here and the add-in's allowlist reader
    /// cannot stringify the same parameter differently - a baked value that
    /// disagrees with the extract would be worse than no baked value.
    ///
    /// `AsValueString` is preferred because it is the formatted, unit-aware
    /// text Revit shows the user. The StorageType fallbacks only run when that
    /// is empty, and note the trap in the Double case: it is the raw INTERNAL
    /// value, which for a length is decimal feet, not millimetres.
    /// </summary>
    public static string? ParameterText(Parameter p)
    {
        var text = p.AsValueString() ?? p.AsString();
        if (!string.IsNullOrWhiteSpace(text))
        {
            return text;
        }
        return p.StorageType switch
        {
            StorageType.Integer => p.AsInteger().ToString(),
            StorageType.Double => p.AsDouble().ToString("0.###"),
            StorageType.ElementId => IdValue(p.AsElementId()).ToString(),
            _ => null,
        };
    }

    /// <summary>All instance parameters that actually carry a value.</summary>
    public static Dictionary<string, string?> AllParameters(Element element, int max = 200)
    {
        var result = new Dictionary<string, string?>();
        try
        {
            foreach (Parameter p in element.Parameters)
            {
                if (result.Count >= max)
                {
                    break;
                }
                try
                {
                    if (!p.HasValue)
                    {
                        continue;
                    }
                    var name = p.Definition?.Name;
                    if (string.IsNullOrWhiteSpace(name) || result.ContainsKey(name))
                    {
                        continue;
                    }
                    var text = ParameterText(p);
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

    /// <summary>
    /// Resolve a category name to a BuiltInCategory.
    /// Accepts "OST_Walls", "Walls", or the localised display name, because the
    /// MCP tools let callers type any of the three.
    /// </summary>
    public static BuiltInCategory? ResolveCategory(string name, Document doc)
    {
        if (string.IsNullOrWhiteSpace(name))
        {
            return null;
        }

        if (Enum.TryParse<BuiltInCategory>(name, true, out var direct))
        {
            return direct;
        }
        if (Enum.TryParse<BuiltInCategory>("OST_" + name.Replace(" ", ""), true, out var prefixed))
        {
            return prefixed;
        }

        try
        {
            foreach (Category category in doc.Settings.Categories)
            {
                if (string.Equals(category.Name, name, StringComparison.OrdinalIgnoreCase))
                {
                    return (BuiltInCategory)IdValue(category.Id);
                }
            }
        }
        catch
        {
            // Fall through to null.
        }
        return null;
    }
}
