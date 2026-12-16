using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

namespace TerminalDeckConfig
{
/// <summary>终端面板分配界面 主窗口（无边框、自绘、终端风）。</summary>
    public class MainForm : Form
    {
        // ---------- 常量 ----------
        const float W = 900f, H = 470f;
        const int Slots = 8;
        const int VisibleRows = 6;
        const string FmtCandidate = "TerminalDeck.Candidate";
        const string FmtMove = "TerminalDeck.MoveCell";

        // hover 类型
        const int HNONE = 0, HCLOSE = 1, HADDPAGE = 2, HDELPAGE = 3, HTAB = 4, HCELL = 5,
                  HCAND = 6, HMORE = 7, HADDEXE = 8, HTABPREV = 9, HTABNEXT = 10;

        // ---------- 状态 ----------
        readonly ConfigStore _store;
        readonly IconStore _icons;
        readonly TextPainter _tp = new TextPainter();
        AppConfig _cfg;
        float _s = 1f;
        PlaceholderTextBox _search;

        List<Candidate> _all = new List<Candidate>();
        List<Candidate> _view = new List<Candidate>();
        bool _scanning;

        int _page = 0;
        int _selected = -1;
        int _tabOffset = 0;
        int _candScroll = 0;

        int _hoverKind = HNONE;
        int _hoverIndex = -1;
        int _dropCell = -1;

        int _pressCell = -1;
        int _pressCandidate = -1;
        Point _pressPoint = Point.Empty;
        bool _dragging;

        bool _dim;
        string _status;
        DateTime _statusUntil;
        System.Windows.Forms.Timer _timer;

        readonly Dictionary<string, Bitmap> _iconCache = new Dictionary<string, Bitmap>(StringComparer.OrdinalIgnoreCase);
        readonly Dictionary<string, Bitmap> _miniCache = new Dictionary<string, Bitmap>(StringComparer.OrdinalIgnoreCase);
        Bitmap _glyphBig;
        Bitmap _glyphSmall;

        [DllImport("user32.dll")] static extern bool ReleaseCapture();
        [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);

        // ---------- 构造 ----------
        public MainForm(string pcDir, string configPath)
        {
            _store = new ConfigStore(pcDir, configPath);
            _icons = new IconStore(pcDir);

            string loadMsg = null;
            try
            {
                _cfg = _store.Load();
            }
            catch (ConfigCorruptException ex)
            {
                _cfg = ex.Recovered;
                loadMsg = ex.Message;
            }
            catch (Exception ex)
            {
                _cfg = AppConfig.CreateDefault();
                loadMsg = "读取配置失败：" + ex.Message;
            }
            if (_cfg == null || _cfg.Pages == null || _cfg.Pages.Count == 0) _cfg = AppConfig.CreateDefault();

            Text = "终端面板分配界面";
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Theme.BG;
            KeyPreview = true;
            AllowDrop = true;
            ShowInTaskbar = true;
            AutoScaleMode = AutoScaleMode.None;
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);

            _timer = new System.Windows.Forms.Timer();
            _timer.Interval = 250;
            _timer.Tick += OnTimerTick;

            if (loadMsg != null) StatusLong(loadMsg, 8);
        }

        protected override void OnLoad(EventArgs e)
        {
            base.OnLoad(e);
            try
            {
                using (Graphics g = CreateGraphics()) _s = g.DpiX / 96f;
            }
            catch { _s = 1f; }
            if (_s <= 0.1f) _s = 1f;
        ClientSize = new Size((int)Math.Round(W * _s), (int)Math.Round(H * _s));
            // 以工作区居中（显式定位，避免 StartPosition.CenterScreen 在 DPI 缩放下的偏移）
            try
            {
                Rectangle wa = Screen.FromPoint(Cursor.Position).WorkingArea;
                Location = new Point(wa.Left + (wa.Width - Width) / 2, wa.Top + (wa.Height - Height) / 2);
            }
            catch { }

            _search = new PlaceholderTextBox();
            _search.Placeholder = "搜索应用…";
            _search.PlaceholderColor = Theme.DIM;
            _search.BackColor = Theme.BG;
            _search.ForeColor = Theme.BRIGHT;
            _search.Font = new Font("Microsoft YaHei", 11f * _s * 72f / 96f, FontStyle.Regular, GraphicsUnit.Point);
            _search.MaxLength = 80;
            _search.Bounds = new Rectangle(
                (int)Math.Round(706f * _s), (int)Math.Round(77f * _s),
                (int)Math.Round(130f * _s), (int)Math.Round(20f * _s));
            _search.TextChanged += delegate { ApplyFilter(); };
            Controls.Add(_search);

            EnsureTabVisible();
            StartScan();
        }

        // ---------- 布局（逻辑坐标） ----------
        static RectangleF MakeRect(float x, float y, float w, float h) { return new RectangleF(x, y, w, h); }
        static RectangleF CellRect(int i) { int col = i % 4, row = i / 4; return MakeRect(28f + col * 164f, 62f + row * 174f, 150f, 160f); }
        static RectangleF AddPageRect { get { return MakeRect(630f, 8f, 86f, 28f); } }
        static RectangleF DelPageRect { get { return MakeRect(728f, 8f, 100f, 28f); } }
        static RectangleF CloseRect { get { return MakeRect(856f, 8f, 30f, 28f); } }
        static RectangleF PanelRect { get { return MakeRect(690f, 62f, 186f, 336f); } }
        static RectangleF AddExeRect { get { return MakeRect(690f, 408f, 186f, 28f); } }
        static RectangleF MoreRect { get { return MakeRect(700f, 372f, 166f, 20f); } }
        static RectangleF RowRect(int row) { return MakeRect(696f, 118f + row * 40f, 174f, 40f); }
        static RectangleF TabPrevRect { get { return MakeRect(514f, 10f, 13f, 24f); } }
        static RectangleF TabNextRect { get { return MakeRect(615f, 10f, 14f, 24f); } }

