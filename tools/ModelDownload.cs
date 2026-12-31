using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Security.Cryptography;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

// Only files named in the embedded release manifest can be installed.
class Asset
{
    public readonly string Name, Hash;
    public readonly long Size;
    public static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    public string Target { get { return Path.Combine(Root, Name); } }
    public Asset(string line)
    {
        string[] fields = line.Split(' ');
        Name = fields[0];
        Size = long.Parse(fields[1]);
        Hash = fields[2];
    }
    public bool Present(string path)
    {
        return File.Exists(path) && new FileInfo(path).Length == Size;
    }
    public bool Verified(string path)
    {
        if (!Present(path)) return false;
        using (var sha = SHA256.Create())
        using (var input = File.OpenRead(path))
            return string.Equals(BitConverter.ToString(sha.ComputeHash(input)).Replace("-", ""),
                                 Hash, StringComparison.OrdinalIgnoreCase);
    }
}

sealed class ModelPack : Asset
{
    public const string GitHub = "https://github.com/louisyuanbiu/MeetingAI/releases/download/v1.1.0/";
    public const string Mirror = "https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/resolve/d7f544eead698dbd1f15126ef60b45a1e1933222/";
    public readonly List<Asset> Files = new List<Asset>();
    public static readonly string Cache = Path.Combine(Root, ".meetingai-downloads");
    public string Part { get { return Path.Combine(Cache, Name + ".part"); } }
    public bool Installed { get { return Files.All(f => f.Present(f.Target)); } }
    public bool Raw { get { return Name.EndsWith(".gguf"); } }
    public ModelPack(string line) : base(line) {}
    public static ModelPack[] Load()
    {
        var packs = new List<ModelPack>();
        using (var reader = new StreamReader(typeof(ModelPack).Assembly.GetManifestResourceStream("components.txt"))) {
            string line;
            while ((line = reader.ReadLine()) != null) {
                if (line.StartsWith("@")) packs.Add(new ModelPack(line.Substring(1)));
                else if (line.Length != 0) packs.Last().Files.Add(new Asset(line));
            }
        }
        // Display and install prerequisites first, independently of manifest order.
        var order = new[] { "MeetingAI-Engine.zip", "MeetingAI-ASR.zip", "MeetingAI-Speakers.zip",
                            "MeetingAI-llama.zip", "Qwen3-1.7B-Q4_K_M.gguf" };
        var ordered = packs.OrderBy(p => Array.IndexOf(order, p.Name)).ToArray();
        if (!ordered.Select(p => p.Name).SequenceEqual(order) || ordered.Any(p => p.Files.Count == 0))
            throw new InvalidDataException("组件清单不完整。");
        return ordered;
    }

