using System;
using System.Drawing;
using System.Windows.Forms;

namespace TerminalDeckConfig
{
    /// <summary>带占位符的无边框 TextBox（占位符在 WM_PAINT 后自绘，不依赖系统 cue banner）。</summary>
    public class PlaceholderTextBox : TextBox
    {
        public string Placeholder = "";
        public Color PlaceholderColor = Color.FromArgb(22, 72, 42);
        const int WM_PAINT = 0x000F;

        public PlaceholderTextBox()
        {
            BorderStyle = BorderStyle.None;
            AutoSize = false;
            Multiline = false;
            AcceptsReturn = false;
            ShortcutsEnabled = true;
        }

        protected override void WndProc(ref Message m)
        {
            base.WndProc(ref m);
            if (m.Msg == WM_PAINT && string.IsNullOrEmpty(Text) && !string.IsNullOrEmpty(Placeholder))
            {
                using (Graphics g = CreateGraphics())
                using (SolidBrush br = new SolidBrush(PlaceholderColor))
                using (StringFormat sf = (StringFormat)StringFormat.GenericTypographic.Clone())
                {
                    sf.FormatFlags |= StringFormatFlags.NoWrap;
                    g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
                    float y = Math.Max(0f, (ClientSize.Height - Font.GetHeight(g)) / 2f) - 1f;
                    g.DrawString(Placeholder, Font, br, new PointF(3f, y), sf);
                }
            }
        }
    }
}