        struct TabLayout { public bool arrows; public float startX, w, gap; public int visible; }

        TabLayout GetTabLayout()
        {
            int n = _cfg.Pages.Count;
            TabLayout tl = new TabLayout();
            tl.arrows = n > 5;
            tl.visible = Math.Max(1, Math.Min(n, tl.arrows ? 4 : 5));
            if (n <= 3) { tl.w = 28f; tl.gap = 6f; }
            else { tl.w = 20f; tl.gap = 2f; }
            tl.startX = tl.arrows ? 530f : 516f;
            return tl;
        }

        RectangleF TabRect(TabLayout tl, int slot)
        {
            return MakeRect(tl.startX + slot * (tl.w + tl.gap), 8f, tl.w, 28f);
        }

        void EnsureTabVisible()
        {
            TabLayout tl = GetTabLayout();
            int n = _cfg.Pages.Count;
            int maxOffset = Math.Max(0, n - tl.visible);
            if (_page < _tabOffset) _tabOffset = _page;
            if (_page >= _tabOffset + tl.visible) _tabOffset = _page - tl.visible + 1;
            if (_tabOffset < 0) _tabOffset = 0;
            if (_tabOffset > maxOffset) _tabOffset = maxOffset;
        }

        static bool In(RectangleF r, float x, float y) { return x >= r.X && x <= r.Right && y >= r.Y && y <= r.Bottom; }

        int CellAt(float lx, float ly)
        {
            for (int i = 0; i < Slots; i++) if (In(CellRect(i), lx, ly)) return i;
            return -1;
        }

        void HitTest(float lx, float ly, out int kind, out int index)
        {
            kind = HNONE; index = -1;
            if (In(CloseRect, lx, ly)) { kind = HCLOSE; return; }
            if (In(AddPageRect, lx, ly)) { kind = HADDPAGE; return; }
            if (In(DelPageRect, lx, ly)) { kind = HDELPAGE; return; }
            TabLayout tl = GetTabLayout();
            if (tl.arrows)
            {
                if (In(TabPrevRect, lx, ly)) { kind = HTABPREV; return; }
                if (In(TabNextRect, lx, ly)) { kind = HTABNEXT; return; }
            }
            for (int slot = 0; slot < tl.visible; slot++)
            {
                int pi = _tabOffset + slot;
                if (pi >= _cfg.Pages.Count) break;
                if (In(TabRect(tl, slot), lx, ly)) { kind = HTAB; index = pi; return; }
            }
            if (In(AddExeRect, lx, ly)) { kind = HADDEXE; return; }
            if (In(PanelRect, lx, ly))
            {
                for (int row = 0; row < VisibleRows; row++)
                {
                    int ci = _candScroll + row;
                    if (ci >= _view.Count) break;
                    if (In(RowRect(row), lx, ly)) { kind = HCAND; index = ci; return; }
                }
                if (In(MoreRect, lx, ly)) { kind = HMORE; return; }
            }
            int cell = CellAt(lx, ly);
            if (cell >= 0) { kind = HCELL; index = cell; return; }
        }

        PointF ToLogical(Point p) { return new PointF(p.X / _s, p.Y / _s); }
        Point ToPhysical(PointF p) { return new Point((int)Math.Round(p.X * _s), (int)Math.Round(p.Y * _s)); }

        // ---------- 绘制 ----------
        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.Clear(Theme.BG);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
            g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
            g.ScaleTransform(_s, _s);

            // 外框
            Draw.Frame(g, 0f, 0f, W, H, Theme.MID, 2f);
            Draw.Corners(g, 0f, 0f, W, H, Theme.BRIGHT, 14f, 2f);

            // 标题
            Draw.TriRight(g, 24f, 23f, 6f, Theme.BRIGHT);
            _tp.Draw(g, "终端面板分配界面", 38f, 30f, 17f, Theme.BRIGHT, true, 0);

            // 页签
            _tp.Draw(g, "页面", 494f, 30f, 12f, Theme.MID, false, 2);
            TabLayout tl = GetTabLayout();
            if (tl.arrows)
            {
                Color pc = _hoverKind == HTABPREV ? Theme.BRIGHT : (_tabOffset > 0 ? Theme.MID : Theme.DIM);
                Color nc = _hoverKind == HTABNEXT ? Theme.BRIGHT : (_tabOffset < _cfg.Pages.Count - tl.visible ? Theme.MID : Theme.DIM);
                Draw.TriLeft(g, 525f, 22f, 5f, pc);
                Draw.TriRight(g, 620f, 22f, 5f, nc);
            }
            for (int slot = 0; slot < tl.visible; slot++)
            {
                int pi = _tabOffset + slot;
                if (pi >= _cfg.Pages.Count) break;
                RectangleF tr = TabRect(tl, slot);
                bool active = pi == _page;
                bool hov = _hoverKind == HTAB && _hoverIndex == pi;
                string label = (pi + 1).ToString();
                if (active)
                {
                    using (SolidBrush b = new SolidBrush(Theme.GREEN)) g.FillRectangle(b, tr);
                    _tp.Draw(g, label, tr.X + tr.Width / 2f, 30f, 13f, Theme.BG, true, 1);
                }
                else
                {
                    Draw.Frame(g, tr.X, tr.Y, tr.Width, tr.Height, hov ? Theme.BRIGHT : Theme.MID, 1f);
                    _tp.Draw(g, label, tr.X + tr.Width / 2f, 30f, tl.w < 24f ? 12f : 13f, hov ? Theme.BRIGHT : Theme.MID, false, 1);
                }
            }

