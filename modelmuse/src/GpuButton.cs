using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

// ModelMuse remains the owner of its File toolbar. No changes to its buttons,
// executable, configuration or the MODFLOW program selected for the green arrow.
static class GpuButtonApp
{
    internal static readonly string Home = AppDomain.CurrentDomain.BaseDirectory;
    internal static string Muse;
    internal static string Monitor;

    static bool UseInstallation(string file)
    {
        if (String.IsNullOrWhiteSpace(file) || !File.Exists(file) ||
            !String.Equals(Path.GetFileName(file), "ModelMuse.exe", StringComparison.OrdinalIgnoreCase))
            return false;
        string program = Path.GetFullPath(file);
        string monitor = Path.Combine(Path.GetDirectoryName(program), "ModelMonitor.exe");
        if (!File.Exists(monitor)) return false;
        Muse = program;
        Monitor = monitor;
        return true;
    }

    static bool LocateModelMuse()
    {
        string path = Environment.GetEnvironmentVariable("MODELMUSE_EXE");
        if (!String.IsNullOrWhiteSpace(path))
        {
            if (UseInstallation(path)) return true;
            throw new FileNotFoundException("Check MODELMUSE_EXE. Select ModelMuse.exe in a folder with ModelMonitor.exe.");
        }
        foreach (var p in Process.GetProcessesByName("ModelMuse"))
            using (p)
            {
                try { if (UseInstallation(p.MainModule.FileName)) return true; }
                catch (System.ComponentModel.Win32Exception) { }
                catch (InvalidOperationException) { }
            }
        foreach (var root in new[] { Environment.SpecialFolder.ProgramFiles, Environment.SpecialFolder.ProgramFilesX86 })
            if (UseInstallation(Path.Combine(Environment.GetFolderPath(root), @"USGS\ModelMuse5\bin\ModelMuse.exe")))
                return true;
        using (var dialog = new OpenFileDialog { Title = "Locate ModelMuse.exe", RestoreDirectory = true,
            Filter = "ModelMuse|ModelMuse.exe", FileName = "ModelMuse.exe" })
        {
            if (dialog.ShowDialog() != DialogResult.OK) return false;
            if (UseInstallation(dialog.FileName)) return true;
            throw new FileNotFoundException("Select ModelMuse.exe in a folder with ModelMonitor.exe.");
        }
    }

    internal static readonly string Solver = Path.Combine(Home, "mf6.exe");
    const string Session = @"Local\ModelMuse_CUDA_Button_v1";
    static readonly Dictionary<IntPtr, GpuButton> buttons = new Dictionary<IntPtr, GpuButton>();
    static readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer { Interval = 500 };
    static DateTime lastSeen = DateTime.UtcNow;
    static EventWaitHandle quit;
    internal static bool Busy;
    internal static string Phase;
    static Form prompt;

    [STAThread]
    static int Main(string[] args)
    {
        Thread.CurrentThread.CurrentUICulture = CultureInfo.GetCultureInfo("en-US");
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        bool created;
        using (quit = new EventWaitHandle(false, EventResetMode.ManualReset, Session, out created))
        {
            try
            {
                if (args.Length == 1 && args[0] == "--close") { quit.Set(); return 0; }
                if (!LocateModelMuse()) return 0;
                if (!File.Exists(Muse) || !File.Exists(Monitor) || !File.Exists(Solver))
                    throw new FileNotFoundException("Check the paths to ModelMuse.exe, ModelMonitor.exe and the GPU launcher mf6.exe.");
                if (args.Length == 1 && !args[0].StartsWith("--"))
                {
                    string project = Path.GetFullPath(args[0]);
                    if (!IsProject(project)) throw new ArgumentException("Select an existing ModelMuse project (.gpt, .gpb, .mmZLib or .mmtext).");
                    Start(Muse, Q(project), Path.GetDirectoryName(project)).Dispose();
                }
                else if (args.Length == 0 && !Running())
                    Start(Muse, "", Path.GetDirectoryName(Muse)).Dispose();
                if (!created) return 0;
                timer.Tick += delegate { Refresh(); };
                timer.Start();
                Application.Run();
                return 0;
            }
            catch (Exception error)
            {
                ReportError(error);
                return 1;
            }
            finally
            {
                foreach (var b in buttons.Values) b.Dispose();
            }
        }
    }

    static bool Running()
    {
        foreach (var p in Process.GetProcessesByName("ModelMuse"))
            using (p) if (IsMuse(p)) return true;
        return false;
    }

    static bool IsMuse(Process p)
    {
        try { return String.Equals(p.MainModule.FileName, Muse, StringComparison.OrdinalIgnoreCase); }
        catch (Exception) { return false; }
    }

    internal static string Title(IntPtr hwnd)
    {
        var text = new StringBuilder(2048);
        GetWindowText(hwnd, text, text.Capacity);
        return text.ToString();
    }

    internal static string Project(IntPtr hwnd)
    {
        string title = Title(hwnd);
        if (!title.StartsWith("ModelMuse: ", StringComparison.OrdinalIgnoreCase)) return null;
        string file = title.Substring(11).Trim();
        return IsProject(file) ? file : null;
    }

