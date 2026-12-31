using System;
using System.Drawing;
using System.Diagnostics;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Threading;
using System.Runtime.InteropServices;
using System.Windows.Forms;
namespace MeetingAI
{
    // Build the real UI against a stub source. Never open a WASAPI endpoint in a GUI test.
    internal sealed class Capture : IDisposable
    {
        public static string[] Devices(bool mic) { return new[]{DefaultName(mic)}; }
        public static string DefaultName(bool mic) {return mic?"麦克风 (Logi USB Headset H340)":"扬声器 (Logi USB Headset H340)";}
        public string Error {get {return null;}}
        public string OutputName {get {return DefaultName(false);}}
        public string InputName {get {return DefaultName(true);}}
        public float InputLevel {get {return MicrophoneState==1?0.035f:0;}}
        public float OutputLevel {get {return 0.25f;}}
        readonly string dir;
        internal static string Fixture;
        internal static bool RoomFlow;
        public bool SourceDisconnected {get {return false;}}
        internal int TestState=1;
        public int MicrophoneState {get {return MicHeld?-2:TestState;}}
        public bool MicHeld {get;private set;}
        public string MicWarning {get{return "";}}
        public void HoldMic(bool value){MicHeld=value;}
        public Capture(string path,string o,string i,Action<string> notify,bool scoped=false,ZoomWindow target=null,string sourceId=null,bool manual=false,bool selectedVideo=false) {
            if(sourceId!=null && (scoped!=MeetingApp.IsClient(sourceId) || (sourceId=="room" && !String.IsNullOrEmpty(o))))throw new Exception("Overbroad source");
            MicHeld=manual;
            dir=Path.Combine(path,"audio");
        }
        public void Start() { Directory.CreateDirectory(dir); }
        public void Dispose()
        {
            if(RoomFlow){
                foreach(string file in Directory.GetFiles(Fixture,"*.mic.wav"))
                    File.Copy(file,Path.Combine(dir,Path.GetFileName(file)));
                foreach(string file in Directory.GetFiles(Fixture,"*.ready"))
                    File.Copy(file,Path.Combine(dir,Path.GetFileName(file)));
                return;
            }
            foreach(string file in Directory.GetFiles(Fixture,"000000.*.wav"))
                File.Copy(file,Path.Combine(dir,Path.GetFileName(file)));
            File.WriteAllText(Path.Combine(dir,"000000.ready"),"");
        }
    }