            // 按钮：+ 加页 / 删除页面 / 关闭
            DrawPlainButton(g, AddPageRect, "+ 加页", _hoverKind == HADDPAGE, true);
            DrawPlainButton(g, DelPageRect, "删除页面", _hoverKind == HDELPAGE, _cfg.Pages.Count > 1);
            // 关闭 X（28 高按钮）
            bool closeHov = _hoverKind == HCLOSE;
            Draw.Frame(g, CloseRect.X, CloseRect.Y, CloseRect.Width, CloseRect.Height, closeHov ? Theme.BRIGHT : Theme.MID, 2f);
            float ccx = CloseRect.X + CloseRect.Width / 2f, ccy = CloseRect.Y + CloseRect.Height / 2f;
            Draw.Line(g, ccx - 6f, ccy - 6f, ccx + 6f, ccy + 6f, Theme.BRIGHT, 2.5f);
            Draw.Line(g, ccx - 6f, ccy + 6f, ccx + 6f, ccy - 6f, Theme.BRIGHT, 2.5f);

            Draw.Line(g, 16f, 44f, W - 16f, 44f, Theme.LINE, 1f);

            // 格子 4×2
            for (int i = 0; i < Slots; i++) DrawCell(g, i);

            // 右侧候选面板
            Draw.Frame(g, 690f, 62f, 186f, 336f, Theme.LINE, 1f);
            Draw.Frame(g, 700f, 72f, 166f, 28f, Theme.MID, 1f);
            // 放大镜
            using (Pen mp = new Pen(Theme.MID, 2f))
            {
                g.DrawEllipse(mp, 846f, 78f, 11f, 11f);
                g.DrawLine(mp, 855f, 87f, 862f, 94f);
            }
            Draw.Line(g, 700f, 108f, 866f, 108f, Theme.LINE, 1f);

            for (int row = 0; row < VisibleRows; row++)
            {
                int ci = _candScroll + row;
                if (ci >= _view.Count) break;
                DrawCandidateRow(g, row, ci);
            }
            if (_view.Count == 0)
            {
                string empty = _scanning ? "正在扫描应用…" : "没有匹配的应用";
                _tp.Draw(g, empty, 783f, 140f, 12f, Theme.MID, false, 1);
            }

            // 更多 / 顶部
            int maxScroll = Math.Max(0, _view.Count - VisibleRows);
            if (maxScroll > 0)
            {
                bool more = _candScroll < maxScroll;
                bool hov = _hoverKind == HMORE;
                Color mc = hov ? Theme.BRIGHT : Theme.MID;
                string mt = more ? "更多" : "顶部";
                float tw = _tp.Measure(g, mt, 10f, false);
                float left = 783f - (tw + 13f) / 2f;
                if (more) Draw.TriDown(g, left + 4f, 381f, 3.5f, mc);
                else Draw.TriUp(g, left + 4f, 388f, 3.5f, mc);
                _tp.Draw(g, mt, left + 12f, 388f, 10f, mc, false, 0);
            }

            // 添加 .exe 按钮
            DrawPlainButton(g, AddExeRect, "+ 添加 .exe", _hoverKind == HADDEXE, true);

            // 底部提示 / 状态
            if (_status != null)
                _tp.Draw(g, _status, 28f, H - 16f, 11f, Theme.AMBER, false, 0);
            else
                _tp.Draw(g, "拖入格子：右侧搜索列表，或直接从桌面/文件管理器拖快捷方式 · 不自动补位/排序", 28f, H - 16f, 11f, Theme.DIM, false, 0);

