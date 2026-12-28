using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using System.Windows.Forms;

sealed class GpuButton : Control
{
    internal readonly IntPtr Main, Bar, Panel;
    readonly ToolTip tip = new ToolTip { InitialDelay = 350, ReshowDelay = 150 };
    bool hovered, pressed, busy;
    string hint;
    int pitch, naturalWidth, expandedWidth;
    readonly Dictionary<IntPtr, Point> original = new Dictionary<IntPtr, Point>();
    readonly Dictionary<IntPtr, Point> placed = new Dictionary<IntPtr, Point>();

    internal GpuButton(IntPtr main, IntPtr bar, IntPtr panel)
    {
        Main = main; Bar = bar; Panel = panel;
        SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint |
                 ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
        SetStyle(ControlStyles.Selectable, false);
        Cursor = Cursors.Hand;
        AccessibleName = Text = "GPU";
        AccessibleRole = AccessibleRole.PushButton;
        AccessibleDescription = "Choose an NVIDIA CUDA or AMD OpenCL graphics card for MODFLOW 6";
        TabStop = false;
        var menu = new ContextMenuStrip();
        menu.Items.Add("Run saved project on GPU", null, delegate { GpuButtonApp.Run(this, false); });
        menu.Items.Add("Select an existing mfsim.nam...", null, delegate { GpuButtonApp.Run(this, true); });
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("Remove GPU button", null, delegate { GpuButtonApp.Close(); });
        ContextMenuStrip = menu;
    }

    protected override CreateParams CreateParams
    {
        get
        {
            var cp = base.CreateParams;
            cp.Parent = Bar;
            cp.Style |= 0x40000000 | 0x04000000; // WS_CHILD | WS_CLIPSIBLINGS
            return cp;
        }
    }

    Point Relative(IntPtr handle)
    {
        Point p = GpuButtonApp.Bounds(handle).Location;
        ScreenToClient(Panel, ref p);
        return p;
    }

    void Slide(IntPtr handle, Point p)
    {
        // Move only on the same row, preserving the toolbar's size and z-order.
        SetWindowPos(handle, IntPtr.Zero, p.X, p.Y, 0, 0, 0x4000 | 0x0015);
    }

    bool MakeRoom(int right, int limit, int gap)
    {
        var row = GpuButtonApp.Neighbors(Bar, Panel);
        var targets = new Dictionary<IntPtr, Point>();
        int next = right;
        foreach (var handle in row)
        {
            Point p = Relative(handle);
            int x = Math.Max(p.X, next);
            if (x > p.X) targets[handle] = new Point(x, p.Y);
            next = x + GpuButtonApp.Bounds(handle).Width + gap;
        }
        if (next - gap > limit || right > limit) return false;
        row.Reverse();
        foreach (var handle in row)
        {
            if (!targets.ContainsKey(handle)) continue;
            Point p = Relative(handle);
            if (!placed.ContainsKey(handle) || placed[handle] != p) original[handle] = p;
            placed[handle] = targets[handle];
            Slide(handle, targets[handle]);
        }
        return targets.Count == 0;
    }

