using System;
using System.Drawing;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Windows.Forms;

namespace MeetingAI
{
    internal class Recorder : Form
    {
        const int W=454, H=696;
        readonly float scale;
        readonly string[] choices = {"",""};
        readonly string[] endpoints = {"",""};
        readonly Stopwatch elapsed = new Stopwatch();
        readonly Timer pulse = new Timer();
        readonly Tile[] sources = new Tile[2];
        readonly ToolTip hints = new ToolTip();
        internal readonly Tile Toggle;
        readonly Tile recent, all, displayPicker, modePicker;
        MeetingAI.Capture recorder;
        ScreenRecorder video;
        string preferenceMode;
        bool online { get { return preferenceMode!="local"; } }
        bool LiveMode {get{return CurrentMode=="audio" || CurrentMode=="combined";}}
        LivePanel livePanel;
        Form liveWindow;
        int columnTop,liveZoom=100;
        bool changingView,wasMaximized,dockedMaximized,detachedMaximized;
        Rectangle compactBounds,dockedBounds,firstDockBounds,detachedBounds,preFullBounds;
        Size preFullMinimum;
        bool Docked {get{return livePanel!=null && liveWindow==null;}}
        string CurrentMode {get{return screenChoice=="off"?Session.WithoutVideo(preferenceMode):preferenceMode;}}
        string Assistant {get{return Session.AssistantName(CurrentMode);}}
        string ModeTitle { get {
            if(Session.IsAgent(CurrentMode))return Assistant+(Session.UsesTranscriptImages(CurrentMode)?" 图文":" 文字");
            return !online?"仅本机整理":preferenceMode=="combined"?"Codex 原音图文":CurrentMode=="audio"?"Codex 原音重整":CurrentMode=="visual"?"Codex 图文整理":"Codex 文字整理";
        } }
        static readonly string[] scenes={"zoom","teams","tencent","feishu","room"};
        static readonly int[] widths={70,71,86,86,93};
        readonly Tile[] tabs=new Tile[scenes.Length];
        string appId="zoom";
        readonly string roomDeviceFile=Path.Combine(Session.Root,"room-mic.txt");
        string roomMic="";
        string DeviceChoice(int i){return i==1 && Room?roomMic:choices[i];}
        bool manual;
        bool Room { get { return appId=="room"; } }
        bool IsApp { get { return MeetingApp.IsClient(appId); } }
        bool Follow { get { return IsApp && !manual; } }
        // The room's picture source never changes the independent mic-only capture.
        bool ApplicationWindow { get { return Room && screenChoice=="window"; } }
        bool WholeDesktop { get { return Room && screenChoice=="desktop"; } }
        bool RoomVideo { get { return Room && screenChoice!="off"; } }
        bool WindowOnly { get { return ApplicationWindow || (MeetingApp.IsClient(screenChoice) && (Room || screenChoice==appId)); } }
        string WindowApp { get { return Room && WindowOnly?screenChoice:appId; } }
        bool WaitingForWindow { get { return recorder==null && Room && WindowOnly &&
            (meetingTarget==null || meetingTarget.Minimized || meetingTarget.Hidden); } }
        string Client { get { return ApplicationWindow?"所选应用":MeetingApp.Name(WindowApp); } }
        string CallName { get { return Client.EndsWith("会议")?Client:Client+" 会议"; } }
        string PictureScope {get{return ApplicationWindow?"指定应用窗口":WindowOnly?"会议窗口":WholeDesktop?"整个桌面":Room?"所选显示器":"整屏";}}
        string WindowDescription { get { return ApplicationWindow?"仅录指定应用窗口":"仅录 "+Client+" 窗口"; } }
        string SwitchWindowHint { get { return ApplicationWindow?"点击可切换到其他应用窗口。":"点击可切换同一客户端的共享窗口。"; } }
        string OnlineContent { get { return CurrentMode=="combined"?((Room?"现场麦克风原音":IsApp?"会议声和麦克风原音":"全部应用声音和麦克风原音")+"及按画面变化筛选的"+PictureScope+"截图"):
            CurrentMode=="audio"?(Room?"现场麦克风原音":IsApp?"会议声和麦克风原音":"全部应用声音和麦克风原音"):
            Session.UsesTranscriptImages(CurrentMode)?"逐字稿和按画面变化筛选的"+PictureScope+"截图":"逐字稿"; } }
        string screenChoice="zoom", videoIssue="";
        string roomDisplays="";
        ZoomWindow chosenWindow, meetingTarget;
        string windowLabel="等待加入会议";
        DateTime nextWindow;
        string optionFile=Path.Combine(Session.Root,"options.txt");
        Session current, latest;
        string lastStatus="", recentLabel="", recentAction="", recentScope="";
        string duration="00:00:00", currentNotice="";
        DateTime nextRefresh, lastSignal;
        bool switching, finished;
        Reader history;
        readonly System.Collections.Generic.Dictionary<Session,System.Threading.EventWaitHandle> reports=
            new System.Collections.Generic.Dictionary<Session,System.Threading.EventWaitHandle>();
        void CheckReports()
        {
            foreach(var entry in reports.ToArray()){
                var item=entry.Key;
                bool ready=entry.Value.WaitOne(0);
                if(!ready && (item.Processing || DateTime.UtcNow-File.GetLastWriteTimeUtc(item.FileAt("state.txt"))<TimeSpan.FromMinutes(1)))continue;
                entry.Value.Dispose();
                reports.Remove(item);
                if(ready && item.FinalHtmlReady){
                    if(WindowState==FormWindowState.Minimized)WindowState=FormWindowState.Normal;
                    ShowHistory(item);
                }
            }
        }

        internal Recorder()
        {
            Text="会议录音笔";
            Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            FormBorderStyle=FormBorderStyle.FixedSingle;
            AutoScaleMode=AutoScaleMode.None;
            MaximizeBox=false;
            BackColor=Art.Paper;
            StartPosition=FormStartPosition.CenterScreen;
            DoubleBuffered=true;
            using(var g=CreateGraphics()) scale=Math.Min(g.DpiX/96f,(Screen.FromControl(this).WorkingArea.Height-75f)/H);
            ClientSize=new Size(P(W),P(H));
            var lines=Session.ReadText(Session.Preferences).Split('\n');
            if(lines.Length==2) {
                for(int i=0;i<2;i++) choices[i]=lines[i].Trim().TrimStart('=');
            }
            roomMic=Session.ReadText(roomDeviceFile);
            var preferences=Session.ReadText(optionFile).Split('\n');
            preferenceMode=preferences[0].Trim();
            // Raw audio is enabled by the saved selection on this installation.
            if(!Session.IsAgent(preferenceMode) && !new[]{"combined","audio","visual","codex","local"}.Contains(preferenceMode))preferenceMode="local";
            if(preferences.Length>=2 && preferences[1].Trim()!="")screenChoice=preferences[1].Trim();
            if(preferences.Length>=3) {
                string saved=preferences[2].Trim();
                if(scenes.Contains(saved) || saved=="device")appId=saved;
            }
            // Starting a fresh room session defaults to microphone-only, even
            // if the previous run used a meeting window.
            if(Room)screenChoice="off";
            else if(MeetingApp.IsClient(screenChoice) && !WindowOnly)
                screenChoice=IsApp?appId:"off";
#if MEETINGAI_VIDEO_FIXTURE
            appId=Environment.GetEnvironmentVariable("MEETINGAI_TEST_ZOOM")=="1"?"zoom":"device";
            screenChoice=IsApp?appId:"";
            if(Environment.GetEnvironmentVariable("MEETINGAI_TEST_AGENT")!="1")
                preferenceMode=Environment.GetEnvironmentVariable("MEETINGAI_TEST_COMBINED")=="1"?"combined":
                Environment.GetEnvironmentVariable("MEETINGAI_TEST_AUDIO")=="1"?"audio":
                Environment.GetEnvironmentVariable("MEETINGAI_TEST_CODEX")!="1"?"local":
                Environment.GetEnvironmentVariable("MEETINGAI_TEST_VISUAL")=="1"?"visual":"codex";
#endif
            int left=24;
            for(int i=0;i<scenes.Length;i++){
                int k=i;
                tabs[k]=new Tile(this,scale,left,68,widths[k],40,MeetingApp.Name(scenes[k]),
                    (g,hover)=>SceneButton(g,hover,k),()=>ChooseScene(scenes[k]));
                left+=widths[k];
            }
            Toggle=new Tile(this,scale,24,443,406,60,"开始记录",MainButton,Switch);
            modePicker=new Tile(this,scale,252,19,178,38,"选择纪要整理方式",ModeButton,ChooseMode);
            ModeHint();
            displayPicker=new Tile(this,scale,24,365,406,58,"选择会议窗口、整屏或仅录音",DisplayButton,ChooseScreen);
            for(int i=0;i<2;i++) {
                int index=i;
                sources[i]=new Tile(this,scale,24,237+index*64,406,58,i==0?"会议声音来源":"选择麦克风",
                    (g,hover)=>Device(g,hover,index),()=>ChooseDevice(index));
            }
            all=new Tile(this,scale,328,575,104,34,"全部记录",AllButton,()=>ShowHistory(null));
            recent=new Tile(this,scale,24,614,406,65,"查看最近一次会议",LastMeeting,OpenLatest);
            RefreshDevices();
            ReloadRecent();
            pulse.Interval=120;
            pulse.Tick+=Tick;
            pulse.Start();
            Activated+=delegate {
                if(recorder==null) { ModeHint(); RefreshDevices(); ReloadRecent(); Invalidate(true); }
            };
            FormClosing+=ClosingWindow;
        }

