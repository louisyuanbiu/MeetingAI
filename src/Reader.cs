using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows.Forms;

namespace MeetingAI
{
    // Only an explicit menu action opens the manager. It receives a tab name,
    // never a meeting directory or permission to download or send anything.
    static class ModelManager
    {
        internal static ProcessStartInfo Command(bool summary)
        {
            return new ProcessStartInfo(Session.ModelDownloader,summary?"--summary":"--asr"){
                WorkingDirectory=Session.Root,UseShellExecute=false};
        }
        internal static void Open(Form owner,bool summary)
        {
            try {
                if(!File.Exists(Session.ModelDownloader))
                    throw new FileNotFoundException("未找到模型下载管理器.exe。请完整解压便携版，或按安装说明手动准备模型。");
                using(var process=Process.Start(Command(summary)))
                    if(process==null)throw new InvalidOperationException("无法启动模型下载管理器。");
            }catch(Exception ex){MessageBox.Show(owner,ex.Message,"模型下载管理器",MessageBoxButtons.OK,MessageBoxIcon.Warning);}
        }
        internal static ToolStripMenuItem MenuItem(Form owner)
        {
            return new ToolStripMenuItem("模型下载管理器…",null,delegate{
                Open(owner,Session.HasAsr && !Session.HasLocalModel);
            }){ToolTipText="按需下载语音转写或本地纪要模型。不会自动下载或重新整理会议。"};
        }
    }

    // The library and individual reports share the same in-app reading surface.
    sealed class Reader : Form
    {
        readonly ComboBox list=new ComboBox();
        readonly Label progress=new Label();
        readonly RichTextBox body=new RichTextBox();
        readonly Timer refresh=new Timer();
        readonly Button summary,transcript,retry,folder,relisten;
        readonly float scale;
        readonly ToolTip hints=new ToolTip();
        Session meeting;
        bool showText,loadingList,restoreOnly;
        string displayed="";
#if !MEETINGAI_VIDEO_FIXTURE
        ReportView viewer;
        readonly Button overview;
        const string OverviewChoice="按主题和时间选择会议";
        bool showingOverview;
        string overviewNotice="";
        string documentKey="",failedKey="",viewerWarning="";
        void CloseDocument()
        {
            if(viewer!=null){viewer.Dispose();viewer=null;}
            documentKey="";
            body.Visible=true;
        }
        bool DisplayDocument()
        {
            string path=showingOverview?Session.OverviewPath:meeting.FileAt(Session.Html);
            string key=path+"|"+File.GetLastWriteTimeUtc(path).Ticks;
            if(key==failedKey){
                progress.Text=viewerWarning;
                hints.SetToolTip(progress,viewerWarning);
                progress.ForeColor=Art.Coral;
                return false;
            }
            if(viewer!=null && documentKey==key)return true;
            CloseDocument();
            documentKey=key;
            try {
                viewer=new ReportView(meeting,delegate(string warning){
                    if(IsDisposed || documentKey!=key)return;
                    viewerWarning=showingOverview?"内置阅读页无法加载会议总览。请从上方选择会议。":warning;
                    failedKey=key;
                    CloseDocument();
                    displayed="";
                    UpdateView();
                },showingOverview?new Action<Session>(FollowMeeting):null);
                viewer.Bounds=body.Bounds;
                viewer.Anchor=body.Anchor;
                Controls.Add(viewer);
                viewer.BringToFront();
                body.Visible=false;
                viewer.OpenDocument();
                return true;
            }catch(Exception){
                CloseDocument();
                failedKey=key;
                viewerWarning="无法初始化内置阅读页，请检查本机 WebView2 运行时。";
                progress.Text=viewerWarning;
                return false;
            }
        }
        void FollowMeeting(Session target)
        {
            if(!showingOverview)return;
            if(target==null){
                overviewNotice="这场会议的纪要已移动或不可用。请从上方选择其他会议。";
                UpdateView();
                return;
            }
            target.RefreshTopic();
            for(int i=0;i<list.Items.Count;i++){
                var candidate=list.Items[i] as Session;
                if(candidate==null || candidate.Folder!=target.Folder)continue;
                list.Items[i]=target;
                list.SelectedIndex=i;
                return;
            }
            // A new recording may have finished while the reader was open.
            int index=list.Items.Contains(OverviewChoice)?1:0;
            list.Items.Insert(index,target);
            list.SelectedIndex=index;
        }
        void OpenOverview()
        {
            if(list.Items.Count>0 && !list.Items.Contains(OverviewChoice)){
                loadingList=true;
                list.Items.Insert(0,OverviewChoice);
                list.SelectedIndex=0;
                loadingList=false;
            }
            meeting=null;
            showingOverview=true;
            overviewNotice=failedKey=displayed="";
            overview.ForeColor=Art.White;
            overview.BackColor=Art.Teal;
            summary.BackColor=transcript.BackColor=Art.White;
            summary.ForeColor=transcript.ForeColor=Art.Teal;
            UpdateView();
        }
#endif
        int P(float v) { return (int)Math.Round(scale*v); }

