// UiaHelper.cs —— 终端面板通知模块的 UI Automation 辅助程序（只读探测 + 按钮 Invoke）
// 编译：build_uia_helper.ps1（csc .NET Framework 4.x，参考 UIAutomationClient/UIAutomationTypes/WindowsBase）
// 用法：
//   UiaHelper.exe tree <hwnd> [maxDepth] [maxNodes]
//   UiaHelper.exe invoke <hwnd> <dry:0|1> <name1|name2|...>
//   UiaHelper.exe serve          （持久进程：stdin/stdout 每行一条命令、一行 JSON 响应）
// serve 协议（TAB 分隔）：
//   TREE\t<hwnd>\t[depth]\t[maxNodes]
//   INVOKE\t<hwnd>\t[dry:0|1]\t<name1|name2|...>
//   PING
// 输出 UTF-8 无 BOM（由调用方 Python 指定编码解码）。
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using System.Windows.Automation;

internal static class UiaHelper
{
    [STAThread]
    private static void Main(string[] args)
    {
        try { Console.OutputEncoding = new UTF8Encoding(false); } catch { }
        try
        {
            if (args.Length > 0 && args[0] == "serve") { Serve(); return; }
            string resp;
            if (args.Length > 1 && args[0] == "tree")
            {
                long hwnd = ParseHwnd(args[1]);
                int depth = args.Length > 2 ? int.Parse(args[2]) : 8;
                int max = args.Length > 3 ? int.Parse(args[3]) : 400;
                resp = HandleTree(hwnd, depth, max);
            }
            else if (args.Length > 1 && args[0] == "invoke")
            {
                long hwnd = ParseHwnd(args[1]);
                bool dry = args.Length > 2 && args[2] == "1";
                string names = args.Length > 3 ? args[3] : "";
                resp = HandleInvoke(hwnd, names, dry);
            }
            else if (args.Length > 0 && args[0] == "ping")
            {
                resp = "{\"ok\":true,\"pong\":true}";
            }
            else
            {
                resp = Err("unknown command");
            }
            Console.WriteLine(resp);
            Console.Out.Flush();
        }
        catch (Exception ex)
        {
            try { Console.WriteLine(Err(ex.Message)); Console.Out.Flush(); } catch { }
        }
    }

    private static void Serve()
    {
        string line;
        while ((line = Console.In.ReadLine()) != null)
        {
            string resp;
            try
            {
                string[] p = line.Split('\t');
                if (p.Length > 1 && p[0] == "TREE")
                {
                    long hwnd = ParseHwnd(p[1]);
                    int depth = p.Length > 2 ? int.Parse(p[2]) : 8;
                    int max = p.Length > 3 ? int.Parse(p[3]) : 400;
                    resp = HandleTree(hwnd, depth, max);
                }
                else if (p.Length > 1 && p[0] == "INVOKE")
                {
                    long hwnd = ParseHwnd(p[1]);
                    bool dry = p.Length > 2 && p[2] == "1";
                    string names = p.Length > 3 ? p[3] : "";
                    resp = HandleInvoke(hwnd, names, dry);
                }
                else if (p[0] == "PING")
                {
                    resp = "{\"ok\":true,\"pong\":true}";
                }
                else
                {
                    resp = Err("unknown command");
                }
            }
            catch (Exception ex)
            {
                resp = Err(ex.Message);
            }
            Console.WriteLine(resp);
            Console.Out.Flush();
        }
    }

    private static long ParseHwnd(string s)
    {
        if (s.StartsWith("0x", StringComparison.OrdinalIgnoreCase))
            return long.Parse(s.Substring(2), NumberStyles.HexNumber, CultureInfo.InvariantCulture);
        return long.Parse(s, CultureInfo.InvariantCulture);
    }

    private static string Err(string msg)
    {
        return "{\"ok\":false,\"err\":" + J(msg) + "}";
    }

    private static string J(string s)
    {
        if (s == null) return "null";
        StringBuilder sb = new StringBuilder(s.Length + 8);
        sb.Append('"');
        foreach (char c in s)
        {
            switch (c)
            {
                case '"': sb.Append("\\\""); break;
                case '\\': sb.Append("\\\\"); break;
                case '\n': sb.Append("\\n"); break;
                case '\r': sb.Append("\\r"); break;
                case '\t': sb.Append("\\t"); break;
                case '\b': sb.Append("\\b"); break;
                case '\f': sb.Append("\\f"); break;
                default:
                    if (c < 0x20 || c == 0x7f) sb.Append("\\u").Append(((int)c).ToString("x4"));
                    else sb.Append(c);
                    break;
            }
        }
        sb.Append('"');
        return sb.ToString();
    }