    async Task Download(HttpClient client, string url, Action<long> progress, CancellationToken cancel)
    {
        string part = Part;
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
                            if (range == null || range.From != offset || range.Length != Size || range.To != Size - 1)
                                throw new InvalidDataException("无法续传，请检查下载来源后重试。");
                        } else if (reply.StatusCode == HttpStatusCode.OK) {
                            offset = 0;
                        } else throw new InvalidDataException("下载来源没有返回模型文件。");
                        long? remaining = reply.Content.Headers.ContentLength;
                        if (remaining.HasValue && remaining.Value != Size - offset)
                            throw new InvalidDataException("文件大小不符，请检查下载来源后重试。");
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
    }

    public void CheckExisting(bool requireAll)
    {
        foreach (var file in Files) {
            if (File.Exists(file.Target)) {
                if (!file.Verified(file.Target))
                    throw new InvalidDataException("已有文件校验不符，请先移走再重试。未覆盖 " + file.Name);
            } else if (requireAll) throw new InvalidDataException("缺少 " + file.Name);
        }
    }

    void Publish(string package, bool imported, CancellationToken cancel)
    {
        if (!Verified(package)) {
            if (!imported) File.Delete(package);
            throw new InvalidDataException(imported ? "本地组件包校验失败，请检查 " + Name : "下载校验失败，请重试。");
        }
        cancel.ThrowIfCancellationRequested();
        if (Raw && !imported) {
            Directory.CreateDirectory(Path.GetDirectoryName(Files[0].Target));
            File.Move(package, Files[0].Target);
            return;
        }
        string temp = Directory.CreateDirectory(Path.Combine(Cache, Guid.NewGuid().ToString("N"))).FullName;
        var staged = new Dictionary<Asset,string>();
        try {
            using (var stream = File.OpenRead(package))
            using (var zip = Raw ? null : new ZipArchive(stream, ZipArchiveMode.Read)) {
                foreach (var item in Files) {
                    cancel.ThrowIfCancellationRequested();
                    if (item.Verified(item.Target)) continue;
                    string dest = Path.Combine(temp, staged.Count.ToString());
                    staged.Add(item, dest);
                    var entry = Raw ? null : zip.GetEntry(item.Name);
                    if (!Raw && (entry == null || entry.Length != item.Size))
                        throw new InvalidDataException("组件包文件不完整。" + item.Name);
                    using (var input = Raw ? (Stream)stream : entry.Open())
                    using (var output = new FileStream(dest, FileMode.CreateNew, FileAccess.Write))
                        input.CopyTo(output);
                    if (!item.Verified(dest)) throw new InvalidDataException("组件校验失败。" + item.Name);
                }
            }
            cancel.ThrowIfCancellationRequested();
            // Move the executable or main weight last. Existing installations are never overwritten.
            foreach (var item in staged.Keys.OrderBy(x => x.Name.EndsWith(".exe") || x.Size > 30000000)) {
                Directory.CreateDirectory(Path.GetDirectoryName(item.Target));
                File.Move(staged[item], item.Target);
            }
            if (!imported) File.Delete(package);
        } finally {
            foreach (string path in staged.Values) File.Delete(path);
            Directory.Delete(temp);
        }
    }

    public async Task Install(HttpClient client, bool mirror, Action<long> progress, CancellationToken cancel)
    {
        Directory.CreateDirectory(Cache);
        using (var guard = new FileStream(Path.Combine(Cache, "install.lock"), FileMode.OpenOrCreate,
                                          FileAccess.Write, FileShare.None, 1, FileOptions.DeleteOnClose)) {
            progress(-1);
            await Task.Run(() => CheckExisting(false), cancel);
            if (Installed) return;
            bool imported = File.Exists(Target);
            if (!imported) await Download(client, (mirror && Raw ? Mirror : GitHub) + Name, progress, cancel);
            cancel.ThrowIfCancellationRequested();
            progress(-1);
            await Task.Run(() => Publish(imported ? Target : Part, imported, cancel), cancel);
        }
    }
}

sealed class ModelDownload : Form
{
    const int Engine = 0, Speech = 1, Speakers = 2, Llama = 3, Summary = 4;
    static readonly string[] Names = { "语音引擎", "语音转写", "发言人区分", "本地纪要引擎", "本地纪要模型" };
    static readonly string[] Descriptions = {
        "转写和发言人区分共用", "生成逐字稿和发言摘录", "为不同说话人添加编号",
        "运行本地模型 · llama.cpp", "提炼结论与行动项 · Qwen3 1.7B"
    };
    static readonly Color Ink = Color.FromArgb(24, 43, 67), Muted = Color.FromArgb(71, 91, 113),
                          Accent = Color.FromArgb(0, 103, 102);
    readonly ModelPack[] packs;
    readonly CheckBox[] select = new CheckBox[Names.Length];
    readonly Label[] states = new Label[Names.Length];
    readonly CheckBox mirror = new CheckBox { Text = "Qwen 模型改用 Hugging Face 下载" };
    readonly ProgressBar bar = new ProgressBar { Maximum = 1000 };
    readonly Label total, info;
    readonly Button install = new Button { Text = "下载并安装", BackColor = Accent, ForeColor = Color.White, FlatStyle = FlatStyle.Flat };
    readonly Button verify = new Button { Text = "校验已安装" };
    readonly Button close = new Button { Text = "关闭" };
    bool refreshing;
    CancellationTokenSource active;

