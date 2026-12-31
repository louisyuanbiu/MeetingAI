// Offline integration test using a local read-only reference model. Compile into
// an empty dltest directory with Framework64 csc, then pass the GGUF path
// and optionally the directory containing the four release component ZIPs.
// csc /codepage:65001 /r:System.Net.Http.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll /r:System.IO.Compression.dll /resource:tools\portable-components.txt,components.txt /main:TestModelDownload /out:dltest\TestModelDownload.exe tools\ModelDownload.cs tests\TestModelDownload.cs
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

sealed class TestModelDownload : HttpMessageHandler
{
    const int TailBytes = 1024 * 1024;
    static readonly ModelPack[] Packs = ModelPack.Load();
    static readonly ModelPack Summary = Packs.Single(p => p.Raw);
    static readonly long Size = Summary.Size;
    static readonly long Offset = Size - TailBytes;
    static readonly string Model = Summary.Files.Single().Target;
    static readonly string Part = Summary.Part;
    static byte[] tail;
    readonly string response, expectedUrl, zipSource;
    int calls;

    TestModelDownload(string response, string expectedUrl, string zipSource) {
        this.response = response;
        this.expectedUrl = expectedUrl;
        this.zipSource = zipSource;
    }
    static void Check(bool ok, string message) { if (!ok) throw new Exception(message); }

    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage req, CancellationToken token)
    {
        ++calls;
        Check(response != "no-http", "Unexpected HTTP attempt");
        Check(calls == 1 && req.Method == HttpMethod.Get && req.RequestUri.AbsoluteUri == expectedUrl, "Wrong request");
        if (zipSource != null) {
            Check(req.Headers.Range == null, "Unexpected partial request for fresh ZIP");
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) {
                Content = new StreamContent(File.OpenRead(zipSource))
            });
        }
        Check(req.Headers.Range != null && req.Headers.Range.ToString() == "bytes=" + Offset + "-", "Wrong Range header");
        byte[] payload = (byte[])tail.Clone();
        if (response == "bad-hash") payload[0] ^= 1;
        if (response == "short" || response == "interrupted") Array.Resize(ref payload, TailBytes / 2);
        var res = new HttpResponseMessage(HttpStatusCode.PartialContent);
        res.Content = new ByteArrayContent(payload);
        if (response != "missing-range") {
            long start = response == "wrong-offset" ? Offset - 17 : Offset;
            long total = response == "wrong-total" ? Size + 1 : Size;
            long last = response == "wrong-last" ? Size - 2 : Size - 1;
            res.Content.Headers.ContentRange = new ContentRangeHeaderValue(start, last, total);
        }
        if (response == "interrupted") res.Content.Headers.ContentLength = TailBytes;
        return Task.FromResult(res);
    }

    static List<long> Attempt(string response, Type expected, string text,
                              ModelPack pack = null, bool mirror = false, string zipSource = null)
    {
        if (pack == null) pack = Summary;
        var recorded = new List<long>();
        var fake = new TestModelDownload(response, (mirror && pack.Raw ? ModelPack.Mirror : ModelPack.GitHub) + pack.Name, zipSource);
        Exception caught = null;
        using (var client = new HttpClient(fake)) {
            try { pack.Install(client, mirror, recorded.Add, CancellationToken.None).GetAwaiter().GetResult(); }
            catch (Exception ex) { caught = ex; }
        }
        Check(fake.calls == (response == "no-http" ? 0 : 1), "Unexpected HTTP call count");
        if (expected == null) { if (caught != null) throw caught; }
        else {
            Check(caught != null && caught.GetType() == expected, "Wrong failure for " + response + " " + caught);
            Check(caught.Message.Contains(text), "Wrong message: " + caught.Message);
        }
        return recorded;
    }
    static void Truncate(long size) {
        using (var file = File.Open(Part, FileMode.Open, FileAccess.Write, FileShare.None)) file.SetLength(size);
    }

    static void CheckChoices()
    {
        // Construct controls only. Restore the calling context before waiting on async I/O.
        var original = SynchronizationContext.Current;
        try {
            using (var form = new ModelDownload(Packs, false)) {
                var choices = form.Controls.OfType<CheckBox>().OrderBy(x => x.Top).ToArray();
                Check(choices.Length == 6 && choices[0].Checked && choices[1].Checked && choices.Skip(2).All(c => !c.Checked),
                      "Default selection must request the speech engine and ASR");
                choices[0].Checked = false;
                Check(!choices[1].Checked, "ASR requires the speech engine");
                choices[1].Checked = true;
                Check(choices[0].Checked, "ASR must select the speech engine");
                choices[0].Checked = false;
                choices[2].Checked = true;
                Check(choices[0].Checked && choices[1].Checked && !choices[3].Checked && !choices[4].Checked,
                      "Speakers must select the speech engine and ASR");
                choices[1].Checked = false;
                Check(!choices[2].Checked, "Turning off ASR left speakers selected");
                choices[0].Checked = false;
                choices[4].Checked = true;
                Check(choices[0].Checked && choices[1].Checked && choices[3].Checked && choices[5].Enabled,
                      "Summary must select both engines and ASR");
                choices[3].Checked = false;
                Check(!choices[4].Checked && !choices[5].Enabled, "Summary engine dependency lost");
                choices[4].Checked = true;
                choices[0].Checked = false;
                Check(choices.Take(5).All(c => !c.Checked) && !choices[5].Enabled, "Speech engine dependency lost");
            }
            using (var form = new ModelDownload(Packs, true)) {
                var choices = form.Controls.OfType<CheckBox>().OrderBy(x => x.Top).ToArray();
                Check(choices[0].Checked && choices[1].Checked && !choices[2].Checked && choices[3].Checked && choices[4].Checked,
                      "Wrong summary preselection");
            }
        } finally { SynchronizationContext.SetSynchronizationContext(original); }
        Console.WriteLine("PASS component dependencies and summary preselection without showing a window");
    }

    static void CheckZip(ModelPack pack, string directory)
    {
        string reference = Path.Combine(directory, pack.Name);
        Check(pack.Verified(reference), "Unexpected component " + pack.Name);
        if (pack.Name == "MeetingAI-llama.zip") {
            // Even with the GGUF mirror enabled, a ZIP always uses the release URL.
            Attempt("fresh", null, null, pack, true, reference);
        } else {
            File.WriteAllText(pack.Target, "incomplete package");
            Attempt("no-http", typeof(InvalidDataException), "本地组件包校验失败", pack);
            Check(File.ReadAllText(pack.Target) == "incomplete package" && !pack.Files.Any(f => File.Exists(f.Target)),
                  "Invalid local archive was modified or published");
            File.Delete(pack.Target);
            File.Copy(reference, pack.Target);
            Attempt("no-http", null, null, pack);
            Check(pack.Verified(pack.Target), "Local archive not preserved");
            File.Delete(pack.Target);
        }
        Check(pack.Installed && !File.Exists(pack.Part), "Incomplete installation: " + pack.Name);
        pack.CheckExisting(true);
        Check(!Directory.EnumerateDirectories(ModelPack.Cache).Any(), "Temporary files left behind");
        Console.WriteLine("PASS verified " + pack.Name + " and all " + pack.Files.Count + " extracted files");
    }

    [STAThread]
    static int Main(string[] args)
    {
        try {
            var here = new DirectoryInfo(AppDomain.CurrentDomain.BaseDirectory);
            Check((args.Length == 1 || args.Length == 2) && here.Name == "dltest",
                  "Run from an empty dltest folder and pass a reference GGUF and optional ZIP folder.");
            string source = Path.GetFullPath(args[0]);
            Check(!here.EnumerateDirectories().Any() && !Packs.Any(p => File.Exists(p.Target)) &&
                  Summary.Verified(source), "Unexpected files");
            Check(ModelPack.GitHub.EndsWith("/v1.1.0/"), "Unexpected release URL");
            Check(Packs.Select(p => p.Name).SequenceEqual(new[] {"MeetingAI-Engine.zip","MeetingAI-ASR.zip",
                  "MeetingAI-Speakers.zip","MeetingAI-llama.zip","Qwen3-1.7B-Q4_K_M.gguf"}),
                  "Install order must put the speech engine first");
            Check(Packs[0].Files.All(f => f.Name.StartsWith("engine/") && f.Name.EndsWith(".dll")),
                  "Unexpected speech engine contents");
            CheckChoices();
            Directory.CreateDirectory(ModelPack.Cache);
            using (var input = File.OpenRead(source)) {
                using (var output = File.Open(Part, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    input.CopyTo(output, 1024 * 1024);
                input.Position = Offset;
                using (var reader = new BinaryReader(input)) tail = reader.ReadBytes(TailBytes);
            }
            Check(tail.Length == TailBytes, "Missing test data");
            Truncate(Offset);
            foreach (string variant in new[] { "missing-range", "wrong-offset", "wrong-total", "wrong-last", "short" }) {
                Attempt(variant, typeof(InvalidDataException), variant == "short" ? "文件大小不符" : "无法续传");
                Check(!File.Exists(Model) && new FileInfo(Part).Length == Offset, "Unexpected mutation after invalid range");
                Console.WriteLine("PASS rejected " + variant + " and preserved partial file");
            }
            var steps = Attempt("valid", null, null, Summary, true);
            Check(steps.SequenceEqual(new long[] {-1, Offset, Size, -1}), "Unexpected progress");
            Check(Summary.Installed && !File.Exists(Part) && Summary.Verified(Model), "Missing verified output");
            Console.WriteLine("PASS resumed at " + Offset + ", received final 1 MiB, verified and moved");
            var existing = Attempt("no-http", null, null);
            Check(existing.Count == 1 && existing[0] == -1, "Unexpected verified existing progress");
            Console.WriteLine("PASS existing valid model with zero requests");
            using (var f = File.Open(Model, FileMode.Open, FileAccess.Write, FileShare.None)) {
                f.Position = Size - 1;
                f.WriteByte((byte)(tail[tail.Length - 1] ^ 1));
            }
            Attempt("no-http", typeof(InvalidDataException), "已有文件校验不符");
            Check(File.Exists(Model) && new FileInfo(Model).Length == Size && !File.Exists(Part), "Invalid existing model replaced");
            Console.WriteLine("PASS existing invalid model rejected and preserved with zero requests");
            File.Move(Model, Part);
            Truncate(Offset);
            Attempt("interrupted", typeof(IOException), "下载中断");
            Check(!File.Exists(Model) && new FileInfo(Part).Length == Offset + TailBytes/2, "Partial response not preserved");
            Console.WriteLine("PASS interrupted 206 retains received bytes but does not publish");
            Truncate(Offset);
            Attempt("bad-hash", typeof(InvalidDataException), "下载校验失败");
            Check(!File.Exists(Model) && !File.Exists(Part), "Corrupt new download not rejected");
            Console.WriteLine("PASS corrupt final 1 MiB rejected and unverified temporary file cleared");
            if (args.Length == 2) {
                foreach (var pack in Packs.Where(p => !p.Raw)) CheckZip(pack, Path.GetFullPath(args[1]));
                foreach (var pack in Packs.Where(p => !p.Raw))
                    foreach (var file in pack.Files) File.Delete(file.Target);
                Directory.Delete(Path.Combine(Asset.Root,"models","sherpa-onnx-pyannote-segmentation-3-0"));
                Directory.Delete(Path.Combine(Asset.Root,"llama"));
                Directory.Delete(Path.Combine(Asset.Root,"engine"));
            }
            Directory.Delete(Path.GetDirectoryName(Model));
            Directory.Delete(ModelPack.Cache);
            return 0;
        } catch (Exception ex) { Console.WriteLine(ex.ToString()); return 1; }
    }
}
