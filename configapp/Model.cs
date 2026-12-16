using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Threading;

namespace TerminalDeckConfig
{
    /// <summary>快捷页里的一个应用格子。</summary>
    public class AppCell
    {
        public string Name;
        public string Path;
        public string Icon;
        public AppCell Clone() { return new AppCell { Name = this.Name, Path = this.Path, Icon = this.Icon }; }
    }

    /// <summary>pc\config.json 的内存模型。</summary>
    public class AppConfig
    {
        public int Rev;
        public List<List<AppCell>> Pages;
        public const int Slots = 8;

        public static List<AppCell> NewPage() { return new List<AppCell>(new AppCell[Slots]); }

        public static AppConfig CreateDefault()
        {
            AppConfig c = new AppConfig();
            c.Rev = 0;
            c.Pages = new List<List<AppCell>>();
            c.Pages.Add(NewPage());
            return c;
        }
    }

    /// <summary>config.json 的读写：结构校验、规范化、rev 自增、原子写入。</summary>
    public class ConfigStore
    {
        public string PcDir;
        public string ConfigPath;
        public string IconsDir;

        public ConfigStore(string pcDir) : this(pcDir, null) { }

        public ConfigStore(string pcDir, string configPath)
        {
            PcDir = System.IO.Path.GetFullPath(pcDir);
            ConfigPath = string.IsNullOrEmpty(configPath)
                ? System.IO.Path.Combine(PcDir, "config.json")
                : System.IO.Path.GetFullPath(configPath);
            IconsDir = System.IO.Path.Combine(PcDir, "icons");
        }

        /// <summary>读取配置；文件不存在/损坏时生成默认配置（至少 1 页空页）。</summary>
        public AppConfig Load()
        {
            if (!File.Exists(ConfigPath))
            {
                AppConfig def = AppConfig.CreateDefault();
                Save(def); // rev 0 -> 1，写入默认配置
                return def;
            }
            string text;
            try
            {
                text = File.ReadAllText(ConfigPath, new UTF8Encoding(false));
            }
            catch (Exception ex)
            {
                throw new IOException("无法读取 " + ConfigPath + "：" + ex.Message, ex);
            }
            AppConfig cfg;
            try
            {
                cfg = FromJson(text);
            }
            catch (Exception ex)
            {
                // 损坏的文件先备份，再用默认配置；不让程序启动失败
                string bak = ConfigPath + ".corrupt-" + DateTime.Now.ToString("yyyyMMdd-HHmmss");
                try { File.Copy(ConfigPath, bak, true); } catch { }
                cfg = AppConfig.CreateDefault();
                Save(cfg);
                throw new ConfigCorruptException("config.json 格式损坏，已备份到 " + System.IO.Path.GetFileName(bak) + " 并重新生成默认配置：" + ex.Message, cfg);
            }
            return cfg;
        }

