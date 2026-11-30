// A native child control on the Antigravity window. No application files or chat titles are edited.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Automation;
using System.Windows.Forms;

static class Native {
    internal delegate bool EnumCallback(IntPtr window, IntPtr data);
    [DllImport("user32")] internal static extern bool EnumWindows(EnumCallback callback, IntPtr data);
    [DllImport("user32")] internal static extern bool IsWindow(IntPtr window);
    [DllImport("user32")] internal static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32")] internal static extern bool IsWindowEnabled(IntPtr window);
    [DllImport("user32")] internal static extern bool IsIconic(IntPtr window);
    [DllImport("user32")] internal static extern uint GetWindowThreadProcessId(IntPtr window, out int pid);
    [DllImport("user32", CharSet=CharSet.Unicode)] internal static extern int GetClassName(IntPtr window, StringBuilder text, int size);
    [DllImport("user32")] internal static extern uint GetDpiForWindow(IntPtr window);
    [DllImport("user32")] internal static extern bool SetProcessDpiAwarenessContext(IntPtr context);
    [DllImport("user32")] internal static extern bool GetClientRect(IntPtr window, out RectangleParts rect);
    [DllImport("user32")] internal static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int w, int h, uint flags);
    [DllImport("user32")] internal static extern bool SetLayeredWindowAttributes(IntPtr window, uint key, byte opacity, uint flags);
    [StructLayout(LayoutKind.Sequential)] internal struct RectangleParts { public int Left, Top, Right, Bottom; }

    internal static HashSet<IntPtr> AppWindows(out bool appRunning) {
        var handles = new HashSet<IntPtr>();
        var ids = new HashSet<int>();
        foreach (var p in Process.GetProcessesByName("Antigravity")) {
            using (p) { ids.Add(p.Id); }
        }
        appRunning = ids.Count > 0;
        EnumWindows(delegate(IntPtr w, IntPtr unused) {
            int id;
            GetWindowThreadProcessId(w, out id);
            if (!ids.Contains(id) || !IsWindowVisible(w) || IsIconic(w) || !IsWindowEnabled(w)) return true;
            var cls = new StringBuilder(96);
            GetClassName(w, cls, cls.Capacity);
            if (cls.ToString() == "Chrome_WidgetWin_1") handles.Add(w);
            return true;
        }, IntPtr.Zero);
        return handles;
    }
}

sealed class ActivePage {
    // Stop at document boundaries. Chat messages and embedded previews need not be traversed.
    static AutomationElement FindDocument(IntPtr window) {
        var walker = TreeWalker.RawViewWalker;
        var queue = new Queue<AutomationElement>();
        queue.Enqueue(AutomationElement.FromHandle(window));
        int examined = 0;
        while (queue.Count > 0 && examined++ < 120) {
            var node = queue.Dequeue();
            if (node.Current.ControlType == ControlType.Document) {
                if (ReadLocation(node) != null) return node;
                continue;
            }
            for (var child = walker.GetFirstChild(node); child != null; child = walker.GetNextSibling(child)) {
                queue.Enqueue(child);
            }
        }
        return null;
    }

    static Uri ReadLocation(AutomationElement doc) {
        if (doc.Current.AutomationId != "RootWebArea" || doc.Current.IsOffscreen) return null;
        string value = doc.GetCurrentPropertyValue(ValuePattern.ValueProperty, true) as string;
        Uri uri;
        if (!Uri.TryCreate(value, UriKind.Absolute, out uri)) return null;
        return uri.Scheme == "https" && uri.IsLoopback ? uri : null;
    }

    AutomationElement document;
    internal string Read(IntPtr window) {
        try {
            var uri = document == null ? null : ReadLocation(document);
            if (uri == null) {
                document = FindDocument(window);
                uri = document == null ? null : ReadLocation(document);
            }
            if (uri == null || uri.Query.IndexOf("settingsOpen=true", StringComparison.OrdinalIgnoreCase) >= 0) return null;
            if (uri.AbsolutePath == "/") return "new";
            string[] parts = uri.AbsolutePath.Trim('/').Split('/');
            Guid id;
            if (parts.Length == 2 && parts[0] == "c" && Guid.TryParseExact(parts[1], "D", out id)) return id.ToString("D");
        } catch (ElementNotAvailableException) { document = null; }
          catch (InvalidOperationException) { document = null; }
          catch (COMException) { document = null; }
        return null;
    }
}

sealed class StateReader : IDisposable {
    readonly string python;
    Process process;
    internal StateReader(string python) { this.python = python; }
    internal string Lookup(string conversation) {
        if (conversation == "new") return "new";
        try {
            if (process == null || process.HasExited) {
                Dispose();
                var info = new ProcessStartInfo(python, "-X utf8 -B \"" +
                    Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "dot_state.py") + "\"");
                info.UseShellExecute = false;
                info.CreateNoWindow = true;
                info.RedirectStandardInput = true;
                info.RedirectStandardOutput = true;
                process = Process.Start(info);
            }
            process.StandardInput.WriteLine(conversation);
            process.StandardInput.Flush();
            return process.StandardOutput.ReadLine() ?? "unknown";
        } catch (IOException) { Dispose(); }
          catch (InvalidOperationException) { Dispose(); }
          catch (System.ComponentModel.Win32Exception) { Dispose(); }
        return "unknown";
    }
    public void Dispose() {
        if (process == null) return;
        try { process.StandardInput.Close(); } catch (InvalidOperationException) {} catch (IOException) {}
        process.Dispose();
        process = null;
    }
}

