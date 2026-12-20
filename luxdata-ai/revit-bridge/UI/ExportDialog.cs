using System.ComponentModel;
using System.Windows.Forms;
using System.Drawing;
using BimTwin.RevitBridge.Export;

namespace BimTwin.RevitBridge.UI;

/// <summary>
/// The export dialog.
///
/// NOTE the import list: there is no `using Autodesk.Revit.DB` here, and there
/// must never be one. Two reasons, and both matter:
///
///   1. `System.Windows.Forms.View` and `.TaskDialog` collide with Revit's types
///      of the same name. Keeping the namespaces apart is cheaper than aliasing
///      every use.
///   2. A dialog that cannot see Revit types cannot accidentally call the Revit
///      API - which, from the background thread that runs the conversion, would
///      be a crash rather than an exception.
///
/// So everything Revit-shaped arrives as plain data in <see cref="Model"/>, and
/// the caller does the Revit work.
///
/// Laid out in code rather than with the designer: there is no .resx or designer
/// partial in this project, and adding the pair for one dialog is more surface
/// than the layout is worth.
/// </summary>
public sealed class ExportDialog : Form
{
    /// <summary>Everything the dialog needs to know, with no Revit types in it.</summary>
    public sealed class Model
    {
        public required IReadOnlyList<string> ViewNames { get; init; }

        /// <summary>Category bundles the extract can collect, in display order.</summary>
        public required IReadOnlyList<string> CategoryScopes { get; init; }
        public required string DocumentTitle { get; init; }
        public required ExportSettings Settings { get; init; }

        /// <summary>Called on the UI thread when the view selection changes. Returns candidates.</summary>
        public required Func<string, IReadOnlyList<ParameterOption>> ParametersForView { get; init; }

        /// <summary>How the candidate list was gathered, in the caller's words.</summary>
        public required Func<int, string> ParameterNote { get; init; }

        /// <summary>Runs the whole pipeline. Phase A must be marshalled by the caller.</summary>
        public required Func<Request, IProgress<string>, CancellationToken, Task<string>> Run { get; init; }
    }

    public sealed record ParameterOption(string Name, int SampleHits, string? Example);

    /// <summary>What the user asked for.</summary>
    public sealed class Request
    {
        public required string ViewName { get; init; }
        public required string OutputFolder { get; init; }
        public required string BaseName { get; init; }
        public required IReadOnlyList<string> Parameters { get; init; }
        public required bool AlsoExportModel { get; init; }
        public required string? CategoryScope { get; init; }
        public required bool ExportRooms { get; init; }
        public required string WorkerUrl { get; init; }
        public required string WorkerToken { get; init; }
    }

    private readonly Model _model;
    private readonly ComboBox _views = new() { DropDownStyle = ComboBoxStyle.DropDownList };
    private readonly ComboBox _scope = new() { DropDownStyle = ComboBoxStyle.DropDownList, Width = 150 };
    private readonly CheckBox _rooms = new() { Text = "실(Room) 데이터", AutoSize = true };
    private readonly TextBox _folder = new();
    private readonly TextBox _baseName = new();
    private readonly CheckedListBox _parameters = new() { CheckOnClick = true, IntegralHeight = false };
    private readonly TextBox _filter = new() { PlaceholderText = "파라미터 이름 검색" };
    private readonly CheckBox _alsoModel = new() { Text = "모델 추출(JSON)도 함께 생성", AutoSize = true };
    private readonly Label _parameterNote = new() { AutoSize = false, ForeColor = Color.DimGray };
    private readonly Button _run = new() { Text = "내보내기", Width = 110 };
    private readonly Button _close = new() { Text = "닫기", Width = 90 };
    private readonly ProgressBar _progress = new() { Style = ProgressBarStyle.Continuous };
    private readonly TextBox _log = new()
    {
        Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical,
        BackColor = Color.White, Font = new Font(FontFamily.GenericMonospace, 8.5f),
    };