        /// <summary>保存：rev 自增；临时文件 + 原子替换。</summary>
        public void Save(AppConfig cfg)
        {
            Normalize(cfg);
            cfg.Rev = cfg.Rev + 1;
            string json = Serialize(cfg);
            byte[] bytes = new UTF8Encoding(false).GetBytes(json); // 无 BOM 的 UTF-8
            Directory.CreateDirectory(PcDir);
            string tmp = ConfigPath + ".tmp-" + System.Diagnostics.Process.GetCurrentProcess().Id + "-" + Guid.NewGuid().ToString("N").Substring(0, 8);
            try
            {
                using (FileStream fs = new FileStream(tmp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                    fs.Write(bytes, 0, bytes.Length);
                    fs.Flush(true);
                }
                if (File.Exists(ConfigPath))
                {
                    bool done = false;
                    for (int attempt = 0; attempt < 20 && !done; attempt++)
                    {
                        try
                        {
                            File.Replace(tmp, ConfigPath, null, true);
                            done = true;
                        }
                        catch (IOException)
                        {
                            Thread.Sleep(10 + attempt * 5);
                        }
                        catch (UnauthorizedAccessException)
                        {
                            Thread.Sleep(10 + attempt * 5);
                        }
                    }
                    if (!done)
                    {
                        // 最后退路：覆盖写（非原子）
                        File.Copy(tmp, ConfigPath, true);
                        TryDelete(tmp);
                    }
                }
                else
                {
                    try { File.Move(tmp, ConfigPath); }
                    catch (IOException)
                    {
                        File.Copy(tmp, ConfigPath, true);
                        TryDelete(tmp);
                    }
                }
            }
            catch
            {
                TryDelete(tmp);
                cfg.Rev = cfg.Rev - 1; // 写失败时回滚内存中的 rev
                throw;
            }
        }

        static void TryDelete(string p)
        {
            try { if (File.Exists(p)) File.Delete(p); } catch { }
        }

        public static void Normalize(AppConfig cfg)
        {
            if (cfg.Pages == null) cfg.Pages = new List<List<AppCell>>();
            if (cfg.Pages.Count == 0) cfg.Pages.Add(AppConfig.NewPage());
            for (int p = 0; p < cfg.Pages.Count; p++)
            {
                if (cfg.Pages[p] == null) cfg.Pages[p] = AppConfig.NewPage();
                List<AppCell> pg = cfg.Pages[p];
                while (pg.Count < AppConfig.Slots) pg.Add(null);
                if (pg.Count > AppConfig.Slots) pg.RemoveRange(AppConfig.Slots, pg.Count - AppConfig.Slots);
                for (int s = 0; s < AppConfig.Slots; s++)
                {
                    AppCell c = pg[s];
                    if (c == null) continue;
                    if (c.Name == null) c.Name = "";
                    if (c.Path == null) c.Path = "";
                    if (c.Icon == null) c.Icon = "";
                    if (c.Name.Length == 0 && c.Path.Length == 0 && c.Icon.Length == 0) pg[s] = null;
                }
            }
        }

        public static AppConfig FromJson(string json)
        {
            object rootObj = Json.Parse(json);
            Dictionary<string, object> root = rootObj as Dictionary<string, object>;
            if (root == null) throw new FormatException("根节点不是对象");
            AppConfig cfg = new AppConfig();
            cfg.Rev = Json.GetInt(root, "rev", 0);
            if (cfg.Rev < 0) cfg.Rev = 0;
            object pagesObj;
            if (!root.TryGetValue("pages", out pagesObj)) throw new FormatException("缺少 pages 字段");
            List<object> pages = pagesObj as List<object>;
            if (pages == null) throw new FormatException("pages 不是数组");
            cfg.Pages = new List<List<AppCell>>();
            foreach (object po in pages)
            {
                List<object> pl = po as List<object>;
                if (pl == null) throw new FormatException("pages 的元素不是数组");
                List<AppCell> page = AppConfig.NewPage();
                for (int s = 0; s < AppConfig.Slots && s < pl.Count; s++)
                {
                    Dictionary<string, object> cd = pl[s] as Dictionary<string, object>;
                    if (cd == null) continue; // null 或其他类型 → 空格
                    AppCell c = new AppCell();
                    c.Name = Json.GetString(cd, "name");
                    c.Path = Json.GetString(cd, "path");
                    c.Icon = Json.GetString(cd, "icon");
                    if (!string.IsNullOrEmpty(c.Name) || !string.IsNullOrEmpty(c.Path) || !string.IsNullOrEmpty(c.Icon))
                        page[s] = c;
                }
                cfg.Pages.Add(page);
            }
            Normalize(cfg);
            return cfg;
        }

        public static string Serialize(AppConfig cfg)
        {
            StringBuilder sb = new StringBuilder();
            sb.Append("{\n");
            sb.Append("  \"rev\": ").Append(cfg.Rev.ToString(System.Globalization.CultureInfo.InvariantCulture)).Append(",\n");
            sb.Append("  \"pages\": [\n");
            for (int p = 0; p < cfg.Pages.Count; p++)
            {
                List<AppCell> page = cfg.Pages[p];
                sb.Append("    [\n");
                for (int s = 0; s < AppConfig.Slots; s++)
                {
                    AppCell c = s < page.Count ? page[s] : null;
                    sb.Append("      ");
                    if (c == null)
                    {
                        sb.Append("null");
                    }
                    else
                    {
                        sb.Append("{\"name\": ").Append(Json.Str(c.Name ?? ""));
                        sb.Append(", \"path\": ").Append(Json.Str(c.Path ?? ""));
                        sb.Append(", \"icon\": ").Append(Json.Str(c.Icon ?? "")).Append("}");
                    }
                    if (s < AppConfig.Slots - 1) sb.Append(",");
                    sb.Append("\n");
                }
                sb.Append("    ]");
                if (p < cfg.Pages.Count - 1) sb.Append(",");
                sb.Append("\n");
            }
            sb.Append("  ]\n");
            sb.Append("}\n");
            return sb.ToString();
        }
    }

    public class ConfigCorruptException : Exception
    {
        public AppConfig Recovered;
        public ConfigCorruptException(string msg, AppConfig recovered) : base(msg) { Recovered = recovered; }
    }

    /// <summary>页面/格子的纯逻辑操作（不依赖 UI，便于自测）。</summary>
    public static class ConfigLogic
    {
        public static bool PageHasApps(List<AppCell> page)
        {
            if (page == null) return false;
            foreach (AppCell c in page) if (c != null) return true;
            return false;
        }

        public static int FirstEmptySlot(List<AppCell> page)
        {
            if (page == null) return -1;
            for (int i = 0; i < AppConfig.Slots; i++)
                if (i >= page.Count || page[i] == null) return i;
            return -1;
        }

        /// <summary>追加一个空页，返回新页下标。</summary>
        public static int AddPage(AppConfig cfg)
        {
            ConfigStore.Normalize(cfg);
            cfg.Pages.Add(AppConfig.NewPage());
            return cfg.Pages.Count - 1;
        }

        public static bool CanDeletePage(AppConfig cfg, int page)
        {
            return cfg.Pages.Count > 1 && page >= 0 && page < cfg.Pages.Count;
        }

        /// <summary>删除页面，返回删除后应选中的页下标；不允许删除时返回 -1。</summary>
        public static int DeletePage(AppConfig cfg, int page)
        {
            if (!CanDeletePage(cfg, page)) return -1;
            cfg.Pages.RemoveAt(page);
            if (page >= cfg.Pages.Count) page = cfg.Pages.Count - 1;
            return page;
        }

        /// <summary>把 from 槽移动到 to 槽；两者都有应用时交换位置。不自动补位/排序。</summary>
        public static void MoveOrSwap(List<AppCell> page, int from, int to)
        {
            if (page == null || from == to || from < 0 || to < 0 || from >= AppConfig.Slots || to >= AppConfig.Slots) return;
            AppCell a = page[from];
            if (a == null) return;
            AppCell b = page[to];
            page[to] = a;
            page[from] = b;
        }
    }
}
