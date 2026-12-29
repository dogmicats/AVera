// Portable launcher. Uses a tray icon for the lifetime of one local Web server.
using System;
using System.Diagnostics;
using System.Collections.Generic;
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
    static volatile bool ready, missingTools, legacy;
    static volatile string phase;
    static bool stopping;

    static void CheckFolder(string dir, Dictionary<string,string> files, SHA256 hash) {
        if ((File.GetAttributes(dir) & FileAttributes.ReparsePoint) != 0)
            throw new InvalidDataException();
        foreach (string path in Directory.EnumerateFileSystemEntries(dir)) {
            FileAttributes attr = File.GetAttributes(path);
            if ((attr & FileAttributes.ReparsePoint) != 0) throw new InvalidDataException();
            if ((attr & FileAttributes.Directory) != 0) {
                CheckFolder(path, files, hash);
                continue;
            }
            string relative = path.Substring(Root.Length).Replace('\\', '/');
            string expected;
            if (!files.TryGetValue(relative, out expected)) throw new InvalidDataException();
            using (var input = File.OpenRead(path)) {
                string digest = BitConverter.ToString(hash.ComputeHash(input)).Replace("-", "");
                if (!String.Equals(digest, expected, StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException();
            }
            files.Remove(relative);
        }
    }

    static bool CheckPackage() {
        using (Stream pins = Assembly.GetExecutingAssembly().GetManifestResourceStream("AVera.Pins")) {
            if (pins == null) return false;
            var files = new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
            using (var lines = new StreamReader(pins, Encoding.UTF8)) {
                string line;
                while ((line = lines.ReadLine()) != null)
                    files.Add(line.Substring(65), line.Substring(0,64));
            }
            if (!files.ContainsKey("app/portable.json")) throw new InvalidDataException();
            using (var hash = SHA256.Create()) {
                CheckFolder(Path.Combine(Root, "runtime"), files, hash);
                CheckFolder(Path.Combine(Root, "app"), files, hash);
            }
            if (files.Count != 0) throw new InvalidDataException();
            return true;
        }
    }

    static void Open(string route = "") {
        if ((stopping && phase != "AVERA_EXIT_WAIT") || !ready ||
            phase == "AVERA_PORT_WAIT" || phase == "AVERA_SPACE_WAIT") return;
        try { Process.Start(new ProcessStartInfo(Home + route) { UseShellExecute = true }); }
        catch { MessageBox.Show("请在浏览器中打开 " + Home, "AVera"); }
    }

    static int Inspect(bool quiet) {
        string message = "暂时无法检查。请保留原安装和资料，检查程序文件和读取权限。";
        int code = 18;
        try {
            if (CheckPackage()) {
                using (var probe = new Process()) {
                    probe.StartInfo = new ProcessStartInfo(Path.Combine(Root, @"runtime\python.exe"),
                            @"-I -B -u app\deploy\windows\launcher.py --managed --recovery-check") {
                        WorkingDirectory = Root, UseShellExecute = false, CreateNoWindow = true,
                        WindowStyle = ProcessWindowStyle.Hidden, RedirectStandardOutput = true,
                        StandardOutputEncoding = Encoding.UTF8, RedirectStandardError = true
                    };
                    probe.ErrorDataReceived += (s, e) => { };
                    probe.Start();
                    probe.BeginErrorReadLine();
                    string text = probe.StandardOutput.ReadToEnd().Trim();
                    probe.WaitForExit();
                    if (text.StartsWith("恢复检查只读取本机资料") && text.Length < 1200 &&
                            (probe.ExitCode == 0 || probe.ExitCode == 18 || probe.ExitCode == 19)) {
                        code = probe.ExitCode;
                        message = text;
                    }
                }
            } else {
                message = "这份程序没有配套的更新助手。请保留原文件夹，按原安装说明恢复。";
            }
        } catch (Exception) {
            message = "安装文件未通过检查。请保留原资料，用原安装包核对程序文件。";
        }
        if (quiet) {
            // A GUI program has no Windows console code page. A caller may
            // have provided a plain pipe, in which case write UTF-8 directly.
            using (var output = Console.OpenStandardOutput()) {
                byte[] text = Encoding.UTF8.GetBytes(message + "\n");
                output.Write(text, 0, text.Length);
            }
        } else {
            MessageBox.Show(message, "AVera · 只读恢复检查", MessageBoxButtons.OK,
                code == 18 ? MessageBoxIcon.Warning : MessageBoxIcon.Information);
        }
        return code;
    }

    [STAThread]
    static int Main(string[] args) {
        Application.EnableVisualStyles();
        bool quiet = Array.IndexOf(args, "--no-browser") >= 0;
        bool close = Array.IndexOf(args, "--stop") >= 0;
        bool inspect = Array.IndexOf(args, "--recovery-check") >= 0 ||
            (args.Length == 0 && Control.ModifierKeys == Keys.Control);
        if (inspect) {
            foreach (string option in args)
                if (option != "--recovery-check" && option != "--no-browser" && option != "--headless")
                    return 18;
            return Inspect(quiet);
        }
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
                    bool managed;
                    try { managed = CheckPackage(); }
                    catch (Exception) {
                        if (!quiet) MessageBox.Show("程序文件不完整或已改变。请先保留资料，再从原安装包恢复程序文件。", "AVera");
                        return 17;
                    }
                    child.StartInfo = new ProcessStartInfo(Path.Combine(Root, @"runtime\python.exe"),
                            @"-I -B -u app\deploy\windows\launcher.py") {
                        WorkingDirectory = Root, UseShellExecute = false,
                        CreateNoWindow = true, WindowStyle = ProcessWindowStyle.Hidden,
                        RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
                    };
                    if (isolated) child.StartInfo.Arguments += " --isolated";
                    if (managed) child.StartInfo.Arguments += " --managed";
                    if (managed && !quiet && !isolated && source == null)
                        child.StartInfo.Arguments += " --offer-enrollment";
                    if (source != null) {
                        child.StartInfo.Arguments += " --restore";
                        child.StartInfo.EnvironmentVariables["AVERA_RESTORE_FROM"] = source;
                    }
                    child.OutputDataReceived += (s, e) => {
                        if (e.Data == "AVERA_READY" || e.Data == "AVERA_READY_NO_TOOLS") {
                            missingTools = e.Data == "AVERA_READY_NO_TOOLS";
                            ready = true;
                        }
                        else if (e.Data == "AVERA_LEGACY") legacy = true;
                        else if (managed && e.Data != null && e.Data.StartsWith("AVERA_")) phase = e.Data;
                    };
                    // The launcher never persists media paths or HTTP request information.
                    child.ErrorDataReceived += (s, e) => { };
                    tray.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
                    tray.Text = source == null ? "AVera 正在启动" : "AVera 正在复制并检查备份";
                    var open = menu.Items.Add("打开 AVera", null, (s,e) => Open());
                    open.Enabled = false;
                    if (!isolated) {
                        var network = menu.Items.Add("家庭影音服务器…", null, (s,e) => Open("#/admin?tab=network"));
                        network.Enabled = false;
                        open.EnabledChanged += (s,e) => network.Enabled = open.Enabled;
                    }
                    menu.Items.Add(new ToolStripSeparator());
                    var exit = menu.Items.Add("退出 AVera", null, (s,e) => quit.Set());
                    var stay = menu.Items.Add("取消等待退出", null, (s,e) => {
                        try { child.StandardInput.WriteLine("stay"); stopping = false; exit.Enabled = true; }
                        catch (IOException) { tray.Text = "AVera 正在退出"; }
                    });
                    stay.Visible = false;
                    tray.ContextMenuStrip = menu;
                    tray.DoubleClick += (s,e) => Open();
                    tray.Visible = !quiet || Array.IndexOf(args, "--headless") < 0;
                    child.Start();
                    child.BeginOutputReadLine();
                    child.BeginErrorReadLine();
                    bool requested = !quiet, shown = false, asked = false;
                    string last = null;
                    string homeLabel = isolated ? "AVera · 并排体验" : "AVera · 这台电脑";
                    tick.Interval = 160;
                    tick.Tick += (s, e) => {
                        if (child.HasExited) { Application.ExitThread(); return; }
                        if (quit.WaitOne(0) && !stopping) {
                            stopping = true;
                            tray.Text = managed && !legacy ? "AVera 将在任务和更新结束后退出" : "AVera 正在退出";
                            exit.Enabled = false;
                            try { child.StandardInput.WriteLine("stop"); }
                            catch (IOException) { tray.Text = "AVera 正在退出"; }
                        }
                        if (stopping && phase != "AVERA_EXIT_WAIT") return;
                        if (activate.WaitOne(0)) requested = true;
                        if (phase == "AVERA_PORT_WAIT" || phase == "AVERA_SPACE_WAIT") {
                            open.Enabled = false;
                            tray.Text = phase == "AVERA_PORT_WAIT"
                                ? "AVera · 原端口被占用，空闲后自动恢复原版"
                                : "AVera · 恢复暂停，请保留安装资料并腾出磁盘空间";
                            last = phase;
                            return;
                        }
                        if (phase == "AVERA_ENROLL_OFFER" && !asked) {
                            asked = true;
                            tick.Stop();
                            try {
                                var choice = MessageBox.Show(
                                    "管理员已在这台电脑上准备接入。现在启用本机更新助手吗？\r\n\r\n" +
                                    "选“是”会先备份并检查原资料，不升级、不移动影片。\r\n" +
                                    "选“否”仍按原方式启动，本次许可会失效。选“取消”先退出。",
                                    "AVera · 接入本机更新助手", MessageBoxButtons.YesNoCancel,
                                    MessageBoxIcon.Question, MessageBoxDefaultButton.Button2);
                                if (quit.WaitOne(0) || choice == DialogResult.Cancel) {
                                    stopping = true;
                                    child.StandardInput.WriteLine("stop");
                                } else {
                                    bool join = choice == DialogResult.Yes;
                                    tray.Text = join ? "AVera 正在备份并核对原资料" : "AVera 正在启动";
                                    child.StandardInput.WriteLine(join ? "enroll" : "legacy");
                                }
                            } catch (IOException) {
                                tray.Text = "AVera 正在退出";
                            } finally { tick.Start(); }
                            return;
                        }
                        if (!ready) return;
                        open.Enabled = true;
                        if (!shown) {
                            tray.Text = legacy ? homeLabel + " · 旧资料，仍按原方式更新" : homeLabel;
                            shown = true;
                            if (legacy && !quiet) tray.ShowBalloonTip(6000, "AVera",
                                "已打开这份资料。未接管旧安装，仍可按原方式更新。", ToolTipIcon.Info);
                            if (missingTools && !quiet) tray.ShowBalloonTip(6500, "AVera",
                                "未找到 FFmpeg 或 FFprobe。截帧、读取时长或转封装可能受影响，请检查程序目录或安装相应工具。",
                                ToolTipIcon.Info);
                        }
                        if (phase != last) {
                            last = phase;
                            stay.Visible = stopping && last == "AVERA_EXIT_WAIT";
                            string detail = last == "AVERA_EXIT_WAIT" ? "任务结束后退出，可在菜单中取消等待"
                                : last == "AVERA_CHECKING" ? "正在检查更新，关闭网页不影响进度"
                                : last == "AVERA_WAITING" ? "已安排更新，等待合适时间"
                                : last == "AVERA_RESTORED" ? "更新未成功，已恢复原版本"
                                : last == "AVERA_FAILED" ? "未能更新，请打开版本与更新查看"
                                : "可在版本与更新中管理";
                            tray.Text = homeLabel + " · " + detail;
                            if (!quiet && (stay.Visible || last == "AVERA_RESTORED" || last == "AVERA_FAILED"))
                                tray.ShowBalloonTip(6500, homeLabel, detail, ToolTipIcon.Info);
                        }
                        if (requested) { requested = false; Open(); }
                    };
                    tick.Start();
                    Application.Run();
                    tray.Visible = false;
                    if (!child.HasExited) { child.StandardInput.Close(); child.WaitForExit(); }
                    if ((!stopping || child.ExitCode != 0) && !quiet) {
                        if (child.ExitCode == 17 && managed) {
                            Inspect(false);
                            return child.ExitCode;
                        }
                        MessageBox.Show(child.ExitCode == 12
                            ? (isolated ? "已有并排体验在运行。请先从托盘退出该副本。"
                                : "本机已有服务在运行。按住 Shift 再打开这份 AVera，可用独立目录并排体验。也可以从托盘退出旧版后再打开。")
                            : child.ExitCode == 20 ? "本次未接入，原资料保留。请按原方式启动，核对任务、磁盘空间和配套安装包，再到「版本与更新」重新准备接入。"
                            : child.ExitCode == 15 ? "这里已经有 data，未覆盖任何记录。请把旧 data 拖到新解压、尚未启动过的程序上。"
                            : child.ExitCode == 16 ? "备份未能完整恢复，原件保留。请退出旧程序，检查磁盘空间，再拖入完整的 data 文件夹（不含链接目录）。"
                            : child.ExitCode == 17 ? "本机更新服务未能安全启动。请保留 data 和同目录的恢复资料，确认使用原安装目录、原启动方式和完整程序后重试。"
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