        int P(float v) { return (int)Math.Round(v*scale); }
        Screen SelectedScreen()
        {
            if(WholeDesktop || WindowOnly || screenChoice=="off")return null;
            if(screenChoice=="")return Room?null:Screen.PrimaryScreen;
            return Screen.AllScreens.FirstOrDefault(x=>x.DeviceName==screenChoice);
        }
        string Describe(Screen monitor)
        {
            if(Room && monitor==null){
                if(WindowOnly)return WindowDescription;
                if(WholeDesktop)return DesktopLabel();
                if(screenChoice=="off")return "不录屏，仅录现场声音。点击可选择应用窗口或整个桌面。";
            }
            if(monitor==null)return screenChoice=="off"?"不录屏，仅录制双轨声音":"屏幕已断开，请重选";
            string number=System.Text.RegularExpressions.Regex.Match(monitor.DeviceName,@"\d+$").Value;
            return "屏幕 "+number+(monitor.Primary?"（主屏）":"  ")+
                monitor.Bounds.Width+" × "+monitor.Bounds.Height;
        }
        static string DesktopLabel()
        {
            int count=Screen.AllScreens.Length;
            return count>1?"整个桌面 · 全部 "+count+" 个显示器":"整个桌面";
        }
        static string DisplayLayout()
        {
            return String.Join("|",Screen.AllScreens.OrderBy(s=>s.DeviceName)
                .Select(s=>s.DeviceName+" "+s.Bounds.ToString()));
        }
        void SaveOptions()
        {
            ModeHint();
            Invalidate(true);
#if !MEETINGAI_VIDEO_FIXTURE
            try {File.WriteAllText(optionFile,preferenceMode+"\n"+(Room?"off":screenChoice)+"\n"+appId,new UTF8Encoding(false));}
            catch(Exception ex) {Problem("本次选择已生效，但无法保存设置。\n"+ex.Message);}
#endif
        }
        void ModeHint()
        {
            hints.SetToolTip(modePicker,!LiveMode && !Session.HasAsr?
                "可直接录音和录屏。需要逐字稿时，选择“模型下载管理器…”下载语音转写模型。":
                Session.IsAgent(CurrentMode)?Session.AgentHint(CurrentMode):
                "选择纪要整理方式。WorkBuddy 和 Claude Code 需先登录对应的命令行工具。");
        }
        internal static ProcessStartInfo SetupCommand(string id)
        {
            if(id!="workbuddy" && id!="claude")throw new ArgumentException("未知的整理助手。");
            return new ProcessStartInfo {
                FileName=Path.Combine(Session.Root,"runtime","python.exe"),
                Arguments="-I -X utf8 \"src\\summary_agents.py\" --setup "+id,
                WorkingDirectory=Session.Root,UseShellExecute=false,CreateNoWindow=false
            };
        }
        void SetupAssistant(string id)
        {
            if(recorder!=null || switching)return;
            try{
                using(var helper=Process.Start(SetupCommand(id)))
                    if(helper==null)throw new InvalidOperationException("未能启动助手检测。");
            }catch(Exception ex){Problem("助手检测启动失败。\n"+ex.Message);}
        }
        internal ContextMenuStrip BuildModeMenu()
        {
            var menu=new ContextMenuStrip{Font=new Font("Microsoft YaHei UI",10),ShowItemToolTips=true};
            string selected=Room && !RoomVideo && preferenceMode!="combined"?CurrentMode:preferenceMode;
            bool asr=Session.HasAsr;
            Action<string,string> add=(mode,title)=>{
                if(!asr && mode!="audio" && mode!="combined" && mode!="local")title+="（需转写模型）";
                var item=new ToolStripMenuItem(title,null,delegate {
                    if(recorder!=null || switching)return;
                    preferenceMode=mode;
                    finished=false;
                    duration="00:00:00";
                    SaveOptions();
                }){Checked=selected==mode};
                if(Session.IsAgent(mode))item.ToolTipText=Session.AgentHint(screenChoice=="off"?Session.WithoutVideo(mode):mode);
                menu.Items.Add(item);
            };
            string combinedLabel="Codex 原音图文 · "+(screenChoice=="off"?"当前只发原音，有录屏时实时发送关键截图":
                "实时发送"+(Room?"现场原音":"原音")+"和"+PictureScope+"截图，按变化筛选，整场不限张数");
            string audioLabel="Codex 原音重整 · 实时发送"+(Room?"现场麦克风原音":IsApp?"会议声和麦克风原音":"全部应用声音和麦克风原音");
            add("combined",combinedLabel);
            add("audio",audioLabel);
            menu.Items.Add(new ToolStripSeparator());
            string visual=screenChoice=="off"?"开启录屏后生效，当前只发送逐字稿":"会后发送逐字稿和"+PictureScope+"关键截图";
            if(!Room || RoomVideo)add("visual","Codex 图文整理 · "+visual);
            add("codex","Codex 文字整理 · 会后只发送逐字稿");
            foreach(string mode in Session.AgentModes){
                bool pictures=Session.UsesTranscriptImages(mode);
                if(pictures && Room && !RoomVideo)continue;
                if(!pictures)menu.Items.Add(new ToolStripSeparator());
                add(mode,Session.AssistantName(mode)+(pictures?" 图文整理 · "+visual:" 文字整理 · 会后只发送逐字稿"));
            }
            menu.Items.Add(new ToolStripSeparator());
            add("local",Session.LocalLabel);
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add(ModelManager.MenuItem(this));
            var setup=new ToolStripMenuItem("助手检测与登录…"){
                ToolTipText="发送不含会议内容的固定测试，不更改本机整理方式。"};
            foreach(string name in new[]{"workbuddy","claude"}){
                string id=name;
                setup.DropDownItems.Add(Session.AssistantName(id),null,delegate{SetupAssistant(id);});
            }
            menu.Items.Add(setup);
            return menu;
        }
        void ChooseMode()
        {
            if(recorder!=null || switching)return;
            var menu=BuildModeMenu();
            menu.Closed+=delegate { BeginInvoke(new Action(menu.Dispose)); };
            menu.Show(modePicker,new Point(0,modePicker.Height));
        }
        void ChooseScene(string id,string roomWindow=null,ZoomWindow selectedWindow=null)
        {
            if(recorder!=null || switching || appId==id || (!scenes.Contains(id) && id!="device"))return;
            if(roomWindow!=null && (id!="room" || !MeetingApp.IsClient(roomWindow) ||
                (selectedWindow!=null && selectedWindow.App!=roomWindow)))return;
            appId=id;
            manual=false;
            screenChoice=IsApp?appId:roomWindow??"off";
            chosenWindow=selectedWindow;
            meetingTarget=null;
            currentNotice=videoIssue="";
            finished=false;
            duration="00:00:00";
            RefreshDevices();
            SaveOptions();
        }
        void SceneButton(Graphics g,bool hover,int index)
        {
            string id=scenes[index];
            bool selected=appId==id;
            int width=widths[index];
            Art.Box(g,selected?Art.Teal:hover?Art.Pale:Art.White,2,2,width-4,36,11,selected?Art.Teal:hover?Art.Teal:Art.Line);
            Art.Label(g,MeetingApp.Name(id),13.2f,selected?Art.White:Art.Ink,0,0,width,40,selected,true);
        }
#if MEETINGAI_VIDEO_FIXTURE
        internal ZoomWindow[] TestApplications=new ZoomWindow[0];
        internal Func<string,bool> TestConfirmScreen;
#endif
        ZoomWindow[] ApplicationWindows()
        {
#if MEETINGAI_VIDEO_FIXTURE
            return TestApplications;
#else
            try {return ZoomWindow.ListApplications();}
            catch(Exception){return new ZoomWindow[0];}
#endif
        }
        ZoomWindow[] AppWindows()
        {
            if(ApplicationWindow)return ApplicationWindows();
#if MEETINGAI_VIDEO_FIXTURE
            return new ZoomWindow[0];
#else
            if(!IsApp && !WindowOnly)return new ZoomWindow[0];
            try {return ZoomWindow.List(WindowApp);}
            catch(Exception){return new ZoomWindow[0];}
#endif
        }
        void RefreshWindow()
        {
            nextWindow=DateTime.Now.AddSeconds(2);
            if(recorder!=null)return;
            if(!IsApp && !WindowOnly){
                meetingTarget=null;
                hints.SetToolTip(displayPicker,Describe(SelectedScreen()));
                return;
            }
            if(ApplicationWindow){
                // Never scan other titles during polling or fall back to a window
                // with the same caption when the user-selected handle closes.
                meetingTarget=chosenWindow!=null && chosenWindow.App=="window" && chosenWindow.IsValid()?chosenWindow:null;
                windowLabel="原窗口已关闭，请重新选择应用窗口";
            }else{
                var windows=AppWindows();
                var meetings=windows.Where(w=>w.IsMeeting).ToArray();
                if(chosenWindow!=null){
                    meetingTarget=chosenWindow.IsValid()?windows.FirstOrDefault(w=>w.Handle==chosenWindow.Handle &&
                        w.ProcessId==chosenWindow.ProcessId):null;
                    windowLabel="原窗口已失效，点击重选";
                }else{
                    meetingTarget=meetings.Length==1?meetings[0]:null;
                    windowLabel=meetings.Length>1?"多个会议窗口，点击选择":
                        windows.Length>0?"请加入会议或点击选择窗口":"等待加入 "+CallName;
                }
            }
            if(meetingTarget!=null)windowLabel=meetingTarget.Minimized || meetingTarget.Hidden?"请先恢复 "+Client+" 窗口":meetingTarget.Label;
            if(Room && WindowOnly)Invalidate(new Rectangle(0,P(120),P(W),P(40)));
            hints.SetToolTip(displayPicker,WindowOnly?windowLabel+"\n只录选中的窗口。可以切换到其他应用，请勿最小化所选窗口。":Describe(SelectedScreen()));
            if(!WindowOnly){
                endpoints[0]=windowLabel;
                sources[0].Invalidate();
            }
            displayPicker.Invalidate();
        }
        void ChooseScreen()
        {
            if(switching)return;
            if(recorder!=null){
                if(WindowOnly && video!=null && videoIssue=="")ChooseActiveWindow();
                return;
            }
            var menu=BuildScreenMenu();
            menu.Closed+=delegate { BeginInvoke(new Action(menu.Dispose)); };
            menu.Show(displayPicker,new Point(0,displayPicker.Height));
        }
        bool ConfirmScreen(string scope)
        {
            string message="将录制"+scope+"，包括其他窗口、通知和鼠标指针。"+
                (preferenceMode=="combined" || Session.UsesTranscriptImages(preferenceMode)?
                 "\n当前图文模式会将筛选的截图发送给 "+Assistant+"。":"")+
                "\n\n确定选择这个录制范围吗？";
#if MEETINGAI_VIDEO_FIXTURE
            return TestConfirmScreen!=null && TestConfirmScreen(message);
#else
            return MessageBox.Show(this,message,"确认录屏范围",MessageBoxButtons.YesNo,
                MessageBoxIcon.Warning,MessageBoxDefaultButton.Button2)==DialogResult.Yes;
#endif
        }
        void SelectScreen(string key,ZoomWindow window)
        {
            if(recorder!=null || switching)return;
            bool single=MeetingApp.IsClient(key) || (Room && key=="window");
            if(single){
                if(!Room && key!=appId)return;
                if(key=="window" && window==null)return;
                if(window!=null && (window.App!=key || !window.IsValid())){
                    Problem("这个窗口已关闭，请重新选择要录制的窗口。");
                    return;
                }
            }else if(key!="off"){
                string layout=Room?DisplayLayout():"";
                if(Room && key=="desktop"){
                    if(!ConfirmScreen(DesktopLabel()))return;
                }else{
                    var device=Screen.AllScreens.FirstOrDefault(s=>s.DeviceName==key);
                    if(device==null){Problem("显示器已断开，请重新选择。");return;}
                    if((Room || screenChoice!=key) && !ConfirmScreen(Describe(device)))return;
                }
                roomDisplays=layout;
            }
            if(Room){finished=false;duration="00:00:00";}
            screenChoice=key;
            if(WindowOnly || Room)chosenWindow=window;
            RefreshDevices();
            SaveOptions();
        }
        internal ContextMenuStrip BuildScreenMenu()
        {
            var menu=new ContextMenuStrip{Font=new Font("Microsoft YaHei UI",10),ShowItemToolTips=true};
            Action<string,string,ZoomWindow,bool> add=(label,key,window,selected)=>{
                var option=new ToolStripMenuItem(label,null,delegate{SelectScreen(key,window);}){Checked=selected};
                menu.Items.Add(option);
            };
            if(Room){
                add("不录屏，仅录现场声音","off",null,screenChoice=="off");
                var applications=new ToolStripMenuItem("选择应用窗口"){Checked=ApplicationWindow};
                foreach(var item in ApplicationWindows()){
                    var target=item;
                    applications.DropDownItems.Add(new ToolStripMenuItem(target.Label,null,
                        delegate{SelectScreen("window",target);}){
                        Checked=ApplicationWindow && chosenWindow!=null && chosenWindow.Handle==target.Handle && chosenWindow.IsValid(),
                        ToolTipText=target.Title
                    });
                }
                if(applications.DropDownItems.Count==0)
                    applications.DropDownItems.Add(new ToolStripMenuItem("请先打开要录制的窗口，再重新选择"){Enabled=false});
                menu.Items.Add(applications);
                add(DesktopLabel(),"desktop",null,WholeDesktop);
                if(Screen.AllScreens.Length>1){
                    foreach(var screen in Screen.AllScreens)
                        add("仅录"+Describe(screen),screen.DeviceName,null,screenChoice==screen.DeviceName);
                }
                menu.Items.Add(new ToolStripSeparator());
                foreach(string id in scenes.Where(MeetingApp.IsClient))
                    add("仅录 "+MeetingApp.Name(id)+" 窗口",id,null,screenChoice==id && chosenWindow==null);
                if(!WindowOnly || ApplicationWindow)return menu;
                menu.Items.Add(new ToolStripSeparator());
            }
            if(IsApp || WindowOnly){
                if(!Room)add("仅录 "+Client+" 窗口 · 自动识别",appId,null,WindowOnly && chosenWindow==null);
                var windows=AppWindows();
                foreach(var window in windows)
                    add("仅录窗口  "+window.Label.Replace("&","&&"),WindowApp,window,WindowOnly && chosenWindow!=null &&
                        chosenWindow.Handle==window.Handle && chosenWindow.IsValid());
                if(windows.Length==0)menu.Items.Add(new ToolStripMenuItem("加入 "+CallName+" 后可选择具体窗口"){Enabled=false});
                if(Room)return menu;
                menu.Items.Add(new ToolStripSeparator());
            }
            var device=SelectedScreen();
            foreach(var screen in Screen.AllScreens)
                add("整屏录制 · "+Describe(screen),screen.DeviceName,null,device!=null && device.DeviceName==screen.DeviceName);
            add("不录屏，仅录音","off",null,screenChoice=="off");
            return menu;
        }
        void ChooseActiveWindow()
        {
            var recording=video;
            var menu=new ContextMenuStrip{Font=new Font("Microsoft YaHei UI",10)};
            var windows=AppWindows();
            menu.Items.Add(new ToolStripMenuItem(ApplicationWindow?
                (windows.Length==0?"请先打开要录制的应用窗口":"切换录制窗口，现场收音继续"):
                windows.Length==0?"等待 "+CallName+" 或共享窗口":
                Room?"切换 "+Client+" 画面，继续录制现场麦克风":
                Follow && (appId=="tencent" || appId=="feishu")?"切换到其他窗口后，麦克风将暂停，会议声继续":
                "切换 "+Client+" 画面，声音仍来自原会议进程"){Enabled=false});
            foreach(var window in windows){
                var target=window;
                menu.Items.Add(new ToolStripMenuItem(target.Label,null,delegate{
                    if(video!=recording || recorder==null || switching)return;
                    try {
                        recording.SelectZoomWindow(target);
                        meetingTarget=target;
                        windowLabel=target.Label;
                        hints.SetToolTip(displayPicker,"正在录制 "+windowLabel+"\n"+SwitchWindowHint);
                        displayPicker.Invalidate();
                    } catch(Exception ex) {Problem(ex.Message);}
                }){Checked=!recording.LostWindow && meetingTarget!=null && target.Handle==meetingTarget.Handle,
                   Enabled=!target.Minimized});
            }
            menu.Closed+=delegate { BeginInvoke(new Action(menu.Dispose)); };
            menu.Show(displayPicker,new Point(0,displayPicker.Height));
        }
        void RefreshDevices()
        {
            RefreshWindow();
            displayPicker.Enabled=true;
            sources[0].Enabled=!Room;
            sources[0].AccessibleName=Room?"现场讨论自动区分发言人":"会议声音来源";
            sources[1].AccessibleName=IsApp?"选择麦克风和静音策略":"选择麦克风";
            displayPicker.AccessibleName=Room?(RoomVideo?"现场讨论 · "+Describe(SelectedScreen()):"现场讨论 · 选择应用窗口或整个桌面"):"选择会议窗口、整屏或仅录音";
            displayPicker.Invalidate();
            for(int i=0;i<2;i++){
                if(i==0 && (IsApp || Room)){
                    endpoints[0]=Room?(RoomVideo?"仅收现场声音，不跟随会议静音":"根据声纹区分发言人，按首次发言编号"):WindowOnly?"自动匹配 "+Client+" 的音频进程":windowLabel;
                    hints.SetToolTip(sources[0],Room?"现场讨论共用一支麦克风，不采集电脑的播放声音。":
                        "只采集 "+Client+" 进程及其子进程的声音，可能包含该应用的提示音。");
                    sources[0].Invalidate();
                    continue;
                }
                string name=DeviceChoice(i);
                try {
                    if(String.IsNullOrEmpty(name)) name=MeetingAI.Capture.DefaultName(i==1);
                    else if(!MeetingAI.Capture.Devices(i==1).Contains(name)) name="设备已断开，点击重选";
                } catch { name="无法读取设备，点击重试"; }
                endpoints[i]=String.IsNullOrEmpty(name)?"未检测到设备，点击重选":name;
                hints.SetToolTip(sources[i],(DeviceChoice(i)==""?"系统默认 · ":"")+endpoints[i]+
                    (i==1 && IsApp?"\n点击可更换设备或选择本场手动开麦。":""));
                sources[i].Invalidate();
            }
        }
        void ChooseDevice(int i)
        {
            if(i==1 && recorder!=null && (IsApp || Room) && !switching){
                recorder.HoldMic(!recorder.MicHeld);
                MicHint();
                sources[1].Invalidate();
                if(RoomVideo)InvalidateColumn(532,34);
                nextRefresh=DateTime.MinValue;
                return;
            }
            if(recorder!=null || switching || (Room && i==0))return;
            try {
                var menu=new ContextMenuStrip {Font=new Font("Microsoft YaHei UI",10)};
                if(i==0){
                    if(IsApp){
                        if(WindowOnly)menu.Items.Add(new ToolStripMenuItem("仅录 "+Client+" 的进程声音 · 随选定窗口"){Checked=true,Enabled=false});
                        else{
                            menu.Items.Add(new ToolStripMenuItem("仅录 "+Client+" 的进程声音 · 自动识别",null,delegate{
                                chosenWindow=null;RefreshDevices();
                            }){Checked=chosenWindow==null});
                            foreach(var item in AppWindows()){
                                var pick=item;
                                menu.Items.Add(new ToolStripMenuItem("匹配会议声音  "+pick.Label,null,delegate{
                                    chosenWindow=pick;RefreshDevices();
                                }){Checked=chosenWindow!=null && chosenWindow.Handle==pick.Handle && chosenWindow.IsValid()});
                            }
                        }
                        menu.Items.Add(new ToolStripSeparator());
                        menu.Items.Add("切换到现场讨论 · 录现场麦克风和 "+Client+" 窗口（不跟随静音）",null,
                            delegate{UseRoomMicrophone();});
                        menu.Items.Add(new ToolStripSeparator());
                    }
                    menu.Items.Add(new ToolStripMenuItem("其他会议 · 以下设备会录入所有应用声音"){Enabled=false});
                }else if(IsApp){
                    menu.Items.Add(new ToolStripMenuItem("跟随 "+Client+" 静音 · 无法确认时暂停",null,delegate{
                        manual=false;Invalidate(true);
                    }){Checked=!manual});
                    menu.Items.Add(new ToolStripMenuItem("本场手动开麦 · 初始关闭，不跟随会议静音",null,delegate{
                        manual=true;Invalidate(true);
                    }){Checked=manual});
                    menu.Items.Add(new ToolStripSeparator());
                }
                string defaultDevice=MeetingAI.Capture.DefaultName(i==1);
                var def=new ToolStripMenuItem("跟随系统默认 · " + defaultDevice,null,delegate { SaveChoice(i,""); });
                def.Checked=DeviceChoice(i)=="" && (i==1 || !IsApp);
                menu.Items.Add(def);
                menu.Items.Add(new ToolStripSeparator());
                foreach(var item in MeetingAI.Capture.Devices(i==1)) {
                    string device=item;
                    var option=new ToolStripMenuItem(device,null,delegate{ SaveChoice(i,device); });
                    option.Checked=DeviceChoice(i)==device && (i==1 || !IsApp);
                    menu.Items.Add(option);
                }
                menu.Closed+=delegate { BeginInvoke(new Action(menu.Dispose)); };
                menu.Show(sources[i],new Point(0,sources[i].Height));
            } catch(Exception ex) { Problem(ex.Message); }
        }
        internal void UseRoomMicrophone()
        {
            if(IsApp)ChooseScene("room",appId,chosenWindow);
        }
        void MicHint()
        {
            string hint=Follow?(recorder.MicHeld?"点击恢复跟随 "+Client+"。状态不明时仍会保持静音。":
                "点击锁定录音笔的麦克风，不改变 "+Client+" 的静音状态。"):
                recorder.MicHeld?"点击开始采集麦克风":"点击暂停采集麦克风";
            sources[1].AccessibleName=hint;
            hints.SetToolTip(sources[1],hint);
        }
        void SaveChoice(int i,string name)
        {
            if(i==0 && IsApp){
                if(MessageBox.Show(this,"切换到其他会议后，将录制所选播放设备上所有应用的声音，麦克风持续开启，录屏关闭。确认切换吗？",
                    "更改录音范围",MessageBoxButtons.YesNo,MessageBoxIcon.Warning,MessageBoxDefaultButton.Button2)!=DialogResult.Yes)return;
                ChooseScene("device");
            }
            if(Room && i==1){
                roomMic=name;
                RefreshDevices();
                try {File.WriteAllText(roomDeviceFile,name,new UTF8Encoding(false));}
                catch(Exception ex){Problem("这次选择有效，但无法保存现场麦克风。\n"+ex.Message);}
                return;
            }
            choices[i]=name;
            RefreshDevices();
            try { File.WriteAllText(Session.Preferences,"="+choices[0]+"\n="+choices[1],new UTF8Encoding(false)); }
            catch(Exception ex){ Problem("这次选择有效，但无法保存设备偏好。\n"+ex.Message); }
        }
        void ReloadRecent()
        {
            try {
                latest=Session.History().FirstOrDefault(s=>current==null || current.Folder!=s.Folder);
                recent.Enabled=latest!=null;
                recentLabel=latest==null?"":latest.Label;
                RefreshRecent(true);
            } catch(Exception ex) { lastStatus=ex.Message; }
        }

