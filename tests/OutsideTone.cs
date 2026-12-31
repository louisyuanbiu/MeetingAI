// Independent foreground test window. Generates output only, never captures.
using System;
using System.Diagnostics;
using System.Linq;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using NAudio.CoreAudioApi;
using NAudio.Wave;

namespace MeetingAI
{
    internal sealed class OutsideTone : Form
    {
        const int Rate=48000, Frames=5*Rate;
        readonly Stopwatch timer=new Stopwatch();
        readonly ManualResetEvent close=new ManualResetEvent(false);
        readonly System.Windows.Forms.Timer tick=new System.Windows.Forms.Timer { Interval=40 };
        readonly object writeLock=new object();
        readonly string log;
        Thread thread;
        volatile bool success;

        OutsideTone()
        {
            Text="会议录音笔 · 其他应用隔离测试 · 10 秒后关闭";
            FormBorderStyle=FormBorderStyle.FixedSingle;
            MaximizeBox=false;
            StartPosition=FormStartPosition.CenterScreen;
            AutoScaleMode=AutoScaleMode.None;
            ClientSize=new Size(1000,660);
            BackColor=Color.FromArgb(255,0,255);
            TopMost=true;
            var folder=Directory.CreateDirectory(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,
                "..","tests","outside-tone"));
            log=Path.Combine(folder.FullName,"last.log");
            File.WriteAllText(log,"");
            tick.Tick+=delegate { if(timer.ElapsedMilliseconds>=10000)Close(); };
            Shown+=delegate {
                timer.Start();
                Log("Window visible RGB=255,0,255");
                thread=new Thread(Play) { IsBackground=true };
                thread.SetApartmentState(ApartmentState.MTA);
                thread.Start();
                tick.Start();
            };
            FormClosing+=delegate { tick.Stop();close.Set(); };
            FormClosed+=delegate {
                if(thread!=null)thread.Join(1000);
                Log("Window closed");
                tick.Dispose();
            };
        }
        protected override bool ShowWithoutActivation { get { return true; } }
        void Log(string message)
        {
            lock(writeLock){
                string line=DateTimeOffset.Now.ToString("o",CultureInfo.InvariantCulture)+" "+
                    timer.ElapsedMilliseconds+"ms "+message;
                File.AppendAllText(log,line+Environment.NewLine);
                Console.WriteLine(line);
            }
        }
        void Play()
        {
            try {
                var pcm=new short[Frames*2];
                for(int i=0;i<Frames;i++){
                    double ramp=Math.Min(1.0,Math.Min(i,Frames-1-i)/(Rate*.1));
                    pcm[2*i]=pcm[2*i+1]=(short)Math.Round(32767*.035*ramp*Math.Sin(2*Math.PI*997*i/Rate));
                }
                using(var devices=new MMDeviceEnumerator())
#if REALTEK
                using(var speaker=devices.EnumerateAudioEndPoints(DataFlow.Render,DeviceState.Active).First(d=>d.FriendlyName.Contains("Realtek")))
#else
                using(var speaker=devices.GetDefaultAudioEndpoint(DataFlow.Render,Role.Multimedia))
#endif
                using(var client=speaker.AudioClient){
                    client.Initialize(AudioClientShareMode.Shared,AudioClientStreamFlags.AutoConvertPcm|
                        AudioClientStreamFlags.SrcDefaultQuality|AudioClientStreamFlags.NoPersist,
                        1600000,0,new WaveFormat(Rate,16,2),Guid.NewGuid());
                    var renderer=client.AudioRenderClient;
                    int n=Math.Min(Frames,client.BufferSize);
                    Marshal.Copy(pcm,0,renderer.GetBuffer(n),n*2);
                    renderer.ReleaseBuffer(n,AudioClientBufferFlags.None);
                    if(close.WaitOne((int)Math.Max(0,2000-timer.ElapsedMilliseconds)))return;
                    client.Start();
                    try {
                        Log("Playback started 997 Hz, 0.035 peak, 100ms ramps");
                        while(!close.WaitOne(4)){
                            int pending=client.CurrentPadding;
                            if(n==Frames && pending==0){success=true;break;}
                            int frames=Math.Min(Frames-n,client.BufferSize-pending);
                            if(frames<=0)continue;
                            Marshal.Copy(pcm,n*2,renderer.GetBuffer(frames),frames*2);
                            renderer.ReleaseBuffer(frames,AudioClientBufferFlags.None);
                            n+=frames;
                        }
                    } finally {
                        client.Stop();
                        Log("Playback stopped, frames="+n+" complete="+success);
                    }
                }
            } catch(Exception ex){Log("Playback failed "+ex.GetType().Name+" 0x"+ex.HResult.ToString("X8"));}
        }
        [STAThread]
        static int Main()
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using(var form=new OutsideTone()){
                Application.Run(form);
                return form.success?0:1;
            }
        }
    }
}
