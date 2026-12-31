#if !MEETINGAI_LIVE_CHECK
#error LiveScope requires the discard-only Capture build.
#endif
using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Threading;

namespace MeetingAI
{
    // Single-session diagnostic. No recordings, snapshots, titles or exception
    // messages leave the process. Only aggregate measurements go to stdout.
    internal sealed class LiveScope
    {
        [StructLayout(LayoutKind.Sequential)]
        struct Rect { internal int Left,Top,Right,Bottom; }
        [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr hwnd,out Rect rect);
        [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
        readonly ManualResetEvent stop=new ManualResetEvent(false);
        readonly ZoomWindow target;
        readonly Capture capture;
        volatile string audio="starting";
        volatile string video="video=starting";
        static readonly CultureInfo Invariant=CultureInfo.InvariantCulture;
        LiveScope(ZoomWindow target)
        {
            this.target=target;
            capture=new Capture(null,null,null,null,true,target,target.App,false,true);
        }

        void Audio()
        {
            try {
                using(capture){
                    capture.Start();
                    audio="ok";
                    stop.WaitOne();
                }
            } catch(Exception ex) {audio=ex.GetType().Name;}
        }

        void Video()
        {
            try {
                using(var source=new WindowCapture(target)){
                    int changes=0;
                    uint previous=0;
                    bool seen=false;
                    while(!stop.WaitOne(0)){
                        source.Sample();
                        capture.ReviewToolbar(source);
                        int lit=0,pink=0;
                        uint hash=2166136261;
                        var pixels=source.Pixels;
                        if(!source.Paused && source.HasPicture){
                            for(int i=0;i<pixels.Length;i+=4){
                                int b=pixels[i],g=pixels[i+1],r=pixels[i+2];
                                if(r>8 || g>8 || b>8)lit++;
                                if(r==255 && g==0 && b==255)pink++;
                                hash=unchecked((hash^(uint)((r<<16)|(g<<8)|b))*16777619u);
                            }
                            if(seen && previous!=hash)changes++;
                            previous=hash;
                            seen=true;
                        }
                        double scale=100.0/(source.Width*source.Height);
                        video=String.Format(Invariant,
                            "video={0} width={1} height={2} changes={3} nonblankPct={4:F4} magentaPct={5:F6}",
                            source.Paused?"paused":source.HasPicture?"ok":"waiting",
                            source.Width,source.Height,changes,lit*scale,pink*scale);
                        if(stop.WaitOne(83))break;
                    }
                }
            } catch(Exception ex) {video="video="+ex.GetType().Name;}
        }

        void Report(Stopwatch watch)
        {
            IntPtr fg=GetForegroundWindow();
            string state=capture.SourceDisconnected?"disconnected":capture.Error!=null?"failed":audio;
            Console.WriteLine(String.Format(Invariant,
                "utc={0:HH:mm:ss.fff} t={1:F2} audio={2} gate={3} micStarts={4} micStops={5} micPackets={6} {7} {8} foreground={9} background={10}",
                DateTime.UtcNow,watch.Elapsed.TotalSeconds,state,state=="ok"?capture.MicrophoneState:0,
                capture.MicStarts,capture.MicStops,capture.MicPackets,capture.SampleOutput(),video,
                fg.ToInt64(),fg!=target.Handle?1:0));
        }

        int Run(string sentinel,int seconds)
        {
            if(File.Exists(sentinel))return 3;
            var clock=Stopwatch.StartNew();
            var audioWorker=new Thread(Audio){IsBackground=true};
            var videoWorker=new Thread(Video){IsBackground=true};
            audioWorker.Start();
            videoWorker.Start();
            try {
                for(int next=1;next<=seconds;next++){
                    while(clock.ElapsedMilliseconds<next*1000){
                        if(File.Exists(sentinel) || !target.IsValid())return 0;
                        Thread.Sleep((int)Math.Min(75,Math.Max(1,next*1000-clock.ElapsedMilliseconds)));
                    }
                    Report(clock);
                }
                return 0;
            } finally {
                stop.Set();
                audioWorker.Join(1200);
                videoWorker.Join(1200);
            }
        }

        [MTAThread]
        static int Main(string[] args)
        {
            try {
                Console.OutputEncoding=new System.Text.UTF8Encoding(false);
                int seconds=90;
                long hwnd=0;
                if(args.Length<2 || args.Length>3 || !MeetingApp.IsClient(args[0]))return 2;
                bool list=args[1]=="list" && args.Length==2;
                if(!list && (!Int64.TryParse(args[1],NumberStyles.None,Invariant,out hwnd) || hwnd<=0))return 2;
                if(args.Length==3 && (!Int32.TryParse(args[2],out seconds) || seconds<1 || seconds>92))return 2;
                // Independent limit for blocked device startup, frame reads or console pipes.
                using(var deadline=new Timer(_=>Environment.Exit(124),null,94500,Timeout.Infinite)){
                    var windows=ZoomWindow.List(args[0]);
                    if(list){
                        foreach(var w in windows){
                            Rect r;
                            if(!w.IsValid() || !GetWindowRect(w.Handle,out r))continue;
                            Console.WriteLine("hwnd={0} IsMeeting={1} pid={2} width={3} height={4} minimized={5}",
                                w.Handle.ToInt64(),w.IsMeeting,w.ProcessId,r.Right-r.Left,r.Bottom-r.Top,w.Minimized);
                        }
                        return 0;
                    }
                    var target=windows.SingleOrDefault(w=>w.Handle.ToInt64()==hwnd);
                    if(target==null || target.Minimized || target.Hidden || !target.IsValid())return 4;
                    string sentinel=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"..","tests","stop-"+args[0]+".flag");
                    return new LiveScope(target).Run(sentinel,seconds);
                }
            } catch(Exception ex) {Console.WriteLine("error="+ex.GetType().Name);return 5;}
        }
    }
}