        internal static string RecentAction(Session target)
        {
            if(target==null)return "";
            if(target.Processing)return "查看进度";
            if(target.State=="recorded")return "查看回放";
            if(target.AwaitingClick && target.HasOriginalAudio)return "开始整理";
            if(target.State=="agent_waiting")return "查看原因";
            if(target.Has(Session.Html) ||
               (!target.AutoAudio && (target.Has(Session.Note) || target.Has(Session.Extract))))return "查看纪要";
            return "查看原因";
        }

        void RefreshRecent(bool force=false)
        {
            // The worker can release its lock without changing the status text.
            string message=latest==null?"":latest.Status();
            string action=RecentAction(latest);
            if(!force && action==recentAction && message==lastStatus)return;
            lastStatus=message;
            recentAction=action;
            recent.AccessibleName=latest==null?"暂无会议记录":"最近一次会议 · "+action;
            string hint=latest==null?"":"打开最近一次会议，"+action+"。";
            if(action=="开始整理"){
                bool pictures=latest.Read("summary-mode.txt")=="combined" && latest.HasRecordedScreen;
                hint="确认后将本场原音"+(pictures?"和关键截图":"")+"发给 Codex 整理。";
            }
            hints.SetToolTip(recent,hint);
            recentScope=action=="查看回放"?"录音已保存在本机，可从“查看回放”重新整理":
                latest==null || (!latest.AutoAudio && !latest.AutoAgent)?"":
                action=="开始整理"?"本场录音已保存，联网后点下方“开始整理”":
                action=="查看纪要"?"点下方“查看纪要”回顾本场会议":
                action=="查看进度"?"正在整理，可点下方“查看进度”":"点下方“查看原因”了解处理结果";
            recent.Invalidate();
            if(recorder==null && finished)Invalidate(new Rectangle(0,P(112),P(W),P(118)));
        }