    void Place(Control control, int x, int y, int width, int height)
    {
        control.SetBounds(x, y, width, height);
        Controls.Add(control);
    }
    Label Caption(string text, int x, int y, int w, int h)
    {
        var label = new Label { Text = text, ForeColor = Muted, TextAlign = ContentAlignment.MiddleLeft };
        Place(label, x, y, w, h);
        return label;
    }
    static string SizeText(long size)
    {
        return size >= 1000000000 ? (size / 1e9).ToString("0.00") + " GB" : (size / 1e6).ToString("0.#") + " MB";
    }
    public ModelDownload(ModelPack[] components, bool summary)
    {
        packs = components;
        Text = "会议录音笔 · 模型下载管理器";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Font = new Font("Microsoft YaHei UI", 10);
        ForeColor = Ink;
        BackColor = Color.White;
        ClientSize = new Size(700, 496);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;

        var title = Caption("选择本机功能", 24, 14, 310, 40);
        title.Font = new Font(Font.FontFamily, 16, FontStyle.Bold);
        title.ForeColor = Ink;
        total = Caption("", 340, 15, 334, 40);
        total.TextAlign = ContentAlignment.MiddleRight;
        total.ForeColor = Accent;
        Caption("录音、录屏和回放无需下载。安装组件只获取文件，不发送会议内容。", 25, 54, 655, 28);
        for (int i = 0; i < packs.Length; i++) {
            int row = i, y = 85 + i * 41;
            Caption("", 25, y, 650, 1).BackColor = Color.FromArgb(222, 230, 237);
            select[i] = new CheckBox { Text = Names[i] };
            Place(select[i], 26, y + 3, 148, 35);
            Caption(Descriptions[i], 180, y + 3, 265, 35);
            Caption(SizeText(packs[i].Size), 452, y + 3, 98, 35);
            states[i] = Caption("", 550, y + 3, 124, 35);
            states[i].TextAlign = ContentAlignment.MiddleRight;
            select[i].CheckedChanged += delegate { UpdateChoices(row); };
        }
        Caption("", 25, 290, 650, 1).BackColor = Color.FromArgb(222, 230, 237);
        Place(mirror, 25, 300, 365, 34);
        Caption("默认来源  GitHub Release", 409, 300, 265, 34).TextAlign = ContentAlignment.MiddleRight;
        Place(bar, 25, 345, 649, 9);
        info = Caption("自动勾选所需组件。支持暂停续传，也可将组件包放在程序旁边再安装。", 24, 361, 650, 57);
        Place(verify, 24, 433, 130, 40);
        Place(install, 392, 433, 156, 40);
        Place(close, 560, 433, 114, 40);
        install.Click += delegate { Run(false); };
        verify.Click += delegate { Run(true); };
        close.Click += delegate { if (active == null) Close(); else active.Cancel(); };
        FormClosing += delegate(object sender, FormClosingEventArgs e) {
            if (active != null) { active.Cancel(); e.Cancel = true; }
        };
        AutoScaleDimensions = new SizeF(96F, 96F);
        AutoScaleMode = AutoScaleMode.Dpi;
        refreshing = true;
        select[Engine].Checked = !packs[Engine].Installed;
        select[Speech].Checked = !packs[Speech].Installed;
        if (summary) {
            select[Llama].Checked = !packs[Llama].Installed;
            select[Summary].Checked = !packs[Summary].Installed &&
                !File.Exists(Path.Combine(Asset.Root, "models", "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"));
        }
        refreshing = false;
        UpdateChoices(-1);
    }