    /// <summary>
    /// Show it MODELESS, owned by the Revit window.
    ///
    /// Modal would be simpler and is wrong: `ShowDialog` pumps its own loop and
    /// Revit never goes idle, so `ExternalEvent` never fires and every TCP
    /// bridge request queues until it times out. The add-in would disable its
    /// own API for as long as the dialog was open. Modeless keeps Revit's loop
    /// running, so the bridge keeps answering between messages.
    ///
    /// The static reference is not a leak - without it the only reference to a
    /// modeless form is the message loop's, and a GC can collect it mid-export.
    /// </summary>
    private static ExportDialog? _open;

    public static void ShowFor(IntPtr ownerHandle, Model model)
    {
        if (_open is { IsDisposed: false })
        {
            _open.Activate();
            return;
        }
        var dialog = new ExportDialog(model);
        dialog.FormClosed += (_, _) => _open = null;
        _open = dialog;
        dialog.Show(new OwnerWindow(ownerHandle));
    }

    private sealed class OwnerWindow(IntPtr handle) : IWin32Window
    {
        public IntPtr Handle { get; } = handle;
    }

    private IReadOnlyList<ParameterOption> _candidates = [];
    private readonly HashSet<string> _checked = new(StringComparer.Ordinal);
    private CancellationTokenSource? _cancel;
    private bool _running;

    public ExportDialog(Model model)
    {
        _model = model;

        Text = $"BimTwin 내보내기 — {model.DocumentTitle}";
        StartPosition = FormStartPosition.CenterScreen;
        MinimumSize = new Size(760, 640);
        Size = new Size(820, 720);

        foreach (var name in model.ViewNames)
        {
            _views.Items.Add(name);
        }
        var remembered = model.Settings.ViewName;
        _views.SelectedIndex = remembered is not null && model.ViewNames.Contains(remembered)
            ? model.ViewNames.ToList().IndexOf(remembered)
            : (model.ViewNames.Count > 0 ? 0 : -1);

        foreach (var name in model.CategoryScopes)
        {
            _scope.Items.Add(name);
        }
        var scope = model.Settings.CategoryScope;
        _scope.SelectedIndex = scope is not null && model.CategoryScopes.Contains(scope)
            ? model.CategoryScopes.ToList().IndexOf(scope)
            : (model.CategoryScopes.Count > 0 ? 0 : -1);

        _folder.Text = model.Settings.OutputFolder ?? string.Empty;
        _baseName.Text = model.Settings.BaseName ?? string.Empty;
        _alsoModel.Checked = model.Settings.AlsoExportModel;
        _rooms.Checked = model.Settings.ExportRooms;
        foreach (var name in model.Settings.Parameters)
        {
            _checked.Add(name);
        }

        BuildLayout();

        _views.SelectedIndexChanged += (_, _) => ReloadParameters();
        _filter.TextChanged += (_, _) => RenderParameters();
        _parameters.ItemCheck += OnItemCheck;
        _run.Click += async (_, _) => await RunAsync();
        _close.Click += (_, _) => Close();

        ReloadParameters();
    }

