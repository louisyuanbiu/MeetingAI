using System;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Security.Cryptography;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

// Optional, user-initiated download. No recording paths or assistant settings are read.
static class SummaryModel
{
    public const string Name = "Qwen3-1.7B-Q4_K_M.gguf";
    public const long Size = 1107409472;
    const string Hash = "B139949C5BD74937AD8ED8C8CF3D9FFB1E99C866C823204DC42C0D91FA181897";
    public static readonly string FilePath = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "models", Name);
    public const string GitHub = "https://github.com/louisyuanbiu/MeetingAI/releases/download/v1.0.1/" + Name;
    public const string HuggingFace = "https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/resolve/d7f544eead698dbd1f15126ef60b45a1e1933222/" + Name;

    public static bool Verified(string file)
    {
        if (!File.Exists(file) || new FileInfo(file).Length != Size) return false;
        using (var sha = SHA256.Create())
        using (var input = File.OpenRead(file))
            return BitConverter.ToString(sha.ComputeHash(input)).Replace("-", "") == Hash;
    }

    public static async Task Install(HttpClient client, string url, Action<long> progress, CancellationToken cancel)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(FilePath));
        if (File.Exists(FilePath)) {
            progress(-1);
            if (!await Task.Run(() => Verified(FilePath)))
                throw new InvalidDataException("已有模型校验不符。请先移走 models 目录中的同名文件，再重试。");
            return;
        }
        string part = FilePath + ".part";
        using (var output = new FileStream(part, FileMode.OpenOrCreate, FileAccess.Write, FileShare.None, 131072, true)) {
            if (output.Length > Size) output.SetLength(0);
            long offset = output.Length;
            if (offset < Size) {
                progress(offset);
                using (var request = new HttpRequestMessage(HttpMethod.Get, url)) {
                    if (offset > 0) request.Headers.Range = new RangeHeaderValue(offset, null);
                    using (var reply = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancel)) {
                        reply.EnsureSuccessStatusCode();
                        if (reply.StatusCode == HttpStatusCode.PartialContent) {
                            var range = reply.Content.Headers.ContentRange;
                            if (range == null || range.From != offset || range.Length != Size)
                                throw new InvalidDataException("无法续传，请切换下载来源重试。");
                        } else if (reply.StatusCode == HttpStatusCode.OK) {
                            offset = 0;
                        } else throw new InvalidDataException("下载来源没有返回模型文件。");
                        long? remaining = reply.Content.Headers.ContentLength;
                        if (remaining.HasValue && remaining.Value != Size - offset)
                            throw new InvalidDataException("文件大小不符，请切换下载来源重试。");
                        output.SetLength(offset);
                        output.Position = offset;
                        using (var input = await reply.Content.ReadAsStreamAsync())
                        using (cancel.Register(() => input.Dispose())) {
                            byte[] buffer = new byte[131072];
                            long shown = offset;
                            int count;
                            while ((count = await input.ReadAsync(buffer, 0, buffer.Length, cancel)) > 0) {
                                if (output.Position + count > Size) throw new InvalidDataException("文件超过预期大小。");
                                await output.WriteAsync(buffer, 0, count, cancel);
                                if (output.Position - shown >= 1048576) progress(shown = output.Position);
                            }
                            if (output.Position != Size) throw new IOException("下载中断，再次点击下载可续传。");
                        }
                    }
                }
            }
        }
        cancel.ThrowIfCancellationRequested();
        progress(-1);
        if (!await Task.Run(() => Verified(part))) {
            File.Delete(part);
            throw new InvalidDataException("模型校验失败，已清除不完整的下载。请重试。");
        }
        cancel.ThrowIfCancellationRequested();
        File.Move(part, FilePath);
    }
}

