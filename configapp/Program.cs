using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;

namespace TerminalDeckConfig
{
    public static class Program
    {
        [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
        [DllImport("kernel32.dll")] static extern bool AttachConsole(int dwProcessId);

        [STAThread]
        public static int Main(string[] args)
        {
            bool selftest = false;
            string configPath = null;
            string logPath = null;
            bool help = false;
            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i];
                if (a == "--selftest") selftest = true;
                else if (a == "--config" && i + 1 < args.Length) { configPath = args[++i]; }
                else if (a == "--log" && i + 1 < args.Length) { logPath = args[++i]; }
                else if (a == "--help" || a == "-h" || a == "/?") help = true;
            }

            if (help)
            {
                PrintHelp();
                return 0;
            }
            if (selftest)
            {
                try
                {
                    return SelfTest.Run(logPath);
                }
                catch (Exception ex)
                {
                    try
                    {
                        string crash = string.IsNullOrEmpty(logPath)
                            ? Path.Combine(Path.GetDirectoryName(Application.ExecutablePath), "selftest.log")
                            : logPath;
                        File.WriteAllText(crash, "[FAIL] 自测异常: " + ex.ToString() + "\r\n", new UTF8Encoding(false));
                    }
                    catch { }
                    return 3;
                }
            }

            try { SetProcessDPIAware(); } catch { }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
            Application.ThreadException += delegate(object sender, System.Threading.ThreadExceptionEventArgs e)
            {
                try
                {
                    MessageBox.Show("发生错误：\r\n" + e.Exception.Message, "终端面板分配界面", MessageBoxButtons.OK, MessageBoxIcon.Error);
                }
                catch { }
            };

            string pcDir;
            if (!string.IsNullOrEmpty(configPath))
            {
                string full = Path.GetFullPath(configPath);
                pcDir = Path.GetDirectoryName(full);
            }
            else
            {
                string exeDir = Path.GetDirectoryName(Application.ExecutablePath);
                pcDir = Path.GetFullPath(Path.Combine(exeDir, "..", "pc"));
            }

            Application.Run(new MainForm(pcDir, configPath));
            return 0;
        }

        static void PrintHelp()
        {
            try { AttachConsole(-1); } catch { }
            StreamWriter w;
            try { w = new StreamWriter(Console.OpenStandardOutput()); w.AutoFlush = true; } catch { return; }
            w.WriteLine("终端面板分配界面");
            w.WriteLine("用法:");
            w.WriteLine("  终端面板分配界面                 启动图形界面（读写 ..\\pc\\config.json）");
            w.WriteLine("  终端面板分配界面 --config <path> 指定 config.json 路径（图标目录为同目录下的 icons\\）");
            w.WriteLine("  终端面板分配界面 --selftest      离线自测（写 selftest.log，退出码 0=全部通过）");
            w.WriteLine("  终端面板分配界面 --help          显示本帮助");
        }
    }
}
