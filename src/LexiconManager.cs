using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace MeetingAI
{
    // Only the learning service owns the vocabulary. The optional manager
    // never reads meeting folders or writes configuration files itself.
    internal sealed class Lexicon
    {
        internal sealed class Entry
        {
            internal string Id, Term, Kind, State, Evidence, Last;
            internal int Meetings;
            internal bool Matches(string state, string query)
            {
                return (state=="" || state==State) &&
                    (query=="" || Term.IndexOf(query,StringComparison.OrdinalIgnoreCase)>=0 ||
                     Kind.IndexOf(query,StringComparison.OrdinalIgnoreCase)>=0 ||
                     Evidence.IndexOf(query,StringComparison.OrdinalIgnoreCase)>=0);
            }
        }

        internal readonly List<Entry> Items=new List<Entry>();
        internal bool Enabled;
        static bool ValidId(string id) {return id!=null && Regex.IsMatch(id,@"\A[0-9a-f]{16}\z");}

        internal static string Command(string action, string id)
        {
            switch(action){
                case "list":case "enable":case "disable":
                    if(id==null)return action;
                    break;
                case "approve":case "block":case "restore":
                    if(ValidId(id))return action+" "+id;
                    break;
            }
            throw new ArgumentException("无效的词库操作。");
        }

        internal static Lexicon Parse(string json)
        {
            var parser=new JavaScriptSerializer{MaxJsonLength=16*1024*1024,RecursionLimit=8};
            var root=parser.DeserializeObject(json) as Dictionary<string,object>;
            if(root==null || !(root["enabled"] is bool) || !(root["items"] is object[]))
                throw new InvalidDataException();
            var snapshot=new Lexicon{Enabled=(bool)root["enabled"]};
            var ids=new HashSet<string>();
            foreach(var value in (object[])root["items"]){
                var row=value as Dictionary<string,object>;
                if(row==null)throw new InvalidDataException();
                var item=new Entry{
                    Id=row["id"] as string, Term=row["term"] as string, Kind=row["kind"] as string,
                    State=row["state"] as string, Meetings=(int)row["meetings"],
                    Evidence=row["evidence"] as string, Last=row["last"] as string
                };
                if(!ValidId(item.Id) || !ids.Add(item.Id) || String.IsNullOrWhiteSpace(item.Term) ||
                   item.Kind==null || item.Evidence==null || item.Last==null || item.Meetings<0 ||
                   (item.State!="active" && item.State!="pending" && item.State!="blocked"))
                    throw new InvalidDataException();
                snapshot.Items.Add(item);
            }
            return snapshot;
        }

        internal void Verify(string action,string id)
        {
            if(action=="list")return;
            if(action=="enable" || action=="disable"){
                if(Enabled==(action=="enable"))return;
            }else{
                string expected=action=="approve"?"active":action=="block"?"blocked":"pending";
                if(Items.Any(e=>e.Id==id && e.State==expected))return;
            }
            throw new InvalidDataException();
        }

        internal static Lexicon Execute(string action,string id)
        {
            string command=Command(action,id);
            string root=Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,".."));
            string python=Path.Combine(root,"runtime","python.exe");
            if(!File.Exists(python) || !File.Exists(Path.Combine(root,"src","learning.py")))
                throw new FileNotFoundException();
            // The executable and script are fixed. No display text or user
            // input reaches the command line, and no command shell is used.
            var info=new ProcessStartInfo {
                FileName=python,WorkingDirectory=root,Arguments="-I -X utf8 src/learning.py "+command,
                UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,
                StandardOutputEncoding=new UTF8Encoding(false,true),RedirectStandardError=true
            };
            using(var process=Process.Start(info)){
                var output=process.StandardOutput.ReadToEndAsync();
                var errors=process.StandardError.ReadToEndAsync();
                if(!process.WaitForExit(20000)){
                    try{process.Kill();}catch(Exception){}
                    throw new TimeoutException();
                }
                if(!Task.WaitAll(new Task[]{output,errors},3000))throw new TimeoutException();
                if(process.ExitCode!=0)throw new IOException();
                var result=Parse(output.Result);
                result.Verify(action,id);
                return result;
            }
        }

        // This check creates no windows, never calls the Python service and
        // uses fabricated entries only.
        internal static void Check()
        {
            const string id="1234567890abcdef";
            const string sample=@"{""enabled"":true,""items"":[{""id"":""1234567890abcdef"",""term"":""dma_core"",
                ""kind"":""模块"",""state"":""pending"",""meetings"":2,""evidence"":""发言与画面"",""last"":""2026-12-28""}]}";
            var list=Parse(sample);
            var entry=list.Items.Single();
            if(!entry.Matches("pending","DMA") || !entry.Matches("","画面") || !entry.Matches("","模块") ||
                entry.Matches("blocked","") || entry.Matches("","no-match"))throw new Exception();
            list.Verify("enable",null);
            list.Verify("restore",id);
            Parse(sample.Replace("pending","active")).Verify("approve",id);
            Parse(sample.Replace("pending","blocked")).Verify("block",id);
            Parse(@"{""enabled"":false,""items"":[]}").Verify("disable",null);
            foreach(string key in new[]{"list","enable","disable"})
                if(Command(key,null)!=key)throw new Exception();
            foreach(string key in new[]{"approve","block","restore"})
                if(Command(key,id)!=key+" "+id)throw new Exception();
            foreach(Action invalid in new Action[]{
                ()=>Command("other",null),()=>Command("list",id),()=>Command("block",null),
                ()=>Command("approve",id+"\n"),()=>Command("restore",id+" disable"),
                ()=>Command("block",id.ToUpperInvariant()),()=>Parse(sample.Replace("pending","unknown")),
                ()=>Parse(sample.Replace(id,id+"!")),()=>list.Verify("approve",id)}){
                try{invalid();}
                catch(ArgumentException){continue;}
                catch(InvalidDataException){continue;}
                throw new Exception();
            }
        }
    }

    internal sealed class LexiconManager : Form
    {
        static readonly string[] States={"","active","pending","blocked"};
        static readonly string[] Names={"全部","已启用","候选","已停用"};
        readonly int[] counts=new int[4];
        readonly Tile[] tabs=new Tile[4];
        readonly TextBox query=new TextBox();
        readonly DataGridView table=new DataGridView();
        readonly Label empty=new Label();
        readonly Tile learning, refresh, primary, block;
        readonly float scale;
        readonly Font body;
        Lexicon snapshot;
        List<Lexicon.Entry> rows=new List<Lexicon.Entry>();
        bool busy, saving, changing, failed;
        int filter;
        string notice="正在读取本机词库…";

        int Px(float value){return (int)Math.Round(value*scale);}
        Lexicon.Entry Selected {
            get {
                if(table.SelectedRows.Count!=1)return null;
                int index=table.SelectedRows[0].Index;
                return index>=0 && index<rows.Count?rows[index]:null;
            }
        }
        bool Ready {get{return snapshot!=null && !busy && !failed;}}
        const AnchorStyles RightTop=AnchorStyles.Top|AnchorStyles.Right;
        const AnchorStyles RightBottom=AnchorStyles.Bottom|AnchorStyles.Right;
        const AnchorStyles Stretch=AnchorStyles.Top|AnchorStyles.Bottom|AnchorStyles.Left|AnchorStyles.Right;

        LexiconManager()
        {
            Text="会议词库  ·  会议录音笔";
            Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            StartPosition=FormStartPosition.CenterScreen;
            BackColor=Art.Paper;
            AutoScaleMode=AutoScaleMode.None;
            DoubleBuffered=true;
            ResizeRedraw=true;
            var area=Screen.FromControl(this).WorkingArea;
            using(var g=CreateGraphics())
                scale=Math.Min(g.DpiX/96f,Math.Min((area.Width-48)/806f,(area.Height-85)/452f));
            int w=Math.Min(964,(int)((area.Width-48)/scale));
            int h=Math.Min(654,(int)((area.Height-85)/scale));
            ClientSize=new Size(Px(w),Px(h));
            MinimumSize=SizeFromClientSize(new Size(Px(802),Px(448)));
            body=new Font("Microsoft YaHei UI",Px(14),FontStyle.Regular,GraphicsUnit.Pixel);
            Font=body;

            learning=new Tile(this,scale,w-277,21,147,42,"自动学习",PaintLearning,ToggleLearning);
            learning.Anchor=RightTop;
            learning.BackColor=Color.White;
            refresh=new Tile(this,scale,w-118,21,96,42,"刷新",delegate(Graphics g,bool hover){
                PaintAction(g,hover,96,busy?"请稍候":"刷新",Art.White,busy?Art.Muted:Art.Teal);
            },delegate{LoadList("list",null);});
            refresh.Anchor=RightTop;
            refresh.BackColor=Color.White;
            for(int i=0;i<tabs.Length;i++){
                int n=i;
                tabs[n]=new Tile(this,scale,21+n*112,102,108,38,Names[n],delegate(Graphics g,bool hover){
                    bool selected=filter==n;
                    if(selected || hover)Art.Box(g,selected?Art.Teal:Art.Pale,1,1,106,36,8);
                    Art.Label(g,Names[n]+"  "+counts[n],13,selected?Color.White:Art.Ink,2,0,104,38,true,true);
                },delegate{
                    filter=n;
                    ApplyFilter(null);
                });
            }
            query.AccessibleName="搜索词条、类别或来源";
            query.Anchor=RightTop;
            query.BorderStyle=BorderStyle.None;
            query.ForeColor=Art.Ink;
            query.SetBounds(Px(w-232),Px(121)-query.PreferredHeight/2,Px(196),query.PreferredHeight);
            query.TextChanged+=delegate{ApplyFilter(null);};
            query.GotFocus+=delegate{Invalidate();};
            query.LostFocus+=delegate{Invalidate();};
            query.KeyDown+=delegate(object s,KeyEventArgs e){
                if(e.KeyCode==Keys.Escape){query.Clear();e.SuppressKeyPress=true;}
            };
            Controls.Add(query);
            ConfigureTable(w,h);
            primary=new Tile(this,scale,w-314,h-64,124,42,"启用候选",delegate(Graphics g,bool hover){
                PaintAction(g,hover,124,primary.AccessibleName,primary.Enabled?Art.Teal:Art.Line,
                    primary.Enabled?Art.White:Art.Muted);
            },ApproveOrRestore);
            primary.Anchor=RightBottom;
            block=new Tile(this,scale,w-178,h-64,156,42,"停用并阻止再学",delegate(Graphics g,bool hover){
                PaintAction(g,hover,156,"停用并阻止再学",Art.White,block.Enabled?Art.Coral:Art.Muted);
            },Block);
            block.Anchor=RightBottom;
            UpdateActions();
            Shown+=delegate{LoadList("list",null);};
            FormClosing+=delegate(object s,FormClosingEventArgs e){
                if(saving && e.CloseReason==CloseReason.UserClosing){
                    e.Cancel=true;
                    notice="正在保存，请稍后关闭。";
                    Invalidate();
                }
            };
        }

        void ConfigureTable(int w,int h)
        {
            table.AccessibleName="会议词条";
            table.SetBounds(Px(22),Px(154),Px(w-44),Px(h-240));
            table.Anchor=Stretch;
            table.BackgroundColor=Color.White;
            table.BorderStyle=BorderStyle.None;
            table.EnableHeadersVisualStyles=false;
            table.ColumnHeadersDefaultCellStyle=new DataGridViewCellStyle {
                BackColor=Art.Pale, ForeColor=Art.Teal, SelectionBackColor=Art.Pale,
                SelectionForeColor=Art.Teal, Padding=new Padding(Px(10),0,0,0), Font=body
            };
            table.ColumnHeadersHeightSizeMode=DataGridViewColumnHeadersHeightSizeMode.DisableResizing;
            table.ColumnHeadersHeight=Px(40);
            table.ColumnHeadersBorderStyle=DataGridViewHeaderBorderStyle.None;
            table.DefaultCellStyle=new DataGridViewCellStyle {
                BackColor=Color.White,ForeColor=Art.Ink,SelectionBackColor=Art.H("DCF0EB"),
                SelectionForeColor=Art.Ink,Padding=new Padding(Px(10),0,0,0),Font=body
            };
            table.RowTemplate.Height=Px(42);
            table.RowHeadersVisible=false;
            table.CellBorderStyle=DataGridViewCellBorderStyle.SingleHorizontal;
            table.GridColor=Art.Line;
            table.ReadOnly=true;
            table.MultiSelect=false;
            table.SelectionMode=DataGridViewSelectionMode.FullRowSelect;
            table.AllowUserToAddRows=table.AllowUserToDeleteRows=table.AllowUserToResizeRows=false;
            table.ClipboardCopyMode=DataGridViewClipboardCopyMode.Disable;
            table.VirtualMode=true;
            string[] headers={"词条","类别","状态","会议数","学习来源","最近出现"};
            int[] widths={195,103,95,86,135,125};
            for(int i=0;i<headers.Length;i++){
                table.Columns.Add(new DataGridViewTextBoxColumn {
                    HeaderText=headers[i],SortMode=DataGridViewColumnSortMode.NotSortable,
                    Width=Px(widths[i]),MinimumWidth=Px(62),
                    AutoSizeMode=i==0?DataGridViewAutoSizeColumnMode.Fill:DataGridViewAutoSizeColumnMode.None
                });
            }
            table.CellValueNeeded+=delegate(object s,DataGridViewCellValueEventArgs e){
                if(e.RowIndex<0 || e.RowIndex>=rows.Count)return;
                var row=rows[e.RowIndex];
                switch(e.ColumnIndex){
                    case 0:e.Value=row.Term;break;
                    case 1:e.Value=row.Kind;break;
                    case 2:e.Value=Names[Array.IndexOf(States,row.State)];break;
                    case 3:e.Value=row.Meetings;break;
                    case 4:e.Value=row.Evidence;break;
                    case 5:e.Value=row.Last;break;
                }
            };
            table.CellFormatting+=delegate(object s,DataGridViewCellFormattingEventArgs e){
                if(e.ColumnIndex!=2 || e.RowIndex<0 || e.RowIndex>=rows.Count)return;
                string state=rows[e.RowIndex].State;
                e.CellStyle.SelectionForeColor=e.CellStyle.ForeColor=state=="active"?Art.Teal:
                    state=="blocked"?Art.Coral:Art.H("8B5609");
            };
            table.SelectionChanged+=delegate{if(!changing)UpdateActions();};
            Controls.Add(table);
            empty.SetBounds(Px(22),Px(194),Px(w-44),Px(h-280));
            empty.TextAlign=ContentAlignment.MiddleCenter;
            empty.ForeColor=Art.Muted;
            empty.BackColor=Color.White;
            empty.Anchor=Stretch;
            empty.Text="正在读取本机词库…";
            Controls.Add(empty);
            empty.BringToFront();
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            if(scale<=0)return;
            var g=e.Graphics;
            Art.Quality(g,scale);
            float w=ClientSize.Width/scale,h=ClientSize.Height/scale;
            Art.Box(g,Art.White,0,0,w,84,0.5f);
            Art.Logo(g,22,22,40);
            Art.Label(g,"会议词库",21,Art.Ink,76,12,w-365,30,true);
            Art.Label(g,"关闭自动学习后不再新增记录，已启用的词仍用于本机校对。",13,Art.Muted,76,42,w-365,25);
            Art.Box(g,Art.White,w-302,102,280,38,8,query.Focused?Art.Teal:Art.Line);
            Art.Label(g,"搜索",13,Art.Muted,w-289,102,49,38);
            Art.Box(g,Art.White,21,153,w-42,h-238,3,Art.Line);
            var item=Selected;
            string hint=item==null?"选择词条即可管理。日常自动学习无需打开此窗口。":
                item.State=="blocked"?"恢复后只回到候选，旧记录不会自动启用该词。":
                item.State=="active"?"已用于本机校对。停用后将阻止自动重新采用。":
                "启用后用于本机校对。停用后将阻止自动采用。";
            Art.Label(g,notice,14,failed?Art.Coral:Art.Ink,22,h-70,w-352,25,true);
            Art.Label(g,failed?"请先刷新词库，核实当前状态后再操作。":hint,13,Art.Muted,22,h-45,w-352,25);
        }

        void PaintAction(Graphics g,bool hover,int width,string text,Color fill,Color ink)
        {
            if(hover)fill=fill==Art.Teal?Art.H("006451"):ink==Art.Coral?Art.H("FFF0F0"):Art.Pale;
            Art.Box(g,fill,1,1,width-2,40,9,fill==Art.White?Art.Line:fill);
            Art.Label(g,text,14,ink,1,1,width-2,40,true,true);
        }

        void PaintLearning(Graphics g,bool hover)
        {
            bool known=snapshot!=null && !failed;
            bool on=known && snapshot.Enabled;
            Art.Label(g,"自动学习",14,Art.Ink,3,0,75,42,true);
            Art.Box(g,on?Art.Teal:Art.H("899A9C"),80,9,62,24,12);
            Art.Dot(g,Color.White,on?130:92,21,8.5f);
            Art.Label(g,!known?"—":on?"开":"关",12,Art.White,on?85:105,9,32,24,true,true);
        }

        void ApplyFilter(string keep)
        {
            changing=true;
            try{
                string queryText=query.Text.Trim();
                table.CurrentCell=null;
                table.ClearSelection();
                rows=snapshot==null?new List<Lexicon.Entry>():
                    snapshot.Items.Where(e=>e.Matches(States[filter],queryText)).ToList();
                table.RowCount=rows.Count;
                table.CurrentCell=null;
                table.ClearSelection();
                int index=keep==null?-1:rows.FindIndex(e=>e.Id==keep);
                if(index>=0)table.CurrentCell=table.Rows[index].Cells[0];
                if(rows.Count>0 && index<0)table.FirstDisplayedScrollingRowIndex=0;
                table.Invalidate();
                empty.Visible=rows.Count==0;
                empty.Text=failed?"词库读取失败，请点击刷新。":snapshot==null?"正在读取本机词库…":
                    snapshot.Items.Count==0?"词库暂无记录。开启自动学习后，会议中发现的术语会出现在这里。":
                    "没有匹配的词条，请更换搜索词或状态。";
                for(int i=0;i<tabs.Length;i++)tabs[i].Invalidate();
            }finally{changing=false;}
            UpdateActions();
        }

        void UpdateActions()
        {
            var item=Selected;
            bool blocked=item!=null && item.State=="blocked";
            primary.AccessibleName=blocked?"恢复为候选":"启用候选";
            primary.Enabled=Ready && item!=null && item.State!="active";
            block.Enabled=Ready && item!=null && !blocked;
            learning.Enabled=Ready;
            learning.AccessibleName=!Ready?"自动学习":snapshot.Enabled?"自动学习已开启，点击关闭":"自动学习已关闭，点击开启";
            refresh.Enabled=!busy;
            primary.Invalidate();block.Invalidate();learning.Invalidate();
            Invalidate();
        }

        void ToggleLearning()
        {
            if(Ready)LoadList(snapshot.Enabled?"disable":"enable",null);
        }
        void ApproveOrRestore()
        {
            var item=Selected;
            if(!Ready || item==null || item.State=="active")return;
            LoadList(item.State=="blocked"?"restore":"approve",item.Id);
        }
        void Block()
        {
            var item=Selected;
            if(!Ready || item==null || item.State=="blocked")return;
            if(MessageBox.Show(this,"停用“"+item.Term+"”并阻止今后自动采用？\n可在“已停用”中恢复为候选。",
                "停用词条",MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)==DialogResult.Yes)
                LoadList("block",item.Id);
        }

        async void LoadList(string action,string id)
        {
            if(busy || (action!="list" && !Ready))return;
            var selected=Selected;
            busy=true;saving=action!="list";
            notice=saving?"正在保存更改…":"正在刷新词库…";
            UpdateActions();
            try{
                var result=await Task.Run(()=>Lexicon.Execute(action,id));
                if(IsDisposed || Disposing)return;
                snapshot=result;
                failed=false;
                counts[0]=snapshot.Items.Count;
                for(int i=1;i<counts.Length;i++)counts[i]=snapshot.Items.Count(e=>e.State==States[i]);
                switch(action){
                    case "enable":notice="已开启自动学习";break;
                    case "disable":notice="已关闭自动学习，已启用词条继续生效";break;
                    case "approve":notice="词条已启用";break;
                    case "block":notice="已停用，今后不会自动采用";break;
                    case "restore":notice="已恢复为候选，旧记录不会自动启用该词";break;
                    default:notice="本机词库共 "+counts[0]+" 条";break;
                }
            }catch(Exception ex){
                if(IsDisposed || Disposing)return;
                failed=true;
                snapshot=null;
                Array.Clear(counts,0,counts.Length);
                notice=ex is FileNotFoundException?"找不到本机词库组件，请检查安装目录。":
                    saving?"未能确认保存结果，请勿重复提交。":
                    ex is TimeoutException?"读取词库超时，请稍后再试。":"无法读取词库，请检查本机词库数据。";
            }finally{
                busy=saving=false;
                if(!IsDisposed && !Disposing)ApplyFilter(selected==null?null:selected.Id);
            }
        }

        protected override void Dispose(bool disposing)
        {
            base.Dispose(disposing);
            if(disposing && body!=null)body.Dispose();
        }

        [STAThread]
        static int Main(string[] args)
        {
            if(args.Length!=0){
                if(args.Length==1 && args[0]=="/check-service"){
                    try{Lexicon.Execute("list",null);return 0;}
                    catch(Exception){return 1;}
                }
                if(args.Length!=1 || args[0]!="/check")return 2;
                try{Lexicon.Check();return 0;}
                catch(Exception){return 1;}
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            try{
                using(var main=new LexiconManager())Application.Run(main);
                return 0;
            }catch(Exception){
                MessageBox.Show("词库管理工具未能正常运行，请重新打开并刷新。","会议词库",MessageBoxButtons.OK,MessageBoxIcon.Error);
                return 1;
            }
        }
    }
}