        void LayoutToolbar()
        {
            int left=P(20), right=ClientSize.Width-P(20);
#if !MEETINGAI_VIDEO_FIXTURE
            if(overview.Enabled)left=overview.Right+P(8);
#endif
            foreach(var button in new[]{folder,retry,relisten}){
                if(!button.Enabled)continue;
                button.Left=right-button.Width;
                right=button.Left-P(8);
            }
            int tabs=meeting==null?0:summary.Width+(transcript.Enabled?transcript.Width:0)+P(10);
            list.Left=left;
            list.Width=Math.Min(P(650),Math.Max(1,right-left-tabs));
            summary.Left=list.Right+P(10);
            transcript.Left=summary.Right;
        }

        void DrawMeeting(object sender,DrawItemEventArgs e)
        {
            if(e.Index<0 || e.Index>=list.Items.Count)return;
            var item=list.Items[e.Index];
            var session=item as Session;
            bool active=(e.State&DrawItemState.Selected)!=0 && (e.State&DrawItemState.ComboBoxEdit)==0;
            using(var brush=new SolidBrush(active?Art.Teal:Art.White))e.Graphics.FillRectangle(brush,e.Bounds);
            var text=Rectangle.Inflate(e.Bounds,-P(8),0);
            var flags=TextFormatFlags.NoPrefix|TextFormatFlags.SingleLine|TextFormatFlags.VerticalCenter|TextFormatFlags.NoPadding;
            if(session!=null){
                // Keep the time visible even when the title needs an ellipsis.
                string format=text.Width>=P(340)?"yyyy-MM-dd  HH:mm:ss":text.Width>=P(200)?"MM-dd HH:mm":"HH:mm";
                string time=session.When.ToString(format);
                int width=TextRenderer.MeasureText(e.Graphics,time,list.Font,Size.Empty,flags).Width;
                TextRenderer.DrawText(e.Graphics,time,list.Font,text,active?Art.White:Art.Muted,flags|TextFormatFlags.Right);
                text.Width=Math.Max(0,text.Width-width-P(14));
            }
            if(text.Width>0)TextRenderer.DrawText(e.Graphics,session==null?item.ToString():session.Topic,list.Font,text,
                active?Art.White:Art.Ink,flags|TextFormatFlags.EndEllipsis);
        }

        static void ShowAction(Button button,bool available)
        {
            button.Enabled=available;
            button.Visible=available;
        }

        Button MakeButton(string text,int x,int y,int w,Action click)
        {
            var b=new Button {
                Text=text,FlatStyle=FlatStyle.Flat,ForeColor=Art.Teal,BackColor=Art.White,Cursor=Cursors.Hand,
                UseVisualStyleBackColor=false,TabStop=true
            };
            b.SetBounds(P(x),P(y),P(w),P(33));
            b.FlatAppearance.BorderSize=0;
            b.Click+=delegate { click(); };
            Controls.Add(b);
            return b;
        }

