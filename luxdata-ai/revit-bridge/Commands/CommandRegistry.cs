using System.Text.Json.Nodes;
using Autodesk.Revit.UI;
using BimTwin.RevitBridge.Execution;

namespace BimTwin.RevitBridge.Commands;

public interface IBridgeCommand
{
    string Method { get; }
    Task<object?> InvokeAsync(JsonNode? parameters);
}

/// <summary>
/// Base for everything that touches the Revit API. Subclasses implement
/// <see cref="Execute"/> and are guaranteed to run on Revit's UI thread.
/// </summary>
public abstract class RevitCommand : IBridgeCommand
{
    public abstract string Method { get; }

    protected virtual TimeSpan Timeout => TimeSpan.FromSeconds(90);

    public Task<object?> InvokeAsync(JsonNode? parameters)
        => RevitTask.Run(app => Execute(app, new Params(parameters)), Timeout);

    protected abstract object? Execute(UIApplication app, Params parameters);
}

public sealed class CommandRegistry
{
    private readonly Dictionary<string, IBridgeCommand> _byMethod =
        new(StringComparer.OrdinalIgnoreCase);

    public void Add(IBridgeCommand command) => _byMethod[command.Method] = command;

    public IBridgeCommand? Find(string method)
        => _byMethod.TryGetValue(method, out var c) ? c : null;

    public IReadOnlyCollection<string> Names => _byMethod.Keys.OrderBy(k => k).ToList();
}

/// <summary>
/// Tolerant reader for the loosely typed `params` object.
///
/// The MCP server sends whatever the tool's zod schema produced, and optional
/// fields simply go missing, so every accessor has to cope with absence and
/// with the wrong JSON type rather than throwing.
/// </summary>
public sealed class Params(JsonNode? node)
{
    private readonly JsonObject? _obj = node as JsonObject;

    public bool Has(string name) => _obj is not null && _obj.ContainsKey(name);

    public string? String(string name, string? fallback = null)
    {
        if (_obj is null || !_obj.TryGetPropertyValue(name, out var v) || v is null)
        {
            return fallback;
        }
        try
        {
            return v.GetValue<string>();
        }
        catch
        {
            return v.ToString();
        }
    }

    public int Int(string name, int fallback)
    {
        if (_obj is null || !_obj.TryGetPropertyValue(name, out var v) || v is null)
        {
            return fallback;
        }
        try
        {
            return v.GetValue<int>();
        }
        catch
        {
            return int.TryParse(v.ToString(), out var parsed) ? parsed : fallback;
        }
    }

    public bool Bool(string name, bool fallback)
    {
        if (_obj is null || !_obj.TryGetPropertyValue(name, out var v) || v is null)
        {
            return fallback;
        }
        try
        {
            return v.GetValue<bool>();
        }
        catch
        {
            return bool.TryParse(v.ToString(), out var parsed) ? parsed : fallback;
        }
    }

    public List<string> StringList(string name)
    {
        var result = new List<string>();
        if (_obj is null || !_obj.TryGetPropertyValue(name, out var v) || v is null)
        {
            return result;
        }
        if (v is JsonArray array)
        {
            foreach (var item in array)
            {
                if (item is null)
                {
                    continue;
                }
                var text = item.GetValueKind() == System.Text.Json.JsonValueKind.String
                    ? item.GetValue<string>()
                    : item.ToString();
                if (!string.IsNullOrWhiteSpace(text))
                {
                    result.Add(text);
                }
            }
        }
        else
        {
            var single = v.ToString();
            if (!string.IsNullOrWhiteSpace(single))
            {
                result.Add(single);
            }
        }
        return result;
    }
}