        void ResumeLive()
        {
            Session target=current;
            if(target==null || switching || recorder==null || !target.AutoAudio ||
                target.Has("STOP") || target.Has("LIVE_RESUME") || target.Read("live-state.txt")!="manual")return;
            try { target.Put("LIVE_RESUME","resume"); }
            catch(Exception ex) {Problem("手动启动失败，录音继续保存。\n"+ex.Message);return;}
            RefreshLive();
        }
        void RefreshLive()
        {
            if(livePanel==null || current==null)return;
            bool previous=livePanel.WaitingForResume;
            livePanel.RefreshSession(current);
            if(previous!=livePanel.WaitingForResume)InvalidateColumn(205,24);
        }
        void InvalidateColumn(int y,int height)
        {
            Invalidate(new Rectangle(0,columnTop+P(y),P(W),P(height)));
        }
        void ArrangeView()
        {
            if(changingView || WindowState==FormWindowState.Minimized || IsDisposed)return;
            bool full=Docked && livePanel.IsFullScreen;
            int offset=Docked && !full?Math.Max(0,(ClientSize.Height-P(H))/2):0;
            if(offset!=columnTop){
                int delta=offset-columnTop;
                columnTop=offset;
                foreach(var tile in Controls.OfType<Tile>())tile.Top+=delta;
                Invalidate();
            }
            if(Docked){
                int left=full?0:P(W);
                livePanel.SetBounds(left,0,Math.Max(1,ClientSize.Width-left),Math.Max(1,ClientSize.Height));
            }
        }
        protected override void OnResize(EventArgs e)
        {
            base.OnResize(e);
            if(livePanel!=null || columnTop!=0)ArrangeView();
        }
        protected override bool ProcessCmdKey(ref Message msg,Keys key)
        {
            if(livePanel!=null && !switching && livePanel.HandleViewKey(key))return true;
            return base.ProcessCmdKey(ref msg,key);
        }
        static Rectangle NormalBounds(Form host)
        {
            return host.WindowState==FormWindowState.Normal?host.Bounds:host.RestoreBounds;
        }
        static Rectangle FitTo(Rectangle box,Rectangle area)
        {
            box.Width=Math.Min(box.Width,area.Width);
            box.Height=Math.Min(box.Height,area.Height);
            box.X=Math.Max(area.Left,Math.Min(box.X,area.Right-box.Width));
            box.Y=Math.Max(area.Top,Math.Min(box.Y,area.Bottom-box.Height));
            return box;
        }
        bool CanDockHere()
        {
            var area=Screen.FromControl(this).WorkingArea;
            return P(W+380)+Width-ClientSize.Width<=area.Width && P(H)+Height-ClientSize.Height<=area.Height;
        }
        // During live capture only the notes column grows. The recorder's
        // controls keep their original hit boxes and return to their old size.
        void ExpandRecorder()
        {
            compactBounds=NormalBounds(this);
            var area=Screen.FromRectangle(compactBounds).WorkingArea;
            WindowState=FormWindowState.Normal;
            FormBorderStyle=FormBorderStyle.Sizable;
            MaximizeBox=true;
            MinimumSize=SizeFromClientSize(new Size(P(W+380),P(H)));
            var box=dockedBounds.IsEmpty?new Rectangle(compactBounds.Location,
                SizeFromClientSize(new Size(P(W+428),P(H)))):dockedBounds;
            if(!dockedBounds.IsEmpty && !compactBounds.IsEmpty && compactBounds.Location!=firstDockBounds.Location)
                box.Location=compactBounds.Location;
            Bounds=Visible && Opacity>0?FitTo(box,area):box;
            firstDockBounds=Bounds;
            if(dockedMaximized)WindowState=FormWindowState.Maximized;
        }
        void CompactRecorder()
        {
            bool minimized=WindowState==FormWindowState.Minimized;
            dockedMaximized=WindowState==FormWindowState.Maximized;
            dockedBounds=NormalBounds(this);
            var origin=dockedBounds.Location==firstDockBounds.Location?compactBounds.Location:dockedBounds.Location;
            if(!minimized)WindowState=FormWindowState.Normal;
            MinimumSize=Size.Empty;
            MaximizeBox=false;
            FormBorderStyle=FormBorderStyle.FixedSingle;
            var box=new Rectangle(origin,SizeFromClientSize(new Size(P(W),P(H))));
            Bounds=Visible && Opacity>0?FitTo(box,Screen.FromRectangle(box).WorkingArea):box;
            if(minimized)WindowState=FormWindowState.Minimized;
        }
        void MovePanel(bool separate)
        {
            if(changingView || livePanel==null || livePanel.IsFullScreen)return;
            if(!separate && !CanDockHere()){
                if(liveWindow!=null)liveWindow.WindowState=FormWindowState.Minimized;
                return;
            }
            changingView=true;
            SuspendLayout();
            try{
                livePanel.PrepareForMove();
                if(separate){
                    bool wasDocked=livePanel.Parent==this;
                    if(wasDocked){
                        Controls.Remove(livePanel);
                        CompactRecorder();
                    }
                    var host=liveWindow=new Form{
                        Text="会议录音笔 · 实时纪要",Icon=Icon,AutoScaleMode=AutoScaleMode.None,
                        FormBorderStyle=FormBorderStyle.Sizable,StartPosition=FormStartPosition.Manual,
                        BackColor=Art.Paper,KeyPreview=true,ShowInTaskbar=true
                    };
                    var area=Screen.FromControl(this).WorkingArea;
                    int frameWidth=host.Width-host.ClientSize.Width, frameHeight=host.Height-host.ClientSize.Height;
                    host.MinimumSize=new Size(Math.Min(P(380)+frameWidth,area.Width),Math.Min(P(310)+frameHeight,area.Height));
                    var initial=new Rectangle(Right+P(12),Top,P(640)+frameWidth,P(H)+frameHeight);
                    if(initial.Right>area.Right && Left-initial.Width-P(12)>=area.Left)initial.X=Left-initial.Width-P(12);
                    host.Bounds=detachedBounds.IsEmpty?FitTo(initial,area):
                        FitTo(detachedBounds,Screen.FromRectangle(detachedBounds).WorkingArea);
                    livePanel.Dock=DockStyle.Fill;
                    host.Controls.Add(livePanel);
                    livePanel.SetDetached(true,CanDockHere());
                    host.KeyDown+=delegate(object sender,KeyEventArgs e){
                        if(livePanel!=null && livePanel.HandleViewKey(e.KeyData))e.SuppressKeyPress=true;
                    };
                    host.FormClosing+=delegate(object sender,FormClosingEventArgs e){
                        if(e.CloseReason!=CloseReason.UserClosing || liveWindow!=host || livePanel==null)return;
                        e.Cancel=true;
                        // Closing the notes never stops capture. Let WM_CLOSE unwind
                        // before possibly disposing this modeless window.
                        BeginInvoke(new Action(delegate{
                            if(liveWindow!=host || livePanel==null)return;
                            if(livePanel.IsFullScreen)SetLiveFullScreen(false);
                            else MovePanel(false);
                        }));
                    };
                    if(!Visible || Opacity==0){host.ShowInTaskbar=false;host.Opacity=0;}
                    if(detachedMaximized)host.WindowState=FormWindowState.Maximized;
                    if(Visible)host.Show();
                }else{
                    var host=liveWindow;
                    if(host!=null){
                        detachedMaximized=host.WindowState==FormWindowState.Maximized;
                        detachedBounds=NormalBounds(host);
                        host.Controls.Remove(livePanel);
                        liveWindow=null;
                        host.Dispose();
                    }
                    if(WindowState==FormWindowState.Minimized)WindowState=FormWindowState.Normal;
                    ExpandRecorder();
                    livePanel.Dock=DockStyle.None;
                    Controls.Add(livePanel);
                    livePanel.BringToFront();
                    livePanel.SetDetached(false,true);
                }
            }finally{
                changingView=false;
                ResumeLayout();
                ArrangeView();
                Invalidate(true);
            }
        }
        void SetLiveFullScreen(bool value)
        {
            if(changingView || livePanel==null || value==livePanel.IsFullScreen)return;
            Form host=liveWindow??this;
            changingView=true;
            host.SuspendLayout();
            try{
                livePanel.PrepareForMove();
                if(value){
                    var monitor=Screen.FromControl(livePanel);
                    wasMaximized=host.WindowState==FormWindowState.Maximized;
                    preFullBounds=NormalBounds(host);
                    preFullMinimum=host.MinimumSize;
                    host.WindowState=FormWindowState.Normal;
                    host.MinimumSize=Size.Empty;
                    host.FormBorderStyle=FormBorderStyle.None;
                    host.Bounds=monitor.Bounds;
                }else{
                    host.WindowState=FormWindowState.Normal;
                    host.FormBorderStyle=FormBorderStyle.Sizable;
                    host.MinimumSize=preFullMinimum;
                    host.Bounds=Visible && Opacity>0?FitTo(preFullBounds,Screen.FromRectangle(preFullBounds).WorkingArea):preFullBounds;
                    if(wasMaximized)host.WindowState=FormWindowState.Maximized;
                }
                if(Docked)foreach(var tile in Controls.OfType<Tile>())tile.Visible=!value;
                livePanel.SetFullScreen(value);
            }finally{
                changingView=false;
                host.ResumeLayout(true);
                ArrangeView();
                host.Invalidate(true);
            }
        }
        void OpenLivePanel()
        {
            livePanel=new LivePanel(scale,ResumeLive);
            livePanel.ToggleFullScreen=()=>SetLiveFullScreen(!livePanel.IsFullScreen);
            livePanel.ToggleDock=()=>MovePanel(liveWindow==null);
            livePanel.SetZoom(liveZoom);
            dockedBounds=detachedBounds=Rectangle.Empty;
            dockedMaximized=detachedMaximized=false;
            MovePanel(!CanDockHere());
            RefreshLive();
        }
        void CloseLivePanel()
        {
            if(livePanel==null)return;
            if(livePanel.IsFullScreen)SetLiveFullScreen(false);
            liveZoom=livePanel.ZoomPercent;
            livePanel.Dispose();
            livePanel=null;
            if(liveWindow!=null){liveWindow.Dispose();liveWindow=null;}
            else CompactRecorder();
            ArrangeView();
        }
        void Tick(object sender,EventArgs args)
        {
            var now=DateTime.Now;
            if(recorder!=null) {
                if(Room?(recorder.InputLevel>0.001f || recorder.MicHeld):recorder.OutputLevel>0.001f)lastSignal=now;
                string clock=Session.Clock(elapsed.Elapsed);
                if(clock!=duration) {
                    duration=clock;
                    Text="● 记录中   "+duration+"    会议录音笔";
                    InvalidateColumn(118,116);
                }
                if(WindowState!=FormWindowState.Minimized)foreach(var tile in sources)tile.Invalidate();
            }
            if(now<nextRefresh)return;
            nextRefresh=now.AddMilliseconds(850);
            RefreshLive();
            if(reports.Count>0)CheckReports();
            if((IsApp || WindowOnly) && recorder==null && !switching && now>=nextWindow && WindowState!=FormWindowState.Minimized)
                RefreshWindow();
            if(latest!=null)RefreshRecent();
            if(recorder!=null){
                string notice="";
                if(WindowOnly)displayPicker.Invalidate();
                if(IsApp && recorder.SourceDisconnected)notice=Client+" 音频已断开，麦克风已暂停。请结束后重新开始。";
                else if(Follow && recorder.MicrophoneState==0 && !recorder.MicHeld)
                    notice=(appId=="tencent" || appId=="feishu")?
                        "麦克风已暂停。请仅录原会议窗口并显示底部工具栏。":
                        "未确认静音状态，麦克风已暂停。请保持会议控件可见。";
                else if(videoIssue!="")notice=WindowOnly?Client+" 窗口录制已停止，声音继续录制。":"录屏异常，声音仍在录制。请检查显示器和磁盘空间。";
                else if(WindowOnly && video!=null && video.LostWindow)notice="窗口已失效，点画面来源重选。声音仍在录制。";
                else if(WindowOnly && video!=null && video.Paused)notice=Client+" 已隐藏，画面暂停。请恢复窗口，声音仍在录制。";
                else if(current.State.EndsWith("failed"))notice="转写异常，录音继续保存。会后可重新整理。";
                else if((now-lastSignal).TotalSeconds>=25)notice=Room?"未检测到现场声音，请检查麦克风位置或硬件静音开关。":IsApp?"未检测到 "+Client+" 声音，请确认已接入电脑音频。":"未检测到会议声，请核对会议软件的播放设备。";
                if(currentNotice!=notice){
                    currentNotice=notice;
                    InvalidateColumn(503,70);
                }
            }
        }