    void UpdateChoices(int changed)
    {
        if (refreshing) return;
        refreshing = true;
        if (changed == Engine && !select[Engine].Checked) {
            select[Speech].Checked = select[Speakers].Checked = false;
            select[Llama].Checked = select[Summary].Checked = false;
        }
        if (changed == Speech && !select[Speech].Checked)
            select[Speakers].Checked = select[Summary].Checked = false;
        if (changed == Llama && !select[Llama].Checked) select[Summary].Checked = false;
        if (select[Summary].Checked && !packs[Llama].Installed) select[Llama].Checked = true;
        if ((select[Speakers].Checked || select[Summary].Checked) && !packs[Speech].Installed)
            select[Speech].Checked = true;
        if ((select[Speech].Checked || select[Speakers].Checked || select[Llama].Checked || select[Summary].Checked)
            && !packs[Engine].Installed) select[Engine].Checked = true;
        long bytes = 0;
        bool any = false;
        for (int i = 0; i < packs.Length; i++) {
            ModelPack pack = packs[i];
            bool ready = pack.Installed, local = File.Exists(pack.Target);
            if (ready) select[i].Checked = false;
            select[i].Enabled = !ready && active == null;
            states[i].ForeColor = ready ? Accent : Muted;
            states[i].Text = ready ? "已安装" : local ? "本地安装包" : File.Exists(pack.Part) ? "可续传" :
                pack.Files.Any(f => File.Exists(f.Target)) ? "未完整安装" : "未安装";
            if (select[i].Checked) {
                any = true;
                if (!local) {
                    long saved = File.Exists(pack.Part) ? new FileInfo(pack.Part).Length : 0;
                    bytes += saved <= pack.Size ? pack.Size - saved : pack.Size;
                }
            }
        }
        total.Text = any ? "还需下载  " + SizeText(bytes) : "请勾选需要的组件";
        if (packs.All(p => p.Installed)) total.Text = "全部组件已安装";
        install.Enabled = any && active == null;
        verify.Enabled = active == null && packs.Any(p => p.Files.Any(f => File.Exists(f.Target)));
        mirror.Enabled = active == null && select[Summary].Checked && !File.Exists(packs[Summary].Target);
        refreshing = false;
    }

    async void Run(bool checkOnly)
    {
        if (active != null) return;
        active = new CancellationTokenSource();
        close.Text = "暂停";
        UpdateChoices(-1);
        int row = 0;
        try {
            using (var client = new HttpClient()) {
                client.DefaultRequestHeaders.UserAgent.ParseAdd("MeetingAI-Models/1.1");
                for (; row < packs.Length; row++) {
                    active.Token.ThrowIfCancellationRequested();
                    var pack = packs[row];
                    if (checkOnly) {
                        if (!pack.Files.Any(f => File.Exists(f.Target))) continue;
                        info.Text = "正在校验 " + Names[row] + "…";
                        await Task.Run(() => pack.CheckExisting(true), active.Token);
                    } else {
                        if (!select[row].Checked) continue;
                        await pack.Install(client, mirror.Checked, n => {
                            bar.Value = n < 0 ? 0 : (int)(n * 1000 / pack.Size);
                            info.Text = Names[row] + (n < 0 ? " · 正在校验并安装…" :
                                " · " + SizeText(n) + " / " + SizeText(pack.Size) + "    " + (n / (double)pack.Size).ToString("P1"));
                        }, active.Token);
                    }
                    states[row].Text = "已校验";
                    states[row].ForeColor = Accent;
                }
            }
            bar.Value = 1000;
            info.Text = checkOnly ? "已安装的组件全部通过 SHA-256 校验。" :
                "所选组件已安装并通过校验。已有录音可在“全部记录”中重新整理。";
        } catch (Exception error) {
            info.Text = active.IsCancellationRequested ? "已暂停。重新选择组件后可继续下载。" :
                error is InvalidDataException ? error.Message :
                "未能完成操作。请检查网络、可用空间、目录权限或其他正在运行的下载管理器。";
        } finally {
            close.Text = "关闭";
            active.Dispose();
            active = null;
            UpdateChoices(-1);
        }
    }

    [STAThread]
    static int Main(string[] args)
    {
        bool check = args.Contains("--check");
        try {
            var packs = ModelPack.Load();
            if (check) {
                foreach (ModelPack pack in packs) pack.CheckExisting(true);
                return 0;
            }
            ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new ModelDownload(packs, args.Contains("--summary")));
            return 0;
        } catch (Exception e) {
            if (!check) MessageBox.Show(e.Message, "无法打开模型下载管理器");
            return 1;
        }
    }
}
