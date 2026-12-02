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
    [DllImport("user32")] internal static extern bool ClientToScreen(IntPtr window, ref Point point);
    [DllImport("user32")] internal static extern IntPtr WindowFromPoint(Point point);
    [DllImport("user32")] internal static extern IntPtr GetAncestor(IntPtr window, uint flags);
    [DllImport("user32")] internal static extern bool ShowWindow(IntPtr window, int command);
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
    AutomationElement captionButtons;
    internal bool DarkSurface { get; private set; }

    // Measure the free space on the menu row. Coordinates returned by UI Automation
    // are physical screen pixels, while SetWindowPos needs client coordinates.
    internal Rectangle ReadTitleGap(IntPtr window, out int clientWidth) {
        clientWidth = 0;
        Native.RectangleParts client;
        Point origin = Point.Empty;
        if (!Native.GetClientRect(window, out client) || !Native.ClientToScreen(window, ref origin))
            return Rectangle.Empty;
        try {
            var root = AutomationElement.FromHandle(window);
            if (captionButtons == null)
                captionButtons = root.FindFirst(TreeScope.Descendants,
                    new PropertyCondition(AutomationElement.ClassNameProperty, "WinCaptionButtonContainer"));
            if (captionButtons == null) return Rectangle.Empty;
            var buttons = captionButtons.Current.BoundingRectangle;
            if (buttons.IsEmpty || captionButtons.Current.IsOffscreen) return Rectangle.Empty;
            int padding = (int)Math.Ceiling(6 * Native.GetDpiForWindow(window) / 96.0);
            int top = Math.Max(origin.Y, (int)Math.Ceiling(buttons.Top) + padding / 2);
            int bottom = Math.Min(origin.Y + client.Bottom, (int)Math.Floor(buttons.Bottom) - padding / 2);
            int right = Math.Min(origin.X + client.Right, (int)Math.Floor(buttons.Left)) - padding;
            int left = origin.X;
            if (bottom <= top || right <= left) return Rectangle.Empty;

            var walker = TreeWalker.RawViewWalker;
            var queue = new Queue<AutomationElement>();
            queue.Enqueue(root);
            bool foundMenu = false;
            for (int count = 0; queue.Count > 0; count++) {
                if (count >= 160) return Rectangle.Empty;
                var node = queue.Dequeue();
                var bounds = node.Current.BoundingRectangle;
                if (bounds.IsEmpty || bounds.Top >= bottom || bounds.Bottom <= top ||
                    bounds.Left >= right || node.Current.ProcessId == Program.IndicatorPid) continue;
                var type = node.Current.ControlType;
                if (type == ControlType.Group && bounds.Width >= client.Right - 2 && bounds.Height > bottom - top) {
                    var classes = " " + node.Current.ClassName + " ";
                    if (classes.Contains(" theme-dark ")) DarkSurface = true;
                    else if (classes.Contains(" theme-light ")) DarkSurface = false;
                }
                if (type != ControlType.Window && type != ControlType.Pane && type != ControlType.Group &&
                    type != ControlType.Document && type != ControlType.Custom && type != ControlType.MenuBar &&
                    type != ControlType.ToolBar) {
                    if (!node.Current.IsOffscreen) {
                        left = Math.Max(left, (int)Math.Ceiling(bounds.Right));
                        foundMenu |= type == ControlType.Button || type == ControlType.MenuItem;
                    }
                    continue;
                }
                for (var child = walker.GetFirstChild(node); child != null; child = walker.GetNextSibling(child))
                    queue.Enqueue(child);
            }
            left += padding;
            if (!foundMenu || right <= left) return Rectangle.Empty;
            Point currentOrigin = Point.Empty;
            Native.RectangleParts current;
            if (!Native.ClientToScreen(window, ref currentOrigin) || currentOrigin != origin ||
                !Native.GetClientRect(window, out current) || current.Right != client.Right) return Rectangle.Empty;
            clientWidth = client.Right;
            return Rectangle.FromLTRB(left - origin.X, top - origin.Y, right - origin.X, bottom - origin.Y);
        } catch (ElementNotAvailableException) { captionButtons = null; }
          catch (InvalidOperationException) { captionButtons = null; }
          catch (COMException) { captionButtons = null; }
        return Rectangle.Empty;
    }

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
    internal string Lookup(string conversation, out string detail) {
        detail = "暂时无法读取当前对话的状态，是否停止仍待确认。";
        if (conversation == "new") {
            detail = "这是新对话，正在等待第一条请求。";
            return "new";
        }
        try {
            if (process == null || process.HasExited) {
                Dispose();
                var info = new ProcessStartInfo(python, "-X utf8 -B \"" +
                    Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "dot_state.py") + "\" --details");
                info.UseShellExecute = false;
                info.CreateNoWindow = true;
                info.RedirectStandardInput = true;
                info.RedirectStandardOutput = true;
                process = Process.Start(info);
            }
            process.StandardInput.WriteLine(conversation);
            process.StandardInput.Flush();
            string line = process.StandardOutput.ReadLine();
            if (String.IsNullOrEmpty(line)) { Dispose(); return "unknown"; }
            int split = line.IndexOf('\t');
            if (split <= 0 || line.Length > 16384) return "unknown";
            var decoded = Encoding.UTF8.GetString(Convert.FromBase64String(line.Substring(split + 1)));
            if (!String.IsNullOrWhiteSpace(decoded)) detail = decoded.Replace("\r\n", "\n").Replace("\n", Environment.NewLine);
            return line.Substring(0, split);
        } catch (IOException) { Dispose(); }
          catch (FormatException) { }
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