        internal Reader(Icon icon)
        {
            Icon=icon;
            Text="会议录音笔 · 会议记录";
            Font=new Font("Microsoft YaHei UI",10);
            BackColor=Art.Paper;
            AutoScaleMode=AutoScaleMode.None;
            StartPosition=FormStartPosition.CenterScreen;
            var screen=Screen.FromControl(this).WorkingArea;
            using(var g=CreateGraphics()) scale=Math.Min(g.DpiX/96f,(screen.Width-32)/786f);
            ClientSize=new Size(Math.Min(P(1296),screen.Width-32),Math.Min(P(860),screen.Height-P(66)));
            MinimumSize=new Size(P(786),P(304));
            list.SetBounds(P(20),P(17),P(228),P(33));
            list.DropDownWidth=Math.Min(P(760),screen.Width-P(40));
            list.DropDownStyle=ComboBoxStyle.DropDownList;
            list.FlatStyle=FlatStyle.Flat;
            list.DrawMode=DrawMode.OwnerDrawFixed;
            list.ItemHeight=P(27);
            list.DrawItem+=DrawMeeting;
            list.DropDown+=delegate {
                foreach(var item in list.Items){
                    var session=item as Session;
                    if(session!=null && session!=meeting)session.RefreshTopic();
                }
            };
            list.AccessibleName="按会议主题和开始时间选择会议";
            Controls.Add(list);
            summary=MakeButton("会议纪要",0,17,84,()=>SelectTab(false));
            transcript=MakeButton("逐字稿",0,17,68,()=>SelectTab(true));
            hints.SetToolTip(summary,"在录音笔内查看完整纪要、截图和回放");
            hints.SetToolTip(transcript,"查看和复制本机转写的逐字稿");
            relisten=MakeButton("开始整理",0,17,86,()=>Relisten(false));
            relisten.BackColor=Art.Teal;
            relisten.ForeColor=Art.White;
            retry=MakeButton("重新整理 ▼",0,17,108,Retry);
            folder=MakeButton("打开目录",0,17,90,OpenFolder);
#if !MEETINGAI_VIDEO_FIXTURE
            overview=MakeButton("总览",20,17,62,OpenOverview);
            hints.SetToolTip(overview,"查看全部纪要，点击会议标题打开详情");
#endif
            ClientSizeChanged+=delegate {LayoutToolbar();};
            progress.SetBounds(P(20),P(54),ClientSize.Width-P(40),P(30));
            progress.ForeColor=Art.Muted;
            progress.TextAlign=ContentAlignment.MiddleLeft;
            progress.AutoEllipsis=true;
            progress.Anchor=AnchorStyles.Top|AnchorStyles.Left|AnchorStyles.Right;
            Controls.Add(progress);
            body.SetBounds(P(20),P(90),ClientSize.Width-P(40),ClientSize.Height-P(110));
            body.Anchor=AnchorStyles.Top|AnchorStyles.Bottom|AnchorStyles.Left|AnchorStyles.Right;
            body.ReadOnly=true;
            body.BackColor=Art.White;
            body.BorderStyle=BorderStyle.None;
            body.DetectUrls=false;
            body.ShortcutsEnabled=true;
            body.AccessibleName="会议内容";
            Controls.Add(body);
            list.SelectedIndexChanged+=delegate {
                if(loadingList || !(list.SelectedItem is Session))return;
                meeting=(Session)list.SelectedItem;
                SelectTab(false);
            };
            refresh.Tick+=delegate { UpdateView(); };
            refresh.Interval=950;
            refresh.Start();
        }