sealed class Badge : Control {
    readonly IntPtr host;
    string code;
    string caption;
    int captionWidth;
    uint captionDpi;
    Color dot, ink;
    readonly Font badgeFont;
    internal Badge(IntPtr host) {
        this.host = host;
        badgeFont = new Font("Segoe UI", 9f, FontStyle.Regular, GraphicsUnit.Point);
        SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint |
                 ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
        TabStop = false;
        AccessibleRole = AccessibleRole.StaticText;
    }
    protected override CreateParams CreateParams {
        get {
            var cp = base.CreateParams;
            cp.Parent = host;
            cp.Style = 0x40000000 | 0x10000000; // WS_CHILD | WS_VISIBLE
            cp.ExStyle |= 0x08000000 | 0x00080000;  // WS_EX_NOACTIVATE | WS_EX_LAYERED
            return cp;
        }
    }
    protected override void OnHandleCreated(EventArgs e) {
        base.OnHandleCreated(e);
        Native.SetLayeredWindowAttributes(Handle, 0, 255, 2);
    }
    void PaintState(string state) {
        var parts = state.Split('|');
        state = parts[0];
        int seconds = 0;
        if (parts.Length == 2) int.TryParse(parts[1], out seconds);
        string delay = seconds < 120 ? seconds + "s" : (seconds / 60) + "m";
        Color bg = Color.FromArgb(235, 237, 240);
        dot = Color.FromArgb(117, 124, 133);
        ink = Color.FromArgb(57, 65, 74);
        switch (state) {
            case "running": case "tool":
                bg = Color.FromArgb(227, 240, 254); dot = Color.FromArgb(35, 111, 201); ink = Color.FromArgb(23, 72, 131);
                caption = state == "tool" ? "Running tool" : "Running"; break;
            case "finished":
                bg = Color.FromArgb(226, 244, 233); dot = Color.FromArgb(27, 143, 79); ink = Color.FromArgb(21, 92, 51);
                caption = "Turn complete"; break;
            case "failed": case "error-idle": case "offline":
                bg = Color.FromArgb(255, 232, 229); dot = Color.FromArgb(201, 58, 47); ink = Color.FromArgb(138, 38, 32);
                caption = state == "offline" ? "Service offline" : state == "error-idle" ? "Stopped after an error" : "Failed"; break;
            case "late": case "retry":
                bg = Color.FromArgb(255, 233, 215); dot = Color.FromArgb(217, 102, 16); ink = Color.FromArgb(135, 58, 8);
                caption = state == "late" ? "No progress · " + delay : "Recent error"; break;
            case "stalled":
                bg = Color.FromArgb(255, 228, 233); dot = Color.FromArgb(202, 45, 71); ink = Color.FromArgb(133, 27, 47);
                caption = "Possibly stalled · " + delay; break;
            case "quiet": case "waiting": case "pending":
                bg = Color.FromArgb(255, 241, 205); dot = Color.FromArgb(184, 121, 0); ink = Color.FromArgb(109, 70, 0);
                caption = state == "quiet" ? "No progress · " + delay : state == "waiting" ? "Waiting for input" : "Background activity"; break;
            case "new": caption = "Ready"; break;
            case "stopped": caption = "Stopped"; break;
            case "idle": caption = "Idle"; break;
            default: caption = "Status unknown"; break;
        }
        BackColor = bg;
        AccessibleName = "Gemini Activity · " + caption;
        Text = AccessibleName;
    }
    internal void Display(string state) {
        bool changed = state != code;
        if (changed) {
            code = state;
            PaintState(state);
            Invalidate();
        }
        Native.RectangleParts rect;
        if (!Native.GetClientRect(host, out rect)) return;
        uint dpi = Native.GetDpiForWindow(host);
        float scale = Math.Max(1, dpi) / 96f;
        int height = (int)Math.Round(23 * scale);
        if (changed || dpi != captionDpi) {
            using (var graphics = Graphics.FromHwnd(Handle)) {
                captionWidth = TextRenderer.MeasureText(graphics, caption, badgeFont, Size.Empty,
                    TextFormatFlags.SingleLine | TextFormatFlags.NoPadding).Width;
            }
            captionDpi = dpi;
        }
        int width = rect.Right / scale > 700 ? captionWidth + (int)Math.Ceiling(32 * scale) : height;
        // Leave room for the conversation menu and both side-panel controls.
        int x = rect.Right - width - (int)Math.Round(120 * scale);
        int y = (int)Math.Round(38 * scale);
        Native.SetWindowPos(Handle, IntPtr.Zero, x, y, width, height, 0x0010 | 0x0040);
    }
    protected override void OnSizeChanged(EventArgs e) {
        base.OnSizeChanged(e);
        if (Width <= 1 || Height <= 1) return;
        using (var path = new GraphicsPath()) {
            path.AddArc(0, 0, Height, Height, 90, 180);
            path.AddArc(Width - Height, 0, Height, Height, 270, 180);
            path.CloseFigure();
            var previous = Region;
            Region = new Region(path);
            if (previous != null) previous.Dispose();
        }
    }
    protected override void OnPaint(PaintEventArgs e) {
        float unit = Height / 23f;
        int diameter = (int)Math.Round(9 * unit);
        int x = (int)Math.Round(8 * unit);
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        using (var brush = new SolidBrush(dot))
            e.Graphics.FillEllipse(brush, Width == Height ? (Width-diameter)/2 : x, (Height-diameter)/2, diameter, diameter);
        if (Width > Height)
            TextRenderer.DrawText(e.Graphics, caption, badgeFont, new Rectangle((int)(23*unit),0,Width-(int)(24*unit),Height),
                                  ink, TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.NoPadding);
    }
    protected override void WndProc(ref Message message) {
        if (message.Msg == 0x84) { message.Result = new IntPtr(-1); return; } // HTTRANSPARENT
        base.WndProc(ref message);
    }
    protected override void Dispose(bool disposing) {
        base.Dispose(disposing);
        if (disposing) badgeFont.Dispose();
    }
}