sealed class DiagnosticTip : Form {
    const TextFormatFlags TextFlags = TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix | TextFormatFlags.NoPadding;
    readonly Font summaryFont = CardFont("Noto Sans SC Medium", 9.5f, FontStyle.Bold);
    readonly Font detailFont = CardFont("Noto Sans SC", 9f, FontStyle.Regular);
    string detail;
    string[] lines = new string[0];
    Rectangle[] rows = new Rectangle[0];
    Rectangle marker;
    int inset, dividerY, radius, previousRadius, previousWidth;
    uint previousDpi;
    Size cardSize;
    Color summaryInk, detailInk, border, divider, accent;

    static Font CardFont(string family, float size, FontStyle fallbackStyle) {
        var font = new Font(family, size);
        if (String.Equals(font.Name, family, StringComparison.OrdinalIgnoreCase)) return font;
        font.Dispose();
        return new Font("Microsoft YaHei UI", size, fallbackStyle);
    }
    internal DiagnosticTip() {
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        AutoScaleMode = AutoScaleMode.None;
        ShowInTaskbar = false;
        DoubleBuffered = true;
        AccessibleRole = AccessibleRole.ToolTip;
    }
    protected override bool ShowWithoutActivation { get { return true; } }
    protected override CreateParams CreateParams {
        get {
            var cp = base.CreateParams;
            cp.ExStyle |= 0x08000000 | 0x00080000 | 0x00000020 | 0x00000080; // NOACTIVATE | LAYERED | TRANSPARENT | TOOLWINDOW
            return cp;
        }
    }
    protected override void OnHandleCreated(EventArgs e) {
        base.OnHandleCreated(e);
        Native.SetLayeredWindowAttributes(Handle, 0, 255, 2);
    }
    void MeasureRows(Graphics g, string value, float scale, int maxWidth) {
        lines = value.Replace("\r\n", "\n").Split('\n');
        rows = new Rectangle[lines.Length];
        inset = (int)Math.Ceiling(13 * scale);
        radius = (int)Math.Round(8 * scale);
        int padY = (int)Math.Ceiling(10 * scale);
        int markerSize = Math.Max(4, (int)Math.Round(5 * scale));
        int lead = markerSize + (int)Math.Round(7 * scale);
        int rowGap = (int)Math.Round(4 * scale);
        int sectionGap = (int)Math.Round(7 * scale);
        int contentWidth = 1;
        // Pick a width first, then measure every wrapped row at its actual drawing width.
        for (int i = 0; i < lines.Length; i++) {
            var font = i == 0 ? summaryFont : detailFont;
            int natural = TextRenderer.MeasureText(g, lines[i], font, Size.Empty,
                TextFormatFlags.SingleLine | TextFormatFlags.NoPrefix | TextFormatFlags.NoPadding).Width;
            contentWidth = Math.Max(contentWidth, natural + 1 + (i == 0 ? lead : 0));
        }
        contentWidth = Math.Min(contentWidth, Math.Max(1, maxWidth - 2 * inset));
        int y = padY;
        dividerY = -1;
        for (int i = 0; i < lines.Length; i++) {
            if (i == 1) {
                dividerY = y + sectionGap;
                y = dividerY + 1 + sectionGap;
            } else if (i > 1) y += rowGap;
            int indent = i == 0 ? lead : 0;
            int width = Math.Max(1, contentWidth - indent);
            var font = i == 0 ? summaryFont : detailFont;
            int h = TextRenderer.MeasureText(g, lines[i], font, new Size(width, Int32.MaxValue), TextFlags).Height;
            rows[i] = new Rectangle(inset + indent, y, width, h);
            y += h;
        }
        int firstLine = TextRenderer.MeasureText(g, "测", summaryFont, Size.Empty, TextFlags).Height;
        marker = new Rectangle(inset, padY + (firstLine - markerSize) / 2, markerSize, markerSize);
        cardSize = new Size(contentWidth + 2 * inset, y + padY);
    }

