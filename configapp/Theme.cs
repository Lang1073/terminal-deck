using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;

namespace TerminalDeckConfig
{
    /// <summary>配色（与 mockups\ui_preview.py 一致）。</summary>
    public static class Theme
    {
        public static readonly Color BG = Color.FromArgb(4, 11, 7);
        public static readonly Color GREEN = Color.FromArgb(86, 255, 138);
        public static readonly Color BRIGHT = Color.FromArgb(176, 255, 200);
        public static readonly Color MID = Color.FromArgb(46, 168, 92);
        public static readonly Color DIM = Color.FromArgb(22, 72, 42);
        public static readonly Color LINE = Color.FromArgb(26, 86, 48);
        public static readonly Color AMBER = Color.FromArgb(255, 180, 90);
    }

    /// <summary>
    /// 终端风文字绘制：CJK 用微软雅黑（0.92 倍字号），ASCII 用 Consolas，逐字符混排；
    /// 坐标 (x, y) 中 y 为基线，与 mockup 脚本的 draw_text 语义一致。
    /// </summary>
    public class TextPainter : IDisposable
    {
        readonly Dictionary<string, Font> _fonts = new Dictionary<string, Font>();
        readonly Dictionary<string, float> _widths = new Dictionary<string, float>();
        readonly Dictionary<string, float> _ascents = new Dictionary<string, float>();
        readonly StringFormat _fmt;

        public TextPainter()
        {
            _fmt = (StringFormat)StringFormat.GenericTypographic.Clone();
            _fmt.FormatFlags |= StringFormatFlags.MeasureTrailingSpaces | StringFormatFlags.NoWrap;
        }

        public void Dispose()
        {
            foreach (Font f in _fonts.Values) f.Dispose();
            _fonts.Clear();
            _fmt.Dispose();
        }

        static bool IsCjk(char ch)
        {
            int o = (int)ch;
            return o > 0x2E7F || (o >= 0x3000 && o <= 0x30FF) || (o >= 0xFF00 && o <= 0xFFEF);
        }

        Font GetFont(float size, bool bold, bool cjk, out float px, out float ascent)
        {
            px = cjk ? size * 0.92f : size;
            string key = (cjk ? "Y" : "C") + (bold ? "B" : "R") + "|" + px.ToString("0.0", System.Globalization.CultureInfo.InvariantCulture);
            Font f;
            if (!_fonts.TryGetValue(key, out f))
            {
                FontStyle st = bold ? FontStyle.Bold : FontStyle.Regular;
                try
                {
                    f = new Font(cjk ? "Microsoft YaHei" : "Consolas", px, st, GraphicsUnit.Pixel);
                    if (string.Equals(f.Name, "Microsoft Sans Serif", StringComparison.OrdinalIgnoreCase))
                    {
                        // 字体缺失时回退
                        f.Dispose();
                        f = new Font(FontFamily.GenericSansSerif, px, st, GraphicsUnit.Pixel);
                    }
                }
                catch
                {
                    f = new Font(FontFamily.GenericSansSerif, px, st, GraphicsUnit.Pixel);
                }
                _fonts[key] = f;
            }
            if (!_ascents.TryGetValue(key, out ascent))
            {
                FontFamily fam = f.FontFamily;
                ascent = f.Size * (float)fam.GetCellAscent(f.Style) / (float)fam.GetEmHeight(f.Style) - 1.0f;
                _ascents[key] = ascent;
            }
            return f;
        }

        float CharWidth(Graphics g, char ch, Font f, string key)
        {
            if (ch == '\t') ch = ' ';
            string k = key + "|" + ch;
            float w;
            if (!_widths.TryGetValue(k, out w))
            {
                w = g.MeasureString(ch.ToString(), f, 1000, _fmt).Width;
                if (w <= 0.01f && ch != ' ') w = f.Size * 0.55f;
                _widths[k] = w;
            }
            return w;
        }

        public float Measure(Graphics g, string text, float size, bool bold)
        {
            if (string.IsNullOrEmpty(text)) return 0f;
            float total = 0f;
            foreach (char ch in text)
            {
                bool cjk = IsCjk(ch);
                float px, asc;
                Font f = GetFont(size, bold, cjk, out px, out asc);
                total += CharWidth(g, ch, f, (cjk ? "Y" : "C") + (bold ? "B" : "R") + "|" + px.ToString("0.0", System.Globalization.CultureInfo.InvariantCulture));
            }
            return total;
        }