    private static string ShortControlType(string programmatic)
    {
        if (programmatic == null) return "";
        int i = programmatic.LastIndexOf('.');
        return i >= 0 ? programmatic.Substring(i + 1) : programmatic;
    }

    private static AutomationElement GetRoot(long hwnd)
    {
        try { return AutomationElement.FromHandle(new IntPtr(hwnd)); }
        catch { return null; }
    }

    private static string HandleTree(long hwnd, int maxDepth, int maxNodes)
    {
        AutomationElement root = GetRoot(hwnd);
        if (root == null) return Err("window not found / element unavailable");
        if (maxDepth < 0) maxDepth = 0;
        if (maxNodes <= 0) maxNodes = 1;

        StringBuilder sb = new StringBuilder(4096);
        sb.Append("{\"ok\":true,\"nodes\":[");
        int count = 0;
        bool first = true;
        // 显式栈 DFS（保证子节点按视觉顺序出现）
        Stack<KeyValuePair<AutomationElement, int>> stack = new Stack<KeyValuePair<AutomationElement, int>>();
        stack.Push(new KeyValuePair<AutomationElement, int>(root, 0));
        while (stack.Count > 0 && count < maxNodes)
        {
            KeyValuePair<AutomationElement, int> item = stack.Pop();
            AutomationElement el = item.Key;
            int depth = item.Value;
            AutomationElement.AutomationElementInformation info;
            try { info = el.Current; }
            catch { continue; }

            string name = "";
            string ct = "";
            string cls = "";
            string aid = "";
            bool enabled = false;
            bool offscreen = false;
            double x = 0, y = 0, w = 0, h = 0;
            try { name = info.Name ?? ""; } catch { }
            try { ct = ShortControlType(info.ControlType == null ? "" : info.ControlType.ProgrammaticName); } catch { }
            try { cls = info.ClassName ?? ""; } catch { }
            try { aid = info.AutomationId ?? ""; } catch { }
            try { enabled = info.IsEnabled; } catch { }
            try { offscreen = info.IsOffscreen; } catch { }
            try
            {
                System.Windows.Rect r = info.BoundingRectangle;
                if (!r.IsEmpty && !double.IsNaN(r.X) && !double.IsInfinity(r.X))
                {
                    x = r.X; y = r.Y; w = r.Width; h = r.Height;
                }
            }
            catch { }

            bool invokable = false;
            try
            {
                object pat;
                invokable = el.TryGetCurrentPattern(InvokePattern.Pattern, out pat);
            }
            catch { }

            string value = null;
            if (ct == "Edit" || ct == "Document" || ct == "ComboBox")
            {
                try
                {
                    object vp;
                    if (el.TryGetCurrentPattern(ValuePattern.Pattern, out vp))
                        value = ((ValuePattern)vp).Current.Value;
                }
                catch { }
            }

            if (!first) sb.Append(',');
            first = false;
            sb.Append("{\"name\":").Append(J(name));
            sb.Append(",\"ct\":").Append(J(ct));
            sb.Append(",\"cls\":").Append(J(cls));
            sb.Append(",\"aid\":").Append(J(aid));
            sb.Append(",\"enabled\":").Append(enabled ? "true" : "false");
            sb.Append(",\"offscreen\":").Append(offscreen ? "true" : "false");
            sb.Append(",\"invokable\":").Append(invokable ? "true" : "false");
            sb.Append(",\"rect\":[").Append((int)Math.Round(x)).Append(',').Append((int)Math.Round(y))
              .Append(',').Append((int)Math.Round(w)).Append(',').Append((int)Math.Round(h)).Append(']');
            sb.Append(",\"value\":").Append(value == null ? "null" : J(value));
            sb.Append(",\"depth\":").Append(depth).Append('}');
            count++;

            if (depth < maxDepth)
            {
                List<AutomationElement> kids = new List<AutomationElement>();
                try
                {
                    TreeWalker walker = TreeWalker.ControlViewWalker;
                    AutomationElement child = walker.GetFirstChild(el);
                    int guard = 0;
                    while (child != null && guard++ < 200)
                    {
                        kids.Add(child);
                        child = walker.GetNextSibling(child);
                    }
                }
                catch { }
                if (kids.Count == 0)
                {
                    // 某些 Chromium/Qt 窗口 ControlView 下没有子节点，退回 RawView
                    try
                    {
                        TreeWalker walker = TreeWalker.RawViewWalker;
                        AutomationElement child = walker.GetFirstChild(el);
                        int guard = 0;
                        while (child != null && guard++ < 200)
                        {
                            kids.Add(child);
                            child = walker.GetNextSibling(child);
                        }
                    }
                    catch { }
                }
                for (int i = kids.Count - 1; i >= 0; i--)
                    stack.Push(new KeyValuePair<AutomationElement, int>(kids[i], depth + 1));
            }
        }
        sb.Append("],\"count\":").Append(count).Append('}');
        return sb.ToString();
    }