    GraphicsPath CardOutline(float offset) {
        float w = Math.Max(1, ClientSize.Width - offset * 2);
        float h = Math.Max(1, ClientSize.Height - offset * 2);
        float d = Math.Max(1, Math.Min(2 * radius, Math.Min(w, h)));
        var path = new GraphicsPath();
        path.AddArc(offset, offset, d, d, 180, 90);
        path.AddArc(offset + w - d, offset, d, d, 270, 90);
        path.AddArc(offset + w - d, offset + h - d, d, d, 0, 90);
        path.AddArc(offset, offset + h - d, d, d, 90, 90);
        path.CloseFigure();
        return path;
    }
    internal void ShowDetails(Badge owner, Rectangle anchor, string value) {
        var area = Screen.FromRectangle(anchor).WorkingArea;
        uint dpi = Native.GetDpiForWindow(owner.Handle);
        float scale = dpi > 0 ? dpi / 96f : 1f;
        int maxWidth = Math.Min(area.Width, (int)Math.Round(400 * scale));
        bool layoutChanged = value != detail || dpi != previousDpi || maxWidth != previousWidth;
        if (layoutChanged) {
            using (var g = owner.CreateGraphics()) MeasureRows(g, value, scale, maxWidth);
            previousWidth = maxWidth;
            previousDpi = dpi;
            detail = value;
            AccessibleName = value;
            Text = value;
        }
        bool contrast = SystemInformation.HighContrast;
        bool dark = owner.DarkSurface;
        var surface = contrast ? SystemColors.Window : dark ? Color.FromArgb(38, 41, 46) : Color.White;
        var dotColor = contrast ? SystemColors.WindowText : owner.StatusAccent;
        bool repaint = layoutChanged || surface != BackColor || dotColor != accent;
        accent = dotColor;
        BackColor = surface;
        summaryInk = contrast ? SystemColors.WindowText : dark ? Color.FromArgb(241, 243, 246) : Color.FromArgb(35, 41, 49);
        detailInk = contrast ? SystemColors.WindowText : dark ? Color.FromArgb(194, 201, 211) : Color.FromArgb(83, 94, 108);
        border = contrast ? SystemColors.WindowText : dark ? Color.FromArgb(82, 89, 99) : Color.FromArgb(207, 213, 220);
        divider = contrast ? border : dark ? Color.FromArgb(64, 69, 77) : Color.FromArgb(231, 234, 238);
        int w = Math.Min(area.Width, cardSize.Width);
        int h = Math.Min(area.Height, cardSize.Height);
        int x = Math.Max(area.Left, Math.Min(anchor.Right - w, area.Right - w));
        int gap = (int)Math.Ceiling(6 * scale);
        int y = anchor.Bottom + gap;
        if (y + h > area.Bottom) y = Math.Max(area.Top, anchor.Top - gap - h);
        var target = new Rectangle(x, y, w, h);
        bool shapeChanged = Size != target.Size || previousRadius != radius;
        if (Bounds != target) Bounds = target;
        if (shapeChanged) {
            using (var path = CardOutline(0)) {
                var old = Region;
                Region = new Region(path);
                if (old != null) old.Dispose();
            }
            previousRadius = radius;
        }
        if (repaint) Invalidate();
        if (!Visible) Show(owner);
    }
    protected override void OnPaint(PaintEventArgs e) {
        base.OnPaint(e);
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        using (var path = CardOutline(0.5f))
        using (var pen = new Pen(border)) e.Graphics.DrawPath(pen, path);
        using (var brush = new SolidBrush(accent)) e.Graphics.FillEllipse(brush, marker);
        if (dividerY >= 0) {
            using (var pen = new Pen(divider))
                e.Graphics.DrawLine(pen, inset, dividerY, ClientSize.Width - inset - 1, dividerY);
        }
        for (int i = 0; i < lines.Length; i++)
            TextRenderer.DrawText(e.Graphics, lines[i], i == 0 ? summaryFont : detailFont, rows[i],
                                  i == 0 ? summaryInk : detailInk, TextFlags);
    }
    protected override void Dispose(bool disposing) {
        base.Dispose(disposing);
        if (disposing) { summaryFont.Dispose(); detailFont.Dispose(); }
    }
}

