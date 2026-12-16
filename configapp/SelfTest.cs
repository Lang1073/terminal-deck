using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;

namespace TerminalDeckConfig
{
    /// <summary>离线自测（不依赖手机 / daemon；只写临时目录）。</summary>
    public static class SelfTest
    {
        [DllImport("kernel32.dll")] static extern bool AttachConsole(int dwProcessId);

        static StringBuilder _log;
        static int _pass, _fail;

        static void Check(string name, bool ok, string detail = "")
        {
            if (ok) _pass++; else _fail++;
            _log.Append(ok ? "[PASS] " : "[FAIL] ").Append(name);
            if (!string.IsNullOrEmpty(detail)) _log.Append("  -- ").Append(detail);
            _log.Append("\r\n");
        }

        public static int Run(string logPath)
        {
            _log = new StringBuilder();
            _pass = 0; _fail = 0;
            // 临时目录优先放在 exe 同目录（部分受限环境进程无权写系统 TEMP），失败再回退系统 TEMP
            string tmp = null;
            string[] bases = new string[] { Path.GetDirectoryName(Application.ExecutablePath), Path.GetTempPath() };
            foreach (string b in bases)
            {
                try
                {
                    string cand = Path.Combine(b, "tdconfig_selftest_" + Guid.NewGuid().ToString("N").Substring(0, 8));
                    Directory.CreateDirectory(cand);
                    tmp = cand;
                    break;
                }
                catch { }
            }
            if (tmp == null) tmp = Path.Combine(Path.GetTempPath(), "tdconfig_selftest_" + Guid.NewGuid().ToString("N").Substring(0, 8));
            string pc = Path.Combine(tmp, "pc");
            try { Directory.CreateDirectory(pc); }
            catch (Exception ex)
            {
                try
                {
                    string crashLog = !string.IsNullOrEmpty(logPath) ? logPath : Path.Combine(Path.GetDirectoryName(Application.ExecutablePath), "selftest.log");
                    File.WriteAllText(crashLog, "[FAIL] 无法创建自测临时目录: " + ex.Message + "\r\n", new UTF8Encoding(false));
                }
                catch { }
                return 1;
            }
            try
            {
                string notepad = Environment.ExpandEnvironmentVariables(@"%SystemRoot%\System32\notepad.exe");
                Check("环境: notepad.exe 存在", File.Exists(notepad), notepad);

                // ---------- T1 新建默认配置 ----------
                ConfigStore st = new ConfigStore(pc);
                AppConfig cfg = st.Load();
                bool ok1 = File.Exists(st.ConfigPath) && cfg != null && cfg.Rev == 1 && cfg.Pages != null
                    && cfg.Pages.Count == 1 && cfg.Pages[0].Count == 8;
                if (ok1) foreach (AppCell c in cfg.Pages[0]) if (c != null) ok1 = false;
                Check("T1 文件不存在时新建 config.json：1 页空页、rev=1", ok1, "rev=" + (cfg != null ? cfg.Rev : -1) + " pages=" + (cfg != null && cfg.Pages != null ? cfg.Pages.Count : -1));

                // ---------- T2 JSON 结构 / 无 BOM ----------
                byte[] bytes = File.ReadAllBytes(st.ConfigPath);
                bool noBom = !(bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF);
                string raw = new UTF8Encoding(false).GetString(bytes);
                Dictionary<string, object> root = Json.Parse(raw) as Dictionary<string, object>;
                bool ok2 = noBom && root != null && root.ContainsKey("rev") && root.ContainsKey("pages");
                if (ok2)
                {
                    List<object> pages = root["pages"] as List<object>;
                    ok2 = pages != null && pages.Count == 1 && (pages[0] as List<object>) != null && ((List<object>)pages[0]).Count == 8 && ((List<object>)pages[0])[0] == null;
                    ok2 = ok2 && Convert.ToInt64(root["rev"], CultureInfo.InvariantCulture) == 1;
                }
                Check("T2 JSON 为无 BOM UTF-8，结构 {\"rev\":1,\"pages\":[[null×8]]}", ok2);

                // ---------- T3 保存 rev 自增 + 往返（含中文/引号/反斜杠） ----------
                string weird = "记事本 测试 \"x\" \\ y";
                cfg.Pages[0][2] = new AppCell { Name = weird, Path = notepad, Icon = "icons/test.png" };
                st.Save(cfg);
                bool ok3a = cfg.Rev == 2;
                AppConfig re = st.Load();
                bool ok3 = ok3a && re.Rev == 2 && re.Pages.Count == 1 && re.Pages[0][2] != null
                    && re.Pages[0][2].Name == weird && re.Pages[0][2].Path == notepad
                    && re.Pages[0][2].Icon == "icons/test.png" && re.Pages[0][1] == null && re.Pages[0][7] == null;
                Check("T3 保存 rev 自增（1→2）且字段往返一致（含转义字符）", ok3, "rev=" + re.Rev);

                // ---------- T4 加页 / 删页 / 至少一页 ----------
                int np = ConfigLogic.AddPage(cfg);
                bool ok4 = np == 1 && cfg.Pages.Count == 2;
                st.Save(cfg); // rev 3
                ok4 = ok4 && cfg.Rev == 3 && ConfigLogic.PageHasApps(cfg.Pages[0]) && !ConfigLogic.PageHasApps(cfg.Pages[1]);
                ok4 = ok4 && ConfigLogic.FirstEmptySlot(cfg.Pages[0]) == 0 && ConfigLogic.FirstEmptySlot(cfg.Pages[1]) == 0;
                int keep = ConfigLogic.DeletePage(cfg, 0); // 删除第 1 页（有应用），剩下 1 页
                ok4 = ok4 && keep == 0 && cfg.Pages.Count == 1;
                st.Save(cfg); // rev 4
                re = st.Load();
                ok4 = ok4 && re.Rev == 4 && re.Pages.Count == 1;
                AppConfig single = AppConfig.CreateDefault();
                ok4 = ok4 && !ConfigLogic.CanDeletePage(single, 0) && ConfigLogic.DeletePage(single, 0) == -1 && single.Pages.Count == 1;
                Check("T4 加页/删页逻辑 + 至少保留 1 页 + 删页后 rev 递增", ok4);
                Check("T4b 保存后不残留临时文件", Directory.GetFiles(pc, "config.json.tmp-*").Length == 0);

                // ---------- T5 MoveOrSwap 不自动补位/排序 ----------
                List<AppCell> pg = AppConfig.NewPage();
                AppCell A = new AppCell { Name = "A", Path = "C:\\A.exe", Icon = "icons/a.png" };
                AppCell B = new AppCell { Name = "B", Path = "C:\\B.exe", Icon = "icons/b.png" };
                pg[0] = A; pg[1] = B;
                ConfigLogic.MoveOrSwap(pg, 0, 3);
                bool ok5 = pg[0] == null && pg[1] == B && pg[3] == A;
                ConfigLogic.MoveOrSwap(pg, 1, 3); // 都有应用 → 交换
                ok5 = ok5 && pg[1] == A && pg[3] == B;
                ConfigLogic.MoveOrSwap(pg, 0, 1); // 从空格拖 → 不变
                ok5 = ok5 && pg[0] == null && pg[1] == A && pg[3] == B;
                Check("T5 格子移动/替换：只动目标槽，不补位不排序", ok5);

                // ---------- T6 损坏配置恢复 ----------
                string pc2 = Path.Combine(tmp, "pc2");
                Directory.CreateDirectory(pc2);
                string badPath = Path.Combine(pc2, "config.json");
                File.WriteAllText(badPath, "{ this is broken", new UTF8Encoding(false));
                ConfigStore st2 = new ConfigStore(pc2);
                AppConfig rec = null;
                bool threw = false;
                try { st2.Load(); }
                catch (ConfigCorruptException ex) { threw = true; rec = ex.Recovered; }
                bool ok6 = threw && rec != null && rec.Pages.Count == 1 && rec.Pages[0].Count == 8;
                string[] baks = Directory.GetFiles(pc2, "config.json.corrupt-*");
                ok6 = ok6 && baks.Length == 1;
                AppConfig rec2 = st2.Load();
                ok6 = ok6 && rec2.Rev == 1 && rec2.Pages.Count == 1;
                Check("T6 损坏 JSON 自动备份并重建默认配置", ok6);

                // ---------- T7 兼容已有 config（缺省字段/多余槽位/多页） ----------
                string pc3 = Path.Combine(tmp, "pc3");
                Directory.CreateDirectory(pc3);
                File.WriteAllText(Path.Combine(pc3, "config.json"),
                    "{\"rev\":7,\"pages\":[[{\"name\":\"A\",\"path\":\"C:\\\\a.exe\",\"icon\":\"icons/a.png\"}],[]]}", new UTF8Encoding(false));
                ConfigStore st3 = new ConfigStore(pc3);
                AppConfig c3 = st3.Load();
                bool ok7 = c3.Rev == 7 && c3.Pages.Count == 2 && c3.Pages[0].Count == 8 && c3.Pages[1].Count == 8
                    && c3.Pages[0][0] != null && c3.Pages[0][0].Name == "A" && c3.Pages[0][1] == null && c3.Pages[1][0] == null;
                st3.Save(c3);
                ok7 = ok7 && c3.Rev == 8 && st3.Load().Rev == 8;
                Check("T7 读取已有 config：补齐每页 8 槽、保留多页/rev，保存后 rev+1", ok7);

                // ---------- T8 图标：提取 + 终端绿转换 + 落盘 ----------
                IconStore icons = new IconStore(pc);
                string rel = icons.EnsureIcon(notepad, notepad, "记事本");
                string abs = icons.AbsolutePath(rel);
                bool ok8 = rel.StartsWith("icons/", StringComparison.Ordinal) && rel.EndsWith(".png", StringComparison.OrdinalIgnoreCase) && File.Exists(abs);
                string relDup = icons.EnsureIcon(notepad, notepad, "记事本");
                ok8 = ok8 && relDup == rel;
                int w = 0, h = 0, transparent = 0, greenPx = 0, otherColor = 0, semi = 0, opaque = 0;
                string colorSample = "";
                if (ok8)
                {
                    using (Bitmap bmp = IconStore.LoadBitmap(pc, rel))
                    {
                        if (bmp == null) ok8 = false;
                        else
                        {
                            w = bmp.Width; h = bmp.Height;
                            ok8 = ok8 && bmp.PixelFormat == PixelFormat.Format32bppArgb;
                            BitmapData bd = bmp.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.ReadOnly, PixelFormat.Format32bppArgb);
                            try
                            {
                                byte[] buf = new byte[bd.Stride * h];
                                Marshal.Copy(bd.Scan0, buf, 0, buf.Length);
                                for (int y = 0; y < h; y++)
                                {
                                    int off = y * bd.Stride;
                                    for (int x = 0; x < w; x++)
                                    {
                                        int p = off + x * 4;
                                        int b = buf[p], g = buf[p + 1], r = buf[p + 2], a = buf[p + 3];
                                        if (a == 0) transparent++;
                                        else if (a < 250) semi++;
                                        else opaque++;
                                        if (a > 0)
                                        {
                                            // GDI+ 以预乘 alpha 存 PNG，低 alpha 像素反预乘会有取整误差：
                                            // alpha>=128 要求 RGB 精确等于终端绿（±2），低 alpha 只要求仍是绿色系。
                                            bool strict = Math.Abs(r - 86) <= 2 && g >= 253 && Math.Abs(b - 138) <= 2;
                                            bool greenish = g >= r && g >= b && g >= 200;
                                            if ((a >= 128 && strict) || (a < 128 && greenish)) greenPx++;
                                            else
                                            {
                                                if (otherColor < 3) colorSample += string.Format("[r={0},g={1},b={2},a={3}] ", r, g, b, a);
                                                otherColor++;
                                            }
                                        }
                                    }
                                }
                            }
                            finally { bmp.UnlockBits(bd); }
                        }
                    }
                }
                ok8 = ok8 && w == 128 && h == 128 && greenPx > 500 && transparent > 100 && otherColor == 0;
                Check("T8 图标：提取 notepad → 128×128 透明底终端绿 PNG（RGB 恒为 86,255,138）", ok8,
                    string.Format("size={0}x{1} transparent={2} semi={3} opaque={4} green={5} otherColor={6} {7}", w, h, transparent, semi, opaque, greenPx, otherColor, colorSample));

                // T8b 默认图标
                bool ok8b = false;
                string glyphInfo = "";
                using (Bitmap gb = IconTinter.DefaultGlyph(128))
                {
                    int gtr = 0, ggreen = 0;
                    for (int y = 0; y < gb.Height; y++)
                        for (int x = 0; x < gb.Width; x++)
                        {
                            Color c = gb.GetPixel(x, y);
                            if (c.A == 0) gtr++;
                            else if (c.A > 200 && Math.Abs(c.R - 86) <= 1 && Math.Abs(c.G - 255) <= 1 && Math.Abs(c.B - 138) <= 1) ggreen++;
                        }
                    ok8b = gb.Width == 128 && gb.Height == 128 && gtr > 5000 && ggreen > 300;
                    glyphInfo = "transparent=" + gtr + " greenOpaque=" + ggreen;
                    gb.Save(Path.Combine(tmp, "default_glyph.png"), ImageFormat.Png);
                }
                Check("T8b 默认绿色图标（终端窗口 >_）可生成", ok8b, glyphInfo);

                // T8c 提取失败回退默认图标
                string fake = Path.Combine(tmp, "no_such_app.exe");
                string relFake = icons.EnsureIcon(fake, fake, "fake");
                bool ok8c = File.Exists(icons.AbsolutePath(relFake));
                Check("T8c 提取失败时回退默认绿色图标并保存", ok8c, relFake);

                // T8d 不透明图标抠图路径（无 alpha 的位图也能转换）
                bool ok8d = false;
                using (Bitmap srcOpaque = new Bitmap(64, 64, PixelFormat.Format32bppArgb))
                {
                    using (Graphics g = Graphics.FromImage(srcOpaque))
                    {
                        g.Clear(Color.FromArgb(255, 240, 240, 240));
                        using (SolidBrush b = new SolidBrush(Color.FromArgb(255, 30, 30, 120))) g.FillRectangle(b, 16, 16, 32, 32);
                    }
                    using (Bitmap green = IconTinter.ToTerminalGreen(srcOpaque, 64))
                    {
                        int tr = 0, col = 0;
                        for (int y = 0; y < 64; y++)
                            for (int x = 0; x < 64; x++)
                            {
                                Color c = green.GetPixel(x, y);
                                if (c.A == 0) tr++;
                                if (c.A > 0 && Math.Abs(c.R - 86) <= 1 && Math.Abs(c.G - 255) <= 1 && Math.Abs(c.B - 138) <= 1) col++;
                            }
                        ok8d = tr > 200 && col > 200;
                    }
                }
                Check("T8d 无 alpha 的不透明图标按底色抠图并转绿", ok8d);

                // ---------- T9 清理未引用图标 ----------
                File.WriteAllBytes(Path.Combine(icons.IconsDir, "stray_icon.png"), new byte[] { 1, 2, 3 });
                AppConfig cfg9 = AppConfig.CreateDefault();
                cfg9.Pages[0][0] = new AppCell { Name = "记事本", Path = notepad, Icon = rel };
                int delCount = icons.DeleteUnused(cfg9);
                bool ok9 = !File.Exists(Path.Combine(icons.IconsDir, "stray_icon.png")) && File.Exists(abs) && delCount >= 1;
                Check("T9 icons\\ 清理：删除未引用 PNG，保留在用图标", ok9, "deleted=" + delCount);

                // ---------- T10 .lnk 解析 ----------
                string lnk = Path.Combine(tmp, "记事本 测试 - 快捷方式.lnk");
                CreateShortcut(lnk, notepad);
                string resolved = ShortcutResolver.Resolve(lnk);
                Candidate lc = ShortcutResolver.ResolveFile(lnk);
                bool ok10 = string.Equals(resolved, notepad, StringComparison.OrdinalIgnoreCase)
                    && lc != null && lc.Name == "记事本 测试" && string.Equals(lc.Target, notepad, StringComparison.OrdinalIgnoreCase) && lc.Source == lnk;
                ok10 = ok10 && ShortcutResolver.ResolveFile(Path.Combine(tmp, "x.txt")) == null;
                Check("T10 .lnk 解析目标 + 名称清理 + 不支持扩展名拒绝", ok10, "resolved=" + resolved + " name=" + (lc != null ? lc.Name : "null"));

                // ---------- T11 扫描开始菜单/桌面（只读） ----------
                List<Candidate> cands = null;
                string scanErr = null;
                try { cands = CandidateScanner.Scan(); }
                catch (Exception ex) { scanErr = ex.Message; }
                bool ok11 = cands != null && cands.Count > 0 && scanErr == null;
                int badTarget = 0, dup = 0;
                if (cands != null)
                {
                    HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    foreach (Candidate c in cands)
                    {
                        if (string.IsNullOrEmpty(c.Target) || !File.Exists(c.Target)) badTarget++;
                        if (!seen.Add(c.Target)) dup++;
                    }
                    ok11 = ok11 && badTarget == 0 && dup == 0;
                }
                Check("T11 扫描开始菜单/桌面快捷方式：目标均存在、无重复、不写系统位置", ok11,
                    "count=" + (cands != null ? cands.Count : -1) + " badTarget=" + badTarget + " dup=" + dup + (scanErr != null ? " err=" + scanErr : ""));
                if (cands != null && cands.Count > 0)
                {
                    StringBuilder sample = new StringBuilder();
                    for (int i = 0; i < cands.Count && i < 5; i++) sample.Append(i == 0 ? "" : " | ").Append(cands[i].Name);
                    _log.Append("       样例: ").Append(sample).Append("\r\n");
                }

                // ---------- T12 搜索过滤（不区分大小写，匹配名称/路径） ----------
                List<Candidate> testList = new List<Candidate>();
                testList.Add(new Candidate { Name = "Chrome", Target = "C:\\Program Files\\Google\\Chrome\\chrome.exe", Source = "x" });
                testList.Add(new Candidate { Name = "记事本", Target = "C:\\Windows\\System32\\notepad.exe", Source = "y" });
                bool ok12 = CandidateScanner.Filter(testList, "CHRO").Count == 1
                    && CandidateScanner.Filter(testList, "chro").Count == 1
                    && CandidateScanner.Filter(testList, "system32").Count == 1
                    && CandidateScanner.Filter(testList, "记事").Count == 1
                    && CandidateScanner.Filter(testList, "").Count == 2
                    && CandidateScanner.Filter(testList, "zzzz").Count == 0;
                Check("T12 候选过滤：不区分大小写，匹配名称或路径", ok12);

                // ---------- T13 图标 hash 文件名 ----------
                string relA = "icons/" + IconStore.HashPath("C:\\Windows\\System32\\notepad.exe") + ".png";
                string relB = "icons/" + IconStore.HashPath("c:\\windows\\system32\\NOTEPAD.EXE") + ".png";
                bool ok13 = relA == relB && relA.Length == "icons/".Length + 16 + 4;
                Check("T13 图标文件名按 path hash，大小写不同视为同一图标", ok13, relA);
            }
            catch (Exception ex)
            {
                _fail++;
                _log.Append("[FAIL] 自测过程异常: ").Append(ex.ToString()).Append("\r\n");
            }
            finally
            {
                try { Directory.Delete(tmp, true); } catch { }
            }