    internal void UpdatePosition()
    {
        if (!GpuButtonApp.Enabled(Main) || !GpuButtonApp.Enabled(Bar))
        {
            if (IsHandleCreated) Visible = false;
            return;
        }
        Rectangle bar = GpuButtonApp.Bounds(Bar), panel = GpuButtonApp.Bounds(Panel);
        if (pitch == 0 || pitch > bar.Height + 4) pitch = GpuButtonApp.IconWidth(Bar);
        int cell = pitch > 10 ? pitch : (int)Math.Round(bar.Width / 7.0);
        double scale = cell / 23.0;
        int w = (int)Math.Round(36 * scale);
        int h = (int)Math.Round(22 * scale);
        Point start = Relative(Bar);
        if (bar.Width != expandedWidth) naturalWidth = bar.Width;
        int x = naturalWidth - (int)Math.Round(4 * scale);
        int gap = (int)Math.Round(13 * scale);
        int y = (cell - h) / 2;
        int target = x + w + 2;
        if (!MakeRoom(start.X + target + gap, panel.Width - 4, gap))
        {
            Visible = false;
            return;
        }
        if (bar.Width != target)
        {
            expandedWidth = target;
            SetWindowPos(Bar, IntPtr.Zero, 0, 0, target, bar.Height, 0x4016);
            return;
        }
        Rectangle box = new Rectangle(x, y, w, h);
        if (!new Rectangle(Point.Empty, panel.Size).Contains(box)) { Visible = false; return; }
        if (Bounds != box || !IsHandleCreated || !Visible)
        {
            Bounds = box;
            Visible = true;
            SetWindowPos(Handle, IntPtr.Zero, box.X, box.Y, w, h, 0x0010 | 0x0040);
            Invalidate();
        }
        if (GpuButtonApp.Busy != busy)
        {
            busy = !busy;
            Cursor = busy ? Cursors.WaitCursor : Cursors.Hand;
            Invalidate();
        }
        string msg = busy ? GpuButtonApp.Phase : "Select a GPU and run the saved project\r\nRight-click to select an existing mfsim.nam";
        if (msg != hint) { hint = msg; tip.SetToolTip(this, msg); }
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        float scale = Height / 22f;
        int h = Height - 1, w = Width - 1;
        g.Clear(SystemColors.Control);
        g.SmoothingMode = SmoothingMode.AntiAlias;
        var bounds = new Rectangle(0, 0, w, h);
        Color light = busy ? Color.FromArgb(253, 236, 166) : Color.FromArgb(218, 255, 199);
        Color dark = busy ? Color.FromArgb(248, 192, 78) : Color.FromArgb(151, 234, 116);
        if (hovered && !busy) { light = Color.FromArgb(199, 255, 167); dark = Color.FromArgb(111, 229, 66); }
        if (pressed) { light = dark; dark = Color.FromArgb(153, 216, 108); }
        using (var shape = new GraphicsPath())
        using (var brush = new LinearGradientBrush(bounds, light, dark, 90f))
        using (var edge = new Pen(busy ? Color.DarkGoldenrod : Color.FromArgb(76, 143, 55), scale))
        {
            float d = 6 * scale;
            shape.AddArc(.5f, .5f, d, d, 180, 90);
            shape.AddArc(w-d-.5f, .5f, d, d, 270, 90);
            shape.AddArc(w-d-.5f, h-d-.5f, d, d, 0, 90);
            shape.AddArc(.5f, h-d-.5f, d, d, 90, 90);
            shape.CloseFigure();
            g.FillPath(brush, shape);
            g.DrawPath(edge, shape);
        }
        using (var glyphs = new GraphicsPath())
        using (var family = new FontFamily("Segoe UI"))
        using (var outline = new Pen(Color.FromArgb(204, 255, 175), 2.3f * scale))
        using (var center = new Matrix())
        {
            glyphs.AddString("GPU", family, (int)FontStyle.Bold, 13 * scale,
                             PointF.Empty, StringFormat.GenericTypographic);
            RectangleF ink = glyphs.GetBounds();
            center.Translate(w/2f - ink.X - ink.Width/2f, h/2f - ink.Y - ink.Height/2f + (pressed ? scale : 0));
            glyphs.Transform(center);
            outline.LineJoin = LineJoin.Round;
            g.DrawPath(outline, glyphs);
            g.FillPath(Brushes.Black, glyphs);
        }
    }

    protected override void OnMouseEnter(EventArgs e) { hovered = true; Invalidate(); base.OnMouseEnter(e); }
    protected override void OnMouseLeave(EventArgs e) { hovered = false; Invalidate(); base.OnMouseLeave(e); }
    protected override void OnMouseDown(MouseEventArgs e) { pressed = e.Button == MouseButtons.Left; Invalidate(); base.OnMouseDown(e); }
    protected override void OnMouseUp(MouseEventArgs e) { pressed = false; Invalidate(); base.OnMouseUp(e); }
    protected override void OnMouseCaptureChanged(EventArgs e) { pressed = false; Invalidate(); base.OnMouseCaptureChanged(e); }
    protected override void OnClick(EventArgs e)
    {
        base.OnClick(e);
        if (!busy) GpuButtonApp.Run(this, false);
    }
    protected override void Dispose(bool disposing)
    {
        if (disposing && !IsDisposed)
        {
            if (GetParent(Bar) == Panel && GpuButtonApp.Bounds(Bar).Width == expandedWidth && naturalWidth > 0)
                SetWindowPos(Bar, IntPtr.Zero, 0, 0, naturalWidth, GpuButtonApp.Bounds(Bar).Height, 0x4016);
            foreach (var item in original)
                if (GetParent(item.Key) == Panel && Relative(item.Key) == placed[item.Key]) Slide(item.Key, item.Value);
            tip.Dispose();
            if (ContextMenuStrip != null) ContextMenuStrip.Dispose();
        }
        base.Dispose(disposing);
    }
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int w, int height, uint flags);
    [DllImport("user32.dll")] static extern bool ScreenToClient(IntPtr hwnd, ref Point point);
    [DllImport("user32.dll")] static extern IntPtr GetParent(IntPtr hwnd);
}