    private static string HandleInvoke(long hwnd, string namesCsv, bool dry)
    {
        AutomationElement root = GetRoot(hwnd);
        if (root == null) return Err("window not found / element unavailable");
        string[] names = namesCsv.Split(new char[] { '|' }, StringSplitOptions.RemoveEmptyEntries);
        if (names.Length == 0) return Err("no button names given");

        // 广度优先收集最多 2000 个元素，深度 12
        List<AutomationElement> all = new List<AutomationElement>();
        Queue<KeyValuePair<AutomationElement, int>> q = new Queue<KeyValuePair<AutomationElement, int>>();
        q.Enqueue(new KeyValuePair<AutomationElement, int>(root, 0));
        while (q.Count > 0 && all.Count < 2000)
        {
            KeyValuePair<AutomationElement, int> item = q.Dequeue();
            all.Add(item.Key);
            if (item.Value >= 12) continue;
            AutomationElement child = null;
            try
            {
                TreeWalker w = TreeWalker.ControlViewWalker;
                child = w.GetFirstChild(item.Key);
                if (child == null) w = TreeWalker.RawViewWalker;
                child = w.GetFirstChild(item.Key);
                int guard = 0;
                while (child != null && guard++ < 200)
                {
                    q.Enqueue(new KeyValuePair<AutomationElement, int>(child, item.Value + 1));
                    child = w.GetNextSibling(child);
                }
            }
            catch { }
        }

        // 先按名字优先级，其次精确匹配优先，再包含匹配
        foreach (string rawWant in names)
        {
            string want = rawWant.Trim();
            if (want.Length == 0) continue;
            for (int pass = 0; pass < 2; pass++)
            {
                foreach (AutomationElement el in all)
                {
                    string nm, ct;
                    bool enabled, invokable, offscreen;
                    try
                    {
                        AutomationElement.AutomationElementInformation info = el.Current;
                        nm = info.Name ?? "";
                        ct = ShortControlType(info.ControlType == null ? "" : info.ControlType.ProgrammaticName);
                        enabled = info.IsEnabled;
                        offscreen = info.IsOffscreen;
                    }
                    catch { continue; }
                    if (nm.Length == 0) continue;
                    bool hit = pass == 0
                        ? string.Equals(nm.Trim(), want, StringComparison.OrdinalIgnoreCase)
                        : nm.IndexOf(want, StringComparison.OrdinalIgnoreCase) >= 0;
                    if (!hit) continue;
                    try
                    {
                        object pat;
                        invokable = el.TryGetCurrentPattern(InvokePattern.Pattern, out pat);
                    }
                    catch { invokable = false; }
                    // 按钮优先：不是 Button 但可 Invoke 的也接受；不可 Invoke 的跳过
                    if (!invokable) continue;
                    if (!enabled || offscreen) continue;
                    if (ct != "Button" && ct != "MenuItem" && ct != "RadioButton" && ct != "Hyperlink" && ct != "Custom" && ct != "ListItem")
                    {
                        // 少数实现把按钮暴露成 Text 等，仍允许（已要求 invokable）
                    }
                    if (dry)
                    {
                        return "{\"ok\":true,\"invoked\":false,\"dry_run\":true,\"found\":" + J(nm)
                            + ",\"control_type\":" + J(ct) + ",\"invokable\":true}";
                    }
                    try
                    {
                        object pat;
                        if (el.TryGetCurrentPattern(InvokePattern.Pattern, out pat))
                        {
                            ((InvokePattern)pat).Invoke();
                            return "{\"ok\":true,\"invoked\":true,\"dry_run\":false,\"found\":" + J(nm)
                                + ",\"control_type\":" + J(ct) + "}";
                        }
                    }
                    catch (Exception ex)
                    {
                        // 继续尝试下一个匹配项；如果都没有成功会在最后返回错误
                        lastErr = ex.Message;
                    }
                }
            }
        }
        return "{\"ok\":true,\"invoked\":false,\"dry_run\":" + (dry ? "true" : "false")
            + ",\"found\":null,\"err\":" + J(lastErr ?? "button not found") + "}";
    }

    private static string lastErr = null;
}