sealed class ModelDownload : Form
{
    readonly ComboBox source = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList };
    readonly Label status = new Label { AutoSize = false };
    readonly ProgressBar bar = new ProgressBar { Maximum = 1000 };
    readonly Button start = new Button();
    readonly Button stop = new Button { Text = "关闭" };
    CancellationTokenSource active;

    ModelDownload()
    {
        Text = "会议录音笔 · 本地纪要模型";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Font = new Font("Microsoft YaHei UI", 10);
        BackColor = Color.White;
        ClientSize = new Size(520, 278);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;
        var title = new Label { Text = "Qwen3 1.7B   ·   1.11 GB", Font = new Font(Font.FontFamily, 14, FontStyle.Bold) };
        var help = new Label { Text = "下载后可在本机提炼结论和行动项。下载只获取模型，不发送会议资料。\n不下载也可以录音、转写和查看摘录。" };
        var label = new Label { Text = "下载来源" };
        title.SetBounds(22, 16, 476, 34);
        help.SetBounds(24, 54, 475, 48);
        label.SetBounds(24, 113, 84, 26);
        source.SetBounds(110, 110, 388, 30);
        source.Items.AddRange(new object[] { "GitHub Release", "Hugging Face · Unsloth" });
        source.SelectedIndex = 0;
        bar.SetBounds(24, 153, 474, 12);
        status.SetBounds(23, 174, 474, 48);
        start.SetBounds(258, 225, 122, 36);
        stop.SetBounds(390, 225, 108, 36);
        Controls.AddRange(new Control[] { title, help, label, source, bar, status, start, stop });
        bool exists = File.Exists(SummaryModel.FilePath);
        start.Text = exists ? "校验已有模型" : "下载模型";
        source.Enabled = !exists;
        status.Text = exists ? "已找到模型，可直接使用或校验文件。" : "保存到当前目录的 models 文件夹，支持断点续传。";
        start.Click += Download;
        stop.Click += delegate { if (active == null) Close(); else active.Cancel(); };
        FormClosing += delegate(object sender, FormClosingEventArgs e) {
            if (active != null) { e.Cancel = true; active.Cancel(); }
        };
        AutoScaleDimensions = new SizeF(96F, 96F);
        AutoScaleMode = AutoScaleMode.Dpi;
    }

    void ShowProgress(long n)
    {
        bar.Value = n < 0 ? 1000 : (int)(1000 * n / SummaryModel.Size);
        status.Text = n < 0 ? "正在校验 SHA-256…" :
            string.Format("已下载 {0:N1} / 1,107.4 MB   ·   {1:P1}", n / 1000000.0, (double)n / SummaryModel.Size);
    }

    async void Download(object sender, EventArgs e)
    {
        if (active != null) return;
        start.Enabled = source.Enabled = false;
        stop.Text = "暂停";
        active = new CancellationTokenSource();
        try {
            using (var client = new HttpClient()) {
                client.DefaultRequestHeaders.UserAgent.ParseAdd("MeetingAI-Model/1.0");
                await SummaryModel.Install(client, source.SelectedIndex == 0 ? SummaryModel.GitHub :
                                           SummaryModel.HuggingFace, ShowProgress, active.Token);
            }
            status.Text = "校验通过。下次选择“仅本机整理”即可生成纪要。\n已有录音可在“全部记录”中选择“重新整理”。";
        } catch (Exception err) {
            status.Text = active.IsCancellationRequested ? "下载已暂停。再次点击可继续。" :
                err is InvalidDataException ? err.Message :
                "未能完成下载。请检查网络、可用空间和写入权限，或切换下载来源。";
            start.Enabled = true;
            source.Enabled = !File.Exists(SummaryModel.FilePath);
            start.Text = "重试";
        } finally {
            stop.Text = "关闭";
            active.Dispose();
            active = null;
        }
    }

    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length != 0) {
            try { return args.Length == 1 && args[0] == "--check" && SummaryModel.Verified(SummaryModel.FilePath) ? 0 : 1; }
            catch { return 1; }
        }
        Application.EnableVisualStyles();
        ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new ModelDownload());
        return 0;
    }
}