sealed class Badge : Control {
    static readonly Dictionary<string, string> Captions = new Dictionary<string, string> {
        {"running", "Running"}, {"tool", "Running tool"}, {"starting", "Starting"}, {"queued", "Queued"},
        {"await-start", "Pending"}, {"await-progress", "Awaiting first progress"}, {"ended", "Run ended"},
        {"wait-tool", "Waiting for tool"}, {"wait-unknown", "Waiting"},
        {"bg-tool", "Background tool started"}, {"waiting", "Waiting for input"}, {"pending", "Background activity"},
        {"finished", "Turn complete"}, {"failed", "Failed"}, {"error-idle", "Stopped after an error"},
        {"offline", "Service not detected"}, {"retry", "Recent error"}, {"retry-recorded", "Retry recorded"},
        {"quiet", "No progress"}, {"late", "No progress"}, {"stalled", "Possibly stalled"},
        {"new", "Ready"}, {"stopped", "Stopped"}, {"idle", "Idle"}, {"unverified", "Activity unverified"}
    };
    readonly IntPtr host;
    string code;
    string caption;
    int captionWidth;
    uint captionDpi;
    Color dot, ink, edge;
    bool paintedDark, paintedHighContrast;
    internal bool DarkSurface { get; set; }
    internal Color StatusAccent { get { return dot; } }
    readonly Font badgeFont;
    readonly Stopwatch hoverTime = new Stopwatch();
    DiagnosticTip tip;
    internal Badge(IntPtr host) {
        this.host = host;
        badgeFont = new Font("Segoe UI Variable Text", 9f, FontStyle.Regular, GraphicsUnit.Point);
        if (badgeFont.Name != "Segoe UI Variable Text") {
            badgeFont.Dispose();
            badgeFont = new Font("Segoe UI", 9f);
        }
        SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint |
                 ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
        TabStop = false;
        AccessibleRole = AccessibleRole.StaticText;
    }
    protected override CreateParams CreateParams {
        get {
            var cp = base.CreateParams;
            cp.Parent = host;
            cp.Style = 0x40000000; // WS_CHILD; show only after a gap has been measured
            cp.ExStyle |= 0x08000000 | 0x00080000 | 0x00000020; // NOACTIVATE | LAYERED | TRANSPARENT
            return cp;
        }
    }
    protected override void OnHandleCreated(EventArgs e) {
        base.OnHandleCreated(e);
        Native.SetLayeredWindowAttributes(Handle, 0, 255, 2);
    }
    static Color Mix(Color surface, Color accent, float amount) {
        return Color.FromArgb((int)Math.Round(surface.R + (accent.R - surface.R) * amount),
                              (int)Math.Round(surface.G + (accent.G - surface.G) * amount),
                              (int)Math.Round(surface.B + (accent.B - surface.B) * amount));
    }
    void PaintState(string state) {
        var parts = state.Split('|');
        state = parts[0];
        int seconds = 0;
        if (parts.Length == 2) int.TryParse(parts[1], out seconds);
        if (!Captions.TryGetValue(state, out caption)) caption = "Status unknown";
        if (state == "quiet" || state == "late" || state == "stalled")
            caption += " · " + (seconds < 120 ? seconds + "s" : (seconds / 60) + "m");
        dot = DarkSurface ? Color.FromArgb(171, 178, 187) : Color.FromArgb(108, 118, 132);
        switch (state) {
            case "running": case "tool": case "starting": case "queued":
            case "await-start": case "await-progress": case "wait-tool": case "wait-unknown": case "bg-tool":
                dot = DarkSurface ? Color.FromArgb(135, 183, 248) : Color.FromArgb(63, 111, 178);
                break;
            case "finished":
                dot = DarkSurface ? Color.FromArgb(125, 207, 166) : Color.FromArgb(41, 129, 91);
                break;
            case "failed": case "error-idle": case "offline":
                dot = DarkSurface ? Color.FromArgb(247, 149, 142) : Color.FromArgb(184, 73, 66);
                break;
            case "late": case "retry": case "retry-recorded":
                dot = DarkSurface ? Color.FromArgb(242, 167, 112) : Color.FromArgb(177, 97, 40);
                break;
            case "stalled":
                dot = DarkSurface ? Color.FromArgb(249, 149, 169) : Color.FromArgb(177, 65, 89);
                break;
            case "quiet": case "waiting": case "pending":
                dot = DarkSurface ? Color.FromArgb(226, 191, 114) : Color.FromArgb(152, 112, 36);
                break;
        }
        ink = DarkSurface ? Color.FromArgb(232, 234, 237) : Color.FromArgb(52, 59, 68);
        BackColor = Mix(DarkSurface ? Color.FromArgb(38, 40, 43) : Color.White, dot, DarkSurface ? .08f : .045f);
        edge = Mix(BackColor, ink, DarkSurface ? .16f : .13f);
        if (SystemInformation.HighContrast) {
            BackColor = SystemColors.Window;
            ink = edge = dot = SystemColors.WindowText;
        }
        AccessibleName = "Gemini Activity · " + caption;
        Text = AccessibleName;
    }
    internal void HideDetails() {
        hoverTime.Reset();
        if (tip != null && tip.Visible) tip.Hide();
    }
    void UpdateHover(string detail) {
        var anchor = RectangleToScreen(ClientRectangle);
        var cursor = Cursor.Position;
        if (!anchor.Contains(cursor) || Control.MouseButtons != MouseButtons.None ||
            Native.GetAncestor(Native.WindowFromPoint(cursor), 2) != host) {
            HideDetails();
            return;
        }
        hoverTime.Start();
        if (hoverTime.ElapsedMilliseconds < 500) return;
        if (tip == null) tip = new DiagnosticTip();
        tip.ShowDetails(this, anchor, detail);
    }
    internal void Display(string state, string detail, Rectangle gap, int measuredClientWidth) {
        Native.RectangleParts rect;
        if (gap.IsEmpty || !Native.GetClientRect(host, out rect) || rect.Right != measuredClientWidth) {
            HideDetails();
            if (IsHandleCreated) Native.ShowWindow(Handle, 0);
            return;
        }
        if (detail != AccessibleDescription) AccessibleDescription = detail;
        bool changed = state != code || paintedDark != DarkSurface || paintedHighContrast != SystemInformation.HighContrast;
        if (changed) {
            code = state;
            paintedDark = DarkSurface;
            paintedHighContrast = SystemInformation.HighContrast;
            PaintState(state);
            Invalidate();
        }
        uint dpi = Native.GetDpiForWindow(host);
        float scale = Math.Max(1, dpi) / 96f;
        int height = Math.Min(gap.Height, (int)Math.Round(21 * scale));
        if (changed || dpi != captionDpi) {
            using (var graphics = Graphics.FromHwnd(Handle)) {
                captionWidth = TextRenderer.MeasureText(graphics, caption, badgeFont, Size.Empty,
                    TextFormatFlags.SingleLine | TextFormatFlags.NoPadding).Width;
            }
            captionDpi = dpi;
        }
        int width = captionWidth + (int)Math.Ceiling(27 * scale);
        if (width > gap.Width) width = height;
        if (width > gap.Width || height < (int)Math.Round(16 * scale)) {
            HideDetails();
            Native.ShowWindow(Handle, 0);
            return;
        }
        int x = gap.Right - width;
        int y = gap.Top + (gap.Height - height) / 2;
        Native.SetWindowPos(Handle, IntPtr.Zero, x, y, width, height, 0x0010 | 0x0040);
        UpdateHover(detail);
    }
    static GraphicsPath Pill(float inset, float width, float height) {
        var path = new GraphicsPath();
        float d = height - 2 * inset;
        path.AddArc(inset, inset, d, d, 90, 180);
        path.AddArc(width - height + inset, inset, d, d, 270, 180);
        path.CloseFigure();
        return path;
    }
    protected override void OnSizeChanged(EventArgs e) {
        base.OnSizeChanged(e);
        if (Width <= 1 || Height <= 1) return;
        using (var path = Pill(0, Width, Height)) {
            var previous = Region;
            Region = new Region(path);
            if (previous != null) previous.Dispose();
        }
    }
    protected override void OnPaint(PaintEventArgs e) {
        if (Width <= 1 || Height <= 1) return;
        float unit = captionDpi / 96f;
        float diameter = Math.Max(4, 6 * unit);
        float x = Width == Height ? (Width - diameter) / 2 : 8 * unit;
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        using (var path = Pill(.5f, Width, Height))
        using (var pen = new Pen(edge))
            e.Graphics.DrawPath(pen, path);
        using (var brush = new SolidBrush(dot))
            e.Graphics.FillEllipse(brush, x, (Height-diameter)/2, diameter, diameter);
        if (Width > Height) {
            int textX = (int)Math.Round(19 * unit);
            TextRenderer.DrawText(e.Graphics, caption, badgeFont, new Rectangle(textX,0,Width-textX,Height),
                                  ink, TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.NoPadding);
        }
    }
    protected override void WndProc(ref Message message) {
        if (message.Msg == 0x84) { message.Result = new IntPtr(-1); return; } // HTTRANSPARENT
        base.WndProc(ref message);
    }
    protected override void Dispose(bool disposing) {
        if (disposing && tip != null) tip.Dispose();
        base.Dispose(disposing);
        if (disposing) badgeFont.Dispose();
    }
}

