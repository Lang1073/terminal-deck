using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;

namespace TerminalDeckConfig
{
    /// <summary>从 exe / lnk 提取大图标（256px，保留 alpha；失败逐级回退）。</summary>
    public static class IconExtractor
    {
        [StructLayout(LayoutKind.Sequential)]
        struct SHFILEINFO
        {
            public IntPtr hIcon;
            public int iIcon;
            public uint dwAttributes;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] public string szDisplayName;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 80)] public string szTypeName;
        }
        [StructLayout(LayoutKind.Sequential)]
        struct RECT { public int left, top, right, bottom; }

        [ComImport, Guid("46EB5926-582E-4017-9FDF-E8998DAA0950"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IImageList
        {
            [PreserveSig] int Add(IntPtr hbmImage, IntPtr hbmMask, out int pi);
            [PreserveSig] int ReplaceIcon(int i, IntPtr hicon, out int pi);
            [PreserveSig] int SetOverlayImage(int iImage, int iOverlay);
            [PreserveSig] int Replace(int i, IntPtr hbmImage, IntPtr hbmMask);
            [PreserveSig] int AddMasked(IntPtr hbmImage, int crMask, out int pi);
            [PreserveSig] int Draw(IntPtr pimldp);
            [PreserveSig] int Remove(int i);
            [PreserveSig] int GetIcon(int i, int flags, out IntPtr picon);
            [PreserveSig] int GetItemRect(int i, out RECT prc);
        }

        [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
        static extern IntPtr SHGetFileInfo(string pszPath, uint attrs, out SHFILEINFO psfi, uint cb, uint flags);
        [DllImport("shell32.dll")]
        static extern int SHGetImageList(int iImageList, ref Guid riid, [MarshalAs(UnmanagedType.Interface)] out IImageList ppv);
        [DllImport("user32.dll")] static extern bool DestroyIcon(IntPtr h);

        const uint SHGFI_SYSICONINDEX = 0x000000100;

        /// <summary>返回调用方负责释放的 Bitmap；全部失败返回 null。</summary>
        public static Bitmap Extract(string path)
        {
            if (string.IsNullOrEmpty(path)) return null;
            Bitmap bmp = null;
            int[] sizes = new int[] { 4, 2 }; // SHIL_JUMBO(256), SHIL_EXTRALARGE(48)
            foreach (int shil in sizes)
            {
                try
                {
                    SHFILEINFO sfi;
                    IntPtr r = SHGetFileInfo(path, 0, out sfi, (uint)Marshal.SizeOf(typeof(SHFILEINFO)), SHGFI_SYSICONINDEX);
                    if (r == IntPtr.Zero) continue;
                    Guid iid = new Guid("46EB5926-582E-4017-9FDF-E8998DAA0950");
                    IImageList list;
                    if (SHGetImageList(shil, ref iid, out list) != 0 || list == null) continue;
                    IntPtr hi;
                    if (list.GetIcon(sfi.iIcon, 1 /*ILD_TRANSPARENT*/, out hi) != 0 || hi == IntPtr.Zero) continue;
                    try
                    {
                        using (Icon ic = Icon.FromHandle(hi))
                        {
                            bmp = ic.ToBitmap();
                        }
                    }
                    finally
                    {
                        DestroyIcon(hi);
                    }
                    if (bmp != null && bmp.Width > 0 && bmp.Height > 0) return Normalize(bmp);
                    if (bmp != null) { bmp.Dispose(); bmp = null; }
                }
                catch { }
            }
            try
            {
                using (Icon ic = Icon.ExtractAssociatedIcon(path))
                {
                    if (ic != null) bmp = ic.ToBitmap();
                }
            }
            catch { bmp = null; }
            return bmp != null ? Normalize(bmp) : null;
        }

        /// <summary>裁剪到不透明内容包围盒并居中放到透明方画布（统一视觉大小，避免小图标缩成一点）。</summary>
        static Bitmap Normalize(Bitmap src)
        {
            int w = src.Width, h = src.Height;
            int minX = w, minY = h, maxX = -1, maxY = -1;
            try
            {
                BitmapData bd = src.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.ReadOnly, PixelFormat.Format32bppArgb);
                try
                {
                    byte[] buf = new byte[bd.Stride * h];
                    Marshal.Copy(bd.Scan0, buf, 0, buf.Length);
                    for (int y = 0; y < h; y++)
                    {
                        int off = y * bd.Stride;
                        for (int x = 0; x < w; x++)
                        {
                            if (buf[off + x * 4 + 3] > 8)
                            {
                                if (x < minX) minX = x;
                                if (x > maxX) maxX = x;
                                if (y < minY) minY = y;
                                if (y > maxY) maxY = y;
                            }
                        }
                    }
                }
                finally { src.UnlockBits(bd); }
            }
            catch { return src; }
            if (maxX < minX || maxY < minY) return src;
            int bw = maxX - minX + 1, bh = maxY - minY + 1;
            int side = (int)Math.Ceiling(Math.Max(bw, bh) * 1.08);
            if (side < 1) return src;
            if (side > 512) side = 512;
            Bitmap dst = new Bitmap(side, side, PixelFormat.Format32bppArgb);
            try
            {
                using (Graphics g = Graphics.FromImage(dst))
                {
                    g.Clear(Color.Transparent);
                    g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                    g.PixelOffsetMode = PixelOffsetMode.HighQuality;
                    g.SmoothingMode = SmoothingMode.HighQuality;
                    float dx = (side - bw) / 2f, dy = (side - bh) / 2f;
                    g.DrawImage(src, new RectangleF(dx, dy, bw, bh), new RectangleF(minX, minY, bw, bh), GraphicsUnit.Pixel);
                }
            }
            catch
            {
                dst.Dispose();
                return src;
            }
            src.Dispose();
            return dst;
        }
    }

    /// <summary>把任意图标转成终端绿单色（透明底）PNG 位图。</summary>
    public static class IconTinter
    {
        public static readonly Color Green = Color.FromArgb(86, 255, 138);
        public static readonly Color Bright = Color.FromArgb(176, 255, 200);

        /// <summary>输出 size×size、32bppARGB、透明底、RGB 恒为终端绿、alpha 由 原alpha×亮度 决定。</summary>
        public static Bitmap ToTerminalGreen(Bitmap source, int size)
        {
            if (source == null) throw new ArgumentNullException("source");
            Bitmap scaled = new Bitmap(size, size, PixelFormat.Format32bppArgb);
            try
            {
                using (Graphics g = Graphics.FromImage(scaled))
                {
                    g.Clear(Color.Transparent);
                    g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                    g.PixelOffsetMode = PixelOffsetMode.HighQuality;
                    g.SmoothingMode = SmoothingMode.HighQuality;
                    g.DrawImage(source, new Rectangle(0, 0, size, size));
                }
                ColorizeInPlace(scaled);
                Bitmap result = scaled;
                scaled = null;
                return result;
            }
            finally
            {
                if (scaled != null) scaled.Dispose();
            }
        }

        public static void ColorizeInPlace(Bitmap bmp)
        {
            int w = bmp.Width, h = bmp.Height;
            BitmapData bd = bmp.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.ReadWrite, PixelFormat.Format32bppArgb);
            try
            {
                int stride = bd.Stride;
                byte[] buf = new byte[stride * h];
                Marshal.Copy(bd.Scan0, buf, 0, buf.Length);
                int n = w * h;
                // 1) 统计原始 alpha 与亮度直方图
                int transparent = 0;
                int[] hist = new int[256];
                int covered = 0;
                byte[] alphas = new byte[n];
                byte[] lumas = new byte[n];
                for (int y = 0; y < h; y++)
                {
                    int off = y * stride;
                    for (int x = 0; x < w; x++)
                    {
                        int p = off + x * 4;
                        int b = buf[p], g = buf[p + 1], r = buf[p + 2], a = buf[p + 3];
                        int idx = y * w + x;
                        alphas[idx] = (byte)a;
                        if (a < 250) transparent++;
                        int l = (299 * r + 587 * g + 114 * b) / 1000;
                        lumas[idx] = (byte)l;
                        if (a >= 128) { hist[l]++; covered++; }
                    }
                }
                bool hasAlpha = transparent > (int)(n * 0.005); // 超过 0.5% 半透明/透明像素则信 alpha

                // 2) 不透明图标：用四角平均色做底色抠图
                int bgR = 0, bgG = 0, bgB = 0;
                if (!hasAlpha)
                {
                    int p3 = (h - 1) * stride + (w - 1) * 4;
                    bgB = (buf[0] + buf[3 * stride + 0] + buf[(h - 1) * stride + 0] + buf[p3 + 0]) / 4;
                    bgG = (buf[1] + buf[3 * stride + 1] + buf[(h - 1) * stride + 1] + buf[p3 + 1]) / 4;
                    bgR = (buf[2] + buf[3 * stride + 2] + buf[(h - 1) * stride + 2] + buf[p3 + 2]) / 4;
                }

                // 3) 亮度百分位（5% / 95%）
                int p05 = 0, p95 = 255;
                if (covered > 0)
                {
                    int cum = 0, targetLo = (int)(covered * 0.05), targetHi = (int)(covered * 0.95);
                    bool loFound = false;
                    for (int l = 0; l < 256; l++)
                    {
                        cum += hist[l];
                        if (!loFound && cum >= targetLo) { p05 = l; loFound = true; }
                        if (cum >= targetHi) { p95 = l; break; }
                    }
                }
                double range = p95 - p05;
                if (range < 16) { p05 = 0; p95 = 255; range = 255; }

                // 4) 重新着色：RGB 恒为终端绿，alpha = 原alpha × (0.26 + 0.74×归一化亮度)
                for (int y = 0; y < h; y++)
                {
                    int off = y * stride;
                    for (int x = 0; x < w; x++)
                    {
                        int p = off + x * 4;
                        int idx = y * w + x;
                        double a = alphas[idx] / 255.0;
                        if (!hasAlpha)
                        {
                            int db = Math.Abs(buf[p] - bgB);
                            int dg = Math.Abs(buf[p + 1] - bgG);
                            int dr = Math.Abs(buf[p + 2] - bgR);
                            int dist = Math.Max(db, Math.Max(dg, dr));
                            double da = (dist - 22.0) / 30.0;
                            if (da < 0) da = 0; if (da > 1) da = 1;
                            a = da;
                        }
                        double t = (lumas[idx] - p05) / range;
                        if (t < 0) t = 0; if (t > 1) t = 1;
                        t = Math.Pow(t, 0.85);
                        double ink = a * (0.26 + 0.74 * t);
                        int alphaOut = (int)Math.Round(ink * 255.0);
                        if (alphaOut < 0) alphaOut = 0; if (alphaOut > 255) alphaOut = 255;
                        buf[p] = 138; // B
                        buf[p + 1] = 255; // G
                        buf[p + 2] = 86; // R
                        buf[p + 3] = (byte)alphaOut;
                    }
                }
                Marshal.Copy(buf, 0, bd.Scan0, buf.Length);
            }
            finally
            {
                bmp.UnlockBits(bd);
            }
        }

        /// <summary>默认图标：终端窗口轮廓 + 提示符 &gt;_（透明底、终端绿线条）。</summary>
        public static Bitmap DefaultGlyph(int size)
        {
            Bitmap bmp = new Bitmap(size, size, PixelFormat.Format32bppArgb);
            using (Graphics g = Graphics.FromImage(bmp))
            {
                g.Clear(Color.Transparent);
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.PixelOffsetMode = PixelOffsetMode.HighQuality;
                float u = size / 128f;
                g.ScaleTransform(u, u);
                using (GraphicsPath path = RoundedRect(20, 24, 88, 80, 14))
                using (Pen pen = new Pen(Green, 8f))
                {
                    pen.LineJoin = LineJoin.Round;
                    g.DrawPath(pen, path);
                }
                using (Pen pen = new Pen(Green, 9f))
                {
                    pen.StartCap = LineCap.Round;
                    pen.EndCap = LineCap.Round;
                    pen.LineJoin = LineJoin.Round;
                    g.DrawLines(pen, new PointF[] { new PointF(40, 54), new PointF(55, 69), new PointF(40, 84) });
                    g.DrawLine(pen, 68, 86, 94, 86);
                }
            }
            return bmp;
        }

        public static GraphicsPath RoundedRect(float x, float y, float w, float h, float r)
        {
            GraphicsPath p = new GraphicsPath();
            float d = r * 2;
            p.AddArc(x, y, d, d, 180, 90);
            p.AddArc(x + w - d, y, d, d, 270, 90);
            p.AddArc(x + w - d, y + h - d, d, d, 0, 90);
            p.AddArc(x, y + h - d, d, d, 90, 90);
            p.CloseFigure();
            return p;
        }
    }

    /// <summary>图标文件管理：icons\ 下按 path 的 hash 命名；也负责清理不再被引用的旧图标。</summary>
    public class IconStore
    {
        public string PcDir;
        public string IconsDir;
        readonly object _lock = new object();

        public IconStore(string pcDir)
        {
            PcDir = Path.GetFullPath(pcDir);
            IconsDir = Path.Combine(PcDir, "icons");
        }

        public static string HashPath(string path)
        {
            string key = (path ?? "").Trim().ToLowerInvariant();
            using (SHA1 sha = SHA1.Create())
            {
                byte[] h = sha.ComputeHash(Encoding.UTF8.GetBytes(key));
                StringBuilder sb = new StringBuilder();
                for (int i = 0; i < 8; i++) sb.Append(h[i].ToString("x2"));
                return sb.ToString();
            }
        }

        public string AbsolutePath(string rel)
        {
            string r = (rel ?? "").Replace('/', '\\').TrimStart('\\');
            return Path.Combine(PcDir, r);
        }

        /// <summary>确保格子对应图标存在，返回相对 pc\ 的路径（icons\xxx.png）。</summary>
        public string EnsureIcon(string iconSourcePath, string launchPath, string name)
        {
            lock (_lock)
            {
                string rel = "icons/" + HashPath(launchPath) + ".png";
                string full = AbsolutePath(rel);
                if (File.Exists(full)) return rel;
                Directory.CreateDirectory(IconsDir);
                Bitmap src = null;
                try
                {
                    try { src = IconExtractor.Extract(iconSourcePath); }
                    catch { src = null; }
                    if (src == null && !string.Equals(iconSourcePath, launchPath, StringComparison.OrdinalIgnoreCase))
                    {
                        try { src = IconExtractor.Extract(launchPath); } catch { src = null; }
                    }
                    Bitmap green;
                    if (src != null) green = IconTinter.ToTerminalGreen(src, 128);
                    else green = IconTinter.DefaultGlyph(128);
                    SavePngAtomic(green, full);
                    return rel;
                }
                catch
                {
                    try
                    {
                        using (Bitmap glyph = IconTinter.DefaultGlyph(128)) SavePngAtomic(glyph, full);
                    }
                    catch { }
                    return rel;
                }
                finally
                {
                    if (src != null) src.Dispose();
                }
            }
        }

        static void SavePngAtomic(Bitmap bmp, string full)
        {
            using (bmp)
            {
                string tmp = full + ".tmp-" + Guid.NewGuid().ToString("N").Substring(0, 6);
                try
                {
                    bmp.Save(tmp, ImageFormat.Png);
                    if (File.Exists(full)) File.Delete(full);
                    File.Move(tmp, full);
                }
                catch
                {
                    try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
                    // 最后退路：直接写
                    bmp.Save(full, ImageFormat.Png);
                }
            }
        }

        /// <summary>加载图标到独立的内存 Bitmap（复制像素、不锁定文件），失败返回 null。</summary>
        public static Bitmap LoadBitmap(string pcDir, string rel)
        {
            try
            {
                if (string.IsNullOrEmpty(rel)) return null;
                string full = Path.Combine(Path.GetFullPath(pcDir), rel.Replace('/', '\\'));
                if (!File.Exists(full)) return null;
                using (FileStream fs = new FileStream(full, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                using (Bitmap tmp = new Bitmap(fs))
                {
                    Bitmap copy = new Bitmap(tmp.Width, tmp.Height, PixelFormat.Format32bppArgb);
                    using (Graphics g = Graphics.FromImage(copy))
                    {
                        g.CompositingMode = CompositingMode.SourceCopy;
                        g.DrawImage(tmp, new Rectangle(0, 0, tmp.Width, tmp.Height));
                    }
                    return copy;
                }
            }
            catch { return null; }
        }

        /// <summary>删除 icons\ 下不再被 config 引用的 png，返回删除数量。</summary>
        public int DeleteUnused(AppConfig cfg)
        {
            lock (_lock)
            {
                try
                {
                    if (!Directory.Exists(IconsDir)) return 0;
                    HashSet<string> used = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    if (cfg != null && cfg.Pages != null)
                    {
                        foreach (List<AppCell> page in cfg.Pages)
                        {
                            if (page == null) continue;
                            foreach (AppCell c in page)
                            {
                                if (c == null || string.IsNullOrEmpty(c.Icon)) continue;
                                string r = c.Icon.Replace('/', '\\').TrimStart('\\').ToLowerInvariant();
                                used.Add(r);
                            }
                        }
                    }
                    int deleted = 0;
                    foreach (string f in Directory.GetFiles(IconsDir, "*.png"))
                    {
                        string name = "icons\\" + Path.GetFileName(f).ToLowerInvariant();
                        if (used.Contains(name)) continue;
                        try { File.Delete(f); deleted++; } catch { }
                    }
                    return deleted;
                }
                catch { return 0; }
            }
        }
    }
}
