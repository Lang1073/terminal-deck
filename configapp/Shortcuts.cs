using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;

namespace TerminalDeckConfig
{
    /// <summary>候选应用（开始菜单/桌面快捷方式或手动 .exe）。</summary>
    public class Candidate
    {
        public string Name;      // 显示名称
        public string Target;    // 启动路径（exe）
        public string Source;    // 图标来源：lnk 或 exe 路径
    }

    /// <summary>解析 .lnk 目标（WScript.Shell COM，只读；不改快捷方式）。</summary>
    public static class ShortcutResolver
    {
        [ThreadStatic] static Type _wsType;
        [ThreadStatic] static object _wsObj;
        [ThreadStatic] static bool _wsFailed;

        static object GetShell()
        {
            if (_wsFailed) return null;
            if (_wsObj == null)
            {
                try
                {
                    if (_wsType == null) _wsType = Type.GetTypeFromProgID("WScript.Shell");
                    if (_wsType == null) { _wsFailed = true; return null; }
                    _wsObj = Activator.CreateInstance(_wsType);
                }
                catch
                {
                    _wsFailed = true;
                    return null;
                }
            }
            return _wsObj;
        }

        /// <summary>返回目标路径（环境变量已展开）；失败返回 null。</summary>
        public static string Resolve(string lnkPath)
        {
            try
            {
                if (string.IsNullOrEmpty(lnkPath) || !File.Exists(lnkPath)) return null;
                object sh = GetShell();
                if (sh == null) return null;
                object sc = _wsType.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, sh, new object[] { lnkPath });
                if (sc == null) return null;
                object target = _wsType.InvokeMember("TargetPath", BindingFlags.GetProperty, null, sc, null);
                string t = target as string;
                if (string.IsNullOrEmpty(t)) return null;
                t = t.Trim().Trim('"');
                t = Environment.ExpandEnvironmentVariables(t);
                return t;
            }
            catch
            {
                return null;
            }
        }

        public static bool IsSupportedFile(string path)
        {
            if (string.IsNullOrEmpty(path)) return false;
            string ext = Path.GetExtension(path).ToLowerInvariant();
            return ext == ".lnk" || ext == ".exe" || ext == ".com" || ext == ".bat" || ext == ".cmd";
        }

        /// <summary>把拖入/选中的文件解析为 (launchPath, iconSource, displayName)；不支持返回 null。</summary>
        public static Candidate ResolveFile(string file)
        {
            if (string.IsNullOrEmpty(file)) return null;
            string ext = Path.GetExtension(file).ToLowerInvariant();
            if (ext == ".lnk")
            {
                if (!File.Exists(file)) return null;
                string target = Resolve(file);
                if (string.IsNullOrEmpty(target) || !File.Exists(target)) return null;
                string name = Path.GetFileNameWithoutExtension(file);
                name = CleanShortcutName(name);
                return new Candidate { Name = name, Target = target, Source = file };
            }
            if (ext == ".exe" || ext == ".com" || ext == ".bat" || ext == ".cmd")
            {
                if (!File.Exists(file)) return null;
                return new Candidate { Name = Path.GetFileNameWithoutExtension(file), Target = file, Source = file };
            }
            return null;
        }

