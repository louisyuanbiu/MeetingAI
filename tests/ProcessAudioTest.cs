// Run only as bin\ProcessAudioTest.exe --tones. Two quiet, brief calibration
// signals. No microphone, global loopback, volume changes or audio files.
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using NAudio.CoreAudioApi;
using NAudio.Wave;

namespace MeetingAI
{
    internal static class ProcessAudioTest
    {
        const int Rate = 48000;
        const int Frames = Rate * 11 / 10;
        const int A = 600, B = 1500;
        static long Now() { return (long)(Stopwatch.GetTimestamp() * (10000000.0 / Stopwatch.Frequency)); }

        // Capture includes descendants of a selected process, so the renderers
        // must be siblings. Each has an independent PID and session.
        static Process StartRenderer(int hz, string group)
        {
            return Process.Start(new ProcessStartInfo {
                FileName = Process.GetCurrentProcess().MainModule.FileName,
                Arguments = "--emit-" + hz + " " + group,
                UseShellExecute = false,
                CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden
            });
        }

        static string Signal(string group, string key)
        {
            return @"Local\MeetingAI-AudioTest-" + group + "-" + key;
        }

        static void Emit(int hz, string group)
        {
            // Peak of 20/32768 (-64.3 dBFS), 100 ms ramps both ends.
            var pcm = new short[Frames * 2];
            // B continues rendering digital silence for 400 ms while A is live.
            int end = hz == A ? Frames : Rate * 7 / 10;
            for (int i = 0; i < end; ++i) {
                double ramp = Math.Min(1.0, Math.Min(i, end - 1 - i) / (Rate * .1));
                pcm[i*2] = pcm[i*2+1] = (short)Math.Round(20 * ramp * Math.Sin(2*Math.PI*hz*i/Rate));
            }
            using (var ready = EventWaitHandle.OpenExisting(Signal(group, hz.ToString())))
            using (var go = EventWaitHandle.OpenExisting(Signal(group, "start")))
            using (var done = EventWaitHandle.OpenExisting(Signal(group, "done")))
            using (var devices = new MMDeviceEnumerator())
            using (var speaker = devices.GetDefaultAudioEndpoint(DataFlow.Render, Role.Multimedia))
            using (var client = speaker.AudioClient) {
                client.Initialize(AudioClientShareMode.Shared, AudioClientStreamFlags.AutoConvertPcm |
                    AudioClientStreamFlags.SrcDefaultQuality | AudioClientStreamFlags.NoPersist,
                    1600000, 0, new WaveFormat(Rate, 16, 2), Guid.NewGuid());
                var renderer = client.AudioRenderClient;
                int frames = Math.Min(Frames, client.BufferSize);
                Marshal.Copy(pcm, 0, renderer.GetBuffer(frames), frames*2);
                renderer.ReleaseBuffer(frames, AudioClientBufferFlags.None);
                ready.Set();
                if (WaitHandle.WaitAny(new WaitHandle[]{go,done}, 20000) != 0) return;
                client.Start();
                try {
                    var clock = Stopwatch.StartNew();
                    while (clock.ElapsedMilliseconds < 1550 && !done.WaitOne(4)) {
                        int padding = client.CurrentPadding;
                        if (frames == Frames && padding == 0) break;
                        int count = Math.Min(client.BufferSize-padding, Frames-frames);
                        if (count <= 0) continue;
                        Marshal.Copy(pcm, frames*2, renderer.GetBuffer(count), count*2);
                        renderer.ReleaseBuffer(count, AudioClientBufferFlags.None);
                        frames += count;
                    }
                    if (frames < Frames) throw new Exception("Synthetic renderer starved");
                } finally { client.Stop(); }
                done.WaitOne(5000);
            }
        }

        sealed class Meter
        {
            // Bin width 20 Hz. Absolute QPC times establish that the two
            // independent target streams were actually audible simultaneously.
            const int N = Rate / 20;
            readonly AudioCaptureClient stream;
            readonly short[] block = new short[N];
            int count;
            readonly int wanted, unwanted;
            long first, last;
            int windows;
            double signal, leak;
            readonly long[] times = new long[80];
            readonly double[] kept = new double[80], rejected = new double[80];
            int bins;

            internal Meter(AudioClient client, int pass, int reject)
            {
                wanted = pass;
                unwanted = reject;
                stream = client.AudioCaptureClient;
            }

            double Power(int hz)
            {
                double cos = 2 * Math.Cos(2*Math.PI*hz/Rate);
                double u = 0, v = 0;
                for (int i=0; i<N; ++i) {
                    double t = block[i] + cos*u - v;
                    v = u;
                    u = t;
                }
                return Math.Max(0, (u*u+v*v-cos*u*v)*4/(N*N));
            }

