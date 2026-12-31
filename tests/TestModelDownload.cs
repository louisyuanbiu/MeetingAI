// Offline integration test using a local read-only reference model. Compile into
// an empty dltest directory with Framework64 csc, then pass the GGUF path.
// csc /codepage:65001 /r:System.Net.Http.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll /main:TestModelDownload /out:dltest\TestModelDownload.exe tools\ModelDownload.cs tests\TestModelDownload.cs
using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Threading;
using System.Threading.Tasks;

sealed class TestModelDownload : HttpMessageHandler
{
    const int TailBytes = 1024 * 1024;
    const long Size = SummaryModel.Size;
    const long Offset = Size - TailBytes;
    const string FakeUrl = "https://offline.invalid/fixture";
    static readonly string Model = SummaryModel.FilePath;
    static readonly string Part = Model + ".part";
    static byte[] tail;
    readonly string response;
    int calls;

    TestModelDownload(string response) { this.response = response; }
    static void Check(bool ok, string message) { if (!ok) throw new Exception(message); }

    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage req, CancellationToken token)
    {
        ++calls;
        Check(response != "no-http", "Unexpected HTTP attempt");
        Check(calls == 1 && req.Method == HttpMethod.Get && req.RequestUri.AbsoluteUri == FakeUrl, "Wrong request");
        Check(req.Headers.Range != null && req.Headers.Range.ToString() == "bytes=" + Offset + "-", "Wrong Range header");
        byte[] payload = (byte[])tail.Clone();
        if (response == "bad-hash") payload[0] ^= 1;
        if (response == "short" || response == "interrupted") Array.Resize(ref payload, TailBytes / 2);
        var res = new HttpResponseMessage(HttpStatusCode.PartialContent);
        res.Content = new ByteArrayContent(payload);
        if (response != "missing-range") {
            long start = response == "wrong-offset" ? Offset - 17 : Offset;
            long total = response == "wrong-total" ? Size + 1 : Size;
            long last = response == "short" ? start + payload.Length - 1 : Size - 1;
            res.Content.Headers.ContentRange = new ContentRangeHeaderValue(start, last, total);
        }
        if (response == "interrupted") res.Content.Headers.ContentLength = TailBytes;
        return Task.FromResult(res);
    }

    static List<long> Attempt(string response, Type expected, string text)
    {
        var recorded = new List<long>();
        var fake = new TestModelDownload(response);
        Exception caught = null;
        using (var client = new HttpClient(fake)) {
            try { SummaryModel.Install(client, FakeUrl, recorded.Add, CancellationToken.None).GetAwaiter().GetResult(); }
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

    static int Main(string[] args)
    {
        try {
            var here = new DirectoryInfo(AppDomain.CurrentDomain.BaseDirectory);
            Check(args.Length == 1 && here.Name == "dltest", "Run the test from an empty dltest folder with a path to the reference GGUF.");
            string source = Path.GetFullPath(args[0]);
            Check(!Directory.Exists(Path.GetDirectoryName(Model)) && SummaryModel.Verified(source), "Unexpected files");
            Directory.CreateDirectory(Path.GetDirectoryName(Model));
            using (var input = File.OpenRead(source)) {
                using (var output = File.Open(Part, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    input.CopyTo(output, 1024 * 1024);
                input.Position = Offset;
                using (var reader = new BinaryReader(input)) tail = reader.ReadBytes(TailBytes);
            }
            Check(tail.Length == TailBytes, "Missing test data");
            Truncate(Offset);
            foreach (string variant in new[] { "missing-range", "wrong-offset", "wrong-total", "short" }) {
                Attempt(variant, typeof(InvalidDataException), variant == "short" ? "文件大小不符" : "无法续传");
                Check(!File.Exists(Model) && new FileInfo(Part).Length == Offset, "Unexpected mutation after invalid range");
                Console.WriteLine("PASS rejected " + variant + " and preserved partial file");
            }
            var steps = Attempt("valid", null, null);
            Check(steps.Count == 3 && steps[0] == Offset && steps[1] == Size && steps[2] == -1, "Unexpected progress");
            Check(File.Exists(Model) && !File.Exists(Part) && SummaryModel.Verified(Model), "Missing verified output");
            Console.WriteLine("PASS resumed at " + Offset + ", received final 1 MiB, verified and moved");
            var existing = Attempt("no-http", null, null);
            Check(existing.Count == 1 && existing[0] == -1, "Unexpected verified existing progress");
            Console.WriteLine("PASS existing valid model with zero requests");
            using (var f = File.Open(Model, FileMode.Open, FileAccess.Write, FileShare.None)) {
                f.Position = Size - 1;
                f.WriteByte((byte)(tail[tail.Length - 1] ^ 1));
            }
            Attempt("no-http", typeof(InvalidDataException), "已有模型校验不符");
            Check(File.Exists(Model) && new FileInfo(Model).Length == Size && !File.Exists(Part), "Invalid existing model replaced");
            Console.WriteLine("PASS existing invalid model rejected and preserved with zero requests");
            File.Move(Model, Part);
            Truncate(Offset);
            Attempt("interrupted", typeof(IOException), "下载中断");
            Check(!File.Exists(Model) && new FileInfo(Part).Length == Offset + TailBytes/2, "Partial response not preserved");
            Console.WriteLine("PASS interrupted 206 retains received bytes but does not publish");
            Truncate(Offset);
            Attempt("bad-hash", typeof(InvalidDataException), "模型校验失败");
            Check(!File.Exists(Model) && !File.Exists(Part), "Corrupt new download not rejected");
            Console.WriteLine("PASS corrupt final 1 MiB rejected and unverified temporary file cleared");
            Directory.Delete(Path.GetDirectoryName(Model));
            return 0;
        } catch (Exception ex) { Console.WriteLine(ex.ToString()); return 1; }
    }
}
