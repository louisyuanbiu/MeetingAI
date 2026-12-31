// Compile together with src/Capture.cs. This test never starts either device.
using System;
using System.IO;
using NAudio.Wave;

namespace MeetingAI
{
    internal static class CaptureTest
    {
        static byte[] Read(string path, int frames)
        {
            using (var reader = new WaveFileReader(path))
            {
                WaveFormat f = reader.WaveFormat;
                if (f.SampleRate != 16000 || f.Channels != 1 || f.BitsPerSample != 16 ||
                    reader.Length != frames * 2) throw new InvalidDataException(path);
                byte[] pcm = new byte[frames * 2];
                if (reader.Read(pcm, 0, pcm.Length) != pcm.Length) throw new EndOfStreamException();
                return pcm;
            }
        }

        static void Verify(byte[] pcm, int begin, int end, int freq)
        {
            double power = 0;
            int edges = 0;
            short prev = 0;
            for (int t = begin; t < end; t++)
            {
                short x = BitConverter.ToInt16(pcm, t * 2);
                power += x * x;
                if (prev < 0 && x >= 0) edges++;
                prev = x;
            }
            double rms = Math.Sqrt(power / (end - begin));
            Console.WriteLine("Tone {0} Hz, RMS {1:F2}, cycles {2}", freq, rms, edges);
            if (freq == 0 ? power != 0 : (rms < 2000 ||
                Math.Abs(edges - freq * (double)(end - begin) / 16000) > 3))
                throw new InvalidDataException("Tone mismatch");
        }

        static void VerifyRouting()
        {
            int[] zoom={101,102,103};
            if(ZoomAudio.Pick(101,zoom,new[]{999,101,102})!=101 ||
               ZoomAudio.Pick(101,zoom,new[]{999,102})!=102 ||
               ZoomAudio.Pick(101,zoom,new[]{999})!=101 ||
               ZoomAudio.Pick(0,zoom,new[]{999,103})!=103)
                throw new Exception("Zoom renderer mismatch");
            Action<int,int[],int[]> reject=(owner,allowed,playing)=>{
                try { ZoomAudio.Pick(owner,allowed,playing); }
                catch(InvalidOperationException) {return;}
                throw new Exception("Unexpected source accepted");
            };
            reject(0,zoom,new[]{999});
            reject(101,zoom,new[]{102,103});
            reject(900,zoom,new[]{101});
            reject(0,new int[0],new[]{999});
            Console.WriteLine("Zoom routing and rejection tests passed");
        }
        public static void Main(string[] args)
        {
            VerifyRouting();
            foreach (bool mic in new[] { false, true })
            {
                Console.WriteLine("Default: " + Capture.DefaultName(mic));
                foreach (string name in Capture.Devices(mic)) Console.WriteLine(" - " + name);
            }
            using (var c = new Capture(args[0], "Nonexistent-test-endpoint-" + Guid.NewGuid(), null, null))
            {
                try { c.Start(); }
                catch (InvalidOperationException) { Console.WriteLine("Missing endpoint test passed"); }
                if (c.Error == null) throw new Exception("Unexpected success with missing endpoint");
            }
            string path = Path.Combine(args[0], "audio");
            Capture.Simulate(args[0]);
            if (Directory.GetFiles(path).Length != 6 ||
                !File.Exists(Path.Combine(path, "000000.ready")) ||
                !File.Exists(Path.Combine(path, "000001.ready"))) throw new InvalidDataException(path);
            byte[] first = Read(Path.Combine(path, "000000.out.wav"), 480000);
            Verify(first, 0, 32000, 500);
            Verify(first, 32000, 464000, 0);
            Verify(first, 464000, 480000, 500);
            Verify(Read(Path.Combine(path, "000000.mic.wav"), 480000), 0, 480000, 800);
            Verify(Read(Path.Combine(path, "000001.out.wav"), 20000), 0, 20000, 500);
            Verify(Read(Path.Combine(path, "000001.mic.wav"), 20000), 0, 20000, 800);
            try { Capture.Simulate(args[0]); }
            catch (IOException) { Console.WriteLine("Existing data protected"); return; }
            throw new Exception("Duplicate recording in same folder accepted");
        }
    }
}
