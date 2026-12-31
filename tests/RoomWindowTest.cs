#if !MEETINGAI_WINDOW_FIXTURE
#error Build this fixture from tests/check_room_window.py
#endif
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using NAudio.CoreAudioApi;
using NAudio.CoreAudioApi.Interfaces;

namespace MeetingAI {
    // No real client, endpoint fallback, monitor capture or foreground activation.
    static class RoomWindowTest {
        const string CableIn = "CABLE Input (VB-Audio Virtual Cable)";
        const string CableOut = "CABLE Output (VB-Audio Virtual Cable)";
        const string Name = "2026-12-29_16-00-00";

        static void Require(bool pass, string message) {
            if (!pass) throw new InvalidOperationException(message);
        }

        static void RequireIdleCable() {
            using (var devices = new MMDeviceEnumerator()) {
                foreach (var flow in new[]{DataFlow.Render,DataFlow.Capture}) {
                    string cable=flow==DataFlow.Render?CableIn:CableOut;
                    int count=0;
                    foreach (var role in new[]{Role.Console,Role.Multimedia,Role.Communications}) {
                        if (!devices.HasDefaultAudioEndpoint(flow,role)) continue;
                        using (var current=devices.GetDefaultAudioEndpoint(flow,role))
                            Require(current.FriendlyName!=cable,"Test cable is a default endpoint");
                    }
                    foreach (var d in devices.EnumerateAudioEndPoints(flow,DeviceState.Active)) using(d) {
                        if(d.FriendlyName!=cable) continue;
                        count++;
                        Require(!d.AudioEndpointVolume.Mute,"Test cable is muted");
                        var sessions=d.AudioSessionManager.Sessions;
                        for (int i=0;i<sessions.Count;i++) using(var s=sessions[i])
                            Require(s.State!=AudioSessionState.AudioSessionStateActive,
                                    "Test cable in use; skipping this test");
                    }
                    Require(count==1,"No unique VB-CABLE endpoint");
                }
            }
        }

        sealed class Slide : Form {
            readonly bool tool;
            protected override bool ShowWithoutActivation {get{return true;}}
            protected override CreateParams CreateParams {get{
                var cp=base.CreateParams;
                cp.ExStyle |= 0x08000000; // WS_EX_NOACTIVATE
                if(tool)cp.ExStyle |= 0x80; // WS_EX_TOOLWINDOW
                else cp.ExStyle &= ~0x80;
                return cp;
            }}
            internal Slide(Rectangle box,Color color,bool overlay=false) {
                tool=overlay;
                Text="MeetingAI · Test presentation";
                FormBorderStyle=FormBorderStyle.None;
                ShowInTaskbar=false;
                StartPosition=FormStartPosition.Manual;
                AutoScaleMode=AutoScaleMode.None;
                DoubleBuffered=true;
                Bounds=box;
                BackColor=color;
            }
            protected override void OnPaint(PaintEventArgs e) {
                base.OnPaint(e);
                if(BackColor==Color.Magenta)return;
                for(int x=0;x<40;x++)
                    e.Graphics.FillRectangle(x%2==0?Brushes.Black:Brushes.White,8+x*5,8,5,20);
                e.Graphics.DrawString("MeetingAI  /  Room window test",Font,Brushes.White,8,Height-28);
            }
        }

        static void VerifyDisplays(string path) {
            // Metadata only. Never call Start() on a desktop recorder in this fixture.
            var snapshots=typeof(ScreenRecorder).GetMethod("Screens",
                System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance);
            using(var entire=ScreenRecorder.ForDesktop(path,null))
            using(var single=new ScreenRecorder(path,Screen.PrimaryScreen,null)) {
                var all=(Dictionary<string,Rectangle>)snapshots.Invoke(entire,null);
                var one=(Dictionary<string,Rectangle>)snapshots.Invoke(single,null);
                Require(one.Count==1 && all.Count>0,"Monitor query failed");
                Require(ScreenRecorder.CaptureBounds(all.Values).Contains(ScreenRecorder.CaptureBounds(one.Values)),
                        "Virtual desktop must include primary");
                ScreenRecorder.CheckLayout(all,(Dictionary<string,Rectangle>)snapshots.Invoke(entire,null));
            }
            var left=new Rectangle(-1440,-260,1440,900);
            var main=new Rectangle(0,0,1920,1080);
            var screens=new Dictionary<string,Rectangle>{{"A",left},{"B",main}};
            Require(ScreenRecorder.CaptureBounds(screens.Values)==new Rectangle(-1440,-260,3360,1340),
                    "Negative monitor coordinates lost");
            foreach(var changed in new[]{new Dictionary<string,Rectangle>{{"A",main},{"B",left}},
                                         new Dictionary<string,Rectangle>{{"A",left}},
                                         new Dictionary<string,Rectangle>{{"C",left},{"B",main}}}){
                try { ScreenRecorder.CheckLayout(screens,changed); }
                catch(InvalidOperationException){ continue; }
                throw new Exception("Display change undetected");
            }
            Console.WriteLine("Physical display metadata and negative coordinates, swap, detach, replacement checks passed");
        }
        [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h,IntPtr after,int x,int y,int w,int height,uint flags);
        [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr h,int cmd);

        static void Pump(int ms) {
            var watch=Stopwatch.StartNew();
            do {Application.DoEvents();Thread.Sleep(10);} while(watch.ElapsedMilliseconds<ms);
        }

        static void Behind(Slide cover,Slide target) {
            foreach(var item in new[]{cover,target})
                Require(SetWindowPos(item.Handle,new IntPtr(1),0,0,0,0,0x13),"Cannot lower synthetic window");
            Pump(120);
            IntPtr h=cover.Handle;
            for(int i=0;i<2000 && h!=IntPtr.Zero && h!=target.Handle;i++) h=GetWindow(h,2);
            Require(h==target.Handle && cover.Bounds.Contains(target.Bounds) && cover.Visible && target.Visible,
                    "Test cover did not fully occlude the target");
        }

