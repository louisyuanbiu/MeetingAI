#if !MEETINGAI_VIDEO_FIXTURE
#error Screen tests must use /define:MEETINGAI_VIDEO_FIXTURE
#endif
using System;
using System.IO;
using System.Diagnostics;
using System.Globalization;
using System.Threading;

namespace MeetingAI
{
    // Synthetic FFmpeg lavfi input only, no desktop or audio access.
    static class ScreenTest
    {
        static void Main(string[] args)
        {
            string folder = Directory.CreateDirectory(args[0]).FullName;
            string path = Path.Combine(folder,"screen.mkv");
            var timer = Stopwatch.StartNew();
            string warning = null;
            bool desktop=args.Length>1 && args[1]=="desktop";
            using (var recorder = desktop?ScreenRecorder.ForDesktop(folder,message=>warning=message):
                    new ScreenRecorder(folder, (System.Windows.Forms.Screen)null, message => warning = message))
            {
                recorder.Start();
                Console.WriteLine("Ready after {0}ms", timer.ElapsedMilliseconds);
                string metadata = Path.Combine(folder, "screen-offset.txt");
                double offset = double.Parse(File.ReadAllText(metadata), CultureInfo.InvariantCulture);
                if (offset < 0 || offset > timer.Elapsed.TotalSeconds + .1)
                    throw new Exception("Unexpected offset");
                Console.WriteLine("First frame offset {0}s", offset);
                if (args.Length > 1 && args[1] == "crash")
                {
                    Thread.Sleep(1800);
                    // Emulate the host disappearing without any managed cleanup.
                    Environment.Exit(0);
                }
                if (args.Length > 1 && args[1] == "failure")
                {
                    for (int i=0; i<100 && warning==null; i++) Thread.Sleep(100);
                    if (warning==null || recorder.Error==null) throw new Exception("No encoder failure warning");
                    Console.WriteLine("Interruption reported: " + warning);
                    return;
                }
                Thread.Sleep(1700);
                timer.Restart();
                recorder.Stop();
                recorder.Stop();
                Console.WriteLine("Stopped in {0}ms", timer.ElapsedMilliseconds);
                if (warning != null || recorder.Error != null || timer.ElapsedMilliseconds > 3500)
                    throw new Exception(warning ?? recorder.Error ?? "Stop timeout");
            }
            long length = new FileInfo(path).Length;
            if (length < 500) throw new Exception("No video");
            using (var duplicate = new ScreenRecorder(folder, (System.Windows.Forms.Screen)null, null))
            {
                try { duplicate.Start(); }
                catch (InvalidOperationException) {
                    if (new FileInfo(path).Length != length) throw new Exception("Original was modified");
                    Console.WriteLine("Existing recording protected");
                    return;
                }
                throw new Exception("Duplicate unexpectedly succeeded");
            }
        }
    }
}
