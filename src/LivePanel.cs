using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace MeetingAI
{
    // Only reads the current session's published preview. The recorder owns
    // network permission and sends manual requests, including when minimized.
    internal sealed class LivePanel : UserControl
    {
        sealed class Picture
        {
            public int id {get;set;}
            public string clock {get;set;}
            public string title {get;set;}
            public string caption {get;set;}
            public string discussion {get;set;}
        }
        sealed class Note
        {
            public string start {get;set;}
            public string end {get;set;}
            public string title {get;set;}
            public string summary {get;set;}
            public string[] decisions {get;set;}
            public string[] actions {get;set;}
            public Picture[] pictures {get;set;}
            // Card-relative coordinates stay valid when new notes arrive above.
            internal int measuredWidth,height;
            internal readonly List<Tuple<Rectangle,Picture>> links=new List<Tuple<Rectangle,Picture>>();
        }
        readonly float scale;
        readonly Feed feed;
        readonly Label status;
        readonly Tile resume;
        readonly Control tools,windowTools;
        readonly Tile smaller,ratio,larger,full,detach;
        readonly ToolTip hints=new ToolTip();
        int zoom=100;
        bool fullScreen,detached,canDock=true;
        internal Action ToggleFullScreen,ToggleDock;
        internal int ZoomPercent {get{return zoom;}}
        internal bool IsFullScreen {get{return fullScreen;}}
        readonly Font statusFont;
        readonly JavaScriptSerializer json=new JavaScriptSerializer {MaxJsonLength=8*1024*1024,RecursionLimit=8};
        string folder="",state="checking",snapshot="";
        long savedLength=-1;
        DateTime savedWrite;
        bool pictures,manual;
        internal bool WaitingForResume {get{return manual;}}
        int P(float n){return (int)Math.Round(n*scale);}

        internal LivePanel(float scale,Action requestManual)
        {
            this.scale=scale;
            AutoScaleMode=AutoScaleMode.None;
            BackColor=Art.Paper;
            DoubleBuffered=true;
            ResizeRedraw=true;
            AccessibleName="实时纪要";
            statusFont=new Font("Microsoft YaHei UI",P(13),FontStyle.Regular,GraphicsUnit.Pixel);
            status=new Label{Font=statusFont,AutoEllipsis=true,ForeColor=Art.Muted,UseMnemonic=false};
            Controls.Add(status);
            feed=new Feed(scale);
            feed.ZoomRequested=steps=>SetZoom(zoom+steps*10);
            Controls.Add(feed);
            resume=new Tile(this,scale,20,90,166,38,"手动开始整理",delegate(Graphics g,bool hover){
                Art.Box(g,hover?Art.H("006956"):Art.Teal,1,1,164,36,10);
                Art.Label(g,"手动开始整理",14,Art.White,0,0,166,38,true,true);
            },requestManual);
            resume.Visible=false;
            tools=new Control{Name="liveTools",BackColor=BackColor,AccessibleName="纪要显示设置"};
            Controls.Add(tools);
            smaller=new Tile(tools,scale,0,0,32,34,"缩小",(g,h)=>StepButton(g,h,false),()=>SetZoom(zoom-10));
            ratio=new Tile(tools,scale,32,0,52,34,"恢复 100%",(g,h)=>{
                Art.Box(g,h?Art.Pale:Art.White,0,1,52,32,7);
                Art.Label(g,zoom+"%",13,zoom==100?Art.Ink:Art.Teal,0,0,52,34,true,true);
            },()=>SetZoom(100));
            larger=new Tile(tools,scale,84,0,32,34,"放大",(g,h)=>StepButton(g,h,true),()=>SetZoom(zoom+10));
            full=new Tile(tools,scale,124,0,76,34,"全屏",FullButton,ToggleFull);
            hints.SetToolTip(smaller,"缩小纪要  Ctrl + −");
            hints.SetToolTip(larger,"放大纪要  Ctrl + 加号");
            hints.SetToolTip(ratio,"恢复 100%  Ctrl + 0");
            hints.SetToolTip(full,"全屏查看实时纪要  F11");
            windowTools=new Control{Name="liveWindowTools",BackColor=BackColor};
            Controls.Add(windowTools);
            detach=new Tile(windowTools,scale,0,0,94,30,"独立窗口",(g,h)=>{
                Art.Box(g,h?Art.Pale:Art.White,1,1,92,28,8,Art.Line);
                using(var p=Art.Stroke(Art.Teal,1.2f)){
                    g.DrawRectangle(p,12,10,14,10);
                    g.DrawLine(p,18,10,18,20);
                    if(detached)g.DrawLine(p,21,14,23,14);
                    else g.DrawRectangle(p,20,7,9,7);
                }
                Art.Label(g,detach.AccessibleName,12.4f,Art.Teal,30,0,58,30,true,true);
            },delegate{if(ToggleDock!=null)ToggleDock();});
            hints.SetToolTip(detach,"将纪要移到可拖动的独立窗口");
            Size=new Size(P(428),P(696));
        }

        void StepButton(Graphics g,bool hover,bool plus)
        {
            bool enabled=plus?zoom<200:zoom>70;
            Art.Box(g,hover?Art.Pale:Art.White,0,1,32,32,8);
            using(var pen=Art.Stroke(enabled?Art.Teal:Art.Line,1.8f)){
                g.DrawLine(pen,10,17,22,17);
                if(plus)g.DrawLine(pen,16,11,16,23);
            }
        }
        void FullButton(Graphics g,bool hover)
        {
            int width=fullScreen?100:76;
            Art.Box(g,hover?Art.H("CFEAE2"):Art.Pale,0,1,width,32,9);
            using(var pen=Art.Stroke(Art.Teal,1.6f)){
                foreach(int sx in new[]{-1,1})foreach(int sy in new[]{-1,1}){
                    int x=19+(fullScreen?3:7)*sx,y=17+(fullScreen?3:7)*sy;
                    int d=fullScreen?4:-4;
                    g.DrawLine(pen,x+d*sx,y,x,y);
                    g.DrawLine(pen,x,y,x,y+d*sy);
                }
            }
            Art.Label(g,fullScreen?"退出全屏":"全屏",13,Art.Teal,30,0,width-36,34,true,true);
        }
        internal void SetZoom(int percent)
        {
            int value=Math.Max(70,Math.Min(200,percent));
            if(zoom==value)return;
            zoom=value;
            smaller.Enabled=zoom>70;
            larger.Enabled=zoom<200;
            ratio.AccessibleDescription="当前缩放 "+zoom+"%";
            tools.Invalidate(true);
            feed.SetZoom(zoom);
        }
        internal void SetDetached(bool value,bool allowDock)
        {
            detached=value;
            canDock=allowDock;
            detach.AccessibleName=value?"放回右侧":"独立窗口";
            hints.SetToolTip(detach,value?"将实时纪要放回录音笔右侧":"将纪要移到可拖动的独立窗口");
            detach.Invalidate();
            LayoutPanel();
            Invalidate();
        }
        internal void SetFullScreen(bool value)
        {
            fullScreen=value;
            full.AccessibleName=value?"退出全屏":"全屏";
            hints.SetToolTip(full,value?"退出全屏  Esc 或 F11":"全屏查看实时纪要  F11");
            LayoutPanel();
            Invalidate(true);
        }
        void ToggleFull(){if(ToggleFullScreen!=null)ToggleFullScreen();}
        internal void PrepareForMove(){feed.CloseViewer();}
        internal bool HandleViewKey(Keys key)
        {
            if(key==Keys.F11 || (fullScreen && key==Keys.Escape)){
                if(ToggleFullScreen==null)return false;
                ToggleFull();
                return true;
            }
            if((key&Keys.Control)==0 || (key&Keys.Alt)!=0)return false;
            switch(key&Keys.KeyCode){
                case Keys.Add: case Keys.Oemplus:SetZoom(zoom+10);return true;
                case Keys.Subtract: case Keys.OemMinus:SetZoom(zoom-10);return true;
                case Keys.D0: case Keys.NumPad0:SetZoom(100);return true;
                default:return false;
            }
        }
        protected override bool ProcessCmdKey(ref Message msg,Keys key)
        {
            return HandleViewKey(key) || base.ProcessCmdKey(ref msg,key);
        }
        internal static string Preview(Session meeting)
        {
            string raw=meeting.Read("live-notes.json");
            if(raw=="")return "";
            try {
                var parser=new JavaScriptSerializer {MaxJsonLength=8*1024*1024,RecursionLimit=8};
                var rows=parser.Deserialize<Note[]>(raw);
                if(rows==null || rows.Length==0)return "";
                bool showScreens=CanShowPictures(meeting);
                var text=new System.Text.StringBuilder("\n\n## 实时速记 · 尚未核对全场\n");
                foreach(var note in rows){
                    if(note==null)continue;
                    text.AppendLine("\n"+note.start+" – "+note.end+"   "+note.title);
                    text.AppendLine(note.summary);
                    if(showScreens)foreach(var pic in Screens(note)){
                        text.AppendLine(pic.clock+"   "+pic.title);
                        if(!String.IsNullOrWhiteSpace(pic.caption))text.AppendLine("画面　"+pic.caption);
                        if(!String.IsNullOrWhiteSpace(pic.discussion))text.AppendLine("发言　"+pic.discussion);
                    }
                    foreach(string row in note.decisions??new string[0])text.AppendLine("决定　"+row);
                    foreach(string row in note.actions??new string[0])text.AppendLine("行动　"+row);
                }
                return text.ToString();
            }catch(ArgumentException){return "";}catch(InvalidOperationException){return "";}
        }

        static bool CanShowPictures(Session meeting)
        {
            return meeting.Read("summary-mode.txt")=="combined" && meeting.Read("live-visual.txt")=="on" &&
                meeting.Read("audio-mode.txt")!="" && meeting.VideoAllowed;
        }
        static IEnumerable<Picture> Screens(Note note)
        {
            if(note.pictures==null)yield break;
            var seen=new HashSet<int>();
            foreach(var pic in note.pictures)
                if(pic!=null && pic.id>=1 && seen.Add(pic.id))yield return pic;
        }
        internal void RefreshSession(Session meeting)
        {
            if(meeting==null || IsDisposed)return;
            bool allow=CanShowPictures(meeting);
            bool reset=folder!=meeting.Folder || pictures!=allow;
            if(reset){
                folder=meeting.Folder;
                snapshot="";
                savedLength=-1;
                pictures=allow;
                feed.SetSource(allow?meeting:null);
                feed.SetNotes(new Note[0],true);
            }
            string phase=meeting.Read("live-state.txt"),message=meeting.Read("live-status.txt");
            if(phase=="")phase=reset?"checking":state;
            if(phase=="manual" && meeting.Has("LIVE_RESUME")){
                phase="checking";
                message="已请求继续整理，正在等待 Codex 连接。";
            }
            bool canStart=phase=="manual" && !meeting.Has("STOP");
            if(message=="")message=phase=="manual"?"已暂停在线整理，录音仍保存在本机。":
                phase=="checking"?"正在检查 Codex 是否可用。":"正在等待下一段语音。";
            if(reset || state!=phase || status.Text!=message || manual!=canStart){
                state=phase;
                manual=canStart;
                status.Text=message;
                status.ForeColor=phase=="manual"?Art.H("89540F"):Art.Muted;
                resume.Visible=manual;
                feed.Phase=state;
                LayoutPanel();
                Invalidate(true);
            }
            // The worker atomically publishes a new array only when a batch is
            // complete. Avoid rereading the entire meeting on each timer tick.
            long length=-1;
            DateTime modified=DateTime.MinValue;
            try{
                var file=new FileInfo(meeting.FileAt("live-notes.json"));
                if(file.Exists){
                    length=file.Length;
                    modified=file.LastWriteTimeUtc;
                    if(length==savedLength && modified==savedWrite)return;
                }
            }catch(IOException){}catch(UnauthorizedAccessException){}
            string raw=meeting.Read("live-notes.json");
            if(raw=="" || raw==snapshot)return;
            try{
                // Only parse the newly appended cards. A corrected or replaced
                // snapshot must be reloaded in full, never mixed with old text.
                int prefix=snapshot.Length-1;
                bool append=prefix>1 && snapshot[prefix]==']' && raw.Length>snapshot.Length &&
                    raw[prefix]==',' && String.CompareOrdinal(raw,0,snapshot,0,prefix)==0;
                var notes=json.Deserialize<Note[]>(append?"["+raw.Substring(prefix+1):raw);
                if(notes==null || Array.Exists(notes,item=>item==null))return;
                feed.SetNotes(notes,false,append);
                snapshot=raw;
                savedLength=length;
                savedWrite=modified;
            }catch(ArgumentException){}catch(InvalidOperationException){}
        }

        void LayoutPanel()
        {
            int fullWidth=P(fullScreen?100:76);
            full.Width=fullWidth;
            int toolWidth=full.Left+fullWidth;
            tools.SetBounds(ClientSize.Width-P(20)-toolWidth,P(19),toolWidth,P(34));
            windowTools.SetBounds(ClientSize.Width-P(20)-P(94),ClientSize.Height-P(38),P(94),P(30));
            windowTools.Visible=!fullScreen && (!detached || canDock);
            int w=Math.Max(P(90),ClientSize.Width-P(40));
            int h=TextRenderer.MeasureText(status.Text,statusFont,new Size(w,Int32.MaxValue),
                TextFormatFlags.WordBreak|TextFormatFlags.NoPrefix).Height+P(4);
            status.SetBounds(P(20),P(60),w,Math.Min(P(76),Math.Max(h,P(22))));
            int top=status.Bottom+P(9);
            if(manual){ resume.Top=top; top=resume.Bottom+P(12); }
            feed.SetBounds(P(9),top,Math.Max(1,ClientSize.Width-P(10)),Math.Max(1,ClientSize.Height-top-P(50)));
        }
        protected override void OnResize(EventArgs e)
        {
            base.OnResize(e);
            if(detach!=null)LayoutPanel();
        }
        protected override void OnPaint(PaintEventArgs e)
        {
            var g=e.Graphics;
            Art.Quality(g,scale);
            float w=ClientSize.Width/scale,h=ClientSize.Height/scale;
            using(var line=new Pen(Art.Line,1)){
                g.DrawLine(line,0,15,0,h-15);
                g.DrawLine(line,20,h-43,w-20,h-43);
            }
            Art.Label(g,"实时纪要",18,Art.Ink,21,17,84,38,true);
            string chip=state=="live"?"已连接":state=="listening"?"正在整理":state=="manual"?"等待操作":
                state=="finishing"?"会后核对":state=="done"?"已完成":"检查连接";
            Color tint=state=="manual"?Art.H("89540F"):Art.Teal;
            if(tools.Left>=P(196)){
                Art.Box(g,state=="manual"?Art.H("FCEDD7"):Art.Pale,105,22,82,28,14);
                Art.Dot(g,tint,117,36,3.5f);
                Art.Label(g,chip,12.4f,tint,122,22,61,28,true,true);
            }
            string help=fullScreen?"Esc 退出全屏　·　Ctrl + 滚轮缩放　·　点击比例还原":
                pictures?"点击截图看大图　·　Ctrl + 滚轮缩放":"Ctrl + 滚轮缩放　·　点击比例还原";
            Art.Label(g,help,12.3f,Art.Muted,21,h-41,w-(fullScreen?42:135),38);
        }
        protected override void Dispose(bool disposing)
        {
            if(disposing){hints.Dispose();statusFont.Dispose();}
            base.Dispose(disposing);
        }

        [StructLayout(LayoutKind.Sequential)]
        struct FileInfoOnDisk {
            public uint Attributes;
            public System.Runtime.InteropServices.ComTypes.FILETIME Created,Accessed,Written;
            public uint Volume,High,Low,Links,IndexHigh,IndexLow;
        }
        [DllImport("kernel32.dll")]
        static extern bool GetFileInformationByHandle(SafeFileHandle h,out FileInfoOnDisk info);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode)]
        static extern uint GetFinalPathNameByHandle(SafeFileHandle h,System.Text.StringBuilder path,uint count,uint flags);

        // Only numeric ids become filenames. Detach the decoded image so the
        // producer can replace or discard the JPEG even while it is visible.
        static Bitmap Decode(Session meeting,int id,int maxWidth)
        {
            if(meeting==null || id<1)return null;
            try {
                string file=Path.GetFullPath(meeting.FileAt(Path.Combine("live-frames",
                    "frame-"+id.ToString("D4",System.Globalization.CultureInfo.InvariantCulture)+".jpg")));
                if(file.StartsWith(@"\\",StringComparison.Ordinal))return null;
                for(var dir=Directory.GetParent(file);dir!=null;dir=dir.Parent)
                    if((dir.Attributes&FileAttributes.ReparsePoint)!=0)return null;
                if((File.GetAttributes(file)&(FileAttributes.Directory|FileAttributes.ReparsePoint))!=0)return null;
                using(var stream=new FileStream(file,FileMode.Open,FileAccess.Read,FileShare.Read|FileShare.Delete)){
                    FileInfoOnDisk info;
                    if(!GetFileInformationByHandle(stream.SafeFileHandle,out info) || info.Links!=1 ||
                        stream.Length<64 || stream.Length>5242880)return null;
                    var final=new System.Text.StringBuilder(file.Length+16);
                    uint n=GetFinalPathNameByHandle(stream.SafeFileHandle,final,(uint)final.Capacity,0);
                    if(n==0 || n>=final.Capacity || !String.Equals(final.ToString(),@"\\?\"+file,StringComparison.OrdinalIgnoreCase))
                        return null;
                    if(stream.ReadByte()!=255 || stream.ReadByte()!=216 || stream.ReadByte()!=255)return null;
                    stream.Position=stream.Length-2;
                    if(stream.ReadByte()!=255 || stream.ReadByte()!=217)return null;
                    stream.Position=0;
                    using(var image=Image.FromStream(stream,false,false)){
                        if(image.RawFormat.Guid!=System.Drawing.Imaging.ImageFormat.Jpeg.Guid || image.Width>4096 ||
                            image.Height>4096 || (long)image.Width*image.Height>9000000)return null;
                        double factor=maxWidth==0?1:Math.Min(1.0,Math.Min((double)maxWidth/image.Width,
                            (double)maxWidth*9/16/image.Height));
                        var bitmap=new Bitmap(Math.Max(1,(int)Math.Round(image.Width*factor)),Math.Max(1,(int)Math.Round(image.Height*factor)));
                        try {
                            using(var g=Graphics.FromImage(bitmap)){
                                g.InterpolationMode=System.Drawing.Drawing2D.InterpolationMode.HighQualityBicubic;
                                g.DrawImage(image,new Rectangle(0,0,bitmap.Width,bitmap.Height));
                            }
                            return bitmap;
                        }catch{bitmap.Dispose();throw;}
                    }
                }
            }catch(IOException){}catch(UnauthorizedAccessException){}catch(ArgumentException){}
             catch(ExternalException){}catch(OutOfMemoryException){}
            return null;
        }

        // A modeless, owned reader leaves the recording buttons usable.
        sealed class Enlargement : Form
        {
            sealed class Canvas : ScrollableControl
            {
                internal readonly Bitmap Image;
                internal float Zoom=1;
                internal Action<int,Point> WheelZoom;
                Point mouseStart,scrollStart;
                bool moving;
                internal Rectangle ImageBounds { get {
                    int w=Math.Max(1,(int)Math.Round(Image.Width*Zoom));
                    int h=Math.Max(1,(int)Math.Round(Image.Height*Zoom));
                    return new Rectangle(Math.Max((ClientSize.Width-w)/2,0)+AutoScrollPosition.X,
                        Math.Max((ClientSize.Height-h)/2,0)+AutoScrollPosition.Y,w,h);
                } }
                internal Canvas(Bitmap image)
                {
                    Image=image; Dock=DockStyle.Fill; BackColor=Art.H("E5ECEE");
                    DoubleBuffered=true; AutoScroll=true; ResizeRedraw=true;
                    SetStyle(ControlStyles.Selectable|ControlStyles.StandardDoubleClick,true);
                    TabStop=true;
                    AccessibleName="截图预览，双击切换全屏，Ctrl 加滚轮缩放，放大后可拖动画面";
                }
                protected override void OnMouseWheel(MouseEventArgs e)
                {
                    if((ModifierKeys&Keys.Control)==0 || WheelZoom==null){base.OnMouseWheel(e);return;}
                    var handled=e as HandledMouseEventArgs;
                    if(handled!=null)handled.Handled=true;
                    WheelZoom(e.Delta,e.Location);
                }
                protected override void OnMouseDown(MouseEventArgs e)
                {
                    base.OnMouseDown(e);
                    if(e.Button!=MouseButtons.Left)return;
                    Focus();
                    if(!HorizontalScroll.Visible && !VerticalScroll.Visible)return;
                    moving=true;
                    mouseStart=e.Location;
                    scrollStart=AutoScrollPosition;
                    Capture=true;
                    Cursor=Cursors.SizeAll;
                }
                protected override void OnMouseMove(MouseEventArgs e)
                {
                    base.OnMouseMove(e);
                    if(!moving || !Capture || e.Button!=MouseButtons.Left)return;
                    AutoScrollPosition=new Point(Math.Max(0,mouseStart.X-e.X-scrollStart.X),
                        Math.Max(0,mouseStart.Y-e.Y-scrollStart.Y));
                    Invalidate();
                }
                protected override void OnMouseCaptureChanged(EventArgs e)
                {
                    if(!Capture){moving=false;Cursor=Cursors.Default;}
                    base.OnMouseCaptureChanged(e);
                }
                protected override void OnPaint(PaintEventArgs e)
                {
                    var bounds=ImageBounds;
                    var g=e.Graphics;
                    if(Zoom==1)g.DrawImageUnscaled(Image,bounds.Location);
                    else {
                        g.InterpolationMode=System.Drawing.Drawing2D.InterpolationMode.HighQualityBicubic;
                        g.DrawImage(Image,bounds);
                    }
                }
                protected override void Dispose(bool disposing)
                {
                    if(disposing)Image.Dispose();
                    base.Dispose(disposing);
                }
            }
            readonly Canvas canvas;
            readonly ToolStripLabel ratio;
            readonly ToolStripItem fullButton,closeButton;
            bool fit=true,fullscreen,resizing;
            Rectangle savedBounds;
            FormWindowState savedState;
            protected override bool ShowWithoutActivation {get{return Opacity==0;}}
            Point Center {get{return new Point(canvas.ClientSize.Width/2,canvas.ClientSize.Height/2);}}
            PointF AtImage(Point point)
            {
                var r=canvas.ImageBounds;
                return new PointF((float)(point.X-r.X)/r.Width,(float)(point.Y-r.Y)/r.Height);
            }
            void ResizeImage(float scale,Point? cursor=null,PointF? anchor=null)
            {
                if(resizing || canvas.IsDisposed)return;
                resizing=true;
                try{
                    if(cursor.HasValue && !canvas.ImageBounds.Contains(cursor.Value))cursor=null;
                    var location=anchor??AtImage(cursor??Center);
                    fit=scale==0;
                    int w=canvas.Image.Width,h=canvas.Image.Height;
                    if(fit)scale=Math.Min(4f,Math.Min((float)Math.Max(1,canvas.Width-12)/w,(float)Math.Max(1,canvas.Height-12)/h));
                    else scale=Math.Max(.1f,Math.Min(4f,scale));
                    canvas.Zoom=scale;
                    var imageSize=canvas.ImageBounds.Size;
                    canvas.AutoScrollMinSize=fit?Size.Empty:imageSize;
                    var focus=cursor??Center;
                    canvas.AutoScrollPosition=fit?Point.Empty:new Point(
                        Math.Max(0,(int)Math.Round(location.X*imageSize.Width)-focus.X),
                        Math.Max(0,(int)Math.Round(location.Y*imageSize.Height)-focus.Y));
                    ratio.Text=Math.Round(scale*100)+"%";
                    canvas.Invalidate();
                }finally{resizing=false;}
            }
            void ToggleFullscreen()
            {
                var anchor=AtImage(Center);
                var screen=Screen.FromControl(this);
                SuspendLayout();
                try{
                    if(!fullscreen){
                        savedState=WindowState;
                        savedBounds=savedState==FormWindowState.Normal?Bounds:RestoreBounds;
                        WindowState=FormWindowState.Normal;
                        FormBorderStyle=FormBorderStyle.None;
                        Bounds=screen.Bounds;
                    }else{
                        WindowState=FormWindowState.Normal;
                        FormBorderStyle=FormBorderStyle.Sizable;
                        Bounds=savedBounds;
                        WindowState=savedState;
                    }
                    fullscreen=!fullscreen;
                    fullButton.Text=fullscreen?"退出全屏":"全屏";
                    fullButton.ToolTipText=fullscreen?"退出全屏 (F11 / Esc)":"全屏查看截图 (F11 或双击)";
                    closeButton.Text=fullscreen?"关闭":"关闭  Esc";
                }finally{ResumeLayout(true);}
                ResizeImage(fit?0:canvas.Zoom,null,anchor);
                if(Opacity>0)canvas.Focus();
            }
            internal Enlargement(Picture picture,Bitmap image,Rectangle area)
            {
                Text="会议录音笔 · "+picture.clock+"   "+picture.title;
                StartPosition=FormStartPosition.CenterParent;
                ShowInTaskbar=false; MinimizeBox=false;
                MinimumSize=new Size(460,300);
                Size=new Size(Math.Min(1370,area.Width-52),Math.Min(865,area.Height-48));
                canvas=new Canvas(image);
                Controls.Add(canvas);
                var bar=new ToolStrip{GripStyle=ToolStripGripStyle.Hidden,BackColor=Art.White,Padding=new Padding(9,7,9,7)};
                ratio=new ToolStripLabel();
                bar.Items.Add("适应窗口",null,delegate{ResizeImage(0);}).ToolTipText="适应窗口 (Ctrl+0)";
                bar.Items.Add("原始大小",null,delegate{ResizeImage(1);});
                bar.Items.Add(new ToolStripSeparator());
                bar.Items.Add("缩小",null,delegate{ResizeImage(canvas.Zoom/1.4f);}).ToolTipText="缩小 (Ctrl+- 或 Ctrl+滚轮)";
                bar.Items.Add(ratio);
                bar.Items.Add("放大",null,delegate{ResizeImage(canvas.Zoom*1.4f);}).ToolTipText="放大 (Ctrl++ 或 Ctrl+滚轮)";
                closeButton=bar.Items.Add("关闭  Esc",null,delegate{Close();});
                closeButton.Alignment=ToolStripItemAlignment.Right;
                fullButton=bar.Items.Add("全屏",null,delegate{ToggleFullscreen();});
                fullButton.ToolTipText="全屏查看截图 (F11 或双击)";
                fullButton.Overflow=ToolStripItemOverflow.Never;
                Controls.Add(bar);
                int barWidth=bar.Padding.Horizontal+36;
                foreach(ToolStripItem item in bar.Items)barWidth+=item.GetPreferredSize(Size.Empty).Width+item.Margin.Horizontal;
                MinimumSize=new Size(Math.Min(area.Width,Math.Max(460,barWidth+TextRenderer.MeasureText("400%",bar.Font).Width)),300);
                canvas.WheelZoom=(delta,point)=>ResizeImage(canvas.Zoom*(float)Math.Pow(1.2,delta/120d),point);
                canvas.MouseDoubleClick+=delegate(object sender,MouseEventArgs e){
                    if(e.Button==MouseButtons.Left && canvas.ImageBounds.Contains(e.Location))ToggleFullscreen();
                };
                canvas.SizeChanged+=delegate{if(fit)ResizeImage(0);};
                Shown+=delegate{ResizeImage(0);if(Opacity>0)canvas.Focus();};
            }
            protected override bool ProcessCmdKey(ref Message msg,Keys key)
            {
                if(key==Keys.F11 || (key==Keys.Escape && fullscreen)){ToggleFullscreen();return true;}
                if(key==Keys.Escape){Close();return true;}
                if(key==(Keys.Control|Keys.D0) || key==(Keys.Control|Keys.NumPad0)){ResizeImage(0);return true;}
                if((key&Keys.Alt)==0){
                    var code=key&Keys.KeyCode;
                    if(code==Keys.Oemplus || code==Keys.Add){ResizeImage(canvas.Zoom*1.4f);return true;}
                    if(code==Keys.OemMinus || code==Keys.Subtract){ResizeImage(canvas.Zoom/1.4f);return true;}
                }
                return base.ProcessCmdKey(ref msg,key);
            }
        }

        // A single scrolling surface keeps long meetings lightweight. Newest
        // items appear first. If the user scrolls back, preserve the old anchor.
        sealed class Feed : ScrollableControl
        {
            readonly float dpi;
            float scale;
            Font normal,bold;
            int zoom=100,wheelDelta,thumbnailWidth;
            int measuredWidth;
            Timer resizeTimer;
            bool layingOut;
            internal Action<int> ZoomRequested {get;set;}
            readonly List<int> tops=new List<int>();
            readonly Dictionary<int,Bitmap> thumbs=new Dictionary<int,Bitmap>();
            readonly Queue<int> cached=new Queue<int>();
            Session session;
            Enlargement viewer;
            readonly List<Note> notes=new List<Note>();
            internal string Phase;
            int P(float n){return (int)Math.Round(n*scale);}
            int U(float n){return (int)Math.Round(n*dpi);}
            // Outer gutters stay fixed so large type doesn't squeeze a narrow
            // column further. On wide displays, use a centered reading column.
            int TargetWidth {get{return Math.Max(U(140),Math.Min(P(960),Width-U(23)-SystemInformation.VerticalScrollBarWidth));}}
            int CardWidth {get{return measuredWidth>0?measuredWidth:TargetWidth;}}
            int CardLeft {get{return Math.Max(U(11),(Width-SystemInformation.VerticalScrollBarWidth-CardWidth)/2);}}
            int TextLeft {get{return CardLeft+U(16);}}
            int ContentWidth {get{return CardWidth-U(32);}}
            const TextFormatFlags Wrap=TextFormatFlags.WordBreak|TextFormatFlags.NoPrefix|
                TextFormatFlags.TextBoxControl|TextFormatFlags.NoPadding;
            internal Feed(float scale)
            {
                this.dpi=this.scale=scale;
                normal=new Font("Microsoft YaHei UI",P(14),FontStyle.Regular,GraphicsUnit.Pixel);
                bold=new Font(normal,FontStyle.Bold);
                DoubleBuffered=true;
                ResizeRedraw=true;
                AutoScroll=true;
                AccessibleName="实时纪要，最新在前";
                SetStyle(ControlStyles.Selectable,true);
                TabStop=true;
            }
            internal void SetZoom(int percent)
            {
                percent=Math.Max(70,Math.Min(200,percent));
                if(zoom==percent || IsDisposed)return;
                zoom=percent;
                scale=dpi*percent/100f;
                normal.Dispose();bold.Dispose();
                normal=new Font("Microsoft YaHei UI",Math.Max(1,P(14)),FontStyle.Regular,GraphicsUnit.Pixel);
                bold=new Font(normal,FontStyle.Bold);
                foreach(var note in notes)note.measuredWidth=0;
                LayoutCards(false,0);
            }
            internal void CloseViewer()
            {
                if(viewer!=null && !viewer.IsDisposed)viewer.Close();
                viewer=null;
            }
            void ClearThumbnails()
            {
                foreach(var image in thumbs.Values)image.Dispose();
                thumbs.Clear();
                cached.Clear();
            }
            internal void SetSource(Session source)
            {
                CloseViewer();
                ClearThumbnails();
                wheelDelta=0;
                session=source;
            }
            Bitmap Thumbnail(int id)
            {
                Bitmap image;
                if(thumbs.TryGetValue(id,out image))return image;
                image=Decode(session,id,thumbnailWidth);
                if(image==null)return null;
                while(cached.Count>=6){
                    int first=cached.Dequeue();
                    thumbs[first].Dispose();
                    thumbs.Remove(first);
                }
                cached.Enqueue(id);
                thumbs[id]=image;
                return image;
            }
            internal void SetNotes(Note[] items,bool reset,bool append=false)
            {
                if(!append)notes.Clear();
                notes.AddRange(items);
                LayoutCards(reset,append?items.Length:0);
            }
            void LayoutCards(bool reset,int prefix)
            {
                if(layingOut)return;
                if(resizeTimer!=null)resizeTimer.Stop();
                layingOut=true;
                measuredWidth=TargetWidth;
                try{Reflow(reset,prefix);}
                finally{layingOut=false;}
            }
            void Reflow(bool reset,int prefix)
            {
                // Capture the top visible note and the position inside it before
                // replacing the old geometry. Preserve it across width changes,
                // zoom steps and batches appended above the current viewport.
                int oldOffset=-AutoScrollPosition.Y,width=CardWidth;
                int anchor=reset || oldOffset<=U(5)?-1:CardAt(oldOffset);
                double fraction=0;
                if(anchor>=0){
                    int bottom=anchor+1<tops.Count?tops[anchor+1]:AutoScrollMinSize.Height;
                    fraction=(double)(oldOffset-tops[anchor])/Math.Max(1,bottom-tops[anchor]);
                    anchor+=prefix;
                }
                // Resize cached images while dragging. Only decode a new set
                // when crossing a size bucket, with at most six 1080p thumbs.
                int limit=Math.Min(1920,((ContentWidth+255)/256)*256);
                if(thumbnailWidth!=limit){ClearThumbnails();thumbnailWidth=limit;}
                tops.Clear();
                int height=P(5);
                for(int i=notes.Count-1;i>=0;--i){
                    var note=notes[i];
                    if(note.measuredWidth!=width){
                        note.links.Clear();
                        note.height=Card(null,note,0);
                        note.measuredWidth=width;
                    }
                    tops.Add(height);
                    height+=note.height+P(12);
                }
                AutoScrollMinSize=new Size(0,notes.Count==0?0:height);
                int offset=0;
                if(anchor>=0 && anchor<tops.Count){
                    int span=(anchor+1<tops.Count?tops[anchor+1]:height)-tops[anchor];
                    offset=tops[anchor]+Math.Min(span-1,(int)Math.Round(span*fraction));
                }
                AutoScrollPosition=new Point(0,offset);
                Invalidate();
            }
            protected override void OnResize(EventArgs e)
            {
                base.OnResize(e);
                if(notes==null || notes.Count==0 || layingOut || measuredWidth==TargetWidth)return;
                // While resizing a long transcript keep the last consistent
                // layout for both hit testing and paint. Reflow once on release.
                if(notes.Count>=60 && (Control.MouseButtons&MouseButtons.Left)!=0){
                    if(resizeTimer==null){
                        resizeTimer=new Timer{Interval=80};
                        resizeTimer.Tick+=delegate{
                            if((Control.MouseButtons&MouseButtons.Left)==0)LayoutCards(false,0);
                        };
                    }
                    resizeTimer.Start();
                }else LayoutCards(false,0);
            }
            int Paragraph(Graphics g,string text,int y,Font font,string kind)
            {
                if(String.IsNullOrWhiteSpace(text))return y;
                bool stack=kind!=null && ContentWidth<P(150);
                int extra=kind==null || stack?0:P(49);
                int width=ContentWidth-extra;
                int height=TextRenderer.MeasureText(text,font,new Size(width,Int32.MaxValue),Wrap).Height;
                int body=stack?y+P(26):y;
                if(g!=null){
                    if(kind!=null){
                        bool action=kind=="行动",screen=kind=="画面";
                        Art.Box(g,action?Art.H("E8ECFC"):screen?Art.H("EAF1F9"):Art.Pale,TextLeft,y,P(41),P(21),P(6));
                        Art.Label(g,kind,P(12),action?Art.Periwinkle:screen?Art.H("215C99"):Art.Teal,TextLeft,y,P(41),P(21),true,true);
                    }
                    TextRenderer.DrawText(g,text,font,new Rectangle(TextLeft+extra,body,width,height),Art.Ink,Wrap);
                }
                return body+Math.Max(height,P(21))+P(8);
            }
            int Shot(Graphics g,Note note,Picture picture,int y)
            {
                int left=TextLeft,width=ContentWidth;
                bool stack=width<P(204);
                int heading=stack && !String.IsNullOrWhiteSpace(picture.title)?
                    TextRenderer.MeasureText(picture.title,normal,new Size(width,Int32.MaxValue),Wrap).Height+P(4):0;
                var rect=new Rectangle(left,y+P(39)+heading,width,width*9/16);
                if(g==null){
                    // Store the horizontal hit target relative to the centered
                    // column, which may move without changing the measured width.
                    note.links.Add(Tuple.Create(new Rectangle(0,y,width,rect.Bottom-y),picture));
                }else if(rect.Bottom>0 && y<Height){
                    using(var separator=new Pen(Art.Line))g.DrawLine(separator,left,y,left+width,y);
                    Art.Label(g,picture.clock,P(12),Art.Muted,left,y+P(7),P(70),P(24),false,false,"Consolas");
                    if(!stack)Art.Label(g,picture.title,P(13),Art.Ink,left+P(70),y+P(7),width-P(121),P(24),true);
                    else if(heading>0)TextRenderer.DrawText(g,picture.title,normal,new Rectangle(left,y+P(33),width,heading),Art.Ink,Wrap);
                    var image=Thumbnail(picture.id);
                    Art.Box(g,Art.Paper,rect.Left,rect.Top,width,rect.Height,P(6),Art.Line);
                    if(image!=null){
                        Art.Label(g,"放大 ↗",P(12),Art.Teal,rect.Right-P(50),y+P(7),P(50),P(24),true,true);
                        double fit=Math.Min((double)rect.Width/image.Width,(double)rect.Height/image.Height);
                        int w=Math.Max(1,(int)Math.Round(image.Width*fit)),h=Math.Max(1,(int)Math.Round(image.Height*fit));
                        int x=rect.Left+(rect.Width-w)/2,t=rect.Top+(rect.Height-h)/2;
                        if(w==image.Width && h==image.Height)g.DrawImageUnscaled(image,x,t);
                        else{
                            var old=g.InterpolationMode;
                            g.InterpolationMode=System.Drawing.Drawing2D.InterpolationMode.HighQualityBilinear;
                            g.DrawImage(image,new Rectangle(x,t,w,h));
                            g.InterpolationMode=old;
                        }
                        using(var border=new Pen(Art.Line))g.DrawRectangle(border,rect);
                    }else Art.Label(g,"画面暂不可用",P(13),Art.Muted,left,rect.Top,width,rect.Height,false,true);
                }
                y=Paragraph(g,picture.caption,rect.Bottom+P(10),normal,"画面");
                return Paragraph(g,picture.discussion,y,normal,"发言")+P(4);
            }
            int Card(Graphics g,Note note,int top)
            {
                int y=top+P(39);
                y=Paragraph(g,note.title,y,bold,null);
                y=Paragraph(g,note.summary,y,normal,null);
                if(note.decisions!=null)foreach(string d in note.decisions)y=Paragraph(g,d,y,normal,"决定");
                if(note.actions!=null)foreach(string a in note.actions)y=Paragraph(g,a,y,normal,"行动");
                if(session!=null)foreach(var picture in Screens(note))y=Shot(g,note,picture,y+P(4));
                return y-top+P(8);
            }
            int CardAt(int y)
            {
                int index=tops.BinarySearch(y);
                return index>=0?index:~index-1;
            }
            Picture Hit(Point point)
            {
                point.Y-=AutoScrollPosition.Y;
                int i=CardAt(point.Y);
                if(i<0)return null;
                point.X-=TextLeft;
                point.Y-=tops[i];
                foreach(var link in notes[notes.Count-1-i].links)if(link.Item1.Contains(point))return link.Item2;
                return null;
            }
            protected override void OnMouseMove(MouseEventArgs e)
            {
                base.OnMouseMove(e);
                var picture=Hit(e.Location);
                Cursor=picture!=null && thumbs.ContainsKey(picture.id)?Cursors.Hand:Cursors.Default;
            }
            protected override void OnMouseClick(MouseEventArgs e)
            {
                base.OnMouseClick(e);
                if(e.Button!=MouseButtons.Left)return;
                var picture=Hit(e.Location);
                if(picture==null)return;
                var image=Decode(session,picture.id,0);
                if(image==null)return;
                CloseViewer();
                viewer=new Enlargement(picture,image,Screen.FromControl(this).WorkingArea);
                viewer.Show(FindForm());
            }
            protected override void OnMouseDown(MouseEventArgs e){Focus();base.OnMouseDown(e);}
            protected override void OnMouseWheel(MouseEventArgs e)
            {
                if((ModifierKeys&Keys.Control)!=0 && ZoomRequested!=null){
                    var handled=e as HandledMouseEventArgs;
                    if(handled!=null)handled.Handled=true;
                    wheelDelta+=e.Delta;
                    int steps=wheelDelta/120;
                    wheelDelta%=120;
                    if(steps!=0)ZoomRequested(steps);
                    return;
                }
                wheelDelta=0;
                base.OnMouseWheel(e);
            }
            protected override void OnScroll(ScrollEventArgs e){base.OnScroll(e);Invalidate();}
            protected override void OnPaint(PaintEventArgs e)
            {
                var g=e.Graphics;
                Art.Quality(g,1);
                if(notes.Count==0){
                    float w=ClientSize.Width,h=ClientSize.Height;
                    float y=Math.Max(P(6),h*.39f-P(45));
                    Art.Logo(g,(w-P(38))/2,y,P(38));
                    string title=Phase=="manual"?"等待手动开始":Phase=="listening"?(session!=null?"正在整理图文纪要":"正在整理发言"):
                        Phase=="finishing" || Phase=="done"?"本场暂无实时要点":session!=null?"等待第一段录制完成":"等待第一段发言";
                    Art.Label(g,title,P(15),Art.Ink,0,y+P(48),w,P(25),true,true);
                    Art.Label(g,Phase=="manual"?"恢复连接后，请点击上方按钮。":session!=null?
                        "每录满 30 秒，结合发言和关键画面整理。":"有清晰发言后，分段显示摘要、决定和行动。",
                        P(12),Art.Muted,0,y+P(76),w,P(25),false,true);
                    return;
                }
                int offset=AutoScrollPosition.Y;
                for(int i=Math.Max(0,CardAt(-offset));i<tops.Count;i++){
                    int y=tops[i]+offset;
                    if(y>Height)break;
                    int h=(i+1<tops.Count?tops[i+1]:AutoScrollMinSize.Height)-tops[i]-P(12);
                    if(y+h<0)continue;
                    Note n=notes[notes.Count-1-i];
                    Art.Box(g,Art.White,CardLeft,y,CardWidth,h,P(13),Art.Line);
                    Art.Dot(g,i==0?Art.Teal:Art.Muted,TextLeft+P(3),y+P(21),P(3));
                    int timeWidth=ContentWidth-P(14);
                    int timeSize=Math.Max(1,Math.Min(P(13),timeWidth/13));
                    Art.Label(g,n.start+"  –  "+n.end,timeSize,i==0?Art.Teal:Art.Muted,
                        TextLeft+P(14),y+P(9),timeWidth,P(23),false,false,"Consolas");
                    Card(g,n,y);
                }
            }
            protected override void Dispose(bool disposing)
            {
                if(disposing){
                    if(resizeTimer!=null){resizeTimer.Dispose();resizeTimer=null;}
                    SetSource(null);normal.Dispose();bold.Dispose();
                }
                base.Dispose(disposing);
            }
        }
    }
}