        static void Run(DirectoryInfo root, string data, bool generic) {
            var desktop=Screen.PrimaryScreen.WorkingArea;
            var box=new Rectangle(desktop.Left+12,desktop.Bottom-226,368,214);
            var panel=new Rectangle(box.X+8,box.Y+8,352,198);
            var colors=new[]{Color.FromArgb(36,192,98), Color.FromArgb(36,110,220),
                             Color.FromArgb(235,186,40), Color.FromArgb(12,195,190)};
            RequireIdleCable();
            using(var target=new Slide(panel,colors[0]))
            using(var cover=new Slide(box,Color.Magenta,true))
            using(var mic=new Capture(data,"",CableOut,null,false,null,"room",false,true)) {
                target.Show();
                cover.Show();
                Behind(cover,target);
                var window=generic?ZoomWindow.ApplicationForTest(target.Handle):ZoomWindow.ForTest(target.Handle);
                Require(window!=null && window.App==(generic?"window":"zoom"),"Wrong window mode");
                Require(ZoomWindow.ApplicationForTest(cover.Handle)==null,"Tool window not excluded");
                Require(ZoomWindow.ApplicationForTest(target.Handle,true)==null,"Self not excluded");
                target.Text="Renamed synthetic slide";
                Require(window.IsValid() && !window.Hidden && !window.Minimized,"Synthetic window not available");
                using(var video=new ScreenRecorder(data,window,null)) {
                    mic.Start();
                    var watch=Stopwatch.StartNew();
                    var task=Task.Factory.StartNew(video.Start);
                    while(!task.IsCompleted && watch.Elapsed.TotalSeconds<12)Pump(20);
                    Require(task.IsCompleted,"Timed out starting window capture");
                    task.GetAwaiter().GetResult();
                    Pump(500);
                    Require(mic.InputName==CableOut && mic.OutputLevel==0 && mic.MicrophoneState==1,
                            "Unexpected audio source or mic was not on");
                    var start=new ProcessStartInfo {
                        FileName=Path.Combine(root.Parent.FullName,"wetype-cable","CableTest.exe"),
                        Arguments="play probe.wav",WorkingDirectory=root.FullName,
                        CreateNoWindow=true, UseShellExecute=false, WindowStyle=ProcessWindowStyle.Hidden
                    };
                    using(var player=Process.Start(start)) {
                        Require(player!=null,"Could not play synthetic speech");
                        target.BackColor=colors[1]; target.Refresh();
                        Pump(4000);
                        Require(!player.HasExited && mic.MicrophoneState==1 && mic.OutputLevel==0,"Early audio failure");
                        double pause=watch.Elapsed.TotalSeconds;
                        mic.HoldMic(true);
                        target.BackColor=colors[2]; target.Refresh();
                        Pump(2300);
                        Require(mic.MicHeld && mic.MicrophoneState==-2 && !video.Paused,"Mic pause stopped window capture");
                        double resume=watch.Elapsed.TotalSeconds;
                        mic.HoldMic(false);
                        target.BackColor=colors[3]; target.Refresh();
                        while(!player.HasExited && watch.Elapsed.TotalSeconds<35)Pump(40);
                        Require(player.HasExited && player.ExitCode==0 && mic.MicrophoneState==1 && mic.OutputLevel==0,
                                "Audio did not resume");
                        Behind(cover,target);
                        File.WriteAllText(Path.Combine(root.FullName,"marks.txt"),String.Format(
                            CultureInfo.InvariantCulture,"{0:F4} {1:F4}",pause,resume));
                    }
                    mic.Stop();
                    video.Stop();
                    Require(mic.Error==null && String.IsNullOrEmpty(mic.MicWarning) && !mic.SourceDisconnected,
                            "Capture failed: "+mic.Error+" "+mic.MicWarning);
                    Require(String.IsNullOrEmpty(video.Error) && !video.MissedWindow,"Video failed: "+video.Error);
                }
            }
        }

        [STAThread] static int Main(string[] args) {
            try {
                Console.OutputEncoding=System.Text.Encoding.UTF8;
                var root=new DirectoryInfo(AppDomain.CurrentDomain.BaseDirectory).Parent;
                Require(root.Name.StartsWith("room-window-") && root.Parent.Name=="tests","Unexpected project root");
                string path=Path.Combine(root.FullName,"录音记录",Name,"会议数据");
                Require(!Directory.Exists(path),"Only use a new fixture");
                Directory.CreateDirectory(path);
                File.WriteAllText(Path.Combine(path,".layout-v1"),"MeetingAI/1");
                File.WriteAllText(Path.Combine(path,"audio-mode.txt"),"room");
                File.WriteAllText(Path.Combine(path,"mic-mode.txt"),"room");
                string scope=args.Length>0 && args[0]=="window"?"window":"zoom";
                File.WriteAllText(Path.Combine(path,"video-mode.txt"),scope);
                File.WriteAllText(Path.Combine(path,"room-video.txt"),scope);
                File.WriteAllText(Path.Combine(path,"session.txt"),"Synthetic meeting only");
                Application.EnableVisualStyles();
                VerifyDisplays(path);
                Run(root,path,scope=="window");
                File.WriteAllText(Path.Combine(path,"STOP"),"");
                Console.WriteLine("Room WASAPI, manual pause, covered HWND capture passed");
                return 0;
            } catch(Exception error) { Console.Error.WriteLine(error);return 1; }
        }
    }
}