sealed class IndicatorContext : ApplicationContext {
    sealed class WindowState {
        internal string Code;
        internal string Detail;
        internal int ClientWidth;
        internal Rectangle TitleGap;
        internal bool DarkSurface;
    }
    readonly object gate = new object();
    readonly string python;
    readonly Dictionary<IntPtr, Badge> badges = new Dictionary<IntPtr, Badge>();
    readonly EventWaitHandle stopSignal;
    readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
    Dictionary<IntPtr, WindowState> states = new Dictionary<IntPtr, WindowState>();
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
                var next = new Dictionary<IntPtr, WindowState>();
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
                    if (conversation != null) {
                        var state = new WindowState();
                        state.TitleGap = page.ReadTitleGap(handle, out state.ClientWidth);
                        state.DarkSurface = page.DarkSurface;
                        state.Code = reader.Lookup(conversation, out state.Detail);
                        next[handle] = state;
                    }
                }
                lock (gate) { states = next; sampled = DateTime.UtcNow; }
                Thread.Sleep(1100);
            }
        }
    }
    void RefreshControls() {
        if (appEnded || stopSignal.WaitOne(0)) { ExitThread(); return; }
        Dictionary<IntPtr, WindowState> next;
        bool stale;
        lock (gate) { next = states; stale = (DateTime.UtcNow-sampled).TotalSeconds > 7; }
        foreach (var handle in new List<IntPtr>(badges.Keys)) {
            if (!next.ContainsKey(handle) || !Native.IsWindow(handle) ||
                !Native.IsWindowVisible(handle) || !Native.IsWindowEnabled(handle) || Native.IsIconic(handle)) {
                badges[handle].Dispose();
                badges.Remove(handle);
            }
        }
        foreach (var row in next) {
            if (!Native.IsWindow(row.Key) || !Native.IsWindowVisible(row.Key) ||
                !Native.IsWindowEnabled(row.Key) || Native.IsIconic(row.Key)) continue;
            Badge badge;
            if (!badges.TryGetValue(row.Key, out badge)) badges[row.Key] = badge = new Badge(row.Key);
            badge.DarkSurface = row.Value.DarkSurface;
            badge.Display(row.Value.Code, row.Value.Detail, stale ? Rectangle.Empty : row.Value.TitleGap, row.Value.ClientWidth);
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
    internal static readonly int IndicatorPid = Process.GetCurrentProcess().Id;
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
