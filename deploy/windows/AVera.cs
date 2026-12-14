// Portable launcher. Uses a tray icon for the lifetime of one local Web server.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("AVera")]
[assembly: AssemblyProduct("AVera")]

internal static class AVera {
    static string Home = "http://127.0.0.1:8780/";
    static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    static volatile bool ready, missingTools;
    static bool stopping;

    static void Open() {
        if (stopping || !ready) return;
        try { Process.Start(new ProcessStartInfo(Home) { UseShellExecute = true }); }
        catch { MessageBox.Show("请在浏览器中打开 " + Home, "AVera"); }
    }

    [STAThread]
    static int Main(string[] args) {
        Application.EnableVisualStyles();
        bool quiet = Array.IndexOf(args, "--no-browser") >= 0;
        bool close = Array.IndexOf(args, "--stop") >= 0;
        // A second, unpacked copy can run beside the original. Keep the
        // per-directory mutex so both modes can never share a writable data folder.
        bool isolated = Array.IndexOf(args, "--isolated") >= 0 ||
            (!quiet && (Control.ModifierKeys & Keys.Shift) != 0);
        if (isolated) Home = "http://127.0.0.4:8780/";
        string source = null;
        foreach (string arg in args) {
            if (arg.StartsWith("--")) continue;
            if (source != null || !Directory.Exists(arg)) {
                if (!quiet) MessageBox.Show("请只拖入一份完整的 data 文件夹。", "AVera");
                return 16;
            }
            source = Path.GetFullPath(arg);
        }
        string name;
        using (var hash = SHA256.Create()) {
            name = @"Local\AVera_" + BitConverter.ToString(hash.ComputeHash(
                Encoding.UTF8.GetBytes(Root.ToUpperInvariant()))).Replace("-", "");
        }
        bool first;
        using (var owner = new Mutex(true, name, out first))
        using (var activate = new EventWaitHandle(false, EventResetMode.AutoReset, name + "_open"))
        using (var quit = new EventWaitHandle(false, EventResetMode.AutoReset, name + "_exit")) {
            if (!first || close) {
                if (source != null) {
                    if (!quiet) MessageBox.Show("请先从托盘退出 AVera，再把旧 data 拖到新解压的程序。", "AVera");
                    return 15;
                }
                if (close) quit.Set();
                else if (!quiet) activate.Set();
                return 0;
            }
            if (source != null && !quiet &&
                    MessageBox.Show("将这份 data 复制到新解压的 AVera？原件会保留。请先退出旧程序，只使用自己的可信备份。",
                        "AVera · 恢复", MessageBoxButtons.YesNo, MessageBoxIcon.Question,
                        MessageBoxDefaultButton.Button2) != DialogResult.Yes) return 0;
            try {
                using (var child = new Process())
                using (var tray = new NotifyIcon())
                using (var menu = new ContextMenuStrip())
                using (var tick = new System.Windows.Forms.Timer()) {
                    child.StartInfo = new ProcessStartInfo(Path.Combine(Root, @"runtime\python.exe"),
                            @"-I -B -u app\deploy\windows\launcher.py") {
                        WorkingDirectory = Root, UseShellExecute = false,
                        CreateNoWindow = true, WindowStyle = ProcessWindowStyle.Hidden,
                        RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
                    };
                    if (isolated) child.StartInfo.Arguments += " --isolated";
                    if (source != null) {
                        child.StartInfo.Arguments += " --restore";
                        child.StartInfo.EnvironmentVariables["AVERA_RESTORE_FROM"] = source;
                    }
                    child.OutputDataReceived += (s, e) => {
                        if (e.Data == "AVERA_READY" || e.Data == "AVERA_READY_NO_TOOLS") {
                            missingTools = e.Data == "AVERA_READY_NO_TOOLS";
                            ready = true;
                        }
                    };
                    // The launcher never persists media paths or HTTP request information.
                    child.ErrorDataReceived += (s, e) => { };
                    tray.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
                    tray.Text = source == null ? "AVera 正在启动" : "AVera 正在复制并检查备份";
                    var open = menu.Items.Add("打开 AVera", null, (s,e) => Open());
                    open.Enabled = false;
                    menu.Items.Add(new ToolStripSeparator());
                    menu.Items.Add("退出 AVera", null, (s,e) => quit.Set());
                    tray.ContextMenuStrip = menu;
                    tray.DoubleClick += (s,e) => Open();
                    tray.Visible = true;
                    child.Start();
                    child.BeginOutputReadLine();
                    child.BeginErrorReadLine();
                    bool requested = !quiet, shown = false;
                    tick.Interval = 160;
                    tick.Tick += (s, e) => {
                        if (child.HasExited) { Application.ExitThread(); return; }
                        if (quit.WaitOne(0) && !stopping) {
                            stopping = true;
                            tray.Text = "AVera 正在退出";
                            menu.Enabled = false;
                            try { child.StandardInput.WriteLine("stop"); child.StandardInput.Close(); }
                            catch (IOException) { }
                        }
                        if (stopping) return;
                        if (activate.WaitOne(0)) requested = true;
                        if (!ready) return;
                        if (!shown) {
                            tray.Text = isolated ? "AVera · 并排体验" : "AVera";
                            open.Enabled = true;
                            shown = true;
                            if (missingTools && !quiet) tray.ShowBalloonTip(6500, "AVera",
                                "未找到 FFmpeg 或 FFprobe。直接播放仍可用，部分封面提取和视频转换暂不可用。",
                                ToolTipIcon.Info);
                        }
                        if (requested) { requested = false; Open(); }
                    };
                    tick.Start();
                    Application.Run();
                    tray.Visible = false;
                    if (!child.HasExited) { child.StandardInput.Close(); child.WaitForExit(); }
                    if (!stopping && !quiet) {
                        MessageBox.Show(child.ExitCode == 12
                            ? (isolated ? "已有并排体验在运行。请先从托盘退出该副本。"
                                : "本机已有服务在运行。按住 Shift 再打开这份 AVera，可用独立目录并排体验。也可以从托盘退出旧版后再打开。")
                            : child.ExitCode == 15 ? "这里已经有 data，未覆盖任何记录。请把旧 data 拖到新解压、尚未启动过的程序上。"
                            : child.ExitCode == 16 ? "备份未能完整恢复，原件保留。请退出旧程序，检查磁盘空间，再拖入完整的 data 文件夹（不含链接目录）。"
                            : "本机服务未能继续运行。请确认已完整解压、目录可写且磁盘有空间。片库数据保留在 data 中。",
                            "AVera", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    }
                    return child.ExitCode;
                }
            } catch (Exception) {
                if (!quiet) MessageBox.Show("无法启动 AVera。请将整个压缩包解压至可写目录后重试。", "AVera");
                return 14;
            }
        }
    }
}
