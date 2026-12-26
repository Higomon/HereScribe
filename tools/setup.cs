// Windows 用の導入の窓。install-windows.ps1 を裏で動かし、進み具合を出す。Windows に入っている csc.exe で作る（make_setup.ps1）。
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("HereScribe Setup")]
[assembly: AssemblyProduct("HereScribe")]
[assembly: AssemblyVersion("@VERSION@.0")]

class Setup : Form {
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    static readonly bool Japanese = CultureInfo.CurrentUICulture.Name.StartsWith("ja");
    static string T(string ja, string en) { return Japanese ? ja : en; }
    readonly Label stage = new Label(), note = new Label();
    readonly ProgressBar bar = new ProgressBar();
    readonly Button go = new Button();
    readonly List<string> lines = new List<string>();
    readonly string folder = Path.Combine(Path.GetTempPath(), "HereScribe-Setup-" + Guid.NewGuid().ToString("N"));
    Process worker;
    bool done;

    Setup() {
        Text = "HereScribe @VERSION@";
        Font = new Font(Japanese ? "Yu Gothic UI" : "Segoe UI", 10);
        AutoScaleMode = AutoScaleMode.Font;
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.White;
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        int unit = Font.Height;
        ClientSize = new Size(unit * 26, unit * 11);
        stage.SetBounds(unit * 2, unit * 2, unit * 22, unit * 2);
        stage.Font = new Font(Font.FontFamily, 13, FontStyle.Bold);
        note.SetBounds(unit * 2, unit * 4, unit * 22, unit * 3);
        bar.SetBounds(unit * 2, unit * 7 + unit / 2, unit * 22, unit / 2);
        go.SetBounds(unit * 18, unit * 8 + unit / 2, unit * 6, unit * 2 - unit / 4);
        go.FlatStyle = FlatStyle.System;
        go.Click += delegate { if (done) Close(); else Begin(); };
        Controls.AddRange(new Control[] { stage, note, bar, go });
        stage.Text = T("HereScribeを入れる", "Install HereScribe");
        note.Text = T("約30GBの空きと、NVIDIAのGPUが必要\n管理者の権限は不要", "Needs about 30 GB of space and an NVIDIA GPU.\nNo administrator rights needed.");
        go.Text = T("始める", "Install");
        FormClosing += delegate(object s, FormClosingEventArgs e) {
            if (worker == null || worker.HasExited) return;
            if (MessageBox.Show(T("中断しますか？次は続きから始まります。", "Stop now? You can continue later."), Text, MessageBoxButtons.YesNo) == DialogResult.No) { e.Cancel = true; return; }
            Process.Start(new ProcessStartInfo("taskkill.exe", "/T /F /PID " + worker.Id) { CreateNoWindow = true, UseShellExecute = false }).WaitForExit();
        };
        FormClosed += delegate { try { Directory.Delete(folder, true); } catch (IOException) { } catch (UnauthorizedAccessException) { } };
    }

    void Unpack(string name) {
        using (Stream from = Assembly.GetExecutingAssembly().GetManifestResourceStream(name))
        using (FileStream to = File.Create(Path.Combine(folder, name))) from.CopyTo(to);
    }

    void Begin() {
        go.Enabled = false;
        lines.Clear();
        Directory.CreateDirectory(folder);
        Unpack("program.zip");
        Unpack("install-windows.ps1");
        ProcessStartInfo how = new ProcessStartInfo("powershell.exe",
            "-NoProfile -ExecutionPolicy Bypass -File \"" + Path.Combine(folder, "install-windows.ps1") + "\" -Zip \"" + Path.Combine(folder, "program.zip") + "\"");
        how.UseShellExecute = false;
        how.CreateNoWindow = true;
        how.RedirectStandardOutput = how.RedirectStandardError = true;
        how.StandardOutputEncoding = how.StandardErrorEncoding = Encoding.UTF8;
        worker = new Process { StartInfo = how, EnableRaisingEvents = true };
        worker.OutputDataReceived += Heard;
        worker.ErrorDataReceived += Heard;
        bar.Style = ProgressBarStyle.Marquee;
        stage.Text = T("準備中", "Getting ready");
        note.Text = T("終わると画面が開く", "HereScribe opens when this is done.");
        worker.Start();
        worker.BeginOutputReadLine();
        worker.BeginErrorReadLine();
        new Thread(delegate() { worker.WaitForExit(); BeginInvoke((Action)Finish); }) { IsBackground = true }.Start();
    }

    void Heard(object sender, DataReceivedEventArgs e) {
        if (string.IsNullOrWhiteSpace(e.Data)) return;
        try { BeginInvoke((Action)delegate { Show(e.Data.Trim()); }); } catch (InvalidOperationException) { }
    }

    void Show(string line) {
        lines.Add(line);
        Match step = Regex.Match(line, @"^\[([1-4])/4\]"), percent = Regex.Match(line, @"^(\d+)%$");
        if (step.Success) {
            bar.Style = ProgressBarStyle.Marquee;
            stage.Text = new[] {
                T("部品をダウンロード中（1/4・約3GB）", "Downloading parts (1/4, about 3 GB)"),
                T("音声認識のモデルをダウンロード中（2/4・約9GB）", "Downloading speech models (2/4, about 9 GB)"),
                T("校正・文書のAIを準備中（3/4・約10GB）", "Preparing the AI model (3/4, about 10 GB)"),
                T("動作を確認中（4/4）", "Checking that it works (4/4)") }[int.Parse(step.Groups[1].Value) - 1];
        } else if (percent.Success) {
            bar.Style = ProgressBarStyle.Continuous;
            bar.Value = Math.Min(100, int.Parse(percent.Groups[1].Value));
        }
    }

    void Finish() {
        bar.Style = ProgressBarStyle.Continuous;
        go.Enabled = true;
        done = worker.ExitCode == 0;
        bar.Value = done ? 100 : 0;
        if (done) {
            stage.Text = T("導入完了", "Installed");
            note.Text = T("次からはデスクトップの「HereScribe」", "Next time, open HereScribe on your desktop.");
            go.Text = T("閉じる", "Close");
            return;
        }
        stage.Text = T("導入が止まりました", "Installation stopped");
        go.Text = T("やり直す", "Try again");
        string last = string.Join("\n", lines.GetRange(Math.Max(0, lines.Count - 6), Math.Min(6, lines.Count)).ToArray());
        note.Text = lines.Count > 0 ? lines[lines.Count - 1] : "";
        MessageBox.Show(last, stage.Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
    }

    // /start を付けると、ボタンを押さなくても始まる
    [STAThread] static void Main(string[] given) {
        SetProcessDPIAware();
        Application.EnableVisualStyles();
        Setup window = new Setup();
        if (Array.IndexOf(given, "/start") >= 0) window.Shown += delegate { window.Begin(); };
        Application.Run(window);
    }
}