sealed class IndicatorContext : ApplicationContext {
    readonly object gate = new object();
    readonly string python;
    readonly Dictionary<IntPtr, Badge> badges = new Dictionary<IntPtr, Badge>();
    readonly EventWaitHandle stopSignal;
    readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
    Dictionary<IntPtr, string> states = new Dictionary<IntPtr, string>();
    DateTime sampled = DateTime.MinValue;
    volatile bool closing;
    volatile bool appEnded;

    internal IndicatorContext(string python, EventWaitHandle stopSignal) {
        this.python = python;
        this.stopSignal = stopSignal;
        timer.Interval = 300;
        timer.Tick += delegate { RefreshControls(); };
        timer.Start();
        var thread = new Thread(Observe) { IsBackground = true, Name = "Antigravity status reader" };
        thread.SetApartmentState(ApartmentState.MTA);
        thread.Start();
    }
    void Observe() {
        var pages = new Dictionary<IntPtr, ActivePage>();
        var absent = Stopwatch.StartNew();
        using (var reader = new StateReader(python)) {
            while (!closing) {
                var next = new Dictionary<IntPtr, string>();
                bool appRunning;
                var windows = Native.AppWindows(out appRunning);
                if (appRunning) absent.Restart();
                if (!appRunning && absent.Elapsed.TotalSeconds > 35) {
                    appEnded = true;
                    return;
                }
                foreach (var old in new List<IntPtr>(pages.Keys))
                    if (!windows.Contains(old)) pages.Remove(old);
                foreach (var handle in windows) {
                    ActivePage page;
                    if (!pages.TryGetValue(handle, out page)) pages[handle] = page = new ActivePage();
                    var conversation = page.Read(handle);
                    if (conversation != null) next[handle] = reader.Lookup(conversation);
                }
                lock (gate) { states = next; sampled = DateTime.UtcNow; }
                Thread.Sleep(1100);
            }
        }
    }
    void RefreshControls() {
        if (appEnded || stopSignal.WaitOne(0)) { ExitThread(); return; }
        Dictionary<IntPtr, string> next;
        bool stale;
        lock (gate) { next = states; stale = (DateTime.UtcNow-sampled).TotalSeconds > 7; }
        foreach (var handle in new List<IntPtr>(badges.Keys)) {
            if (!next.ContainsKey(handle) || !Native.IsWindow(handle) ||
                !Native.IsWindowVisible(handle) || !Native.IsWindowEnabled(handle)) {
                badges[handle].Dispose();
                badges.Remove(handle);
            }
        }
        foreach (var row in next) {
            if (!Native.IsWindow(row.Key) || !Native.IsWindowVisible(row.Key) ||
                !Native.IsWindowEnabled(row.Key) || Native.IsIconic(row.Key)) continue;
            Badge badge;
            if (!badges.TryGetValue(row.Key, out badge)) badges[row.Key] = badge = new Badge(row.Key);
            badge.Display(stale ? "unknown" : row.Value);
        }
    }
    protected override void ExitThreadCore() {
        closing = true;
        timer.Dispose();
        foreach (var b in badges.Values) b.Dispose();
        base.ExitThreadCore();
    }
}

static class Program {
    [STAThread] static void Main(string[] args) {
        if (args.Length != 1 || !File.Exists(args[0])) return;
        bool first;
        using (var mutex = new Mutex(true, @"Local\AntigravityGeminiActivityDot-v1", out first)) {
            if (!first) return;
            Native.SetProcessDpiAwarenessContext(new IntPtr(-4));
            Application.EnableVisualStyles();
            using (var stop = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\AntigravityGeminiActivityDotStop-v1"))
                Application.Run(new IndicatorContext(args[0], stop));
        }
    }
}
