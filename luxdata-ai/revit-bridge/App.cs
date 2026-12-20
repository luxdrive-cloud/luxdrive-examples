using Autodesk.Revit.Attributes;
using Autodesk.Revit.DB;
using Autodesk.Revit.UI;
using BimTwin.RevitBridge.Commands;
using BimTwin.RevitBridge.Execution;
using BimTwin.RevitBridge.Server;

namespace BimTwin.RevitBridge;

/// <summary>
/// Revit 2027 add-in that exposes the open model over the JSON-RPC dialect
/// `mcp-server-for-revit` (npm) already speaks, so the MCP server needs no
/// configuration change.
/// </summary>
public sealed class App : IExternalApplication
{
    public const string BridgeVersion = "0.1.0";

    /// <summary>
    /// Methods the npm MCP server can send that this bridge does not answer.
    /// Reported by `bridge_info` so a caller is never left guessing why a tool
    /// failed. All of them are write operations; BimTwin is read-only by design
    /// (see PRD section 4.3), and `send_code_to_revit` needs Roslyn, which is
    /// deliberately deferred.
    /// </summary>
    public static readonly string[] KnownButUnimplemented =
    [
        "send_code_to_revit", "create_point_based_element", "create_line_based_element",
        "create_surface_based_element", "create_room", "create_level", "create_grid",
        "create_dimensions", "create_structural_framing_system", "delete_element",
        "operate_element", "color_splash", "tag_rooms", "tag_walls",
        "export_room_data", "get_material_quantities", "ai_element_filter",
    ];

    private static BridgeServer? _server;
    private static string? _logPath;

    public Result OnStartup(UIControlledApplication application)
    {
        try
        {
            SetUpLog();
            Log($"=== BimTwin Revit Bridge {BridgeVersion} starting ===");
            Log($"Revit {application.ControlledApplication.VersionNumber} "
                + $"build {application.ControlledApplication.VersionBuild}");

            // Must happen on the UI thread, which OnStartup already is.
            RevitTask.Initialize();

            var registry = new CommandRegistry();
            registry.Add(new SayHelloCommand());
            registry.Add(new GetCurrentViewInfoCommand());
            registry.Add(new GetCurrentViewElementsCommand());
            registry.Add(new GetSelectedElementsCommand());
            registry.Add(new GetAvailableFamilyTypesCommand());
            registry.Add(new AnalyzeModelStatisticsCommand());
            registry.Add(new ExportMepModelCommand());
            registry.Add(new ExportGeometryCommand());
            registry.Add(new ExportRoomsCommand());
            registry.Add(new BridgeInfoCommand(registry));

            _server = new BridgeServer(registry, Log, BridgeServer.ConfiguredPort());
            _server.Start();

            BuildRibbon(application);
            Log("startup complete; methods: " + string.Join(", ", registry.Names));
            return Result.Succeeded;
        }
        catch (Exception ex)
        {
            Log($"STARTUP FAILED: {ex}");
            // Surfacing this is worth a dialog: a silently dead bridge is far
            // more confusing than one that says why it did not come up.
            TaskDialog.Show("BimTwin Revit Bridge",
                $"The bridge failed to start:\n\n{ex.Message}\n\nLog: {_logPath}");
            return Result.Failed;
        }
    }

    public Result OnShutdown(UIControlledApplication application)
    {
        try
        {
            Log("shutting down");
            _server?.StopAsync().GetAwaiter().GetResult();
            _server = null;
            RevitTask.Shutdown();
        }
        catch (Exception ex)
        {
            Log($"shutdown error: {ex.Message}");
        }
        return Result.Succeeded;
    }

    private static void BuildRibbon(UIControlledApplication application)
    {
        const string tab = "BimTwin";
        try
        {
            application.CreateRibbonTab(tab);
        }
        catch (Exception)
        {
            // Tab already exists - fine, another add-in or a previous load made it.
        }

        var panel = application.CreateRibbonPanel(tab, "Digital Twin Bridge");
        var assembly = typeof(App).Assembly.Location;

        var exportButton = new PushButtonData(
            "BimTwinExport",
            "내보내기",
            assembly,
            typeof(Export.ExportCommand).FullName)
        {
            ToolTip = "FBX 내보내기 → GLB 변환 → BIM 식별자·파라미터 주입을 한 번에 실행합니다.",
            LongDescription =
                "선택한 3D 뷰를 FBX로 내보내고, blender-worker로 GLB로 변환한 뒤, "
                + "Revit UniqueId와 선택한 BIM 파라미터를 GLB 노드에 기록합니다. "
                + "FBX를 내보내는 동안에는 Revit이 응답하지 않습니다.",
        };
        panel.AddItem(exportButton);

        panel.AddSeparator();

        var statusButton = new PushButtonData(
            "BimTwinBridgeStatus",
            "Bridge\nStatus",
            assembly,
            typeof(BridgeStatusCommand).FullName)
        {
            ToolTip = "Show whether the BimTwin JSON-RPC bridge is listening, and on which port.",
        };
        panel.AddItem(statusButton);
    }

    public static string StatusText()
    {
        if (_server is null || !_server.IsRunning)
        {
            return "Bridge is NOT running.";
        }
        return $"Bridge is listening on 127.0.0.1:{_server.Port}.";
    }

    public static string LogPath => _logPath ?? "(no log)";

    private static void SetUpLog()
    {
        try
        {
            var dir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
                "Autodesk", "Revit", "Addins", "2027", "BimTwinBridge", "logs");
            Directory.CreateDirectory(dir);
            _logPath = Path.Combine(dir, $"bridge_{DateTime.Now:yyyyMMdd}.log");
        }
        catch
        {
            _logPath = null;
        }
    }

    private static readonly object LogGate = new();

    public static void Log(string message)
    {
        if (_logPath is null)
        {
            return;
        }
        try
        {
            lock (LogGate)
            {
                File.AppendAllText(_logPath,
                    $"{DateTime.Now:HH:mm:ss.fff}  {message}{Environment.NewLine}");
            }
        }
        catch
        {
            // Logging must never take the bridge down.
        }
    }
}

[Transaction(TransactionMode.ReadOnly)]
public sealed class BridgeStatusCommand : IExternalCommand
{
    public Result Execute(ExternalCommandData commandData, ref string message, ElementSet elements)
    {
        TaskDialog.Show("BimTwin Revit Bridge",
            $"{App.StatusText()}\n\nVersion: {App.BridgeVersion}\nLog: {App.LogPath}");
        return Result.Succeeded;
    }
}