        void Switch()
        {
            if(switching)return;
            switching=true;
            try {
                if(recorder==null) BeginSession();
                else {
                    var ended=current;
                    EndSession(true);
                    // Automatic workflows open only the final HTML, even if the recorder closes.
                    if(ended!=null && !ended.AutoAudio && !ended.AutoAgent && !ended.Has("warning.txt") && WindowState!=FormWindowState.Minimized
                       && Visible && Opacity>0 && Form.ActiveForm==this)ShowHistory(ended);
                }
            }
            catch(Exception ex) { Problem(ex.Message); }
            finally { switching=false; Invalidate(true); }
        }
        void BeginSession()
        {
            var selected=SelectedScreen();
            if(IsApp || WindowOnly)RefreshWindow();
            if(IsApp && !WindowOnly && (chosenWindow!=null || appId!="zoom") && (meetingTarget==null || !meetingTarget.IsValid()))
                throw new InvalidOperationException("请加入 "+Client+" 桌面会议，在“仅录 "+Client+" 声音”里选中会议窗口。\n本次尚未开始录音或录像。");
            if(WindowOnly){
                if(ApplicationWindow && (meetingTarget==null || meetingTarget.App!="window" || !meetingTarget.IsValid()))
                    throw new InvalidOperationException("所选应用窗口已失效。请点第三行重新选择窗口。\n本次尚未开始录音或录像。");
                if(meetingTarget==null || meetingTarget.App!=WindowApp || !meetingTarget.IsValid())
                    throw new InvalidOperationException(windowLabel+"。\n请加入 "+Client+" 的桌面会议，在“仅录 "+Client+" 窗口”中选择显示共享内容的窗口，再点开始记录。\n\n本次尚未开始录音或录像。");
                if(meetingTarget.Minimized || meetingTarget.Hidden)throw new InvalidOperationException("请先恢复 "+Client+" 窗口，开始后可切换到其他应用。");
            }else if(RoomVideo && roomDisplays!=DisplayLayout())
                throw new InvalidOperationException("显示器布局已变化。请点第三行重新确认录屏范围。\n本次尚未开始录音或录像。");
            else if(!WholeDesktop && selected==null && screenChoice!="off")throw new InvalidOperationException("选中的屏幕已断开，请重新选择屏幕。");
            var meeting=Session.Create();
            SaveSessionModes(meeting,selected);
            videoIssue="";
            var audio=new MeetingAI.Capture(meeting.WorkFolder,IsApp || Room?"":choices[0],DeviceChoice(1),message=>{
                if(IsDisposed || !IsHandleCreated)return;
                BeginInvoke(new Action(delegate {
                    if(current!=meeting || recorder==null)return;
                    // A capture fault is not an explicit instruction to send a partial recording.
                    if(switching)return;
                    switching=true;
                    try { EndSession(false); }
                    catch(Exception ex) { Problem(ex.Message); }
                    finally { switching=false; Invalidate(true); }
                }));
            },IsApp,IsApp?meetingTarget:null,appId,manual,WindowOnly);
            try {
                audio.Start();
                elapsed.Restart();
                if(WindowOnly || WholeDesktop || selected!=null){
                    Action<string> warning=message=>{
                        if(IsDisposed || !IsHandleCreated)return;
                        BeginInvoke(new Action(delegate {
                            if(current!=meeting || recorder==null)return;
                            videoIssue=message;
                            displayPicker.Enabled=false;
                            displayPicker.AccessibleName="画面录制已中断，声音继续录制";
                            hints.SetToolTip(displayPicker,displayPicker.AccessibleName);
                            displayPicker.Invalidate();
                        }));
                    };
                    video=WindowOnly?new ScreenRecorder(meeting.WorkFolder,meetingTarget,warning):
                        WholeDesktop?ScreenRecorder.ForDesktop(meeting.WorkFolder,warning):
                        new ScreenRecorder(meeting.WorkFolder,selected,warning);
#if MEETINGAI_VISUAL_MIC
                    if(WindowOnly && Follow && (appId=="tencent" || appId=="feishu"))video.ReviewToolbar=audio.ReviewToolbar;
#endif
                    try { video.Start(); }
                    catch(Exception ex) {videoIssue=ex.Message; video.Dispose(); video=null;}
                }
                meeting.Put("session.txt","开始时间  "+meeting.When.ToString("yyyy-MM-dd HH:mm:ss")+
                    "\n会议声  "+audio.OutputName+"\n麦克风  "+audio.InputName+"\n场景  "+MeetingApp.Name(appId)+
                    "\n录屏  "+(WindowOnly?WindowDescription:Describe(selected))+"\n纪要  "+ModeTitle+"\n");
            } catch(Exception ex) {
                if(video!=null){video.Dispose();video=null;}
                audio.Dispose();
                elapsed.Reset();
                throw new InvalidOperationException((IsApp?"未能开始记录。未切换到系统声音。":"未能开始记录，请检查声音设备和麦克风权限。")+"\n\n"+ex.Message,ex);
            }
            current=meeting;
            recorder=audio;
            lastSignal=DateTime.Now;
            duration="00:00:00";
            currentNotice=videoIssue==""?"":"未能启动视频录制，目前仅录音。";
            finished=false;
            if(!Room)endpoints[0]=audio.OutputName;
            endpoints[1]=audio.InputName;
            foreach(var tile in sources) tile.Enabled=false;
            foreach(var tab in tabs)tab.Enabled=false;
            sources[1].Enabled=IsApp || Room;
            if(sources[1].Enabled)MicHint();
            modePicker.Enabled=false;
            displayPicker.Enabled=WindowOnly && video!=null;
            if(displayPicker.Enabled)hints.SetToolTip(displayPicker,"正在录制 "+windowLabel+"\n"+SwitchWindowHint);
            Toggle.AccessibleName="结束记录";
            Text="● 记录中   00:00:00    会议录音笔";
            try {
                if(LiveMode){
                    current.Put("live-mode.txt",CurrentMode);
                    if(CurrentMode=="combined" && video!=null && videoIssue=="")
                        current.Put("live-visual.txt","on");
                    using(var owner=Process.GetCurrentProcess())current.Put("live-owner.txt",owner.Id.ToString());
                    OpenLivePanel();
                }
                current.StartWorker(true);
            }
            catch { currentNotice="转写暂时不可用，录音继续保存。会后可重新整理。"; }
        }