        public static string CleanShortcutName(string name)
        {
            if (name == null) return "";
            string[] suffix = new string[] { " - 快捷方式", " - Shortcut", " - 快捷方式(2)" };
            foreach (string s in suffix)
            {
                if (name.EndsWith(s, StringComparison.OrdinalIgnoreCase))
                {
                    name = name.Substring(0, name.Length - s.Length);
                    break;
                }
            }
            return name.Trim();
        }
    }

    /// <summary>只读扫描开始菜单 / 桌面快捷方式（不修改任何系统位置）。</summary>
    public static class CandidateScanner
    {
        static void AddDir(List<string> dirs, Environment.SpecialFolder folder)
        {
            try
            {
                string p = Environment.GetFolderPath(folder);
                if (!string.IsNullOrEmpty(p) && Directory.Exists(p))
                {
                    string full = Path.GetFullPath(p).TrimEnd('\\');
                    foreach (string d in dirs) if (string.Equals(d, full, StringComparison.OrdinalIgnoreCase)) return;
                    dirs.Add(full);
                }
            }
            catch { }
        }

        public static List<string> GetScanDirs()
        {
            List<string> dirs = new List<string>();
            // 用户开始菜单优先，其次公共开始菜单，再桌面/公共桌面
            AddDir(dirs, Environment.SpecialFolder.Programs);
            AddDir(dirs, Environment.SpecialFolder.CommonPrograms);
            AddDir(dirs, Environment.SpecialFolder.DesktopDirectory);
            AddDir(dirs, Environment.SpecialFolder.CommonDesktopDirectory);
            return dirs;
        }

        static void Walk(string dir, List<string> lnks, List<string> exes, int depth)
        {
            if (depth > 8) return;
            try
            {
                foreach (string f in Directory.GetFiles(dir))
                {
                    string ext = Path.GetExtension(f).ToLowerInvariant();
                    if (ext == ".lnk") lnks.Add(f);
                    else if (ext == ".exe") exes.Add(f);
                }
            }
            catch { }
            try
            {
                foreach (string sub in Directory.GetDirectories(dir))
                {
                    // 跳过明显的缓存/隐藏目录以外不做事；深度限制防止异常目录
                    Walk(sub, lnks, exes, depth + 1);
                }
            }
            catch { }
        }

        public static List<Candidate> Scan()
        {
            List<Candidate> result = new List<Candidate>();
            HashSet<string> seenTargets = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string dir in GetScanDirs())
            {
                List<string> lnks = new List<string>();
                List<string> exes = new List<string>();
                Walk(dir, lnks, exes, 0);
                lnks.Sort(StringComparer.OrdinalIgnoreCase);
                exes.Sort(StringComparer.OrdinalIgnoreCase);
                foreach (string lnk in lnks)
                {
                    try
                    {
                        Candidate c = ShortcutResolver.ResolveFile(lnk);
                        if (c == null) continue;
                        string key = c.Target.Trim();
                        if (!File.Exists(key)) continue;
                        if (seenTargets.Contains(key)) continue;
                        seenTargets.Add(key);
                        result.Add(c);
                    }
                    catch { }
                }
                foreach (string exe in exes)
                {
                    try
                    {
                        string key = Path.GetFullPath(exe);
                        if (seenTargets.Contains(key)) continue;
                        seenTargets.Add(key);
                        result.Add(new Candidate { Name = Path.GetFileNameWithoutExtension(exe), Target = key, Source = key });
                    }
                    catch { }
                }
            }
            try
            {
                CompareInfo ci = CultureInfo.GetCultureInfo("zh-CN").CompareInfo;
                result.Sort(delegate(Candidate a, Candidate b)
                {
                    int r = ci.Compare(a.Name, b.Name, CompareOptions.IgnoreCase);
                    if (r != 0) return r;
                    return string.Compare(a.Target, b.Target, StringComparison.OrdinalIgnoreCase);
                });
            }
            catch
            {
                result.Sort(delegate(Candidate a, Candidate b) { return string.Compare(a.Name, b.Name, StringComparison.OrdinalIgnoreCase); });
            }
            return result;
        }

        /// <summary>过滤候选：不区分大小写匹配名称/路径。</summary>
        public static List<Candidate> Filter(List<Candidate> all, string query)
        {
            List<Candidate> result = new List<Candidate>();
            if (all == null) return result;
            string q = (query ?? "").Trim();
            foreach (Candidate c in all)
            {
                if (q.Length == 0 ||
                    (c.Name != null && c.Name.IndexOf(q, StringComparison.OrdinalIgnoreCase) >= 0) ||
                    (c.Target != null && c.Target.IndexOf(q, StringComparison.OrdinalIgnoreCase) >= 0))
                {
                    result.Add(c);
                }
            }
            return result;
        }
    }
}
