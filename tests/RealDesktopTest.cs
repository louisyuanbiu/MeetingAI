// Explicit, local display integration test. --layout reads geometry only.
// --record-cards briefly covers both displays and runs the installed recorder's
// video-only paths. No audio endpoints, meeting clients or summary workers.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Text;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class RealDesktopTest
{
    const BindingFlags Methods=BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic;
    static Type recorder;
    static readonly Stopwatch Lifetime=new Stopwatch();
    [DllImport("user32.dll")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr w,IntPtr after,int x,int y,int cx,int cy,uint flags);
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(Point p);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr window,out Edges rect);
    [StructLayout(LayoutKind.Sequential)] struct Edges {public int left,top,right,bottom;}
    [DllImport("user32.dll")] static extern IntPtr GetDC(IntPtr hwnd);
    [DllImport("user32.dll")] static extern int ReleaseDC(IntPtr hwnd,IntPtr dc);
    [DllImport("gdi32.dll")] static extern uint GetPixel(IntPtr dc,int x,int y);
    [DllImport("dwmapi.dll")] static extern int DwmFlush();
    [DllImport("wtsapi32.dll",CharSet=CharSet.Unicode)] static extern bool WTSQuerySessionInformation(
        IntPtr server,int session,int info,out IntPtr buffer,out int bytes);
    [DllImport("wtsapi32.dll")] static extern void WTSFreeMemory(IntPtr buffer);
    // WTSINFOEXW level 1, x64. Check the current session only. No desktop switch.
    static bool Unlocked()
    {
        int bytes; IntPtr data;
        if(!Environment.Is64BitProcess || !WTSQuerySessionInformation(IntPtr.Zero,-1,25,out data,out bytes))return false;
        try{
            using(var self=Process.GetCurrentProcess())
                return bytes>=20 && Marshal.ReadInt32(data,0)==1 && Marshal.ReadInt32(data,8)==self.SessionId &&
                    Marshal.ReadInt32(data,12)==0 && Marshal.ReadInt32(data,16)==1;
        }finally{WTSFreeMemory(data);}
    }

    static object NewRecorder(string folder,Screen screen)
    {
        if(screen==null)return recorder.GetMethod("ForDesktop",BindingFlags.Static|BindingFlags.NonPublic)
            .Invoke(null,new object[]{folder,null});
        return recorder.GetConstructor(new[]{typeof(string),typeof(Screen),typeof(Action<string>)})
            .Invoke(new object[]{folder,screen,null});
    }
    static Dictionary<string,Rectangle> Physical(string folder,Screen screen)
    {
        using(var reader=(IDisposable)NewRecorder(folder,screen))
            return (Dictionary<string,Rectangle>)recorder.GetMethod("Screens",Methods).Invoke(reader,null);
    }
    sealed class Display
    {
        public int id,x,y,width,height;
        public bool primary;
        [ScriptIgnore] public Screen screen;
        [ScriptIgnore] public Rectangle area;
        public Display(Screen s,string folder)
        {
            screen=s;
            id=Int32.Parse(Regex.Match(s.DeviceName,@"\d+$").Value,CultureInfo.InvariantCulture);
            primary=s.Primary;
            area=Physical(folder,s).Single().Value;
            x=area.Left;y=area.Top;width=area.Width;height=area.Height;
        }
    }
    sealed class Card : Form
    {
        internal readonly Display D;
        internal int selected=-1;
        internal double seconds;
        protected override bool ShowWithoutActivation {get{return true;}}
        protected override CreateParams CreateParams {get{
            var cp=base.CreateParams;
            cp.ExStyle|=0x08000080; // no activation, tool window
            return cp;
        }}
        public Card(Display display)
        {
            D=display;
            FormBorderStyle=FormBorderStyle.None;
            StartPosition=FormStartPosition.Manual;
            AutoScaleMode=AutoScaleMode.None;
            ShowInTaskbar=false;
            DoubleBuffered=true;
            TopMost=true;
            BackColor=D.id==1?Color.FromArgb(22,73,197):Color.FromArgb(228,98,24);
            Bounds=D.area;
            Text="MeetingAI display test "+D.id;
        }
        internal void Place()
        {
            if(!Visible)Show();
            if(!SetWindowPos(Handle,new IntPtr(-1),D.x,D.y,D.width,D.height,0x0010|0x0040))
                throw new Exception("Could not position the test card");
            Refresh();
        }
        internal void Verify()
        {
            if(!Visible || Bounds!=D.area || ClientRectangle.Size!=D.area.Size)
                throw new Exception("Incorrect position for card "+D.id+" "+Bounds);
            // Verify the cards are on top before each recording, including the taskbar.
            foreach(double fx in new[]{.003,.1,.5,.9,.997})
            foreach(double fy in new[]{.003,.05,.5,.95,.997}){
                var p=new Point(D.x+(int)(D.width*fx),D.y+(int)(D.height*fy));
                if(WindowFromPoint(p)!=Handle)
                    throw new Exception("Card "+D.id+" covered at "+p);
            }
            var dc=GetDC(IntPtr.Zero);
            try{
                foreach(double x in new[]{.06,.94}){
                    var rgb=GetPixel(dc,D.x+(int)(D.width*x),D.y+D.height/2);
                    if(Math.Abs((int)(rgb&255)-BackColor.R)>8 || Math.Abs((int)((rgb>>8)&255)-BackColor.G)>8 ||
                        Math.Abs((int)((rgb>>16)&255)-BackColor.B)>8)
                        throw new Exception("Card "+D.id+" not rendered on display");
                }
            }finally{ReleaseDC(IntPtr.Zero,dc);}
        }
        internal void Probe()
        {
            Console.WriteLine("DISPLAY"+D.id+" "+Bounds+" visible="+Visible);
            var covers=new HashSet<IntPtr>();
            var dc=GetDC(IntPtr.Zero);
            try{
                foreach(double fy in new[]{.003,.035,.18,.5,.77,.963,.997}){
                    string report="";
                    foreach(double fx in new[]{.003,.04,.20,.50,.80,.96,.997}){
                        var p=new Point(D.x+(int)(D.width*fx),D.y+(int)(D.height*fy));
                        var rgb=GetPixel(dc,p.X,p.Y);
                        bool expected=Math.Abs((int)(rgb&255)-BackColor.R)<9 && Math.Abs((int)((rgb>>8)&255)-BackColor.G)<9 &&
                            Math.Abs((int)((rgb>>16)&255)-BackColor.B)<9;
                        var target=WindowFromPoint(p);
                        if(target!=Handle)covers.Add(target);
                        report+=" "+(target==Handle?"W":"-")+(expected?"C":"-");
                    }
                    Console.WriteLine(report);
                }
            }finally{ReleaseDC(IntPtr.Zero,dc);}
            foreach(var cover in covers){
                Edges rect;
                if(GetWindowRect(cover,out rect))
                    Console.WriteLine("Other surface at [{0},{1},{2},{3}]",rect.left,rect.top,rect.right,rect.bottom);
            }
        }
        static void Label(Graphics g,string text,float x,float y,float size,bool bold,StringAlignment a)
        {
            using(var font=new Font("Microsoft YaHei UI",size,bold?FontStyle.Bold:FontStyle.Regular,GraphicsUnit.Pixel))
            using(var fmt=new StringFormat{Alignment=a,LineAlignment=StringAlignment.Center,FormatFlags=StringFormatFlags.NoWrap})
                g.DrawString(text,font,Brushes.White,new PointF(x,y),fmt);
        }
        protected override void OnPaint(PaintEventArgs e)
        {
            var g=e.Graphics;
            int w=ClientSize.Width,h=ClientSize.Height;
            float em=Math.Min(h,w*.69f);
            g.TextRenderingHint=TextRenderingHint.AntiAliasGridFit;
            int inset=(int)Math.Round(.015*h);
            using(var pen=new Pen(Color.White,Math.Max(8,h*.005f)))
                g.DrawRectangle(pen,inset,inset,w-1-2*inset,h-1-2*inset);
            Label(g,"屏幕 "+D.id+(D.primary?"    主显示器":"    扩展显示器"),w*.061f,h*.095f,em*.036f,true,StringAlignment.Near);
            Label(g,D.width+" × "+D.height,w*.939f,h*.095f,em*.036f,false,StringAlignment.Far);
            Label(g,D.id.ToString("00"),w*.5f,h*.40f,em*.32f,true,StringAlignment.Center);
            string stage=selected<0?"双屏录制测试":selected==0?"整个桌面":selected==D.id?"仅录屏幕 "+D.id:"本屏不应出现在录像中";
            Label(g,stage,w*.5f,h*.64f,em*.063f,true,StringAlignment.Center);
            using(var brush=new SolidBrush(Color.FromArgb(40,255,255,255)))
                g.FillRectangle(brush,w*.10f,h*.82f,w*.8f,h*.05f);
            double phase=(seconds/2.8+(D.id==2?.34:0))%1;
            g.FillRectangle(Brushes.White,w*.10f,h*.82f,w*.8f*(float)phase,h*.05f);
            Label(g,"会议录音笔    /    画面实测    ·    自动结束    ·    不采集声音",w*.1f,h*.923f,em*.025f,false,StringAlignment.Near);
            Label(g,seconds.ToString("00.0",CultureInfo.InvariantCulture)+" s",w*.9f,h*.923f,em*.029f,true,StringAlignment.Far);
        }
    }
    static void Pump(List<Card> cards,Stopwatch clock,int ms)
    {
        long end=clock.ElapsedMilliseconds+ms;
        do{
            Application.DoEvents();
            if(Lifetime.Elapsed.TotalSeconds>26)throw new TimeoutException("Timed out during display check");
            foreach(var card in cards){card.seconds=clock.Elapsed.TotalSeconds;card.Refresh();}
            DwmFlush();
            Thread.Sleep(68);
        }while(clock.ElapsedMilliseconds<end);
    }
    static void Record(List<Card> cards,string folder,Display target)
    {
        if(!Unlocked())throw new Exception("Windows 已锁屏或桌面未激活。");
        int id=target==null?0:target.id;
        foreach(var card in cards)card.selected=id;
        var clock=Stopwatch.StartNew();
        Pump(cards,clock,270);
        foreach(var card in cards)card.Verify();
        using(var capture=(IDisposable)NewRecorder(folder,target==null?null:target.screen)){
            try{
                recorder.GetMethod("Start").Invoke(capture,null);
                Pump(cards,clock,3270);
            }finally{
                recorder.GetMethod("Stop").Invoke(capture,null);
            }
            string error=(string)recorder.GetProperty("Error").GetValue(capture,null);
            if(!String.IsNullOrEmpty(error))throw new Exception(error);
            foreach(var card in cards)card.Verify();
            Console.WriteLine("Captured "+Path.GetFileName(folder)+"  "+new FileInfo(Path.Combine(folder,"screen.mkv")).Length+" bytes");
        }
    }
    [STAThread]
    static int Main(string[] args)
    {
        Console.OutputEncoding=new UTF8Encoding(false);
        try{
            if(args.Length!=1 || (args[0]!="--layout" && args[0]!="--record-cards" && args[0]!="--probe"))
                throw new Exception("Use --layout or --record-cards");
            var tests=AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
            if(Path.GetFileName(tests)!="tests")throw new Exception("Compile under tests/");
            string path=Path.Combine(Directory.GetParent(tests).FullName,"bin","MeetingAI.exe");
            recorder=Assembly.LoadFrom(path).GetType("MeetingAI.ScreenRecorder",true);
            if(SetThreadDpiAwarenessContext(new IntPtr(-4))==IntPtr.Zero)throw new Exception("Per-monitor DPI unavailable");
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            var monitors=Screen.AllScreens.Select(x=>new Display(x,tests)).OrderBy(x=>x.id).ToArray();
            var layout=Physical(tests,null);
            var runs=new[]{"desktop","display1","display2"}.Select(k=>new{id=k,folder=k}).ToArray();
            string json=new JavaScriptSerializer().Serialize(new{monitors,runs});
            Console.WriteLine(json);
            if(args[0]=="--layout")return 0;
            if(!Unlocked())throw new Exception("Windows 已锁屏或桌面未激活，请解锁后重试。没有启动录制。");
            if(monitors.Length!=2 || monitors[0].id!=1 || monitors[1].id!=2 || layout.Count!=2 ||
               monitors[0].area.IntersectsWith(monitors[1].area) || monitors.Any(s=>!layout.ContainsValue(s.area)))
                throw new Exception("Expected two distinct, extended displays");
            var dest=Path.Combine(tests,"real-desktop-"+DateTime.Now.ToString("yyyyMMdd-HHmmss-fff"));
            if(args[0]=="--record-cards"){
                if(Directory.Exists(dest))throw new Exception("Duplicate result directory");
                Directory.CreateDirectory(dest);
                Console.WriteLine("Output "+dest);
                File.WriteAllText(Path.Combine(dest,"layout.json"),json,new UTF8Encoding(false));
            }
            var cards=new List<Card>();
            Lifetime.Start();
            using(var watchdog=new System.Threading.Timer(delegate{Environment.Exit(3);},null,31000,Timeout.Infinite))
            try{
                foreach(var d in monitors){var card=new Card(d);cards.Add(card);card.Place();}
                Pump(cards,Lifetime,450);
                foreach(var card in cards)card.Place();
                DwmFlush();
                if(args[0]=="--probe"){foreach(var c in cards)c.Probe();return 0;}
                for(int i=0;i<runs.Length;i++)
                    Record(cards,Directory.CreateDirectory(Path.Combine(dest,runs[i].folder)).FullName,i==0?null:monitors[i-1]);
            }finally{
                foreach(var card in cards)card.Dispose();
            }
            Console.WriteLine("Cards removed, elapsed "+Lifetime.Elapsed.TotalSeconds.ToString("0.00")+" s");
            return 0;
        }catch(Exception ex){
            Console.Error.WriteLine(ex.GetBaseException().Message);
            return 1;
        }
    }
}