        internal void SaveSessionModes(Session meeting,Screen selected)
        {
            meeting.Put("summary-mode.txt",CurrentMode);
            meeting.Put("audio-mode.txt",appId);
            meeting.Put("mic-mode.txt",Room?"room":manual?"manual":IsApp?appId+"-sync":"continuous");
            string source=WindowOnly?WindowApp:WholeDesktop?"desktop":selected==null?"off":selected.DeviceName;
            meeting.Put("video-mode.txt",source);
            if(RoomVideo && source==screenChoice)meeting.Put("room-video.txt",source);
        }

        void EndSession(bool userEnded)
        {
            var audio=recorder;
            var meeting=current;
            bool missed=false;
            elapsed.Stop();
            duration=Session.Clock(elapsed.Elapsed);
            audio.Dispose();
            if(video!=null){
                video.Dispose();
                missed=video.MissedWindow;
                if(!String.IsNullOrEmpty(video.Error))videoIssue=video.Error;
                video=null;
            }
            recorder=null;
            current=null;
            CloseLivePanel();
            finished=true;
            manual=false;
            currentNotice="";
            foreach(var tab in tabs)tab.Enabled=true;
            Toggle.AccessibleName="开始记录";
            Text="会议录音笔";
            foreach(var tile in sources)tile.Enabled=true;
            sources[1].AccessibleName="选择麦克风";
            displayPicker.Enabled=modePicker.Enabled=true;
            string error=audio.Error;
            try {
                meeting.Put("duration.txt",duration);
                if(error!=null)meeting.Put("warning.txt",error);
                if(audio.SourceDisconnected)meeting.Put("audio-warning.txt",Client+" 音频连接中断，此后会议声和麦克风均已暂停。");
                if(!String.IsNullOrEmpty(audio.MicWarning))meeting.Put("mic-warning.txt",audio.MicWarning);
                if(videoIssue!="")meeting.Put("screen-warning.txt",videoIssue);
                else if(missed)meeting.Put("screen-warning.txt",Client+" 窗口曾隐藏、最小化或关闭，部分时段没有画面，请结合录音核对。");
                // STOP releases the transcription worker. Finish all per-session writes first.
                bool autoAudio=meeting.AutoAudio;
                bool autoAgent=meeting.AutoAgent;
                if(userEnded && error==null && (autoAgent || (autoAudio && meeting.Has("live-mode.txt")))){
#if !MEETINGAI_VIDEO_FIXTURE
                    try{reports[meeting]=new System.Threading.EventWaitHandle(false,System.Threading.EventResetMode.AutoReset,meeting.ViewerSignal);}
                    catch(UnauthorizedAccessException){} // The worker can start the viewer directly.
#endif
                    if(autoAgent)meeting.Put("AUTO_AGENT",CurrentMode);
                    else meeting.Put("AUTO_AUDIO",CurrentMode=="combined"?"combined":"");
                }
                meeting.Put("STOP","");
                if(autoAudio || autoAgent){
                    if(!meeting.Processing && (meeting.Has(autoAgent?"AUTO_AGENT":"AUTO_AUDIO") || meeting.State=="asr_failed" || meeting.State=="failed"))
                        meeting.StartWorker(true);
                }else if(meeting.State=="failed" || meeting.State=="asr_failed")meeting.StartWorker(false);
            } catch(Exception ex) { error=(error??"")+"\n无法完成保存，请检查磁盘空间。\n"+ex.Message; }
            string videoNote=videoIssue;
            videoIssue="";
            chosenWindow=null;
            if(Room){screenChoice="off";roomDisplays="";windowLabel="";ModeHint();}
            RefreshDevices();
            ReloadRecent();
            Invalidate(true);
            if(error!=null)Problem("录音可能不完整。\n"+error+"\n"+videoNote+"\n请查看已保存的片段。\n"+meeting.FileAt("audio"));
            else if(videoNote!="")Problem(videoNote+"\n已保留录音和可用的录像片段。");
        }
        void ClosingWindow(object sender,FormClosingEventArgs e)
        {
            if(e.CloseReason==CloseReason.UserClosing && Docked && livePanel.IsFullScreen){
                e.Cancel=true;
                SetLiveFullScreen(false);
                return;
            }
            if(recorder!=null) {
                if(e.CloseReason==CloseReason.UserClosing &&
                   MessageBox.Show(this,"正在记录。结束并"+(!LiveMode && !Session.HasAsr?"保存本场录制":
                       LiveMode && current.Read("live-state.txt")=="manual" && !current.Has("LIVE_RESUME")?
                       "保存录音，等待手动整理":online?"将"+OnlineContent+"发送给 "+Assistant+" 整理":"在本机整理纪要")+"吗？","会议录音笔",
                       MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)!=DialogResult.Yes) {
                    e.Cancel=true;
                    return;
                }
                EndSession(e.CloseReason==CloseReason.UserClosing);
            }
            pulse.Stop();
        }
        protected override void Dispose(bool disposing)
        {
            if(disposing){
                if(recorder!=null)recorder.Dispose();
                if(video!=null)video.Dispose();
                if(liveWindow!=null){liveWindow.Dispose();liveWindow=null;}
                pulse.Dispose();
                foreach(var signal in reports.Values)signal.Dispose();
                reports.Clear();
                hints.Dispose();
            }
            base.Dispose(disposing);
        }
        void Problem(string text) { MessageBox.Show(this,text,"会议录音笔",MessageBoxButtons.OK,MessageBoxIcon.Warning); }
        void OpenLatest()
        {
            var target=latest;
            if(target==null)return;
            // A status change since the last paint must not turn a view click into a send prompt.
            bool waiting=recentAction=="开始整理" && RecentAction(target)=="开始整理";
            ShowHistory(target);
            if(waiting)history.StartWaiting(target);
        }
        void ShowHistory(Session selection)
        {
            if(history==null || history.IsDisposed)history=new Reader(Icon);
            history.LoadList(selection,current);
            if(!history.Visible)history.Show(this);
            if(history.WindowState==FormWindowState.Minimized)history.WindowState=FormWindowState.Normal;
            history.Activate();
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            if(Docked && livePanel.IsFullScreen)return;
            var g=e.Graphics;
            g.TranslateTransform(0,columnTop);
            Art.Quality(g,scale);
            bool active=recorder!=null;
            Art.Logo(g,26,21,34);
            Art.Label(g,"会议录音笔",19,Art.Ink,69,18,190,40,true);
            g.TranslateTransform(0,52);
            string phase=active?"正在记录":finished?"录音已结束":WaitingForWindow?"等待窗口":"准备就绪";
            Color signal=active || (!finished && WaitingForWindow)?Art.Coral:Art.Teal;
            int start=phase.Length>4?181:188;
            Art.Dot(g,signal,start,88,4);
            Art.Label(g,phase,14,signal,start+10,72,150,32,true);
            Art.Label(g,duration,54,Art.Ink,0,98,W,66,true,true,"Consolas");
            bool recordingOnly=!LiveMode && !Session.HasAsr;
            string scope=recordingOnly?(active?"录制保存在本机 · 会后可下载转写模型再整理":
                    "可直接录制 · 需要转写时，从右上角下载语音模型"):
                CurrentMode=="combined" && Room?"Codex 在线时实时发送现场原音和筛选出的"+PictureScope+"截图":
                CurrentMode=="combined"?"Codex 在线时实时发送"+(IsApp?"原音":"全部声音")+"和"+PictureScope+"截图，按变化筛选，整场不限张数":
                CurrentMode=="audio"?"Codex 在线时实时发送"+OnlineContent+"，离线时等你手动开始":
                online?"结束后将"+OnlineContent+"发送给 "+Assistant:Session.HasLocalModel?
                    "本机录制、转写和整理 · 不上传会议内容":"本机转写和摘录 · 需要摘要时，从右上角下载纪要模型";
            if(active && livePanel!=null && livePanel.WaitingForResume)
                scope="已暂停在线整理，录音继续保存在本机";
            if(!active && finished && recentScope!="")scope=recentScope;
            Art.Label(g,scope,scope.Length>31?11.7f:12.6f,Art.Muted,8,153,W-16,24,false,true);
            string line=Room && WindowOnly?(active?"可切换到其他应用，请勿最小化所选窗口。":"请先取得参会人同意。只录所选窗口和现场声音。"):
                RoomVideo?(active?"可最小化录音笔。":"请先取得参会人同意。")+PictureScope+"上的其他窗口和通知也会录入。":
                Room?(active?"点击麦克风可暂停或恢复现场录音。":"请先取得参会人同意，将麦克风放在大家中间。"):
                WindowOnly?(active?"可切换到其他应用，请勿最小化会议窗口。":"请先取得参会人同意。可切换应用，请勿最小化会议窗口。"):
                active?"可最小化录音笔，结束后可从“全部记录”查看回放。":"请先取得参会人同意，"+(screenChoice=="off"?"本次仅录制声音。":"录屏包含所选屏幕的全部内容。");
            bool warn=currentNotice!="";
            Art.Label(g,warn?currentNotice:line,12.5f,warn?Art.Coral:Art.Muted,8,462,W-16,22,warn,true);
            string micNote=RoomVideo?(active && recorder.MicHeld?"现场收音已暂停。点麦克风可恢复。":"会议静音时仍录现场声音。录制中点麦克风可暂停。"):
                Room?"建议轮流发言。距离过远或多人同时说话可能影响区分。":
                manual?"本场手动开麦，不跟随会议静音。请点击麦克风控制收音。":
                IsApp?(active?"点击麦克风可锁定静音，或恢复跟随 "+Client+"。":
                "跟随 "+Client+" 静音。状态不明时暂停收音，可选手动开麦。"):
                "将录制所有应用的声音，会议静音时麦克风仍会录音。";
            Art.Label(g,micNote,12.3f,manual || RoomVideo || (!Room && !IsApp)?Art.Coral:Art.Muted,6,484,W-12,22,false,true);
            using(var p=new Pen(Art.Line,1))g.DrawLine(p,25,520,429,520);
            Art.Label(g,"最近一次",14,Art.Ink,25,523,204,34,true);
        }
        void ModeButton(Graphics g,bool hover)
        {
            Color ink=online?Art.Periwinkle:Art.Teal;
            Art.Box(g,online?Art.H("E7EBFA"):Art.Pale,3,3,173,32,16,hover?(Color?)ink:null);
            Art.Dot(g,ink,19,19,3.6f);
            Art.Label(g,ModeTitle,Session.IsAgent(CurrentMode)?12f:12.8f,ink,28,0,129,38,true,true);
            if(recorder==null)using(var p=Art.Stroke(ink,1.45f)){
                g.DrawLine(p,157,17,161,21);g.DrawLine(p,161,21,165,17);
            }
        }
        void DisplayButton(Graphics g,bool hover)
        {
            bool lost=WindowOnly && video!=null && video.LostWindow;
            bool paused=WindowOnly && video!=null && (video.Paused || lost);
            Color ink=videoIssue=="" && !paused?Art.Teal:Art.Coral;
            Art.Box(g,Art.White,1,1,404,56,13,hover?ink:Art.Line);
            Art.Box(g,Art.Pale,11.5f,10,36,37,10);
            using(var p=Art.Stroke(ink,1.6f)){
                using(var rectangle=Art.PathRound(19,19,21,15,2))g.DrawPath(p,rectangle);
                g.DrawLine(p,29.5f,34,29.5f,38);g.DrawLine(p,24,38,35,38);
                if(displayPicker.Enabled){g.DrawLine(p,379,27,384,32);g.DrawLine(p,384,32,389,27);}
            }
            string title=WindowOnly?WindowDescription:WholeDesktop?"录制整个桌面":RoomVideo?"仅录指定显示器":Room?"录屏范围":"录制屏幕";
            string detail=WindowOnly?windowLabel:WholeDesktop?(Screen.AllScreens.Length>1?"包含所有显示器、其他窗口和通知":"包含其他窗口、通知和鼠标指针"):
                Room && !RoomVideo?(recorder==null?"点击选择应用窗口或整个桌面":"本场仅录现场声音"):Describe(SelectedScreen());
            Art.Label(g,title,13,Art.Ink,57,7,224,21,true);
            Art.Label(g,detail,12.5f,Art.Muted,57,26,237,24);
            string status=videoIssue!=""?"画面中断":lost?"点击重选":paused?"画面暂停":screenChoice=="off"?"已关闭":
                recorder!=null?"录屏中":WindowOnly?(chosenWindow==null?"自动识别":"已选窗口"):"整屏录制";
            Art.Label(g,status,12.5f,ink,297,0,76,58,true,true);
        }
        void MainButton(Graphics g,bool hover)
        {
            bool active=recorder!=null;
            Color fill=active?(hover?Art.H("B72D3D"):Art.Coral):(hover?Art.H("006956"):Art.Teal);
            Art.Box(g,fill,1,1,404,58,15);
            if(active)Art.Box(g,Art.White,149,22.5f,15,15,3);
            else{
                using(var p=Art.Stroke(Art.White,1.8f))g.DrawEllipse(p,147,20.5f,19,19);
                Art.Dot(g,Art.White,156.5f,30,5.4f);
            }
            Art.Label(g,active?"结束记录":"开始记录",18,Art.White,176,0,110,59,true);
        }
        void Device(Graphics g,bool hover,int i)
        {
            bool mic=i==1, active=recorder!=null;
            Color ink=mic?Art.Periwinkle:Art.Teal;
            if(Room && !mic){
                Art.Box(g,Art.White,1,1,404,56,13,Art.Line);
                Art.Box(g,Art.Pale,11.5f,10,36,37,10);
                using(var p=Art.Stroke(Art.Teal,1.65f)){
                    g.DrawEllipse(p,22,19,8,8);
                    g.DrawArc(p,18,30,16,13,180,180);
                    g.DrawArc(p,29,20,8,8,-100,200);
                    g.DrawArc(p,26,31,15,11,262,98);
                }
                Art.Label(g,"多人现场讨论",13,Art.Ink,57,7,210,21,true);
                Art.Label(g,endpoints[0],12.5f,Art.Muted,57,26,255,24);
                Art.Label(g,"仅麦克风",12.5f,Art.Teal,297,0,76,58,true,true);
                return;
            }
            bool sync=mic && (IsApp || Room);
            int state=sync && active?(recorder.MicHeld?-2:recorder.MicrophoneState):0;
            string label=mic?"我的麦克风":IsApp?"仅录 "+Client+" 声音":"录制所有应用声音";
            if(sync){
                label=!active?(Room?"现场麦克风":manual?"麦克风 · 手动开启，初始关闭":"麦克风 · 跟随 "+Client):
                    state==1?"麦克风 · 正在录制":state==-1?Client+" 已静音 · 麦克风暂停":
                    state==-2?(Follow?"麦克风 · 已锁定静音":"麦克风 · 已暂停"):"麦克风 · 等待确认";
                if(active)ink=state==1?Art.Teal:Art.Muted;
            }
            Art.Box(g,Art.White,1,1,404,56,13,hover?ink:Art.Line);
            Art.Box(g,mic?Art.H("EEF0FC"):Art.Pale,11.5f,10,36,37,10);
            Art.DeviceGlyph(g,mic,ink);
            Art.Label(g,label,13,Art.Ink,57,7,226,21,true);
            Art.Label(g,endpoints[i],12.5f,Art.Muted,57,26,228,24);
            float peak=active?(mic?recorder.InputLevel:recorder.OutputLevel):0f;
            int bars=peak<=.0003f?0:Math.Max(1,Math.Min(14,(int)(14+Math.Log10(peak)*4.5)));
            int count=sync && active?6:14;
            for(int k=0;k<count;k++)Art.Box(g,k<bars*count/14f?ink:Art.Line,286+k*6,22,3.7f,14,1.8f);
            if(sync && active){
                Art.Box(g,Art.H("EEF0FC"),327,15,67,27,9);
                Art.Label(g,Follow?(state==-2?"恢复跟随":"锁定静音"):(state==-2?"开启收音":"暂停收音"),11.5f,Art.Periwinkle,327,15,67,27,true,true);
            }
            if(!active)using(var p=Art.Stroke(Art.Muted,1.6f)){
                g.DrawLine(p,379,27,384,32);g.DrawLine(p,384,32,389,27);
            }
        }
        void LastMeeting(Graphics g,bool hover)
        {
            Art.Box(g,Art.White,1,1,404,63,13,hover?Art.Teal:Art.Line);
            if(latest==null) {
                Art.Label(g,"结束记录后，点这里查看回放和整理结果",13,Art.Muted,8,0,390,63,false,true);
                return;
            }
            Art.Label(g,recentLabel,13.5f,Art.Ink,15,8,284,23,true);
            Art.Label(g,lastStatus,12.1f,lastStatus.Contains("失败")?Art.Coral:Art.Muted,15,31,298,24);
            Art.Label(g,recentAction,13,Art.Teal,308,0,80,64,true);
            Art.RightArrow(g,Art.Teal,387,32);
        }
        void AllButton(Graphics g,bool hover)
        {
            Art.Label(g,"全部记录",13,hover?Art.Ink:Art.Teal,31,0,66,34);
            Art.RightArrow(g,Art.Teal,95,17);
        }
    }
}
