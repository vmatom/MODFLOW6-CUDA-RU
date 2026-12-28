using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

// Read the solver's own device inventory. The visible row number is never
// passed to ModelMonitor because different APIs can enumerate in different orders.
sealed class DevicePicker : Form
{
    public sealed class Device
    {
        public string id { get; set; }
        public string name { get; set; }
        public string backend { get; set; }
        public string bus { get; set; }
    }

    public sealed class Inventory
    {
        public Device[] devices { get; set; }
        public string[] warnings { get; set; }
    }

    static string lastChoice;
    readonly ListView cards = new ListView();
    readonly Button run = new Button();
    readonly Button refresh = new Button();
    readonly Label status = new Label();
    readonly TaskCompletionSource<string> result = new TaskCompletionSource<string>();
    bool cpu;
    string chosen;

    internal static readonly string CpuSolver =
        Path.GetFullPath(Path.Combine(GpuButtonApp.Home, @"..\bin\mf6.exe"));

    static Inventory Scan()
    {
        var start = new ProcessStartInfo(GpuButtonApp.Solver, "--list-devices") {
            WorkingDirectory = GpuButtonApp.Home, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true
        };
        using (var process = Process.Start(start))
        {
            var output = process.StandardOutput.ReadToEndAsync();
            var errors = process.StandardError.ReadToEndAsync();
            if (!process.WaitForExit(20000))
            {
                process.Kill();
                throw new TimeoutException();
            }
            if (process.ExitCode != 0) throw new InvalidOperationException(errors.Result);
            return new JavaScriptSerializer().Deserialize<Inventory>(output.Result);
        }
    }

    string Selection
    {
        get { return cards.SelectedItems.Count == 1 ? (string)cards.SelectedItems[0].Tag : null; }
    }

    async void LoadDevices()
    {
        if (!refresh.Enabled) return;
        string previous = Selection ?? lastChoice;
        cpu = false;
        refresh.Enabled = run.Enabled = false;
        run.Text = "Run GPU";
        cards.Items.Clear();
        status.Text = "Looking for NVIDIA CUDA and AMD OpenCL FP64 devices...";
        try
        {
            var scan = await Task.Run(() => Scan());
            if (IsDisposed) return;
            ListViewItem selected = null;
            foreach (var d in scan.devices)
            {
                var row = new ListViewItem(new string[] { d.name, d.backend == "cuda" ? "CUDA" : "OpenCL FP64",
                    String.IsNullOrEmpty(d.bus) ? "N/A" : d.bus });
                row.Tag = d.id;
                row.ToolTipText = d.name + Environment.NewLine + d.id;
                cards.Items.Add(row);
                if (d.id == previous) selected = row;
            }
            if (cards.Items.Count > 0)
            {
                if (selected == null && previous == null) selected = cards.Items[0];
                if (selected != null)
                {
                    selected.Selected = selected.Focused = true;
                    selected.EnsureVisible();
                }
                status.Text = selected == null ? "The previous GPU is unavailable. Select another graphics card."
                    : String.Join(" ", scan.warnings);
                cards.Focus();
            }
            else
            {
                cpu = File.Exists(CpuSolver);
                if (cpu) run.Text = "Run on CPU";
                status.Text = "No compatible GPU found. Check the NVIDIA CUDA or AMD OpenCL FP64 driver."
                    + (cpu ? " You can run this model on the CPU." : "");
            }
        }
        catch (Exception)
        {
            if (!IsDisposed) status.Text = "Could not read the GPU list. Check the launcher and drivers, then click Refresh.";
        }
        finally
        {
            if (!IsDisposed)
            {
                refresh.Enabled = true;
                run.Enabled = cpu || Selection != null;
            }
        }
    }

    internal DevicePicker(IntPtr mainWindow, string file, bool existing)
    {
        Text = "Run MODFLOW 6 on GPU";
        FormBorderStyle = FormBorderStyle.FixedDialog;
        Font = SystemFonts.MessageBoxFont;
        StartPosition = FormStartPosition.Manual;
        MinimizeBox = MaximizeBox = ShowIcon = false;
        BackColor = Color.White;
        ClientSize = new Size(568, 334);
        var heading = new Label { Text = Path.GetFileName(file), UseMnemonic = false, AutoEllipsis = true,
            Font = new Font(Font.FontFamily, 12, FontStyle.Bold), Bounds = new Rectangle(16, 13, 534, 25) };
        var folder = new Label { Text = Path.GetDirectoryName(file), UseMnemonic = false, AutoEllipsis = true,
            ForeColor = Color.DimGray, Bounds = new Rectangle(17, 40, 533, 32) };
        var label = new Label { Text = "Select a graphics card", Font = new Font(Font, FontStyle.Bold),
            Bounds = new Rectangle(17, 79, 404, 21) };
        refresh.Text = "Refresh";
        refresh.UseVisualStyleBackColor = true;
        refresh.Bounds = new Rectangle(465, 71, 85, 26);
        refresh.Click += delegate { LoadDevices(); };
        cards.Bounds = new Rectangle(18, 104, 532, 101);
        cards.View = View.Details;
        cards.HeaderStyle = ColumnHeaderStyle.Nonclickable;
        cards.AccessibleName = "Available graphics cards";
        cards.MultiSelect = cards.HideSelection = false;
        cards.FullRowSelect = cards.ShowItemToolTips = true;
        cards.Columns.Add("Graphics card", 300);
        cards.Columns.Add("Compute API", 113);
        cards.Columns.Add("PCI address", 94);
        cards.SelectedIndexChanged += delegate { run.Enabled = refresh.Enabled && Selection != null; };
        status.Bounds = new Rectangle(17, 209, 534, 32);
        status.ForeColor = Color.FromArgb(113, 72, 19);
        var note = new Label { Bounds = new Rectangle(17, 245, 534, 41), Text = existing ?
            "This will use the existing MODFLOW 6 input files and replace previous results in this folder." :
            "ModelMuse will export the last saved project and replace previous results. If you have unsaved changes, cancel and save the project first." };
        run.Text = "Run GPU";
        run.Enabled = false;
        run.BackColor = Color.FromArgb(185, 245, 153);
        run.FlatStyle = FlatStyle.Flat;
        run.Bounds = new Rectangle(345, 288, 104, 29);
        run.FlatAppearance.BorderColor = Color.FromArgb(88, 153, 61);
        var cancel = new Button { Text = "Cancel", Bounds = new Rectangle(457, 288, 93, 29),
            UseVisualStyleBackColor = true };
        Controls.AddRange(new Control[] { heading, folder, label, cards, refresh, status, note, run, cancel });
        AcceptButton = run;
        CancelButton = cancel;
        Rectangle main = GpuButtonApp.Bounds(mainWindow), desktop = Screen.FromHandle(mainWindow).WorkingArea;
        Location = new Point(Math.Max(desktop.Left, Math.Min(desktop.Right - Width, main.Left + (main.Width - Width)/2)),
                             Math.Max(desktop.Top, Math.Min(desktop.Bottom - Height, main.Top + (main.Height - Height)/2)));
        run.Click += delegate {
            chosen = cpu ? "cpu" : Selection;
            if (chosen == null) return;
            if (!cpu) lastChoice = chosen;
            Close();
        };
        cancel.Click += delegate { Close(); };
        Shown += delegate { LoadDevices(); };
        FormClosed += delegate { result.TrySetResult(chosen); };
    }

    internal Task<string> Choose()
    {
        Show();
        Activate();
        return result.Task;
    }
}