    static class UITest
    {
        [StructLayout(LayoutKind.Sequential)]
        struct FormatRange {
            public IntPtr dc, target;
            public int x, y, right, bottom, pageX, pageY, pageRight, pageBottom, start, end;
        }
        [DllImport("user32.dll")]
        static extern IntPtr SendMessage(IntPtr window,int message,IntPtr w,ref FormatRange range);
        [DllImport("user32.dll")]
        static extern IntPtr SendMessage(IntPtr window,int message,IntPtr w,IntPtr l);
        // DrawToBitmap cannot render the native rich edit control. Ask RichEdit to
        // render its own first page at the current DPI into our test image.
        static void RenderRtf(RichTextBox body, Bitmap screen)
        {
            if(body.GetCharIndexFromPosition(new Point(1,1))>6)throw new Exception("Scrolled past start");
            using(var page=new Bitmap(body.Width-25,body.Height))
            using(var g=Graphics.FromImage(page)){
                g.Clear(Color.White);
                int w=(int)(1440.0*page.Width/body.DeviceDpi);
                int h=(int)(1440.0*page.Height/body.DeviceDpi);
                var dc=g.GetHdc();
                var r=new FormatRange{ dc=dc,target=dc,right=w,bottom=h,pageRight=w,pageBottom=h,end=-1 };
                try { SendMessage(body.Handle,0x439,(IntPtr)1,ref r); }
                finally { SendMessage(body.Handle,0x439,IntPtr.Zero,IntPtr.Zero); g.ReleaseHdc(dc); }
                using(var outer=Graphics.FromImage(screen))outer.DrawImageUnscaled(page,body.Left,body.Top);
            }
        }
        static void Pump(int ms)
        {
            for(int t=0;t<ms;t+=50){Application.DoEvents();Thread.Sleep(50);}
        }
        static void Render(Form f,string name)
        {
            Pump(100);
            using(var b=new Bitmap(f.ClientSize.Width,f.ClientSize.Height)){
                using(var full=new Bitmap(f.Width,f.Height)){
                    f.DrawToBitmap(full,new Rectangle(Point.Empty,f.Size));
                    var corner=f.PointToScreen(Point.Empty);
                    using(var g=Graphics.FromImage(b))g.DrawImageUnscaled(full,f.Left-corner.X,f.Top-corner.Y);
                }
                // WinForms skips child buttons of an unshown form during DrawToBitmap.
                if(!f.Visible)foreach(var tile in f.Controls.OfType<Tile>())tile.DrawToBitmap(b,tile.Bounds);
                foreach(var body in f.Controls.OfType<RichTextBox>())RenderRtf(body,b);
                b.Save(Path.Combine(Session.Root,"tests",name+".png"),ImageFormat.Png);
            }
        }
        static void HideWindow(Form form)
        {
            form.ShowInTaskbar=false; form.Opacity=0;
            form.StartPosition=FormStartPosition.Manual;
            form.Location=new Point(-29000,-29000);
            form.Show();
        }
        // Run under an isolated root with the model files for the given case.
        // Never start a downloader, display a window, or touch a recording device.
        static void CheckModels(string expected)
        {
            bool asr=expected=="asr" || expected=="both";
            bool summary=expected=="summary" || expected=="both";
            if(Session.HasAsr!=asr || Session.HasLocalModel!=summary)
                throw new Exception("Incorrect model detection: "+expected);
            foreach(bool tab in new[]{false,true}){
                var start=ModelManager.Command(tab);
                if(start.FileName!=Path.Combine(Session.Root,"模型下载管理器.exe") || start.UseShellExecute ||
                   start.WorkingDirectory!=Session.Root || start.Arguments!=(tab?"--summary":"--asr"))
                    throw new Exception("Manager command");
            }
            using(var recorder=new Recorder())
            using(var menu=recorder.BuildModeMenu()){
                if(!recorder.Toggle.Enabled || !menu.Items.OfType<ToolStripMenuItem>().Any(m=>m.Text=="模型下载管理器…" && m.Enabled))
                    throw new Exception("Missing recorder or manager");
                if(Session.LocalLabel.Contains("仅保存")==asr)throw new Exception("Misleading recording mode");
            }
            var s=Session.Create();
            s.Put("session.txt","recording-only fixture");
            s.Put("audio-mode.txt","room");
            s.Put("summary-mode.txt","local");
            s.Put("summary-source.txt","recorded");
            s.Put("state.txt","recorded");
            s.Put("STOP","");
            s.Put(Session.Html,"<title>录音回放</title>");
            Directory.CreateDirectory(s.FileAt("audio"));
            s.Put(@"audio\000000.ready","");
            s.Put(@"audio\000000.mic.wav","fixture");
            if(s.Processing || s.Status().Contains("失败") || s.Status().Contains("重新整理")!=asr ||
               !s.Status().Contains("已保存") || Recorder.RecentAction(s)!="查看回放" ||
               s.FinalHtmlReady || Session.FromOverview(Path.GetFileName(s.Folder))==null)
                throw new Exception("Recording-only status: "+s.Status());
            using(var reader=new Reader(null)){
                reader.LoadList(s,null);
                using(var menu=reader.BuildMenu()){
                    var items=menu.Items.OfType<ToolStripMenuItem>();
                    if(!items.Any(m=>m.Text=="模型下载管理器…") ||
                       !items.Any(m=>m.Text.StartsWith("Codex 原音重整")) ||
                       items.Single(m=>m.Text.StartsWith("仅本机整理")).Text.Contains("先下载")==asr)
                        throw new Exception("Recording-only retry choices");
                }
                if(!reader.Controls.OfType<Button>().Any(b=>b.Text=="录音回放" && b.Enabled))
                    throw new Exception("No playback tab");
            }
            Console.WriteLine("Offline model UI checks passed: "+expected);
        }
        // Use only temporary fixtures. No capture, dialogs, workers or network.
        static void CheckRelisten()
        {
            Session s=Session.Create();
            s.Put("session.txt","reader test");
            s.Put("audio-mode.txt","room");
            s.Put("summary-mode.txt","local");
            s.Put("state.txt","done");
            s.Put(Session.Note,"# 离线纪要\n\n原有内容");
            s.Put(Session.Html,"local");
            Directory.CreateDirectory(s.FileAt("audio"));
            s.Put(@"audio\000000.ready","");
            s.Put(@"audio\000000.mic.wav","synthetic placeholder");
            using(var reader=new Reader(null)){
                HideWindow(reader);
                Func<string,Button> button=text=>reader.Controls.OfType<Button>().Single(b=>b.Text==text);
                var send=button("开始整理");
                var retry=button("重新整理 ▼");
                Func<string,bool> choice=title=>{
                    using(var menu=reader.BuildMenu())
                        return menu.Items.OfType<ToolStripMenuItem>().Any(x=>x.Text.StartsWith(title));
                };
                const string original="Codex 原音重整",undo="恢复上一版",pictures="Codex 原音图文";
                var status=reader.Controls.OfType<Label>().Single();
                Action reload=()=>reader.LoadList(s,null);
                reader.LoadList(null,s);
                if(send.Enabled || retry.Visible || button("会议纪要").Visible || button("逐字稿").Visible)
                    throw new Exception("Active meeting enabled");
                reload();
                if(send.Enabled || choice(original) || !choice("仅本机整理"))throw new Exception("Can send before STOP or lost recovery");
                s.Put("STOP","");
                reload();
                string prompt=Reader.RelistenPrompt(s,false);
                if(send.Visible || !retry.Visible || !choice(original) || choice(pictures) || choice(undo) ||
                   !choice("WorkBuddy 文字整理") || !choice("Claude Code 文字整理") ||
                   choice("WorkBuddy 图文整理") || choice("Claude Code 图文整理") ||
                   button("逐字稿").Visible || !prompt.Contains("现场麦克风") ||
                   !prompt.Contains("不发送原逐字稿或录屏") || !prompt.Contains("Codex 用量") ||
                   !prompt.Contains("恢复上一版") || !prompt.Contains(s.When.ToString("HH:mm:ss")))
                    throw new Exception("Room confirmation");
                s.Put("video-mode.txt","zoom");
                s.Put("会议录像.mp4","fixture");
                foreach(string marker in new[]{"", "teams", "zoom"}){
                    if(marker!="")s.Put("room-video.txt",marker);
                    reload();
                    bool allowed=marker=="zoom";
                    if(s.HasRecordedScreen!=allowed || choice(pictures)!=allowed ||
                        choice("WorkBuddy 图文整理")!=allowed || choice("Claude Code 图文整理")!=allowed)
                        throw new Exception("Room screen consent mismatch: "+marker);
                    if(allowed && !Reader.RelistenPrompt(s,false,true).Contains("Zoom 窗口"))
                        throw new Exception("Room screen prompt");
                }
                foreach(string scope in new[]{"window","desktop",@"\\.\DISPLAY23","off","Free title",@"\\.\DISPLAY1backup"}){
                    s.Put("video-mode.txt",scope);
                    s.Put("room-video.txt",scope);
                    reload();
                    string label=scope=="window"?"指定应用窗口截图":scope=="desktop"?"整个桌面截图":scope==@"\\.\DISPLAY23"?"所选显示器截图":"";
                    bool allowed=label!="";
                    if(s.HasRecordedScreen!=allowed || s.HasRoomVideo!=allowed || s.HasRoomWindow!=(scope=="window") ||
                       choice(pictures)!=allowed || choice("WorkBuddy 图文整理")!=allowed || choice("Claude Code 图文整理")!=allowed)
                        throw new Exception("Room source accepted incorrectly: "+scope);
                    if(!allowed)continue;
                    var confirm=Reader.RelistenPrompt(s,false,true);
                    if(!confirm.Contains(label) || !confirm.Contains("现场麦克风") ||
                        confirm.Contains("其他窗口、通知")!=(scope!="window"))
                        throw new Exception("Wrong image scope for "+scope);
                }
                File.Delete(s.FileAt("会议录像.mp4"));
                File.Delete(s.FileAt("room-video.txt"));
                File.Delete(s.FileAt("video-mode.txt"));
                reload();
                var call=s.RelistenCommand(false);
                var restore=s.RelistenCommand(true);
                string backend=Path.Combine(Session.Root,"bin","meetingai-backend.exe");
                string prefix="relisten \""+s.WorkFolder+"\" ";
                if(call.UseShellExecute || !call.CreateNoWindow || call.FileName!=backend || restore.FileName!=backend ||
                   call.Arguments!=prefix+"--send-audio" || restore.Arguments!=prefix+"--restore" ||
                   s.RelistenCommand(false,true).Arguments!=prefix+"--send-combined")
                    throw new Exception("Incorrect worker operation");
                s.Put("audio-mode.txt","zoom");
                reload();
                if(send.Enabled || retry.Visible || choice(original))throw new Exception("Incomplete dual-track recording enabled");
                s.Put(@"audio\000000.out.wav","synthetic placeholder");
                s.Put("warning.txt","录音可能不完整。");
                reload();
                if(!choice(original) || !Reader.RelistenPrompt(s,false).Contains("麦克风和会议声") ||
                   !Reader.RelistenPrompt(s,false).Contains("不完整"))throw new Exception("Dual-track confirmation");
                string dir=Directory.CreateDirectory(s.FileAt(@"纪要备份\20261228-123200-111111")).FullName;
                File.WriteAllText(Path.Combine(dir,"manifest.json"),"{}");
                reload();
                if(choice(undo))throw new Exception("Incomplete backup enabled");
                File.WriteAllText(Path.Combine(dir,Session.Note),"backup");
                using(var busy=new FileStream(s.FileAt("worker.lock"),FileMode.Create,FileAccess.ReadWrite,FileShare.None)){
                    s.Put(Session.AudioStatus,"Codex 正在听取原音 15/28");
                    reload();
                    if(send.Enabled || retry.Enabled || choice(undo) || !status.Text.Contains("15/28") ||
                       Recorder.RecentAction(s)!="查看进度")
                        throw new Exception("Busy state "+status.Text);
                }
                s.Put(Session.AudioStatus,"原音整理未完成，请重试。");
                reload();
                if(!status.Text.Contains("未完成") || !choice(undo) || !choice(original) || !retry.Visible ||
                    !reader.Controls.OfType<RichTextBox>().Single().Text.Contains("原有内容"))
                    throw new Exception("Failure or restore");
                s.Put(Session.AudioStatus,"Codex 原音纪要已生成，旧版已备份");
                s.Put("summary-source.txt","audio");
                s.Put(Session.Note,"# Codex 原音纪要\n\n本场原音");
                reload();
                if(!status.Text.Contains("原音纪要已生成") || s.Read("summary-mode.txt")!="local")
                    throw new Exception("Success status or changed preference");
                Render(reader,"reader-relisten");
                reader.Size=reader.MinimumSize;
                Pump(100);
                if(reader.Controls.OfType<Button>().Any(b=>b.Text.Contains("HTML")) ||
                    retry.Right>button("打开目录").Left || button("会议纪要").Right>retry.Left ||
                    Recorder.RecentAction(s)!="查看纪要")
                    throw new Exception("Narrow reader overlap");
                File.SetLastWriteTimeUtc(s.FileAt(Session.AudioStatus),DateTime.UtcNow.AddHours(-1));
                s.Put("summary-source.txt","local");
                reload();
                if(status.Text.Contains("Codex"))throw new Exception("Stale status hides newer summary");
                s.Put("video-mode.txt","zoom");
                s.Put("会议录像.mp4","synthetic");
                s.Put("summary-mode.txt","combined");
                s.Put(Session.Transcript,"synthetic");
                reload();
                if(!choice(pictures) || !choice(original) || !choice("Codex 图文整理") || send.Visible ||
                   !button("逐字稿").Visible)throw new Exception("Missing video or transcript choices");
                foreach(string mode in new[]{"workbuddy","workbuddy-visual","claude","claude-visual"}){
                    string name=mode.StartsWith("workbuddy")?"WorkBuddy":"Claude Code";
                    bool visual=mode.EndsWith("-visual");
                    string title=name+(visual?" 图文整理":" 文字整理");
                    s.Put("summary-mode.txt",mode);
                    s.Put("summary-source.txt",mode.Split('-')[0]);
                    s.Put("visual-count.txt",visual?"2":"0");
                    reload();
                    using(var menu=reader.BuildMenu()){
                        var option=menu.Items.OfType<ToolStripMenuItem>().Single(x=>x.Text.StartsWith(title));
                        if(!option.Checked || !option.ToolTipText.Contains("命令行") || !s.FinalHtmlReady ||
                            !status.Text.Contains(name) || status.Text.Contains("Codex") ||
                            !status.Text.Contains(visual?"图文纪要":"文字纪要"))
                            throw new Exception("Incorrect published agent or retry choice "+mode);
                    }
                    string how=Reader.RetryPrompt(s,mode);
                    if(!how.Contains(name) || !how.Contains("逐字稿") || !how.Contains("不发送原音") ||
                       how.Contains("窗口截图")!=visual || how.Contains("Codex") || how.Contains("仅本机"))
                        throw new Exception("Incorrect confirmation scope "+mode);
                }
                File.Delete(s.FileAt(Session.Html));
                s.Put("state.txt","agent_waiting");
                s.Put("minutes.txt","Claude Code 尚未登录。");
                reload();
                if(send.Visible || !retry.Visible || !retry.Text.StartsWith("重新整理") ||
                   !status.Text.Contains("Claude Code 尚未登录") || Recorder.RecentAction(s)!="查看原因" ||
                   !reader.Controls.OfType<RichTextBox>().Single().Text.Contains("重新整理"))
                    throw new Exception("Agent retry guidance");
                s.Put("summary-mode.txt","combined");
                s.Put("state.txt","audio_waiting");
                reload();
                if(!send.Visible || send.Text!="开始整理" || !send.AccessibleName.Contains(s.ScreenshotScope) ||
                   choice(pictures) || !choice(original) || !choice("仅本机整理") || !choice(undo) ||
                   !retry.Text.StartsWith("其他方式") || Recorder.RecentAction(s)!="开始整理" ||
                   button("逐字稿").Right>send.Left || send.Right>retry.Left)
                    throw new Exception("Waiting action duplicates or overlaps");
                s.Put("state.txt","audio_failed");
                File.Delete(s.FileAt("会议录像.mp4"));
                reload();
                if(!send.Visible || send.Text!="重试整理" || send.AccessibleName.Contains("截图") ||
                   choice(original) || choice(pictures) || Recorder.RecentAction(s)!="查看原因")
                    throw new Exception("Failed audio retry");
                s.Put("state.txt","audio_waiting");
                File.Delete(s.FileAt(@"audio\000000.mic.wav"));
                reload();
                if(send.Visible || !retry.Visible || retry.Text!=undo || Recorder.RecentAction(s)=="开始整理")
                    throw new Exception("Backup-only actions");
            }
            Console.WriteLine("Relisten reader fixture passed");
        }
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode)]
        static extern bool CreateHardLink(string name,string existing,IntPtr security);
        static void CheckSessionLayout()
        {
            var s=Session.Create();
            if(s.WorkFolder!=Path.Combine(s.Folder,"会议数据") ||
               (File.GetAttributes(s.WorkFolder)&FileAttributes.Hidden)==0 ||
               !File.ReadAllBytes(s.FileAt(".layout-v1")).SequenceEqual(System.Text.Encoding.UTF8.GetBytes("MeetingAI/1")))
                throw new Exception("Missing private layout");
            s.Put("session.txt","new test");
            s.Put("STOP","");
            s.Put("state.txt","done");
            s.Put("audio-mode.txt","zoom");
            s.Put("video-mode.txt","zoom");
            Directory.CreateDirectory(s.FileAt("audio"));
            foreach(string file in new[]{"000000.ready","000000.mic.wav","000000.out.wav"})
                s.Put(Path.Combine("audio",file),"fixture");
            s.Put(Session.Note,"internal note");
            s.Put(Session.Html,"public note");
            s.Put(Session.Transcript,"transcript");
            s.Put("会议录像.mp4","video");
            s.Put("会议录音.m4a","audio");
            string[] files={Session.Html,"逐字稿.md","会议录像.mp4","会议录音.m4a"};
            if(!Directory.GetFiles(s.Folder).Select(Path.GetFileName).OrderBy(x=>x).SequenceEqual(files.OrderBy(x=>x)) ||
               !Directory.GetDirectories(s.Folder).SequenceEqual(new[]{s.WorkFolder}))
                throw new Exception("Leaking internal files to meeting folder");
            var reopened=Session.ForReport(Path.GetFileName(s.Folder));
            if(reopened==null || !reopened.HasOriginalAudio || !reopened.HasRecordedScreen ||
               reopened.ViewerSignal!=s.ViewerSignal || reopened.Read(Session.Transcript)!="transcript" ||
               reopened.Read(Session.Note)!="internal note" ||
               !reopened.RelistenCommand(false,true).Arguments.Contains("\""+s.WorkFolder+"\" --send-combined") ||
               !reopened.RelistenCommand(true).Arguments.Contains("\""+s.WorkFolder+"\" --restore"))
                throw new Exception("Failed to reopen organized meeting");
            string legacy=Directory.CreateDirectory(Path.Combine(Session.Library,"2001-01-01_00-00-00")).FullName;
            foreach(string file in new[]{"session.txt","STOP",Session.Transcript,Session.Html,"state.txt"})
                File.WriteAllText(Path.Combine(legacy,file),file=="state.txt"?"done":"old test");
            var old=Session.ForReport(Path.GetFileName(legacy));
            if(old==null || old.WorkFolder!=legacy || old.Read(Session.Transcript)!="old test" || Session.History().Length!=2)
                throw new Exception("Failed to reopen legacy layout");
            var marker=s.FileAt(".layout-v1");
            var other=Path.Combine(s.WorkFolder,"alias");
            if(!CreateHardLink(other,marker,IntPtr.Zero) || Session.History().Length!=1)
                throw new Exception("Linked marker accepted");
            File.Delete(other);
            s.Put(".layout-v1","unrecognized");
            if(Session.ForReport(Path.GetFileName(s.Folder))!=null || Session.History().Single().Folder!=legacy)
                throw new Exception("Unexpected session metadata accepted");
            Directory.CreateDirectory(Path.Combine(legacy,"会议数据"));
            if(Session.History().Length!=0)throw new Exception("Unmarked data directory accepted");
            Console.WriteLine("Private layout, clean exports, history, report, relisten and legacy sessions passed");
        }
        static void CheckLiveView(Recorder form,LivePanel live,Session session,Action<Button> click)
        {
            var flags=System.Reflection.BindingFlags.Instance|System.Reflection.BindingFlags.NonPublic;
            Func<Form> floating=()=>(Form)typeof(Recorder).GetField("liveWindow",flags).GetValue(form);
            Func<string,Tile> button=name=>live.Controls.Cast<Control>().SelectMany(c=>c.Controls.OfType<Tile>())
                .Single(t=>t.AccessibleName==name);
            var capture=typeof(Recorder).GetField("recorder",flags);
            var recording=capture.GetValue(form);
            Action stillRecording=()=>{
                if(capture.GetValue(form)!=recording || session.Has("STOP") || !session.Running ||
                   session.Has("AUTO_AUDIO") || form.Toggle.AccessibleName!="结束记录")
                    throw new Exception("Changing views interrupted capture");
            };
            if(!form.MaximizeBox || form.FormBorderStyle!=FormBorderStyle.Sizable || live.Parent!=form)
                throw new Exception("Live host not resizable");
            Size first=form.ClientSize;
            var side=live.Bounds;
            form.ClientSize=new Size(first.Width+222,first.Height+104);
            Pump(80);
            if(live.Width!=side.Width+222 || live.Height!=side.Height+104 || live.Left!=side.Left)
                throw new Exception("Live panel did not follow the main frame");
            var expanded=form.Bounds;
            click(button("放大"));click(button("放大"));
            if(live.ZoomPercent!=120)throw new Exception("Zoom commands unavailable");
            var screen=Screen.FromControl(live).Bounds;
            click(button("全屏"));
            Pump(80);
            if(!live.IsFullScreen || live.Bounds!=form.ClientRectangle || form.Bounds!=screen ||
               form.FormBorderStyle!=FormBorderStyle.None || form.Toggle.Visible)
                throw new Exception("Full window mismatch "+form.Bounds+" screen "+screen+" panel "+live.Bounds+" vs "+form.ClientRectangle);
            stillRecording();
            session.Put("live-status.txt","全屏期间收到新内容。");
            live.RefreshSession(session);
            if(!live.Controls.OfType<Label>().Single().Text.Contains("新内容"))throw new Exception("Fullscreen did not refresh");
            click(button("退出全屏"));
            if(live.IsFullScreen || form.Bounds!=expanded || !form.Toggle.Visible || live.ZoomPercent!=120)
                throw new Exception("Main form not restored "+form.Bounds+" vs "+expanded);
            form.WindowState=FormWindowState.Maximized;
            Pump(100);
            if(!live.HandleViewKey(Keys.F11) || !live.HandleViewKey(Keys.Escape) ||
               form.WindowState!=FormWindowState.Maximized)
                throw new Exception("Main maximized restore");
            form.WindowState=FormWindowState.Normal;
            Pump(80);
            if(form.Bounds!=expanded)throw new Exception("Lost the normal restore bounds "+form.Bounds+" vs "+expanded);
            click(button("独立窗口"));
            Pump(80);
            var host=floating();
            if(host==null || !host.Visible || live.Parent!=host || live.ZoomPercent!=120 ||
               form.MaximizeBox || !form.Toggle.Visible || !host.MaximizeBox || !button("放回右侧").Visible)
                throw new Exception("Floating panel unavailable");
            var previousScreen=Screen.FromControl(form);
            var otherScreen=Screen.AllScreens.FirstOrDefault(s=>s.DeviceName!=previousScreen.DeviceName)??previousScreen;
            var area=otherScreen.WorkingArea;
            host.Bounds=new Rectangle(area.Left+25,area.Top+30,Math.Min(area.Width-60,875),Math.Min(area.Height-60,654));
            Pump(60);
            if(live.Size!=host.ClientSize)throw new Exception("Floating panel resize mismatch");
            var restore=host.Bounds;
            click(button("全屏"));
            Pump(80);
            if(host.Bounds!=otherScreen.Bounds || !live.IsFullScreen || !form.Toggle.Visible || live.Size!=host.ClientSize)
                throw new Exception("Floating full screen mismatch "+host.Bounds+" expected "+otherScreen.Bounds);
            stillRecording();
            click(button("缩小"));
            live.HandleViewKey(Keys.Escape);
            if(host.Bounds!=restore || live.ZoomPercent!=110)throw new Exception("Floating bounds or zoom lost");
            Console.WriteLine("Docked fullscreen "+screen+"; floating fullscreen "+otherScreen.Bounds);
            host.WindowState=FormWindowState.Maximized;
            Pump(70);
            click(button("全屏"));
            click(button("退出全屏"));
            if(host.WindowState!=FormWindowState.Maximized)throw new Exception("Floating maximized restore");
            host.WindowState=FormWindowState.Normal;
            Pump(70);
            if(host.Bounds!=restore)throw new Exception("Lost floating restore position");
            click(button("放回右侧"));
            Pump(80);
            if(live.Parent!=form || floating()!=null || !host.IsDisposed || live.ZoomPercent!=110 ||
               form.ClientSize.Width!=first.Width+222)throw new Exception("Return to sidebar failed");
            click(button("独立窗口"));
            floating().Close();
            Pump(100);
            if(floating()!=null || live.Parent!=form || live.IsDisposed)throw new Exception("Closing notes ended the session");
            click(button("恢复 100%"));
            form.ClientSize=first;
            if(live.ZoomPercent!=100 || live.Bounds!=side)throw new Exception("Reset failed "+live.Bounds+" vs "+side);
            stillRecording();
            Console.WriteLine("Live host: resize, docked and floating fullscreen, keyboard, zoom, real-time update, redock and close passed");
        }
        // In an isolated test root copy UITest.exe to bin/meetingai-backend.exe.
        // This exercises the real process boundary without starting a service,
        // recording a device or ever allowing a genuine online worker to run.
        static void StubPipeline(string[] args)
        {
            if(args.Length<3 || args.Length>4 || args[2]!="--follow" ||
               (args.Length==4 && args[3]!="--live"))throw new Exception("Unexpected worker arguments");
            var work=new DirectoryInfo(args[1]);
            if(work.Name!="会议数据" || !work.Parent.Parent.Name.StartsWith("ui-录音记录-") ||
               work.Parent.Parent.Parent.FullName!=Path.Combine(Session.Root,"tests"))
                throw new Exception("Test worker escaped its scratch folder");
            var s=new Session(work.Parent.FullName);
            if(s.WorkFolder!=work.FullName)throw new Exception("Missing meeting layout marker");
            using(var guard=new FileStream(s.FileAt("worker.lock"),FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.None)){
                string mode=s.Read("summary-mode.txt");
                bool voice=mode=="audio" || mode=="combined";
                bool agent=mode=="workbuddy" || mode=="claude";
                if((args.Length==4)!=voice || s.Has("AUTO_AUDIO") || s.Has("AUTO_AGENT") || s.Has("STOP"))
                    throw new Exception("Premature handoff or unexpected input scope");
                s.Put("state.txt","asr");
                s.Put("stub.ready","");
                var wait=Stopwatch.StartNew();
                while(!s.Has("STOP")){
                    if(wait.Elapsed.TotalSeconds>14)throw new TimeoutException();
                    Thread.Sleep(10);
                }
                bool interrupted=Environment.GetEnvironmentVariable("MEETINGAI_TEST_FAULT")=="1";
                if(s.Has("AUTO_AUDIO")!=(voice && !interrupted) || s.Has("AUTO_AGENT")!=(agent && !interrupted) ||
                   (mode=="combined" && (s.Read("AUTO_AUDIO")!="combined" || s.Read("room-video.txt")!="desktop")) ||
                   (s.Has("AUTO_AGENT") && s.Read("AUTO_AGENT")!=mode) ||
                   !s.Has(@"audio\000000.ready") || s.Has(@"audio\000000.out.wav") || s.Has("screen.mkv")!=(mode=="combined"))
                    throw new Exception("Incorrect recording or submission scope");
                File.Delete(s.FileAt("AUTO_AUDIO"));
                File.Delete(s.FileAt("AUTO_AGENT"));
                if(!interrupted){
                    s.Put(Session.Html,"<html>fixture</html>");
                    s.Put(Session.Transcript,"room transcript");
                    s.Put("summary-source.txt",voice?"audio":mode);
                }
                s.Put("state.txt",interrupted?(agent?"agent_waiting":"audio_failed"):"done");
                s.Put("stub.done",mode);
            }
        }

        static void CheckAutoAudio(string requested)
        {
            if(!File.Exists(Session.Backend) ||
               !File.ReadAllBytes(Session.Backend).SequenceEqual(File.ReadAllBytes(Application.ExecutablePath)) ||
               !File.Exists(Path.Combine(Session.Root,"tests","mock","000000.ready")))
                throw new Exception("Use an isolated test root with a copy of UITest.exe as the backend");
            bool interrupted=requested.EndsWith("interrupted");
            bool desktop=requested=="desktop";
            string preference=desktop?"combined":requested=="interrupted"?"audio":requested.Replace("-interrupted","");
            bool external=preference.StartsWith("workbuddy") || preference.StartsWith("claude");
            string roomMode=preference=="visual"?"codex":preference=="combined"?"audio":preference.Replace("-visual","");
            var flags=System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic;
            var mode=typeof(Recorder).GetProperty("CurrentMode",flags);
            var click=typeof(Button).GetMethod("OnClick",flags);
            Action<Button> perform=button=>{
                if(!button.Enabled)throw new Exception("Button disabled: "+button.AccessibleName);
                click.Invoke(button,new object[]{EventArgs.Empty});
            };
            Capture.RoomFlow=true;
            Capture.Fixture=Path.Combine(Session.Root,"tests","mock");
            using(var form=new Recorder()){
                // Realize child handles off-screen so dynamic panels paint during capture.
                if(requested=="combined" || desktop)HideWindow(form);
                Size originalSize=form.ClientSize;
                var tabs=(Tile[])typeof(Recorder).GetField("tabs",flags).GetValue(form);
                foreach(Tile tab in tabs){
                    perform(tab);
                    string expected=tab.AccessibleName!="现场讨论"?preference:roomMode;
                    if((string)mode.GetValue(form,null)!=expected)
                        throw new Exception("Unexpected mode in "+tab.AccessibleName+" for "+requested);
                    if(external){
                        string name=preference.StartsWith("workbuddy")?"WorkBuddy":"Claude Code";
                        bool pictures=expected.EndsWith("-visual");
                        using(var menu=form.BuildModeMenu()){
                            var items=menu.Items.OfType<ToolStripMenuItem>();
                            var active=items.Single(x=>x.Checked);
                            var setup=items.Single(x=>x.Text.Contains("助手检测与登录"));
                            if(!active.Text.StartsWith(name) || !active.Text.Contains("逐字稿") || active.Text.Contains("截图")!=pictures ||
                               !active.ToolTipText.Contains("命令行") || setup.DropDownItems.Count!=2)
                                throw new Exception("Incorrect assistant menu "+requested);
                        }
                        var command=Recorder.SetupCommand(roomMode);
                        if(command.UseShellExecute || command.CreateNoWindow || command.WorkingDirectory!=Session.Root ||
                            command.FileName!=Session.Backend || command.Arguments!="setup "+roomMode)
                            throw new Exception("Incorrect setup command");
                        try{Recorder.SetupCommand("workbuddy --extra");throw new Exception("Invalid assistant allowed");}
                        catch(ArgumentException){}
                        if(tab.AccessibleName=="Zoom"){
                            if(pictures)Render(form,"auto-"+roomMode+"-idle");
                            var screen=typeof(Recorder).GetField("screenChoice",flags);
                            screen.SetValue(form,"off");
                            if((string)mode.GetValue(form,null)!=roomMode)throw new Exception("Agent screenshots enabled with video off");
                            screen.SetValue(form,"zoom");
                        }
                    }
                    if(requested=="combined" && tab.AccessibleName=="Zoom"){
                        Render(form,"auto-combined-idle");
                        var screen=typeof(Recorder).GetField("screenChoice",flags);
                        screen.SetValue(form,"off");
                        if((string)mode.GetValue(form,null)!="audio")throw new Exception("Combined did not disable screenshots");
                        screen.SetValue(form,"zoom");
                    }
                }
                if((string)typeof(Recorder).GetField("appId",flags).GetValue(form)!="room")
                    throw new Exception("Room fixture expected");
                Action<string> selectScreen=title=>{
                    using(var menu=form.BuildScreenMenu()){
                        var items=menu.Items.OfType<ToolStripMenuItem>().Where(x=>x.Enabled).ToArray();
                        if(items.Count(x=>x.Text=="选择应用窗口")!=1 || items.Count(x=>x.Text.StartsWith("整个桌面"))!=1 ||
                           items.Count(x=>x.Text.StartsWith("仅录屏幕 "))!=(Screen.AllScreens.Length>1?Screen.AllScreens.Length:0))
                            throw new Exception("Unexpected room recording scope");
                        items.Single(x=>x.Text==title).PerformClick();
                    }
                };
                Func<string,bool> flag=name=>(bool)typeof(Recorder).GetProperty(name,flags).GetValue(form,null);
                if(requested=="combined")Render(form,"room-screen-picker");
                foreach(string id in new[]{"zoom","teams","tencent","feishu"}){
                    perform(tabs.Single(t=>t.AccessibleName==MeetingApp.Name(id)));
                    if(!flag("Follow") || !flag("IsApp"))throw new Exception("Online mute sync changed "+id);
                    form.UseRoomMicrophone();
                    if(!flag("Room") || flag("Follow") || !flag("WindowOnly") ||
                       (string)typeof(Recorder).GetProperty("WindowApp",flags).GetValue(form,null)!=id)
                        throw new Exception("Meeting to room shortcut failed "+id);
                    selectScreen("不录屏，仅录现场声音");
                    selectScreen("仅录 "+MeetingApp.Name(id)+" 窗口");
                    if(!flag("Room") || flag("Follow") || flag("IsApp") || !flag("WindowOnly") || !flag("WaitingForWindow") ||
                       (string)mode.GetValue(form,null)!=preference)
                        throw new Exception("Window changed room audio or summary mode "+id);
                    if(requested=="combined" && id=="zoom")Render(form,"room-window-idle");
                    var probe=new Session(Directory.CreateDirectory(Path.Combine(Session.Library,"picker-probe-"+id)).FullName);
                    form.SaveSessionModes(probe,null);
                    probe.Put("会议录像.mp4","fixture");
                    if(!probe.HasRoomWindow || !probe.HasRecordedScreen || probe.Read("audio-mode.txt")!="room" ||
                       probe.Read("mic-mode.txt")!="room" || probe.Read("video-mode.txt")!=id ||
                       probe.Read("room-video.txt")!=id || probe.Read("summary-mode.txt")!=preference)
                        throw new Exception("Room window metadata mismatch "+id);
                    try{
                        typeof(Recorder).GetMethod("BeginSession",flags).Invoke(form,null);
                        throw new Exception("Recorded without a meeting window");
                    }catch(System.Reflection.TargetInvocationException e){
                        if(!(e.InnerException is InvalidOperationException) ||
                           !e.InnerException.Message.Contains("尚未开始录音或录像"))throw;
                    }
                }
                selectScreen("不录屏，仅录现场声音");
                if(flag("WindowOnly") || (string)mode.GetValue(form,null)!=roomMode)
                    throw new Exception("Room audio-only mode not restored");
                string saved=roomMode;
#if MEETINGAI_VIDEO_FIXTURE && MEETINGAI_WINDOW_FIXTURE
                if(desktop){
                    using(var choose=form.BuildScreenMenu()){
                        var entry=choose.Items.OfType<ToolStripMenuItem>().Single(x=>x.Text=="选择应用窗口");
                        if(entry.DropDownItems.Count!=1 || entry.DropDownItems[0].Enabled)throw new Exception("Missing empty list prompt");
                    }
                    using(var window=new Form{Text="测试项目 · 设计评审.pptx"}){
                        HideWindow(window);
                        form.TestApplications=new[]{ZoomWindow.ForTest(window.Handle,"window")};
                        using(var choose=form.BuildScreenMenu()){
                            var entry=choose.Items.OfType<ToolStripMenuItem>().Single(x=>x.Text=="选择应用窗口");
                            entry.DropDownItems.OfType<ToolStripMenuItem>().Single(x=>x.Text.Contains("设计评审")).PerformClick();
                        }
                        if(!flag("ApplicationWindow") || !flag("WindowOnly") || flag("Follow") || flag("IsApp") ||
                           flag("WaitingForWindow") || (string)mode.GetValue(form,null)!="combined")
                            throw new Exception("Application window was not bound");
                        Render(form,"room-app-idle");
                        var probe=new Session(Directory.CreateDirectory(Path.Combine(Session.Library,"app-probe")).FullName);
                        form.SaveSessionModes(probe,null);
                        if(!probe.HasRoomWindow || probe.Read("video-mode.txt")!="window" || probe.Read("mic-mode.txt")!="room")
                            throw new Exception("Application window scope missing");
                        form.TestApplications=new ZoomWindow[0];
                    }
                    Action<string> verifyBlocked=reason=>{
                        try{typeof(Recorder).GetMethod("BeginSession",flags).Invoke(form,null);throw new Exception("Scope silently changed");}
                        catch(System.Reflection.TargetInvocationException e){
                            if(!(e.InnerException is InvalidOperationException) || !e.InnerException.Message.Contains(reason))throw;
                        }
                    };
                    verifyBlocked("所选应用窗口已失效");
                    string desktopItem;
                    using(var choose=form.BuildScreenMenu())
                        desktopItem=choose.Items.OfType<ToolStripMenuItem>().Single(x=>x.Text.StartsWith("整个桌面")).Text;
                    bool accepted=false,asked=false;
                    form.TestConfirmScreen=message=>{
                        if(!message.Contains("其他窗口") || !message.Contains("通知") || !message.Contains("Codex"))
                            throw new Exception("Desktop capture needs clear scope");
                        asked=true;
                        return accepted;
                    };
                    selectScreen(desktopItem);
                    if(!asked || !flag("ApplicationWindow"))throw new Exception("Cancelled desktop capture");
                    accepted=true;
                    selectScreen(desktopItem);
                    if(!flag("WholeDesktop") || flag("WindowOnly") || flag("Follow") || flag("IsApp"))throw new Exception("Wrong desktop capture mode");
                    typeof(Recorder).GetField("roomDisplays",flags).SetValue(form,"previous layout");
                    verifyBlocked("显示器布局已变化");
                    selectScreen(desktopItem);
                    Render(form,"room-desktop-idle");
                    saved="combined";
                }
#endif
                if(requested=="audio")Render(form,"auto-audio-idle");
                perform(form.Toggle);
                var session=Session.History().Single();
                var wait=Stopwatch.StartNew();
                while(!session.Has("stub.ready") && wait.Elapsed.TotalSeconds<6)Pump(50);
                if(!session.Has("stub.ready") || !session.Running || form.Toggle.AccessibleName!="结束记录" ||
                   !session.IsRoom || session.Read("summary-mode.txt")!=saved || session.Has("STOP") ||
                   session.Has("AUTO_AUDIO") || session.Has("AUTO_AGENT") || session.Has(Session.Html))
                    throw new Exception("Recording scope or premature submission");
                var live=form.Controls.OfType<LivePanel>().SingleOrDefault();
                if(saved!="audio" && !desktop && (session.Has("live-mode.txt") || live!=null))throw new Exception("Unexpected live mode");
                if(desktop){
                    if(!session.HasRoomVideo || session.HasRoomWindow || session.Read("video-mode.txt")!="desktop" ||
                       session.Read("live-mode.txt")!="combined" || session.Read("live-visual.txt")!="on" ||
                       session.Read("mic-mode.txt")!="room" || !session.Has("screen.mkv"))
                        throw new Exception("Missing desktop data or microphone mode");
                    Pump(500);
                    // The desktop source is a generated test pattern; stop while
                    // the notes are still full screen in a detached window.
                    perform(live.Controls["liveWindowTools"].Controls.OfType<Tile>().Single());
                    live.HandleViewKey(Keys.F11);
                    Pump(100);
                    if(!live.IsFullScreen || live.Parent==form || !form.Toggle.Visible)
                        throw new Exception("Recording controls lost while detached");
                }
                if(requested=="combined"){
                    if(live==null || session.Read("live-mode.txt")!="audio" || session.Read("live-owner.txt")!=Process.GetCurrentProcess().Id.ToString())
                        throw new Exception("Live room activation");
                    session.Put("live-state.txt","manual");
                    session.Put("live-status.txt","Codex 暂不可用，等待手动开始。");
                    live.RefreshSession(session);
                    if(session.Has("LIVE_RESUME"))throw new Exception("Automatic resume");
                    if(!live.Visible || !live.Controls.OfType<Tile>().Single().Visible)throw new Exception("Resume unavailable");
                    Render(form,"live-recorder-waiting");
                    perform(live.Controls.OfType<Tile>().Single());
                    if(!session.Has("LIVE_RESUME") || session.Has("STOP"))throw new Exception("Manual handoff failed");
                    if(live.WaitingForResume || live.Controls.OfType<Tile>().Single().Visible)
                        throw new Exception("Duplicate resume available");
                    session.Put("live-state.txt","live");
                    session.Put("live-status.txt","已整理至 00:00:30。");
                    session.Put("live-notes.json","[{\"start\":\"00:00:00\",\"end\":\"00:00:30\",\"title\":\"蓝鲸七号验收排期\",\"summary\":\"验收时间已调整，清单需在验收前上传。\",\"decisions\":[\"验收改到周五下午 3 点。\"],\"actions\":[\"小林周四前上传清单。\"]}]");
                    live.RefreshSession(session);
                    if(!LivePanel.Preview(session).Contains("小林"))throw new Exception("Pending minutes unavailable");
                    Render(form,"live-in-recorder");
                    CheckLiveView(form,live,session,perform);
                }
                if(interrupted)typeof(Recorder).GetMethod("EndSession",flags).Invoke(form,new object[]{false});
                else perform(form.Toggle);
                if(!session.Has("STOP") || form.Toggle.AccessibleName!="开始记录")
                    throw new Exception("Stop did not finish");
                if(desktop && (flag("RoomVideo") || (string)mode.GetValue(form,null)!="audio" ||
                   new FileInfo(session.FileAt("screen.mkv")).Length<1024 || session.Has("screen-warning.txt")))
                    throw new Exception("Desktop scope was retained or video missing");
                if(form.Controls.OfType<LivePanel>().Any())throw new Exception("Panel still attached");
                if(form.MaximizeBox || form.FormBorderStyle!=FormBorderStyle.FixedSingle || originalSize!=form.ClientSize ||
                   (live!=null && !live.IsDisposed) || typeof(Recorder).GetField("liveWindow",flags).GetValue(form)!=null)
                    throw new Exception("Live host not cleaned up");
                if(typeof(Recorder).GetField("history",flags).GetValue(form)!=null)
                    throw new Exception("Reader was displayed before the final report");
                wait.Restart();
                while((session.Running || !session.Has("stub.done")) && wait.Elapsed.TotalSeconds<6)Pump(50);
                if(session.Read("stub.done")!=saved || !session.HasOriginalAudio || session.Has("AUTO_AUDIO") || session.Has("AUTO_AGENT") ||
                   session.Has(Session.Html)==interrupted || session.AudioHtmlReady!=((saved=="audio" || desktop) && !interrupted) ||
                   session.FinalHtmlReady!=((saved=="audio" || desktop || external) && !interrupted) ||
                   session.State!=(interrupted?(external?"agent_waiting":"audio_failed"):"done"))
                    throw new Exception("End-of-recording handoff did not complete for "+requested);
                if(!interrupted && session.Read(Session.Transcript)!="room transcript")
                    throw new Exception("Transcript location");
            }
            Console.WriteLine("Room handoff and scene modes passed: "+requested);
        }
        [STAThread]
        static void Main(string[] args)
        {
            if(args.Length>0 && args[0]=="pipeline"){ StubPipeline(args); return; }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Session.Library=Path.Combine(Session.Root,"tests","ui-录音记录-"+DateTime.Now.ToString("HHmmss_fff"));
            if(args.Length==2 && args[0]=="--models"){ CheckModels(args[1]); return; }
            if(args.Length==1 && args[0]=="--layout"){ CheckSessionLayout(); return; }
            if(args.Length==2 && args[0]=="--auto-audio"){ CheckAutoAudio(args[1]); return; }
            if(args.Length==1 && args[0]=="--relisten"){ CheckRelisten(); return; }
            Capture.Fixture=Path.Combine(Session.Root,"tests","flow");
            Capture.RoomFlow=args.Length==2 && args[0]=="--room-flow";
            if(Capture.RoomFlow){
                Environment.SetEnvironmentVariable("MEETINGAI_TEST_CODEX","0");
                Capture.Fixture=Path.GetFullPath(args[1]);
                if(!File.Exists(Path.Combine(Capture.Fixture,"000000.ready")))throw new Exception("Missing local room fixture");
            }
            using(var f=new Recorder()) {
                HideWindow(f);
                Render(f,"idle");
                if(args.Length>0 && args[0]=="--idle")return;
                if(args.Length>0 && args[0]=="--scenes"){
                    var flags=System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance;
                    var tabs=(Tile[])typeof(Recorder).GetField("tabs",flags).GetValue(f);
                    var sources=(Tile[])typeof(Recorder).GetField("sources",flags).GetValue(f);
                    var display=(Tile)typeof(Recorder).GetField("displayPicker",flags).GetValue(f);
                    var scene=typeof(Recorder).GetField("appId",flags);
                    var screen=typeof(Recorder).GetField("screenChoice",flags);
                    var manual=typeof(Recorder).GetField("manual",flags);
                    var active=typeof(Recorder).GetField("recorder",flags);
                    var current=typeof(Recorder).GetField("current",flags);
                    string[] ids={"zoom","teams","tencent","feishu","room"};
                    for(int k=0;k<ids.Length;k++){
                        string id=ids[k];
                        bool room=id=="room";
                        tabs[k].PerformClick();
                        if((string)scene.GetValue(f)!=id || (string)screen.GetValue(f)!=(room?"off":id) ||
                   sources[0].Enabled==room || !sources[1].Enabled || !display.Enabled || (bool)manual.GetValue(f))
                            throw new Exception("Wrong scene "+id);
                        Render(f,"scene-"+id);
                        var audio=new Capture(Session.Library,"","",null,!room,null,id);
                        current.SetValue(f,new Session(Session.Library));
                        active.SetValue(f,audio);
                        try {
                            audio.TestState=room?1:-1;
                            tabs[(k+1)%ids.Length].PerformClick();
                            if((string)scene.GetValue(f)!=id)throw new Exception("Switched while active");
                            sources[1].PerformClick();
                            if(!audio.MicHeld)throw new Exception("Hold not active");
                            sources[1].PerformClick();
                            if(audio.MicHeld || audio.MicrophoneState!=(room?1:-1))throw new Exception("Lost mute state");
                            Render(f,"scene-"+id+"-active");
                        } finally {active.SetValue(f,null);current.SetValue(f,null);}
                        if(!room)manual.SetValue(f,true);
                    }
                    Console.WriteLine("Five scene defaults, selection lock, mic control and manual reset passed");
                    return;
                }
                if(args.Length>0 && args[0]=="--mic-status"){
                    var flags=System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance;
                    var instance=typeof(Recorder).GetField("recorder",flags);
                    var current=typeof(Recorder).GetField("current",flags);
                    var microphone=((Tile[])typeof(Recorder).GetField("sources",flags).GetValue(f))[1];
                    var audio=new Capture(Session.Library,"","",null);
                    current.SetValue(f,new Session(Session.Library));
                    instance.SetValue(f,audio);
                    try {
                        audio.TestState=-1;
                        Render(f,"zoom-muted");
                        microphone.PerformClick();
                        if(!audio.MicHeld)throw new Exception("Mic lock unavailable");
                        Render(f,"zoom-locked");
                        microphone.PerformClick();
                        if(audio.MicHeld || audio.MicrophoneState!=-1)throw new Exception("Mute bypassed");
                        audio.TestState=0;
                        Render(f,"zoom-pending");
                        audio.TestState=1;
                        Render(f,"zoom-live");
                    } finally { instance.SetValue(f,null); current.SetValue(f,null); }
                    Console.WriteLine("Synthetic status, lock and release passed");
                    return;
                }
                if(Capture.RoomFlow)f.Controls.OfType<Tile>().Single(x=>x.AccessibleName=="现场讨论").PerformClick();
                var timer=Stopwatch.StartNew();
                f.Toggle.PerformClick();
                while(timer.ElapsedMilliseconds<(Capture.RoomFlow?1650:27700))Pump(50);
                if(f.Toggle.AccessibleName!="结束记录")throw new Exception("Start failed");
                Render(f,"active");
                var s=Session.History().Single();
                Console.WriteLine(s.Folder+" "+s.State+" "+s.Running);
                if(!s.Running)throw new Exception("Worker not live");
                f.Toggle.PerformClick();
                Pump(1200);
                if(!s.Has("STOP") || f.Toggle.AccessibleName!="开始记录")throw new Exception("Stop failed");
                Render(f,"stopped");
                Stopwatch wait=Stopwatch.StartNew();
                while((s.Running || !s.Has("state.txt")) && wait.Elapsed.TotalSeconds<160)Pump(250);
                Pump(1050);
                Console.WriteLine(s.Status());
                if(s.State!="done")throw new Exception(s.State+" "+s.Read("worker.log"));
                if(Capture.RoomFlow){
                    if(!s.IsRoom || s.Read("mic-mode.txt")!="room" || s.Read("video-mode.txt")!="off" || s.Read("summary-mode.txt")!="local" ||
                        s.Has("会议录像.mp4") || s.Has("screen.mkv") || !s.Has("会议录音.m4a") || !s.Has(Session.Html) ||
                        s.Read(Session.Transcript).Contains("**我**") || !s.Read(Session.Transcript).Contains("发言人2") || s.Read("visual-count.txt")!="0")
                        throw new Exception("Room scope failed");
                    Console.WriteLine("Room click-to-HTML flow passed");
                    Render(f,"room-finished");
                    f.Close();
                    return;
                }
                foreach(var file in new[]{"会议录像.mp4","会议录音.m4a",Session.Html})
                    if(!s.Has(file))throw new Exception("Missing "+file);
                if(Environment.GetEnvironmentVariable("MEETINGAI_TEST_CODEX")=="1" && s.Read("summary-source.txt")!="codex")
                    throw new Exception("Online test used fallback "+s.Read("summary-warning.txt"));
                if(!s.Read(Session.Transcript).Contains("**我**") || !s.Read(Session.Transcript).Contains("发言人1　"))
                    throw new Exception("Missing transcript channels");
                Console.WriteLine(s.Read(Session.Note));
                Render(f,"done");
                using(var r=new Reader(f.Icon)){
                    r.LoadList(s,null);
                    HideWindow(r);
                    Render(r,"reader");
                    var body=r.Controls.OfType<RichTextBox>().Single();
                    if(!body.Text.Contains("会议纪要") && !body.Text.Contains("Codex 在线整理") && !body.Text.Contains("Codex 图文整理"))throw new Exception("Reader: "+body.Text);
                    if(r.Controls.OfType<Button>().Any(x=>x.Text.Contains("HTML")))throw new Exception("Duplicate HTML action");
                    r.Controls.OfType<Button>().Single(x=>x.Text=="逐字稿").PerformClick();
                    if(!body.Text.Contains("会议逐字稿"))throw new Exception("Transcript reader: "+body.Text);
                    Render(r,"transcript");
                    r.Close();
                }
                f.Close();
            }
            Console.WriteLine("UI + audio fixture + background processing PASS");
        }
    }
}