    private void BuildLayout()
    {
        var root = new TableLayoutPanel
        {
            Dock = DockStyle.Fill, ColumnCount = 2, Padding = new Padding(12), RowCount = 9,
        };
        root.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 110));
        root.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));

        Label Caption(string text) => new()
        {
            Text = text, AutoSize = true, Anchor = AnchorStyles.Left,
            Margin = new Padding(0, 6, 8, 0),
        };

        _views.Dock = DockStyle.Fill;
        root.Controls.Add(Caption("3D 뷰"), 0, 0);
        root.Controls.Add(_views, 1, 0);

        var folderRow = new TableLayoutPanel
        {
            Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 1, Margin = Padding.Empty, Height = 26,
        };
        folderRow.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        folderRow.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 90));
        _folder.Dock = DockStyle.Fill;
        var browse = new Button { Text = "찾아보기…", Dock = DockStyle.Fill };
        browse.Click += (_, _) =>
        {
            using var picker = new FolderBrowserDialog { SelectedPath = _folder.Text };
            if (picker.ShowDialog(this) == DialogResult.OK)
            {
                _folder.Text = picker.SelectedPath;
            }
        };
        folderRow.Controls.Add(_folder, 0, 0);
        folderRow.Controls.Add(browse, 1, 0);
        root.Controls.Add(Caption("출력 폴더"), 0, 1);
        root.Controls.Add(folderRow, 1, 1);

        _baseName.Dock = DockStyle.Fill;
        root.Controls.Add(Caption("파일 이름"), 0, 2);
        root.Controls.Add(_baseName, 1, 2);

        root.Controls.Add(Caption("BIM 파라미터"), 0, 3);
        _filter.Dock = DockStyle.Fill;
        root.Controls.Add(_filter, 1, 3);

        _parameters.Dock = DockStyle.Fill;
        root.Controls.Add(_parameters, 1, 4);
        root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        root.RowStyles.Add(new RowStyle(SizeType.Percent, 55));

        _parameterNote.Dock = DockStyle.Fill;
        _parameterNote.Height = 40;
        root.Controls.Add(_parameterNote, 1, 5);
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 42));

        // Shares a row with the checkbox because the scope only has meaning
        // when the extract is produced, and the layout has no spare row.
        var extractRow = new FlowLayoutPanel
        {
            Dock = DockStyle.Fill, AutoSize = true, WrapContents = false,
            FlowDirection = FlowDirection.LeftToRight, Margin = new Padding(0),
        };
        _alsoModel.Margin = new Padding(0, 6, 12, 4);
        _alsoModel.AutoSize = true;
        _scope.Margin = new Padding(0, 3, 0, 4);
        extractRow.Controls.Add(_alsoModel);
        extractRow.Controls.Add(new Label
        {
            Text = "범위", AutoSize = true, Margin = new Padding(0, 7, 6, 0),
        });
        extractRow.Controls.Add(_scope);
        _rooms.Margin = new Padding(14, 6, 0, 4);
        extractRow.Controls.Add(_rooms);
        _alsoModel.CheckedChanged += (_, _) => _scope.Enabled = _alsoModel.Checked;
        _scope.Enabled = _alsoModel.Checked;
        root.Controls.Add(extractRow, 1, 6);
        root.RowStyles.Add(new RowStyle(SizeType.AutoSize));

        _progress.Dock = DockStyle.Fill;
        _progress.Height = 16;
        root.Controls.Add(_progress, 1, 7);
        root.RowStyles.Add(new RowStyle(SizeType.Absolute, 20));

        _log.Dock = DockStyle.Fill;
        root.Controls.Add(_log, 1, 8);
        root.RowStyles.Add(new RowStyle(SizeType.Percent, 45));

        var buttons = new FlowLayoutPanel
        {
            Dock = DockStyle.Bottom, FlowDirection = FlowDirection.RightToLeft,
            Height = 44, Padding = new Padding(12, 8, 12, 8),
        };
        buttons.Controls.Add(_close);
        buttons.Controls.Add(_run);

        Controls.Add(root);
        Controls.Add(buttons);
    }

    private void ReloadParameters()
    {
        if (_views.SelectedItem is not string view)
        {
            _candidates = [];
            RenderParameters();
            return;
        }

        UseWaitCursor = true;
        try
        {
            _candidates = _model.ParametersForView(view);
        }
        catch (Exception error)
        {
            Append($"파라미터 목록을 읽지 못했습니다: {error.Message}");
            _candidates = [];
        }
        finally
        {
            UseWaitCursor = false;
        }

        _parameterNote.Text = _model.ParameterNote(_candidates.Count);
        RenderParameters();
    }

    private void RenderParameters()
    {
        var needle = _filter.Text.Trim();
        _parameters.BeginUpdate();
        _parameters.Items.Clear();
        foreach (var option in _candidates)
        {
            if (needle.Length > 0 &&
                option.Name.IndexOf(needle, StringComparison.CurrentCultureIgnoreCase) < 0)
            {
                continue;
            }
            var label = option.Example is null
                ? $"{option.Name}   ({option.SampleHits})"
                : $"{option.Name}   ({option.SampleHits})   예: {option.Example}";
            _parameters.Items.Add(new Row(option.Name, label), _checked.Contains(option.Name));
        }
        _parameters.EndUpdate();
    }

    private sealed record Row(string Name, string Label)
    {
        public override string ToString() => Label;
    }

    private void OnItemCheck(object? sender, ItemCheckEventArgs e)
    {
        if (_parameters.Items[e.Index] is not Row row)
        {
            return;
        }
        // The event fires BEFORE the state flips, so NewValue is the truth.
        if (e.NewValue == CheckState.Checked)
        {
            _checked.Add(row.Name);
        }
        else
        {
            _checked.Remove(row.Name);
        }
    }

    private async Task RunAsync()
    {
        if (_running)
        {
            _cancel?.Cancel();
            return;
        }

        if (_views.SelectedItem is not string view)
        {
            Append("내보낼 3D 뷰가 없습니다.");
            return;
        }
        if (string.IsNullOrWhiteSpace(_folder.Text))
        {
            Append("출력 폴더를 지정하십시오.");
            return;
        }

        var request = new Request
        {
            ViewName = view,
            OutputFolder = _folder.Text.Trim(),
            BaseName = string.IsNullOrWhiteSpace(_baseName.Text) ? _model.DocumentTitle : _baseName.Text.Trim(),
            // Only the names that are actually offered by this view, so a stale
            // remembered selection cannot ask for a parameter that is not there.
            Parameters = _candidates.Select(c => c.Name).Where(_checked.Contains).ToList(),
            AlsoExportModel = _alsoModel.Checked,
            CategoryScope = _scope.SelectedItem as string,
            ExportRooms = _rooms.Checked,
            WorkerUrl = _model.Settings.WorkerUrl,
            WorkerToken = _model.Settings.WorkerToken,
        };

        _running = true;
        _cancel = new CancellationTokenSource();
        _run.Text = "취소";
        _progress.Style = ProgressBarStyle.Marquee;
        SetInputsEnabled(false);
        Append(new string('-', 60));

        try
        {
            var summary = await _model.Run(request, new Progress<string>(Append), _cancel.Token);
            Append(summary);
            Persist(request);
        }
        catch (OperationCanceledException)
        {
            Append("취소했습니다.");
        }
        catch (Exception error)
        {
            Append("실패: " + error.Message);
        }
        finally
        {
            _running = false;
            _cancel?.Dispose();
            _cancel = null;
            _run.Text = "내보내기";
            _progress.Style = ProgressBarStyle.Continuous;
            _progress.Value = 0;
            SetInputsEnabled(true);
        }
    }

    private void Persist(Request request)
    {
        var settings = _model.Settings;
        settings.ViewName = request.ViewName;
        settings.OutputFolder = request.OutputFolder;
        settings.BaseName = request.BaseName;
        settings.Parameters = request.Parameters.ToList();
        settings.AlsoExportModel = request.AlsoExportModel;
        settings.CategoryScope = request.CategoryScope;
        settings.ExportRooms = request.ExportRooms;
        settings.WorkerUrl = request.WorkerUrl;
        settings.WorkerToken = request.WorkerToken;
        // Stored against this document's key (carried on the instance), so two
        // models no longer fight over one BaseName.
        var error = settings.Save();
        if (error is not null)
        {
            Append($"(설정을 저장하지 못했습니다: {error})");
        }
    }

    private void SetInputsEnabled(bool enabled)
    {
        _views.Enabled = enabled;
        _scope.Enabled = enabled && _alsoModel.Checked;
        _rooms.Enabled = enabled;
        _folder.Enabled = enabled;
        _baseName.Enabled = enabled;
        _parameters.Enabled = enabled;
        _filter.Enabled = enabled;
        _alsoModel.Enabled = enabled;
        _close.Enabled = enabled;
    }

    public void Append(string line)
    {
        if (InvokeRequired)
        {
            BeginInvoke(() => Append(line));
            return;
        }
        _log.AppendText(line.TrimEnd() + Environment.NewLine);
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (_running)
        {
            // Closing mid-run would orphan the background work and, worse, leave
            // a half-written GLB nobody is watching.
            e.Cancel = true;
            Append("작업이 진행 중입니다. 취소한 뒤 닫으십시오.");
            return;
        }
        base.OnFormClosing(e);
    }
}