            internal void Drain()
            {
                while (stream.GetNextPacketSize() > 0) {
                    int frames;
                    long position, time;
                    AudioClientBufferFlags flags;
                    var samples = stream.GetBuffer(out frames, out flags, out position, out time);
                    if (frames == 0) break;
                    try {
                        long now = Now();
                        if ((flags & AudioClientBufferFlags.TimestampError) != 0 ||
                            time < now-10000000L || time > now+2000000L)
                            time = now - frames*10000000L/Rate;
                        bool silent = (flags & AudioClientBufferFlags.Silent) != 0;
                        for (int i=0; i<frames; ++i) {
                            block[count++] = silent ? (short)0 : Marshal.ReadInt16(samples, 4*i);
                            if (count < N) continue;
                            count = 0;
                            double power = Power(wanted);
                            double other = Power(unwanted);
                            signal += power;
                            leak += other;
                            long until = time + (i+1)*10000000L/Rate;
                            if (bins < times.Length) {
                                times[bins] = until;
                                kept[bins] = power;
                                rejected[bins] = other;
                                ++bins;
                            }
                            if (power < 0.25) continue;
                            last = until;
                            if (first == 0) first = last - N*10000000L/Rate;
                            ++windows;
                        }
                    } finally { stream.ReleaseBuffer(frames); }
                }
            }

            internal bool Report()
            {
                double separation = 10 * Math.Log10(Math.Max(1e-12, signal) / Math.Max(1e-12, leak));
                Console.WriteLine("Keep {0} Hz, reject {1} Hz: {2} ms of signal, {3:F1} dB separation",
                    wanted, unwanted, windows*50, separation);
                return windows >= 10 && separation >= 20;
            }

            internal void Verify(Meter other)
            {
                bool ok = Report() & other.Report();
                long overlap = (Math.Min(last,other.last) - Math.Max(first,other.first)) / 10000L;
                Console.WriteLine("Overlap {0} ms", overlap);
                if (!ok || overlap < 450) throw new InvalidDataException("Process isolation not established");
                int quiet = 0;
                for (int i=0; i<other.bins; ++i) {
                    if (other.times[i] < other.last + 1000000L) continue;
                    for (int j=0; j<bins; ++j) {
                        if (Math.Abs(times[j] - other.times[i]) > 300000L || kept[j] < 1) continue;
                        if (other.kept[i] + other.rejected[i] > kept[j] * 0.01)
                            throw new InvalidDataException("Nonzero signal during B's silent control");
                        ++quiet;
                        break;
                    }
                }
                Console.WriteLine("B quiet while A active: {0} ms confirmed", quiet*50);
                if (quiet < 2) throw new InvalidDataException("Silent interval not established");
            }
        }

        static void Check()
        {
            string group = Guid.NewGuid().ToString("N");
            using (var one = new EventWaitHandle(false,EventResetMode.ManualReset,Signal(group,A.ToString())))
            using (var two = new EventWaitHandle(false,EventResetMode.ManualReset,Signal(group,B.ToString())))
            using (var go = new EventWaitHandle(false,EventResetMode.ManualReset,Signal(group,"start")))
            using (var done = new EventWaitHandle(false,EventResetMode.ManualReset,Signal(group,"done")))
            using (var p = StartRenderer(A,group))
            using (var q = StartRenderer(B,group)) {
                try {
                    if (!WaitHandle.WaitAll(new WaitHandle[]{one,two},7500) || p.HasExited || q.HasExited)
                        throw new Exception("Synthetic output unavailable");
                    using (var first = new ProcessAudio(p.Id))
                    using (var second = new ProcessAudio(q.Id)) {
                        var a = new Meter(first.Client,A,B);
                        var b = new Meter(second.Client,B,A);
                        first.Client.Start();
                        second.Client.Start();
                        try {
                            go.Set();
                            var clock = Stopwatch.StartNew();
                            while (clock.ElapsedMilliseconds < 1650) {
                                a.Drain();
                                b.Drain();
                                Thread.Sleep(5);
                            }
                        } finally { second.Client.Stop(); first.Client.Stop(); }
                        a.Verify(b);
                    }
                } finally { done.Set(); }
                if (!p.WaitForExit(2000) || !q.WaitForExit(2000) || p.ExitCode != 0 || q.ExitCode != 0)
                    throw new Exception("Renderer failure");
            }
        }

        [MTAThread]
        static int Main(string[] args)
        {
            try {
                Guid group;
                if (args.Length == 2 && Guid.TryParseExact(args[1],"N",out group) &&
                    (args[0]=="--emit-600" || args[0]=="--emit-1500")) {
                    Emit(args[0]=="--emit-600"?A:B,args[1]);
                    return 0;
                }
                if (args.Length != 1 || args[0] != "--tones") return 2;
                Check();
                Console.WriteLine("Synthetic process isolation PASS");
                return 0;
            } catch (Exception e) {
                Console.Error.WriteLine(e);
                return 1;
            }
        }
    }
}
