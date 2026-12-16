using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.Windows.Forms;

namespace TerminalDeckConfig
{
    /// <summary>删除页面确认弹窗（终端风，按 mockups\ui_config.png 右侧样式）。</summary>
    public class ConfirmDialog : Form
    {
        const float LW = 480f, LH = 200f;
        readonly float _s;
        readonly TextPainter _tp = new TextPainter();
        bool _confirmed;
        int _hover; // 0 none, 1 cancel, 2 delete, 3 close

        public bool Confirmed { get { return _confirmed; } }

        public ConfirmDialog(float scale)
        {
            _s = scale <= 0 ? 1f : scale;
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            ShowInTaskbar = false;
            BackColor = Theme.BG;
            KeyPreview = true;
            ClientSize = new Size((int)Math.Round(LW * _s), (int)Math.Round(LH * _s));
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
        }

        RectangleF R(float x, float y, float w, float h) { return new RectangleF(x, y, w, h); }
        RectangleF BtnCancel { get { return R(162, 140, 140, 42); } }
        RectangleF BtnDelete { get { return R(316, 140, 140, 42); } }
        RectangleF BtnClose { get { return R(432, 12, 32, 30); } }

        static bool In(RectangleF r, float x, float y) { return x >= r.X && x <= r.Right && y >= r.Y && y <= r.Bottom; }

        int HitTest(float x, float y)
        {
            if (In(BtnDelete, x, y)) return 2;
            if (In(BtnCancel, x, y)) return 1;
            if (In(BtnClose, x, y)) return 3;
            return 0;
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.Clear(Theme.BG);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
            g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
            g.ScaleTransform(_s, _s);

            Draw.Frame(g, 0, 0, LW, LH, Theme.BRIGHT, 2);
            Draw.Corners(g, 0, 0, LW, LH, Theme.BRIGHT, 14, 2);

            // 标题
            Draw.TriRight(g, 24, 30, 6, Theme.BRIGHT);
            _tp.Draw(g, "删除页面", 38, 40, 17, Theme.BRIGHT, true, 0);

            // 关闭 X
            Draw.Frame(g, 432, 12, 32, 30, _hover == 3 ? Theme.BRIGHT : Theme.MID, 2);
            Draw.Line(g, 440, 19, 456, 35, Theme.BRIGHT, 3);
            Draw.Line(g, 440, 35, 456, 19, Theme.BRIGHT, 3);

            Draw.Line(g, 16, 56, LW - 16, 56, Theme.LINE, 1);

            _tp.Draw(g, "当前页面还有应用", 24, 102, 18, Theme.BRIGHT, true, 0);
            _tp.Draw(g, "是否删除页面？", 24, 132, 15, Theme.MID, false, 0);

            // 按钮：取消 / 删除
            if (_hover == 1)
            {
                using (SolidBrush b = new SolidBrush(Color.FromArgb(28, Theme.MID)))
                    g.FillRectangle(b, BtnCancel);
            }
            Draw.Frame(g, BtnCancel.X, BtnCancel.Y, BtnCancel.Width, BtnCancel.Height, _hover == 1 ? Theme.BRIGHT : Theme.MID, 2);
            _tp.Draw(g, "取消", BtnCancel.X + BtnCancel.Width / 2f, BtnCancel.Y + BtnCancel.Height / 2f + 6f, 16, Theme.BRIGHT, false, 1);

            if (_hover == 2)
            {
                using (SolidBrush b = new SolidBrush(Color.FromArgb(36, Theme.AMBER)))
                    g.FillRectangle(b, BtnDelete);
            }
            Draw.Frame(g, BtnDelete.X, BtnDelete.Y, BtnDelete.Width, BtnDelete.Height, Theme.AMBER, 2);
            _tp.Draw(g, "删除", BtnDelete.X + BtnDelete.Width / 2f, BtnDelete.Y + BtnDelete.Height / 2f + 6f, 16, Theme.AMBER, false, 1);
        }

        protected override void OnMouseMove(MouseEventArgs e)
        {
            base.OnMouseMove(e);
            int h = HitTest(e.X / _s, e.Y / _s);
            if (h != _hover) { _hover = h; Invalidate(); }
        }

        protected override void OnMouseLeave(EventArgs e)
        {
            base.OnMouseLeave(e);
            if (_hover != 0) { _hover = 0; Invalidate(); }
        }

        protected override void OnMouseClick(MouseEventArgs e)
        {
            base.OnMouseClick(e);
            if (e.Button != MouseButtons.Left) return;
            int h = HitTest(e.X / _s, e.Y / _s);
            if (h == 2) { _confirmed = true; DialogResult = DialogResult.OK; Close(); }
            else if (h == 1 || h == 3) { DialogResult = DialogResult.Cancel; Close(); }
        }

        protected override void OnKeyDown(KeyEventArgs e)
        {
            base.OnKeyDown(e);
            if (e.KeyCode == Keys.Escape) { DialogResult = DialogResult.Cancel; Close(); }
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing) _tp.Dispose();
            base.Dispose(disposing);
        }
    }
}