    static bool IsProject(string path)
    {
        return Regex.IsMatch(path, @"^[A-Za-z]:\\.+\.(gpt|gpb|mmzlib|mmtext)$", RegexOptions.IgnoreCase)
            && File.Exists(path);
    }

    static void Refresh()
    {
        if (quit.WaitOne(0) && prompt != null) prompt.Close();
        if (quit.WaitOne(0) && !Busy) { Application.ExitThread(); return; }
        var pids = new HashSet<int>();
        foreach (var p in Process.GetProcessesByName("ModelMuse"))
            using (p) if (IsMuse(p)) pids.Add(p.Id);
        if (pids.Count > 0 || Busy) lastSeen = DateTime.UtcNow;
        if ((DateTime.UtcNow - lastSeen).TotalSeconds > 6) { Application.ExitThread(); return; }
        var found = new HashSet<IntPtr>();
        EnumWindows(delegate(IntPtr main, IntPtr unused) {
            int pid;
            GetWindowThreadProcessId(main, out pid);
            if (!pids.Contains(pid) || !Title(main).StartsWith("ModelMuse:", StringComparison.OrdinalIgnoreCase)) return true;
            found.Add(main);
            GpuButton b;
            if (!buttons.TryGetValue(main, out b) || b.IsDisposed || !IsWindow(b.Panel) || !IsWindow(b.Bar))
            {
                if (Busy) return true; // Do not attach to the temporary export window.
                if (b != null) b.Dispose();
                IntPtr bar = FileBar(main);
                if (bar == IntPtr.Zero) return true;
                b = new GpuButton(main, bar, GetParent(bar));
                buttons[main] = b;
            }
            b.UpdatePosition();
            return true;
        }, IntPtr.Zero);
        foreach (var key in new List<IntPtr>(buttons.Keys))
            if (!found.Contains(key)) { buttons[key].Dispose(); buttons.Remove(key); }
    }

    static IntPtr FileBar(IntPtr main)
    {
        IntPtr fileBar = IntPtr.Zero;
        EnumChildWindows(main, delegate(IntPtr child, IntPtr ignored) {
            var name = new StringBuilder(100);
            GetClassName(child, name, name.Capacity);
            if (name.ToString().IndexOf("toolbar", StringComparison.OrdinalIgnoreCase) < 0) return true;
            var label = new StringBuilder(256);
            UIntPtr size;
            ReadCaption(child, 13, (IntPtr)label.Capacity, label, 2, 100, out size);
            string caption = label.ToString();
            if (caption == "File") fileBar = child;
            return true;
        }, IntPtr.Zero);
        return fileBar;
    }

    internal static Rectangle Bounds(IntPtr hwnd)
    {
        RECT r;
        GetWindowRect(hwnd, out r);
        return Rectangle.FromLTRB(r.left, r.top, r.right, r.bottom);
    }

    internal static bool Enabled(IntPtr hwnd)
    {
        return IsWindowEnabled(hwnd) && IsWindowVisible(hwnd) && !IsIconic(hwnd);
    }

    internal static List<IntPtr> Neighbors(IntPtr bar, IntPtr panel)
    {
        var row = new List<IntPtr>();
        Rectangle file = Bounds(bar);
        EnumChildWindows(panel, delegate(IntPtr child, IntPtr unused) {
            if (GetParent(child) != panel || !IsWindowVisible(child) || child == bar) return true;
            var name = new StringBuilder(100);
            GetClassName(child, name, name.Capacity);
            Rectangle r = Bounds(child);
            if (name.ToString() == "TToolBar" && r.Left >= file.Right &&
                r.Top < file.Bottom && r.Bottom > file.Top) row.Add(child);
            return true;
        }, IntPtr.Zero);
        row.Sort((a,b) => Bounds(a).Left.CompareTo(Bounds(b).Left));
        return row;
    }

    static int Command(IntPtr bar, uint offset)
    {
        UIntPtr answer;
        if (SendMessageTimeout(bar, 0x0400 + offset, IntPtr.Zero, IntPtr.Zero, 2, 100, out answer) == IntPtr.Zero)
            return 0;
        return (int)answer.ToUInt64();
    }

    internal static int IconWidth(IntPtr bar) { return Command(bar, 58) & 65535; }

    static Process Start(string exe, string args, string cwd)
    {
        return Process.Start(new ProcessStartInfo(exe, args) { WorkingDirectory = cwd, UseShellExecute = false });
    }

    static string Q(string value) { return "\"" + value + "\""; }