        internal void LoadList(Session preferred,Session active)
        {
            int index=0;
            loadingList=true;
            list.Items.Clear();
            foreach(var s in Session.History()){
                if(active!=null && active.Folder==s.Folder)continue;
                if(preferred!=null && preferred.Folder==s.Folder)index=list.Items.Count;
                s.RefreshTopic();
                list.Items.Add(s);
            }
            loadingList=false;
#if !MEETINGAI_VIDEO_FIXTURE
            if(preferred==null && File.Exists(Session.OverviewPath)){OpenOverview();return;}
#endif
            if(list.Items.Count>0)list.SelectedIndex=index;
            else { meeting=null; SelectTab(false); }
        }
        void SelectTab(bool text)
        {
#if !MEETINGAI_VIDEO_FIXTURE
            showingOverview=false;
            if(list.Items.Contains(OverviewChoice)){
                loadingList=true;
                list.Items.Remove(OverviewChoice);
                list.SelectedItem=meeting;
                loadingList=false;
            }
            if(!text)failedKey="";
            overview.BackColor=Art.White;
            overview.ForeColor=Art.Teal;
#endif
            showText=text;
            displayed="";
            transcript.ForeColor=summary.BackColor=text?Art.White:Art.Teal;
            transcript.BackColor=summary.ForeColor=text?Art.Teal:Art.White;
            UpdateView();
        }
        // Local re-transcription can also recover old recordings without a mode
        // marker or STOP. Online original-audio actions require HasOriginalAudio.
        static bool CanTranscribe(Session s)
        {
            return s.Has(@"audio\000000.ready") && s.Has(@"audio\000000.mic.wav") &&
                (s.IsRoom || s.Has(@"audio\000000.out.wav"));
        }
        static bool CanUseImages(Session s)
        {
            return s.VideoAllowed && (s.Has("会议录像.mp4") || s.Has("screen.mkv"));
        }
        static string ImageWarning(Session s)
        {
            return s.WindowVideo?"截图可能包含窗口内的聊天或共享资料。":"截图可能包含其他窗口、通知或敏感信息。";
        }
        internal ContextMenuStrip BuildMenu()
        {
            var menu=new ContextMenuStrip{Font=new Font("Microsoft YaHei UI",10),ShowItemToolTips=true};
            var target=meeting;
            if(target==null || target.ArchiveOnly || target.Processing)return menu;
            string saved=target.Read("summary-mode.txt");
            if(!Session.IsAgent(saved) && saved!="codex" && saved!="visual" && saved!="audio" && saved!="combined")saved="local";
            if(target.HasOriginalAudio){
                bool pictures=target.HasRecordedScreen;
                bool primary=relisten.Enabled,combined=pictures && saved=="combined";
                if(pictures && !(primary && combined))
                    menu.Items.Add(new ToolStripMenuItem("Codex 原音图文 · 原音和"+target.ScreenshotScope,null,delegate{
                        if(meeting==target)Relisten(false,true);
                    }){Checked=saved=="combined"});
                if(!primary || combined)
                    menu.Items.Add(new ToolStripMenuItem("Codex 原音重整 · 只发送原音",null,delegate{
                        if(meeting==target)Relisten(false,false);
                    }){Checked=saved=="audio" || (saved=="combined" && !pictures)});
            }
            if(CanTranscribe(target)){
                if(menu.Items.Count>0)menu.Items.Add(new ToolStripSeparator());
                bool screen=CanUseImages(target);
                bool asr=Session.HasAsr;
                string scope=target.ScreenshotScope;
                Action<string> add=mode=>{
                    bool pictures=Session.UsesTranscriptImages(mode);
                    if(pictures && !screen)return;
                    string title=mode=="local"?Session.LocalLabel:Session.AssistantName(mode)+
                        (pictures?" 图文整理 · 逐字稿和"+scope:" 文字整理 · 只发送逐字稿");
                    if(!asr)title=mode=="local"?"仅本机整理 · 先下载语音转写模型…":title+"（需转写模型）";
                    var option=new ToolStripMenuItem(title,null,delegate{
                        if(meeting==target)RetryAs(mode);
                    }){Checked=saved==mode};
                    if(Session.IsAgent(mode))option.ToolTipText=Session.AgentHint(mode);
                    menu.Items.Add(option);
                };
                add("visual");
                add("codex");
                foreach(string mode in Session.AgentModes){
                    if(!Session.UsesTranscriptImages(mode))menu.Items.Add(new ToolStripSeparator());
                    add(mode);
                }
                menu.Items.Add(new ToolStripSeparator());
                add("local");
                menu.Items.Add(ModelManager.MenuItem(this));
            }
            if(target.HasBackup){
                if(menu.Items.Count>0)menu.Items.Add(new ToolStripSeparator());
                menu.Items.Add("恢复上一版",null,delegate{if(meeting==target)Relisten(true);});
            }
            return menu;
        }
        void Retry()
        {
            if(meeting==null || meeting.ArchiveOnly || meeting.Processing)return;
            if(restoreOnly){Relisten(true);return;}
            var menu=BuildMenu();
            if(menu.Items.Count==0){menu.Dispose();return;}
            menu.Closed+=delegate { BeginInvoke(new Action(menu.Dispose)); };
            menu.Show(retry,new Point(0,retry.Height));
        }
        internal static string RetryPrompt(Session target,string mode)
        {
            if(mode=="local")return Session.HasLocalModel ? "将在本机重新转写和整理，不发送会议内容。" :
                "未安装本地纪要模型。本次仅在本机生成逐字稿和发言摘录，不发送会议内容。";
            string assistant=Session.AssistantName(mode);
            bool pictures=Session.UsesTranscriptImages(mode);
            string scope=target.ScreenshotScope;
            string login=Session.IsAgent(mode)?"将使用本机已登录的 "+assistant+" 命令行。\n":"";
            string warning=pictures?"\n"+ImageWarning(target):"";
            return login+"重新转写后，会将逐字稿"+(pictures?"和按画面变化筛选的"+scope:"")+"发送给 "+assistant+
                " 在线整理。"+warning+"\n不发送原音或整段录像。";
        }
        void RetryAs(string mode)
        {
            if(meeting==null || meeting.Processing || !CanTranscribe(meeting))return;
            var target=meeting;
            try{
                if(!Session.HasAsr){
                    ModelManager.Open(this,false);
                    return;
                }
                bool pictures=Session.UsesTranscriptImages(mode);
                if(pictures && !CanUseImages(target))return;
                // A recording-only playback page is not a previously generated summary.
                if(mode=="local" && !Session.HasLocalModel && (target.Has(Session.Note) || target.Has(Session.Html))
                    && target.Read("summary-source.txt")!="extract" && target.Read("summary-source.txt")!="recorded"){
                    ModelManager.Open(this,true);
                    return;
                }
                string how=RetryPrompt(target,mode);
                if(MessageBox.Show(this,how+"\n将先备份已有的文档。继续吗？",
                    "重新整理",MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)!=DialogResult.Yes)return;
                if(target!=meeting || meeting.Processing || !CanTranscribe(meeting))return;
                if(!Session.HasAsr || (pictures && !CanUseImages(target)) || RetryPrompt(target,mode)!=how)return;
                if(meeting.Has(Session.Note)||meeting.Has(Session.Transcript)||meeting.Has(Session.Html)){
                    string dest=Directory.CreateDirectory(meeting.FileAt("备份_"+DateTime.Now.ToString("yyyyMMdd_HHmmss_fff"))).FullName;
                    foreach(string file in new[]{Session.Note,Session.Html,Session.Transcript,Session.Extract,"summary.json","summary-source.txt","summary-model.txt","summary-mode.txt","visual-count.txt","visual-warning.txt","summary-warning.txt"})
                        if(meeting.Has(file))File.Copy(meeting.FileAt(file),Path.Combine(dest,file));
                }
                // A stale authorization must not carry over to a different run.
                File.Delete(meeting.FileAt("AUTO_AGENT"));
                meeting.Put("summary-mode.txt",mode);
                if(Session.IsAgent(mode))meeting.Put("AUTO_AGENT",mode);
                try{meeting.StartWorker(false);}
                catch{
                    if(Session.IsAgent(mode))File.Delete(meeting.FileAt("AUTO_AGENT"));
                    throw;
                }
                SelectTab(false);
            } catch(Exception ex) {MessageBox.Show(this,ex.Message,"无法重新整理");}
        }
        internal static string RelistenPrompt(Session s,bool previous,bool combined=false)
        {
            string name=s.When.ToString("yyyy-MM-dd  HH:mm:ss")+"  ·  "+MeetingApp.Name(s.Read("audio-mode.txt"));
            if(previous)return name+"\n\n将从本机备份恢复上一版纪要，并备份当前版本。不会上传数据或重新转写。\n\n确认恢复吗？";
            string source=s.IsRoom?"现场麦克风录音":"麦克风和会议声音频";
            string warning=s.Has("warning.txt") || s.Has("audio-warning.txt")?
                "这场录音可能不完整，只能整理已保存的部分。\n":"";
            string local=s.Has(Session.Note) || s.Has(Session.Html)?
                "成功后备份并替换本地纪要，可恢复上一版。":"成功后在本地生成纪要。";
            if(combined)return name+"\n\n"+warning+"将本场"+source+"和"+s.ScreenshotScope+
                "发送给 Codex 在线整理，不发送整段录像。截图按画面变化筛选，整场不限张数。"+ImageWarning(s)+"会消耗 Codex 用量。\n\n"+local+"\n\n确认发送吗？";
            return name+"\n\n"+warning+"仅将本场已保存的"+source+"分段发给 Codex 在线整理，不发送原逐字稿或录屏。"+
                "本次操作会消耗 Codex 用量。\n\n"+local+"以后的会议仍按原设置整理。\n\n确认发送本场原音吗？";
        }
        internal void StartWaiting(Session selected)
        {
            if(meeting!=null && selected!=null && selected.Folder==meeting.Folder && meeting.AwaitingClick)
                Relisten(false);
        }
        void Relisten(bool previous,bool? withPictures=null)
        {
            var target=meeting;
            if(target==null || target.Processing || !(previous?target.HasBackup:target.HasOriginalAudio))return;
            bool combined=!previous && target.HasRecordedScreen && (withPictures??(target.Read("summary-mode.txt")=="combined"));
            string title=previous?"恢复上一版纪要":combined?"原音图文 · 仅本场":"原音重整 · 仅本场";
            string how=RelistenPrompt(target,previous,combined);
            if(MessageBox.Show(this,how,title,MessageBoxButtons.YesNo,
                MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)!=DialogResult.Yes || target!=meeting)return;
            if(combined && (!target.HasRecordedScreen || RelistenPrompt(target,previous,true)!=how))return;
            try {
                target.StartRelisten(previous,combined);
                SelectTab(false);
            } catch(Exception ex){ MessageBox.Show(this,ex.Message,title,MessageBoxButtons.OK,MessageBoxIcon.Warning); }
        }
        void OpenFolder()
        {
            try {
                string dir=meeting==null?Session.Library:meeting.Folder;
                if(meeting==null)Directory.CreateDirectory(dir);
                if(!Directory.Exists(dir))throw new DirectoryNotFoundException("该会议目录已移动或删除。");
                Process.Start(new ProcessStartInfo(dir){UseShellExecute=true});
            } catch(Exception ex) {MessageBox.Show(this,ex.Message,"无法打开目录");}
        }
        void UpdateView()
        {
#if !MEETINGAI_VIDEO_FIXTURE
            ShowAction(overview,File.Exists(Session.OverviewPath));
#endif
            list.Visible=list.Items.Count!=0;
            if(meeting!=null && meeting.RefreshTopic())list.Invalidate();
            string label=meeting==null?"选择会议，查看纪要或整理进度":meeting.ToString();
            if(hints.GetToolTip(list)!=label)hints.SetToolTip(list,label);
            folder.Text=meeting==null?"录音目录":"打开目录";
            bool hasTranscript=meeting!=null && !meeting.ArchiveOnly && Session.RegularDocument(meeting.FileAt(Session.Transcript));
            ShowAction(summary,meeting!=null);
            ShowAction(transcript,hasTranscript);
            if(meeting==null){
                ShowAction(retry,false);
                ShowAction(relisten,false);
                LayoutToolbar();
            }
#if !MEETINGAI_VIDEO_FIXTURE
            if(showingOverview){
                progress.Text=overviewNotice!=""?overviewNotice:list.Items.Count>0?
                    "点击标题查看纪要。上方可按主题和时间选择会议，包括待整理的记录。":"点击标题查看纪要。";
                progress.ForeColor=overviewNotice==""?Art.Muted:Art.Coral;
                hints.SetToolTip(progress,progress.Text);
                if(overview.Enabled && DisplayDocument())return;
                CloseDocument();
                body.Text="  无法显示会议总览。可从上方选择会议查看纪要。";
                return;
            }
#endif
            if(meeting==null){
#if !MEETINGAI_VIDEO_FIXTURE
                CloseDocument();
#endif
                hints.SetToolTip(progress,"");
                progress.Text="暂无已结束的会议";
                progress.ForeColor=Art.Muted;
                body.Text="  结束记录后，会议将按开始时间保存在这里。";
                return;
            }
            if(showText && !hasTranscript){SelectTab(false);return;}
            string state=meeting.State;
            summary.Text=state=="recorded"?"录音回放":"会议纪要";
            string audio=meeting.RelistenMessage();
            string message=meeting.ArchiveOnly?"已归档 · 仅保留会议纪要":audio==""?meeting.Status(false):audio;
            bool processing=meeting.Processing;
            bool hasReport=meeting.Has(Session.Html);
            bool canTranscribe=!processing && !meeting.ArchiveOnly && CanTranscribe(meeting);
            bool primary=canTranscribe && (state=="audio_waiting" || state=="audio_failed") && meeting.HasOriginalAudio;
            ShowAction(relisten,primary);
            if(primary){
                bool pictures=meeting.Read("summary-mode.txt")=="combined" && meeting.HasRecordedScreen;
                relisten.Text=state=="audio_waiting"?"开始整理":"重试整理";
                string detail=pictures?"确认后将原音和"+meeting.ScreenshotScope+"发给 Codex":"确认后仅将原音发给 Codex";
                relisten.AccessibleName=relisten.Text+" · "+detail;
                hints.SetToolTip(relisten,detail);
            }
            restoreOnly=!canTranscribe && !processing && !meeting.ArchiveOnly && meeting.HasBackup;
            ShowAction(retry,canTranscribe || restoreOnly);
            retry.Text=restoreOnly?"恢复上一版":primary?"其他方式 ▼":"重新整理 ▼";
            LayoutToolbar();
            string warning=meeting.Read("warning.txt");
            if(warning=="")warning=meeting.Read("audio-warning.txt");
            if(warning=="")warning=meeting.Read("mic-warning.txt");
            if(warning=="")warning=meeting.Read("screen-warning.txt");
            if(warning=="")warning=meeting.Read("media-warning.txt");
            if(warning=="" && !processing && audio=="")warning=meeting.Read("summary-warning.txt");
            if(warning=="" && !processing && audio=="")warning=meeting.Read("visual-warning.txt");
            if(warning!="") message+="    "+warning;
            else if(state=="fallback" && audio=="") message=meeting.Read("minutes.txt");
            if(state=="recorded" && canTranscribe && !Session.HasAsr)
                message+="    重新整理 → 模型下载管理器…";
            progress.Text=message;
            progress.ForeColor=state=="agent_waiting" || warning!="" || message.Contains("失败") || message.Contains("中断") ||
                message.Contains("未完成") || message.Contains("未替换")?Art.Coral:Art.Muted;
            hints.SetToolTip(progress,message);
#if !MEETINGAI_VIDEO_FIXTURE
            if(!showText && !processing && hasReport && DisplayDocument())return;
            if(viewer!=null)CloseDocument();
#endif
            if(!showText && state=="recorded" && !processing){
                string keyRecord=meeting.Folder+"|recorded|"+message;
                if(keyRecord==displayed)return;
                displayed=keyRecord;
                string next=!canTranscribe?"":Session.HasAsr?"点击“重新整理”即可转写这场录音。":
                    "可从“重新整理 → 模型下载管理器…”下载语音转写模型，再选择整理方式。";
                body.Rtf=FormatText("# 录音已保存\n\n点击“打开目录”查看录音和可用的录像。\n\n"+next);
                body.Select(0,0);
                return;
            }
            if(!showText && state=="agent_waiting" && !hasReport){
                string statusKey=meeting.Folder+"|agent_waiting|"+message+canTranscribe;
                if(statusKey==displayed)return;
                displayed=statusKey;
                string next=canTranscribe?"请从上方“重新整理”选择助手并确认重试，也可选择仅本机整理。":
                    "未找到可用的原音，请打开目录检查本场文件。";
                body.Rtf=FormatText("# 等待手动整理\n\n"+message+"\n\n"+next);
                body.Select(0,0);
                body.ScrollToCaret();
                return;
            }
            // The ASR extractor can finish before Codex. A draft is never the audio edition.
            if(!showText && meeting.AutoAudio && (processing || !hasReport)){
                string statusKey=meeting.Folder+"|progress|"+state+"|"+processing+"|"+message+primary+canTranscribe;
                if(statusKey==displayed)return;
                displayed=statusKey;
                string next=primary?(state=="audio_waiting"?"联网不会自动发送。":"")+"点击上方“"+relisten.Text+"”，或选择“其他方式 → 仅本机整理”。":
                    canTranscribe?"可在“重新整理”中选择仅本机整理。":"未找到可用的原音，请打开目录检查本场文件。";
                string text=processing?"# 正在整理原音\n\n"+message+"\n\n完成后会在录音笔里显示会议纪要。":
                    (state=="audio_waiting"?"# 等待手动整理":"# 原音纪要尚未生成")+"\n\n"+message+"\n\n"+next;
                body.Rtf=FormatText(text+LivePanel.Preview(meeting));
                body.Select(0,0);
                body.ScrollToCaret();
                return;
            }
            string file=showText?Session.Transcript:meeting.Has(Session.Note)?Session.Note:Session.Extract;
            string key=meeting.FileAt(file)+File.GetLastWriteTimeUtc(meeting.FileAt(file)).Ticks.ToString()+state;
            if(key==displayed)return;
            string raw=meeting.Read(file);
            if(raw=="") raw=processing?"# 正在整理\n\n录制已结束。整理完成后会在这里显示会议纪要。也可以先关闭窗口，稍后从“全部记录”打开。":
                                      "# 暂无内容\n\n"+message+(canTranscribe?"\n\n可点击“重新整理”。":"");
            else displayed=key;
            body.Rtf=FormatText(raw);
            body.Select(0,0);
            body.ScrollToCaret();
        }