            _log.Append("\r\n结果: ").Append(_pass).Append(" 通过, ").Append(_fail).Append(" 失败\r\n");
            string text = _log.ToString();

            // 写日志文件（默认 exe 同目录 selftest.log）
            string defaultLog = Path.Combine(Path.GetDirectoryName(Application.ExecutablePath), "selftest.log");
            string target = string.IsNullOrEmpty(logPath) ? defaultLog : logPath;
            try { File.WriteAllText(target, text, new UTF8Encoding(false)); } catch { }

            // 附加到父控制台输出（winexe 的 Console 输出需要 AttachConsole）
            try
            {
                AttachConsole(-1);
                using (StreamWriter w = new StreamWriter(Console.OpenStandardOutput()))
                {
                    w.AutoFlush = true;
                    w.Write(text);
                }
            }
            catch { }

            return _fail == 0 ? 0 : 1;
        }

        static void CreateShortcut(string lnkPath, string target)
        {
            Type t = Type.GetTypeFromProgID("WScript.Shell");
            object sh = Activator.CreateInstance(t);
            object sc = t.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, sh, new object[] { lnkPath });
            t.InvokeMember("TargetPath", BindingFlags.SetProperty, null, sc, new object[] { target });
            t.InvokeMember("Save", BindingFlags.InvokeMethod, null, sc, null);
        }
    }
}