            // 弹窗时的背景变暗
            if (_dim)
            {
                using (SolidBrush b = new SolidBrush(Color.FromArgb(175, 4, 11, 7)))
                    g.FillRectangle(b, 0f, 0f, W, H);
            }
        }

        void DrawPlainButton(Graphics g, RectangleF r, string text, bool hover, bool enabled)
        {
            Color frame = !enabled ? Theme.LINE : (hover ? Theme.BRIGHT : Theme.MID);
            Color fg = !enabled ? Theme.DIM : Theme.BRIGHT;
            if (hover && enabled)
            {
                using (SolidBrush b = new SolidBrush(Color.FromArgb(22, Theme.MID))) g.FillRectangle(b, r);
            }
            Draw.Frame(g, r.X, r.Y, r.Width, r.Height, frame, 1f);
            _tp.Draw(g, text, r.X + r.Width / 2f, r.Y + r.Height / 2f + 8f, 12f, fg, false, 1);
        }

        void DrawCell(Graphics g, int i)
        {
            RectangleF r = CellRect(i);
            bool hover = _hoverKind == HCELL && _hoverIndex == i;
            bool drop = _dropCell == i;
            bool sel = _selected == i;
            Color frame = drop ? Theme.GREEN : ((hover || sel) ? Theme.MID : Theme.LINE);
            Color corner = (drop || sel || hover) ? Theme.BRIGHT : Theme.MID;
            if (drop)
            {
                using (SolidBrush b = new SolidBrush(Color.FromArgb(24, Theme.GREEN)))
                    g.FillRectangle(b, r.X + 1f, r.Y + 1f, r.Width - 2f, r.Height - 2f);
            }
            Draw.Frame(g, r.X, r.Y, r.Width, r.Height, frame, (drop || sel) ? 2f : 1f);
            Draw.Corners(g, r.X, r.Y, r.Width, r.Height, corner, 14f, 2f);
            _tp.Draw(g, (i + 1).ToString("00"), r.X + 12f, r.Y + 26f, 11f, Theme.DIM, true, 0);

            AppCell c = _cfg.Pages[_page][i];
            float cx = r.X + r.Width / 2f;
            if (c != null)
            {
                Bitmap bmp = GetCellIcon(c);
                if (bmp != null)
                {
                    float size = 84f;
                    float cy = r.Y + 88f;
                    using (ImageAttributes ia = new ImageAttributes())
                    {
                        ia.SetWrapMode(WrapMode.TileFlipXY);
                        g.DrawImage(bmp, new Rectangle((int)Math.Round(cx - size / 2f), (int)Math.Round(cy - size / 2f), (int)size, (int)size),
                            0, 0, bmp.Width, bmp.Height, GraphicsUnit.Pixel, ia);
                    }
                }
                float tw;
                string nm = _tp.Ellipsize(g, c.Name ?? "", 11f, false, r.Width - 20f, out tw);
                _tp.Draw(g, nm, cx, r.Y + 148f, 11f, Theme.MID, false, 1);
            }
            else
            {
                float cy = r.Y + 86f;
                Color pc = hover ? Theme.MID : Theme.DIM;
                Draw.Line(g, cx - 9f, cy, cx + 9f, cy, pc, 2f);
                Draw.Line(g, cx, cy - 9f, cx, cy + 9f, pc, 2f);
            }
        }

        void DrawCandidateRow(Graphics g, int row, int ci)
        {
            Candidate c = _view[ci];
            RectangleF rr = RowRect(row);
            bool hover = _hoverKind == HCAND && _hoverIndex == ci;
            if (hover)
            {
                using (SolidBrush b = new SolidBrush(Color.FromArgb(26, Theme.GREEN)))
                    g.FillRectangle(b, rr.X, rr.Y + 1f, rr.Width, rr.Height - 2f);
            }
            Bitmap ico = GetMiniIcon(c);
            if (ico != null)
            {
                using (ImageAttributes ia = new ImageAttributes())
                {
                    ia.SetWrapMode(WrapMode.TileFlipXY);
                    g.DrawImage(ico, new Rectangle((int)Math.Round(rr.X + 10f), (int)Math.Round(rr.Y + 8f), 24, 24),
                        0, 0, ico.Width, ico.Height, GraphicsUnit.Pixel, ia);
                }
            }
            float tw;
            string nm = _tp.Ellipsize(g, c.Name ?? "", 13f, false, rr.Right - 8f - (rr.X + 42f), out tw);
            _tp.Draw(g, nm, rr.X + 42f, rr.Y + 25f, 13f, Theme.BRIGHT, false, 0);
        }

        // ---------- 图标缓存 ----------
        Bitmap GetCellIcon(AppCell c)
        {
            string rel = c.Icon ?? "";
            Bitmap bmp;
            if (_iconCache.TryGetValue(rel, out bmp)) return bmp != null ? bmp : GetGlyphBig();
            bmp = IconStore.LoadBitmap(_store.PcDir, rel);
            _iconCache[rel] = bmp;
            return bmp != null ? bmp : GetGlyphBig();
        }

        Bitmap GetGlyphBig()
        {
            if (_glyphBig == null) _glyphBig = IconTinter.DefaultGlyph(128);
            return _glyphBig;
        }

        Bitmap GetGlyphSmall()
        {
            if (_glyphSmall == null) _glyphSmall = IconTinter.DefaultGlyph(24);
            return _glyphSmall;
        }

        Bitmap GetMiniIcon(Candidate c)
        {
            string key = c.Source ?? c.Target ?? "";
            Bitmap bmp;
            if (_miniCache.TryGetValue(key, out bmp)) return bmp;
            bmp = null;
            try
            {
                Bitmap src = null;
                try { src = IconExtractor.Extract(c.Source); } catch { src = null; }
                if (src == null) { try { src = IconExtractor.Extract(c.Target); } catch { src = null; } }
                if (src != null)
                {
                    using (src) bmp = IconTinter.ToTerminalGreen(src, 24);
                }
            }
            catch { bmp = null; }
            if (bmp == null) bmp = GetGlyphSmall();
            _miniCache[key] = bmp;
            return bmp;
        }

        // ---------- 状态提示 ----------
        static void Dbg(string s)
        {
            if (Environment.GetEnvironmentVariable("TDDEBUG") != "1") return;
            try
            {
                File.AppendAllText(Path.Combine(Path.GetDirectoryName(Application.ExecutablePath), "_ui_debug.log"),
                    DateTime.Now.ToString("HH:mm:ss.fff") + " " + s + "\r\n");
            }
            catch { }
        }

        void Status(string s) { StatusLong(s, 4); }

        void StatusLong(string s, int seconds)
        {
            _status = s;
            _statusUntil = DateTime.Now.AddSeconds(seconds);
            if (_timer != null) { _timer.Stop(); _timer.Start(); }
            Invalidate();
        }

        void OnTimerTick(object sender, EventArgs e)
        {
            if (_status != null && DateTime.Now >= _statusUntil)
            {
                _status = null;
                _timer.Stop();
                Invalidate();
            }
        }

        // ---------- 配置操作 ----------
        bool Persist()
        {
            try
            {
                _store.Save(_cfg);
                return true;
            }
            catch (Exception ex)
            {
                Status("保存失败：" + ex.Message);
                return false;
            }
        }

        void PlaceApp(string name, string target, int slot, string iconSource)
        {
            List<AppCell> page = _cfg.Pages[_page];
            AppCell old = page[slot];
            string dispName = string.IsNullOrEmpty(name) ? Path.GetFileNameWithoutExtension(target) : name;
            string rel;
            try { rel = _icons.EnsureIcon(iconSource, target, dispName); }
            catch { rel = ""; }
            page[slot] = new AppCell { Name = dispName, Path = target, Icon = rel };
            if (!Persist())
            {
                page[slot] = old;
                _icons.DeleteUnused(_cfg);
                Invalidate();
                return;
            }
            _icons.DeleteUnused(_cfg);
            _selected = slot;
            Status(old == null ? "已放置：" + dispName : "已替换：" + dispName);
            Invalidate();
        }

        void ClearCell(int slot)
        {
            List<AppCell> page = _cfg.Pages[_page];
            if (page[slot] == null) return;
            AppCell old = page[slot];
            page[slot] = null;
            if (!Persist())
            {
                page[slot] = old;
                Invalidate();
                return;
            }
            _icons.DeleteUnused(_cfg);
            Status("已清除：" + (old.Name ?? ""));
            Invalidate();
        }

        void MoveCell(int src, int dst)
        {
            if (src == dst) return;
            List<AppCell> page = _cfg.Pages[_page];
            if (page[src] == null) return;
            AppCell a = page[src], b = page[dst];
            ConfigLogic.MoveOrSwap(page, src, dst);
            if (!Persist())
            {
                page[src] = a; page[dst] = b;
                Invalidate();
                return;
            }
            _selected = dst;
            Status("已移动：" + (a.Name ?? ""));
            Invalidate();
        }

        void AddPage()
        {
            _page = ConfigLogic.AddPage(_cfg);
            _selected = -1;
            EnsureTabVisible();
            if (Persist()) Status("已添加第 " + (_page + 1) + " 页");
            Invalidate();
        }

        void ScrollTabs(int delta)
        {
            TabLayout tl = GetTabLayout();
            int maxOffset = Math.Max(0, _cfg.Pages.Count - tl.visible);
            _tabOffset = Math.Max(0, Math.Min(maxOffset, _tabOffset + delta));
            Invalidate();
        }

        void DeleteCurrentPage()
        {
            if (!ConfigLogic.CanDeletePage(_cfg, _page))
            {
                Status("至少保留一页");
                return;
            }
            List<AppCell> pg = _cfg.Pages[_page];
            if (ConfigLogic.PageHasApps(pg))
            {
                if (!ConfirmDeletePage()) return;
            }
            int newPage = ConfigLogic.DeletePage(_cfg, _page);
            if (newPage < 0) return;
            _page = newPage;
            _selected = -1;
            EnsureTabVisible();
            if (Persist()) Status("已删除页面");
            _icons.DeleteUnused(_cfg);
            Invalidate();
        }

        bool ConfirmDeletePage()
        {
            _dim = true;
            Invalidate();
            Update();
            try
            {
                using (ConfirmDialog dlg = new ConfirmDialog(_s))
                {
                    Rectangle scr = RectangleToScreen(ClientRectangle);
                    dlg.Location = new Point(scr.Left + (scr.Width - dlg.Width) / 2, scr.Top + (scr.Height - dlg.Height) / 2);
                    dlg.ShowDialog(this);
                    return dlg.Confirmed;
                }
            }
            finally
            {
                _dim = false;
                Invalidate();
            }
        }

        int FindPlacementSlot()
        {
            List<AppCell> pg = _cfg.Pages[_page];
            if (_selected >= 0 && _selected < Slots && pg[_selected] == null) return _selected;
            int slot = ConfigLogic.FirstEmptySlot(pg);
            if (slot >= 0) return slot;
            // 本页满了：追加新页并放到 0 号格（不做自动补位/排序）
            _page = ConfigLogic.AddPage(_cfg);
            _selected = -1;
            EnsureTabVisible();
            return 0;
        }

        void PickExe()
        {
            using (OpenFileDialog dlg = new OpenFileDialog())
            {
                dlg.Title = "选择要添加的应用程序";
                dlg.Filter = "应用程序 (*.exe;*.com;*.bat;*.cmd)|*.exe;*.com;*.bat;*.cmd|快捷方式 (*.lnk)|*.lnk";
                dlg.CheckFileExists = true;
                dlg.Multiselect = true;
                if (dlg.ShowDialog(this) != DialogResult.OK) return;
                foreach (string f in dlg.FileNames)
                {
                    Candidate c = ShortcutResolver.ResolveFile(f);
                    if (c == null)
                    {
                        Status("无法解析（目标不存在）：" + Path.GetFileName(f));
                        continue;
                    }
                    int slot = FindPlacementSlot();
                    PlaceApp(c.Name, c.Target, slot, c.Source);
                }
            }
        }

        void ShowCellMenu(int cell)
        {
            ContextMenuStrip menu = new ContextMenuStrip();
            menu.BackColor = Theme.BG;
            menu.ForeColor = Theme.BRIGHT;
            menu.Renderer = new TerminalMenuRenderer();
            menu.ShowImageMargin = false;
            menu.Font = new Font("Microsoft YaHei", 9f);

            AppCell c = _cfg.Pages[_page][cell];
            ToolStripMenuItem clear = new ToolStripMenuItem("清除此格");
            clear.Enabled = c != null;
            clear.Click += delegate { ClearCell(cell); };
            menu.Items.Add(clear);

            ToolStripMenuItem launch = new ToolStripMenuItem("打开所在位置");
            launch.Enabled = c != null && !string.IsNullOrEmpty(c.Path) && File.Exists(c.Path);
            launch.Click += delegate
            {
                try { System.Diagnostics.Process.Start("explorer.exe", "/select,\"" + c.Path + "\""); } catch { }
            };
            menu.Items.Add(launch);

            // Don't dispose synchronously inside Closed: the Click handler runs
            // around the same time and WinForms can still touch the menu after
            // disposal ("无法访问已释放的对象 ContextMenuStrip"). Dispose on the
            // next message loop turn instead.
            menu.Closed += delegate
            {
                try
                {
                    BeginInvoke((Action)delegate
                    {
                        try { menu.Dispose(); } catch { }
                    });
                }
                catch
                {
                    try { menu.Dispose(); } catch { }
                }
            };
            menu.Show(Cursor.Position);
        }

        // ---------- 搜索 / 扫描 ----------
        void StartScan()
        {
            _scanning = true;
            ThreadPool.QueueUserWorkItem(delegate
            {
                List<Candidate> list = null;
                try { list = CandidateScanner.Scan(); }
                catch { list = new List<Candidate>(); }
                try
                {
                    if (!IsDisposed && IsHandleCreated)
                    {
                        BeginInvoke((Action)delegate
                        {
                            _all = list ?? new List<Candidate>();
                            _scanning = false;
                            ApplyFilter();
                            Status("已扫描到 " + _all.Count + " 个候选应用");
                        });
                    }
                }
                catch { }
            });
        }

        void ApplyFilter()
        {
            string q = _search != null ? _search.Text : "";
            _view = CandidateScanner.Filter(_all, q);
            _candScroll = 0;
            Invalidate();
        }

        void ToggleMore()
        {
            int maxScroll = Math.Max(0, _view.Count - VisibleRows);
            if (_candScroll < maxScroll) _candScroll = Math.Min(maxScroll, _candScroll + VisibleRows);
            else _candScroll = 0;
            Invalidate();
        }

        // ---------- 鼠标 / 键盘 ----------
        void RefreshHover()
        {
            int k, idx;
            PointF lp = ToLogical(PointToClient(Cursor.Position));
            HitTest(lp.X, lp.Y, out k, out idx);
            if (k != _hoverKind || idx != _hoverIndex) { _hoverKind = k; _hoverIndex = idx; Invalidate(); }
        }

        protected override void OnMouseMove(MouseEventArgs e)
        {
            base.OnMouseMove(e);
            if (!_dragging)
            {
                if (_pressCandidate >= 0 && e.Button == MouseButtons.Left &&
                    (Math.Abs(e.X - _pressPoint.X) + Math.Abs(e.Y - _pressPoint.Y)) > 4 * _s)
                {
                    StartCandidateDrag(_pressCandidate);
                    return;
                }
                if (_pressCell >= 0 && e.Button == MouseButtons.Left &&
                    (Math.Abs(e.X - _pressPoint.X) + Math.Abs(e.Y - _pressPoint.Y)) > 5 * _s)
                {
                    StartCellDrag(_pressCell);
                    return;
                }
            }
            PointF p = ToLogical(e.Location);
            int k, idx;
            HitTest(p.X, p.Y, out k, out idx);
            if (k != _hoverKind || idx != _hoverIndex) { _hoverKind = k; _hoverIndex = idx; Invalidate(); }
        }

        void StartCandidateDrag(int ci)
        {
            _pressCandidate = -1;
            if (ci < 0 || ci >= _view.Count) return;
            Candidate c = _view[ci];
            DataObject data = new DataObject();
            data.SetData(FmtCandidate, (c.Name ?? "") + "\n" + (c.Target ?? "") + "\n" + (c.Source ?? ""));
            _dragging = true;
            Dbg("start candidate drag idx=" + ci + " target=" + c.Target);
            try
            {
                DoDragDrop(data, DragDropEffects.Copy);
            }
            finally
            {
                Dbg("end candidate drag");
                _dragging = false;
                _dropCell = -1;
                RefreshHover();
            }
        }

        void StartCellDrag(int cell)
        {
            _pressCell = -1;
            if (_cfg.Pages[_page][cell] == null) return;
            DataObject data = new DataObject();
            data.SetData(FmtMove, cell.ToString());
            _dragging = true;
            try
            {
                DoDragDrop(data, DragDropEffects.Move);
            }
            finally
            {
                _dragging = false;
                _dropCell = -1;
                RefreshHover();
            }
        }

        protected override void OnMouseDown(MouseEventArgs e)
        {
            base.OnMouseDown(e);
            PointF p = ToLogical(e.Location);
            int k, idx;
            HitTest(p.X, p.Y, out k, out idx);
            Dbg("down " + e.X + "," + e.Y + " logical=" + p.X + "," + p.Y + " k=" + k + " idx=" + idx);
            if (e.Button == MouseButtons.Right)
            {
                if (k == HCELL)
                {
                    _selected = idx;
                    ShowCellMenu(idx);
                    Invalidate();
                }
                return;
            }
            if (e.Button != MouseButtons.Left) return;

            // 点击非搜索区时让搜索框失焦（搜索框是子控件，自己会收到点击）
            if (_search != null) ActiveControl = null;

            switch (k)
            {
                case HCLOSE: Close(); break;
                case HADDPAGE: AddPage(); break;
                case HDELPAGE: DeleteCurrentPage(); break;
                case HTABPREV: ScrollTabs(-1); break;
                case HTABNEXT: ScrollTabs(1); break;
                case HTAB:
                    if (idx != _page) { _page = idx; _selected = -1; EnsureTabVisible(); Invalidate(); }
                    break;
                case HADDEXE: PickExe(); break;
                case HMORE: ToggleMore(); break;
                case HCAND:
                    _pressCandidate = idx;
                    _pressPoint = e.Location;
                    break;
                case HCELL:
                    _selected = idx;
                    _pressPoint = e.Location;
                    _pressCell = (_cfg.Pages[_page][idx] != null) ? idx : -1;
                    Invalidate();
                    break;
                default:
                    if (p.Y < 44f) BeginWindowDrag();
                    else if (_selected >= 0) { _selected = -1; Invalidate(); }
                    break;
            }
        }

        protected override void OnMouseUp(MouseEventArgs e)
        {
            base.OnMouseUp(e);
            if (e.Button == MouseButtons.Left)
            {
                _pressCandidate = -1;
                _pressCell = -1;
            }
        }

        protected override void OnMouseDoubleClick(MouseEventArgs e)
        {
            base.OnMouseDoubleClick(e);
            if (e.Button != MouseButtons.Left) return;
            PointF p = ToLogical(e.Location);
            int k, idx;
            HitTest(p.X, p.Y, out k, out idx);
            _pressCandidate = -1;
            _pressCell = -1;
            if (k == HCAND && idx >= 0 && idx < _view.Count)
            {
                Candidate c = _view[idx];
                AddCandidateSlot(c);
            }
        }

        void AddCandidateSlot(Candidate c)
        {
            int slot = FindPlacementSlot();
            PlaceApp(c.Name, c.Target, slot, c.Source);
        }

        protected override void OnMouseWheel(MouseEventArgs e)
        {
            base.OnMouseWheel(e);
            PointF p = ToLogical(e.Location);
            if (In(PanelRect, p.X, p.Y))
            {
                int max = Math.Max(0, _view.Count - VisibleRows);
                int delta = e.Delta > 0 ? -2 : 2;
                _candScroll = Math.Max(0, Math.Min(max, _candScroll + delta));
                Invalidate();
            }
        }

        protected override void OnMouseLeave(EventArgs e)
        {
            base.OnMouseLeave(e);
            if (_hoverKind != HNONE) { _hoverKind = HNONE; _hoverIndex = -1; Invalidate(); }
        }

        protected override void OnKeyDown(KeyEventArgs e)
        {
            base.OnKeyDown(e);
            if (e.KeyCode == Keys.Escape)
            {
                if (_search != null && _search.Focused)
                {
                    _search.Text = "";
                    ActiveControl = null;
                    e.Handled = true;
                }
                else if (_selected >= 0)
                {
                    _selected = -1;
                    Invalidate();
                }
            }
            else if ((e.KeyCode == Keys.Delete || e.KeyCode == Keys.Back) && !(_search != null && _search.Focused))
            {
                if (_selected >= 0 && _selected < Slots && _cfg.Pages[_page][_selected] != null)
                {
                    ClearCell(_selected);
                    e.Handled = true;
                }
            }
        }

        void BeginWindowDrag()
        {
            try
            {
                ReleaseCapture();
                SendMessage(Handle, 0xA1 /*WM_NCLBUTTONDOWN*/, (IntPtr)2 /*HTCAPTION*/, IntPtr.Zero);
            }
            catch { }
        }

        // ---------- 拖放（OLE DragDrop） ----------
        static bool HasSupportedFiles(IDataObject data)
        {
            try
            {
                if (data == null || !data.GetDataPresent(DataFormats.FileDrop)) return false;
                string[] files = data.GetData(DataFormats.FileDrop) as string[];
                if (files == null) return false;
                foreach (string f in files) if (ShortcutResolver.IsSupportedFile(f)) return true;
            }
            catch { }
            return false;
        }

        DragDropEffects EffectFor(IDataObject data, bool hasCell)
        {
            if (data == null) return DragDropEffects.None;
            try
            {
                if (data.GetDataPresent(FmtMove)) return hasCell ? DragDropEffects.Move : DragDropEffects.None;
                if (data.GetDataPresent(FmtCandidate)) return hasCell ? DragDropEffects.Copy : DragDropEffects.None;
                if (HasSupportedFiles(data)) return hasCell ? DragDropEffects.Copy : DragDropEffects.None;
            }
            catch { }
            return DragDropEffects.None;
        }

        // DragEventArgs.X/Y 是屏幕坐标（物理像素），需先转客户端坐标再转逻辑坐标
        int DropCellFromEventArgs(DragEventArgs e)
        {
            Point cp = PointToClient(new Point(e.X, e.Y));
            return CellAt(cp.X / _s, cp.Y / _s);
        }

        protected override void OnDragEnter(DragEventArgs e)
        {
            base.OnDragEnter(e);
            int cell = DropCellFromEventArgs(e);
            _dropCell = cell;
            e.Effect = EffectFor(e.Data, cell >= 0);
            Dbg("dragenter cell=" + cell + " effect=" + e.Effect + " candFmt=" + (e.Data != null && e.Data.GetDataPresent(FmtCandidate)) + " moveFmt=" + (e.Data != null && e.Data.GetDataPresent(FmtMove)) + " files=" + (e.Data != null && e.Data.GetDataPresent(DataFormats.FileDrop)));
            Invalidate();
        }

        protected override void OnDragOver(DragEventArgs e)
        {
            base.OnDragOver(e);
            int cell = DropCellFromEventArgs(e);
            e.Effect = EffectFor(e.Data, cell >= 0);
            Dbg("dragover cell=" + cell + " effect=" + e.Effect + " pos=" + e.X + "," + e.Y);
            if (cell != _dropCell) { _dropCell = cell; Invalidate(); }
        }

        protected override void OnDragLeave(EventArgs e)
        {
            base.OnDragLeave(e);
            Dbg("dragleave");
            if (_dropCell != -1) { _dropCell = -1; Invalidate(); }
        }

        protected override void OnDragDrop(DragEventArgs e)
        {
            base.OnDragDrop(e);
            int cell = DropCellFromEventArgs(e);
            Dbg("dragdrop cell=" + cell);
            _dropCell = -1;
            Invalidate();
            if (cell < 0)
            {
                Status("请把快捷方式拖到格子里");
                return;
            }
            IDataObject data = e.Data;
            if (data == null) return;
            try
            {
                if (data.GetDataPresent(FmtMove))
                {
                    int src;
                    if (int.TryParse(Convert.ToString(data.GetData(FmtMove)), out src)) MoveCell(src, cell);
                    return;
                }
                if (data.GetDataPresent(FmtCandidate))
                {
                    string s = data.GetData(FmtCandidate) as string;
                    string[] parts = (s ?? "").Split(new char[] { '\n' }, 3);
                    if (parts.Length >= 2)
                        PlaceApp(parts[0], parts[1], cell, parts.Length >= 3 && parts[2].Length > 0 ? parts[2] : parts[1]);
                    return;
                }
                if (data.GetDataPresent(DataFormats.FileDrop))
                {
                    string[] files = data.GetData(DataFormats.FileDrop) as string[];
                    if (files == null) return;
                    string chosen = null;
                    foreach (string f in files) if (ShortcutResolver.IsSupportedFile(f)) { chosen = f; break; }
                    if (chosen == null) { Status("仅支持拖入 .lnk / .exe 文件"); return; }
                    Candidate c = ShortcutResolver.ResolveFile(chosen);
                    if (c == null) { Status("无法解析该快捷方式（目标不存在）"); return; }
                    PlaceApp(c.Name, c.Target, cell, c.Source);
                }
            }
            catch (Exception ex)
            {
                Status("拖放出错：" + ex.Message);
            }
        }

        // ---------- 清理 ----------
        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                try { if (_timer != null) _timer.Dispose(); } catch { }
                foreach (Bitmap b in _iconCache.Values) { if (b != null) try { b.Dispose(); } catch { } }
                foreach (Bitmap b in _miniCache.Values) { if (b != null) try { b.Dispose(); } catch { } }
                _iconCache.Clear();
                _miniCache.Clear();
                try { if (_glyphBig != null) _glyphBig.Dispose(); } catch { }
                try { if (_glyphSmall != null) _glyphSmall.Dispose(); } catch { }
                _tp.Dispose();
            }
            base.Dispose(disposing);
        }
    }

    /// <summary>右键菜单的终端风渲染器。</summary>
    public class TerminalMenuRenderer : ToolStripProfessionalRenderer
    {
        protected override void OnRenderToolStripBackground(ToolStripRenderEventArgs e)
        {
            using (SolidBrush b = new SolidBrush(Theme.BG)) e.Graphics.FillRectangle(b, e.AffectedBounds);
        }

        protected override void OnRenderToolStripBorder(ToolStripRenderEventArgs e)
        {
            Rectangle r = e.AffectedBounds;
            using (Pen p = new Pen(Theme.MID, 1f))
                e.Graphics.DrawRectangle(p, r.X, r.Y, r.Width - 1, r.Height - 1);
        }

        protected override void OnRenderMenuItemBackground(ToolStripItemRenderEventArgs e)
        {
            Rectangle r = new Rectangle(Point.Empty, e.Item.Size);
            Color fill = e.Item.Selected && e.Item.Enabled ? Color.FromArgb(30, Theme.MID) : Theme.BG;
            using (SolidBrush b = new SolidBrush(fill)) e.Graphics.FillRectangle(b, r);
        }

        protected override void OnRenderItemText(ToolStripItemTextRenderEventArgs e)
        {
            e.TextColor = e.Item.Enabled ? Theme.BRIGHT : Theme.DIM;
            base.OnRenderItemText(e);
        }
    }
}