    static void Export(string project)
    {
        string folder = Path.GetDirectoryName(project);
        DateTime start = DateTime.UtcNow.AddSeconds(-1);
        using (var app = Start(Muse, Q(project) + " -e -c", folder))
        {
            app.WaitForExit();
            if (app.ExitCode != 0) throw new Exception("ModelMuse export failed with exit code " + app.ExitCode + ".");
        }
        string sim = Path.Combine(folder, "mfsim.nam");
        string specific = Path.ChangeExtension(project, ".mfsim.nam");
        if (!File.Exists(sim) || !File.Exists(specific) || File.GetLastWriteTimeUtc(sim) < start ||
            File.GetLastWriteTimeUtc(specific) < start ||
            !String.Equals(File.ReadAllText(sim), File.ReadAllText(specific), StringComparison.Ordinal))
            throw new Exception("ModelMuse did not export a new MODFLOW 6 simulation for this project. Check the model inputs and export settings.");
    }

    static void ReportError(Exception error)
    {
        string message = Regex.IsMatch(error.Message, @"\p{IsCyrillic}") ?
            "The GPU command failed. Check file permissions, the program paths and the exported model." : error.Message;
        MessageBox.Show(message, "ModelMuse GPU", MessageBoxButtons.OK, MessageBoxIcon.Error);
    }

    static Process StartMonitor(string folder, string choice)
    {
        string program = choice == "cpu" ? DevicePicker.CpuSolver : Solver;
        var command = new ProcessStartInfo(Monitor, "-m " + Q(program) + " -n mfsim.nam -mv 6") {
            WorkingDirectory = folder, UseShellExecute = false
        };
        // Limit this selection to this ModelMonitor and its child solver.
        if (choice != "cpu") command.EnvironmentVariables["MODELMUSE_GPU_DEVICE"] = choice;
        return Process.Start(command);
    }

    internal static async void Run(GpuButton button, bool existing)
    {
        if (Busy) return;
        string project = Project(button.Main);
        string dir = project == null ? null : Path.GetDirectoryName(project);
        Busy = true;
        Phase = "Select a simulation";
        try
        {
            existing = existing || project == null;
            string input = project;
            if (existing)
            {
                using (var file = new OpenFileDialog { FileName = "mfsim.nam", Filter = "MODFLOW 6|mfsim.nam",
                    Title = "Select a MODFLOW 6 simulation for GPU", InitialDirectory = dir, RestoreDirectory = true })
                {
                    if (file.ShowDialog() != DialogResult.OK) return;
                    if (!String.Equals(Path.GetFileName(file.FileName), "mfsim.nam", StringComparison.OrdinalIgnoreCase))
                        throw new Exception("Select the simulation name file mfsim.nam.");
                    dir = Path.GetDirectoryName(file.FileName);
                    input = file.FileName;
                }
            }
            Phase = "Select a graphics card";
            var picker = new DevicePicker(button.Main, input, existing);
            prompt = picker;
            string choice;
            try { choice = await picker.Choose(); }
            finally { prompt = null; }
            if (choice == null) return;
            if (!existing)
            {
                Phase = "Exporting MODFLOW 6 input files";
                await Task.Run(delegate { Export(project); });
            }
            Phase = choice == "cpu" ? "Starting MODFLOW 6 on CPU" : "Starting the GPU solver";
            string status = Path.Combine(dir, @".mf6-gpu\result.json");
            DateTime previous = File.GetLastWriteTimeUtc(status);
            using (var monitor = StartMonitor(dir, choice))
            {
                if (choice == "cpu") return;
                DateTime deadline = DateTime.UtcNow.AddMinutes(1);
                bool started = false;
                while (true)
                {
                    await Task.Delay(500);
                    if (File.Exists(status) && File.GetLastWriteTimeUtc(status) != previous)
                    {
                        string json;
                        try { json = File.ReadAllText(status); }
                        catch (IOException) { continue; }
                        if (Regex.IsMatch(json, "\"status\"\\s*:\\s*\"(done|warning|failed)\"")) break;
                        started = true;
                        Phase = "Running MODFLOW 6 on GPU";
                    }
                    if (monitor.HasExited || (!started && DateTime.UtcNow > deadline)) break;
                }
            }
        }
        catch (Exception error)
        {
            ReportError(error);
        }
        finally { Busy = false; Phase = null; }
    }

    internal static void Close() { quit.Set(); }

    [StructLayout(LayoutKind.Sequential)] struct RECT { public int left, top, right, bottom; }
    delegate bool EnumProc(IntPtr hwnd, IntPtr arg);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc call, IntPtr data);
    [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr main, EnumProc call, IntPtr data);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr hwnd, StringBuilder t, int n);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr hwnd, StringBuilder t, int n);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr hwnd, out RECT r);
    [DllImport("user32.dll")] static extern IntPtr GetParent(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool IsWindow(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool IsWindowEnabled(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out int pid);
    [DllImport("user32.dll")] static extern IntPtr SendMessageTimeout(IntPtr hwnd, uint msg, IntPtr w, IntPtr l, uint flags, uint ms, out UIntPtr result);
    [DllImport("user32.dll", EntryPoint="SendMessageTimeoutW", CharSet=CharSet.Unicode)]
    static extern IntPtr ReadCaption(IntPtr hwnd, uint msg, IntPtr w, StringBuilder text, uint flags, uint ms, out UIntPtr result);
}