        internal static string FormatText(string raw)
        {
            var rtf=new StringBuilder(@"{\rtf1\ansi\ansicpg936\deff0\uc1{\fonttbl{\f0\fnil\fcharset134 Microsoft YaHei UI;}}"+
                @"{\colortbl;\red21\green44\blue49;\red0\green123\blue104;\red87\green107\blue112;}\viewkind4\f0");
            foreach(string item in raw.Split('\n')){
                string t=item.Trim();
                if(t.Length==0)continue;
                string style=@"\fs22\cf1\sb65\sa65";
                if(t.StartsWith("## ")){style=@"\fs25\b\cf2\sb255\sa75"; t=t.Substring(3);}
                else if(t.StartsWith("# ")){style=@"\fs34\b\cf1\sb240\sa105";t=t.Substring(2);}
                else if(t.StartsWith("- ")) {t="•  "+t.Substring(2);}
                else {style=@"\fs20\cf3\sb90\sa90"; if(t.StartsWith("> "))t=t.Substring(2);}
            t=t.Replace("**会议声**","会议声").Replace("**我**","我").Replace("[逐字稿](transcript.md)","逐字稿")
               .Replace("[逐字稿](../逐字稿.md)","逐字稿");
                t=Regex.Replace(t,@"\\([\\*\[\]<>_~\x60])","$1");
                rtf.Append(@"\pard\li300\ri300\sl320\slmult1\b0").Append(style).Append(" ");
                foreach(char c in t){
                    if(c=='{'||c=='}'||c=='\\')rtf.Append('\\').Append(c);
                    else if(c>126)rtf.Append(@"\u").Append((short)c).Append('?');
                    else if(c>=' ')rtf.Append(c);
                }
                rtf.Append(@"\par ");
            }
            return rtf.Append(@"\par}").ToString();
        }
        protected override void Dispose(bool disposing)
        {
            if(disposing) {refresh.Dispose();hints.Dispose();}
            base.Dispose(disposing);
        }
    }
}