        /// <summary>anchor: 0=左对齐，1=居中，2=右对齐（x 为锚点）。返回文字宽度。</summary>
        public float Draw(Graphics g, string text, float x, float baselineY, float size, Color color, bool bold, int anchor)
        {
            if (string.IsNullOrEmpty(text)) return 0f;
            float width = Measure(g, text, size, bold);
            float cx = x;
            if (anchor == 1) cx = x - width / 2f;
            else if (anchor == 2) cx = x - width;
            float startX = cx;
            using (SolidBrush br = new SolidBrush(color))
            {
                foreach (char ch in text)
                {
                    bool cjk = IsCjk(ch);
                    float px, asc;
                    Font f = GetFont(size, bold, cjk, out px, out asc);
                    string key = (cjk ? "Y" : "C") + (bold ? "B" : "R") + "|" + px.ToString("0.0", System.Globalization.CultureInfo.InvariantCulture);
                    float cw = CharWidth(g, ch, f, key);
                    if (ch != ' ' && ch != '\t')
                        g.DrawString(ch.ToString(), f, br, new PointF(cx, baselineY - asc), _fmt);
                    cx += cw;
                }
            }
            return cx - startX;
        }

        /// <summary>按最大宽度截断并加 “…”。</summary>
        public string Ellipsize(Graphics g, string text, float size, bool bold, float maxWidth, out float outWidth)
        {
            outWidth = 0f;
            if (string.IsNullOrEmpty(text)) return "";
            float w = Measure(g, text, size, bold);
            if (w <= maxWidth) { outWidth = w; return text; }
            const string ell = "…";
            float ew = Measure(g, ell, size, bold);
            float acc = 0f;
            int cut = 0;
            foreach (char ch in text)
            {
                bool cjk = IsCjk(ch);
                float px, asc;
                Font f = GetFont(size, bold, cjk, out px, out asc);
                float cw = CharWidth(g, ch, f, (cjk ? "Y" : "C") + (bold ? "B" : "R") + "|" + px.ToString("0.0", System.Globalization.CultureInfo.InvariantCulture));
                if (acc + cw + ew > maxWidth) break;
                acc += cw;
                cut++;
            }
            string res = text.Substring(0, cut) + ell;
            outWidth = acc + ew;
            return res;
        }
    }

    /// <summary>常用绘图辅助。</summary>
    public static class Draw
    {
        public static void Line(Graphics g, float x0, float y0, float x1, float y1, Color c, float w)
        {
            using (Pen p = new Pen(c, w)) g.DrawLine(p, x0, y0, x1, y1);
        }

        public static void Frame(Graphics g, float x, float y, float w, float h, Color c, float pw)
        {
            using (Pen p = new Pen(c, pw)) g.DrawRectangle(p, x, y, w, h);
        }

        /// <summary>四角装饰线（左上、右下各 14 逻辑像素）。</summary>
        public static void Corners(Graphics g, float x, float y, float w, float h, Color c, float len, float pw)
        {
            using (Pen p = new Pen(c, pw))
            {
                g.DrawLine(p, x, y, x + len, y);
                g.DrawLine(p, x, y, x, y + len);
                g.DrawLine(p, x + w, y + h, x + w - len, y + h);
                g.DrawLine(p, x + w, y + h, x + w, y + h - len);
            }
        }

        /// <summary>实心右向小三角（标题前的 ▸，避免字体缺字）。</summary>
        public static void TriRight(Graphics g, float x, float cy, float half, Color c)
        {
            PointF[] pts = new PointF[] { new PointF(x, cy - half), new PointF(x + half * 1.35f, cy), new PointF(x, cy + half) };
            using (SolidBrush b = new SolidBrush(c)) g.FillPolygon(b, pts);
        }

        public static void TriLeft(Graphics g, float x, float cy, float half, Color c)
        {
            PointF[] pts = new PointF[] { new PointF(x, cy - half), new PointF(x - half * 1.35f, cy), new PointF(x, cy + half) };
            using (SolidBrush b = new SolidBrush(c)) g.FillPolygon(b, pts);
        }

        public static void TriDown(Graphics g, float cx, float y, float half, Color c)
        {
            PointF[] pts = new PointF[] { new PointF(cx - half, y), new PointF(cx + half, y), new PointF(cx, y + half * 1.2f) };
            using (SolidBrush b = new SolidBrush(c)) g.FillPolygon(b, pts);
        }

        public static void TriUp(Graphics g, float cx, float y, float half, Color c)
        {
            PointF[] pts = new PointF[] { new PointF(cx - half, y), new PointF(cx + half, y), new PointF(cx, y - half * 1.2f) };
            using (SolidBrush b = new SolidBrush(c)) g.FillPolygon(b, pts);
        }
    }
}
