using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;

namespace MeetingAI
{
    // Labels are transient UI text. A selected target is bound to a particular
    // HWND, window class, thread and process lifetime, never to a title or rect.
    internal sealed class ZoomWindow
    {
        internal readonly IntPtr Handle;
        internal readonly int ProcessId;
        internal readonly string Title, Label, App;
        readonly Dictionary<int,long> controlHosts;
        readonly string windowClass;
        readonly uint threadId;
        readonly long creation;
        readonly bool meeting;
        internal bool IsMeeting { get { return meeting; } }
        internal bool Minimized { get { return IsIconic(Handle); } }
        internal bool Hidden { get { return !IsWindowVisible(Handle) || (App=="window" && Cloaked(Handle)); } }

        delegate bool Visitor(IntPtr hwnd, IntPtr param);
        [StructLayout(LayoutKind.Sequential)]
        struct Rect { internal int Left, Top, Right, Bottom; }

        [DllImport("user32.dll")] static extern bool EnumWindows(Visitor visit, IntPtr param);
        [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out int pid);
        [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
        [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hwnd);
        [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr hwnd, out Rect rect);
        [DllImport("user32.dll")] static extern IntPtr GetShellWindow();
        [DllImport("user32.dll", EntryPoint="GetWindowLongW")] static extern int GetWindowLong(IntPtr hwnd, int index);
        [DllImport("user32.dll", CharSet=CharSet.Unicode)]
        static extern int GetClassName(IntPtr hwnd, StringBuilder name, int size);
        [DllImport("user32.dll", CharSet=CharSet.Unicode)]
        static extern int GetWindowText(IntPtr hwnd, StringBuilder title, int size);
        [DllImport("dwmapi.dll")]
        static extern int DwmGetWindowAttribute(IntPtr hwnd, int attribute, out int value, int size);
        internal static long Created(int pid) {return MeetingProcesses.Created(pid);}

        static string ClassName(IntPtr hwnd)
        {
            var text=new StringBuilder(256);
            return GetClassName(hwnd,text,text.Capacity)>0?text.ToString():"";
        }

        static bool Cloaked(IntPtr hwnd)
        {
            int value;
            return DwmGetWindowAttribute(hwnd,14,out value,4)==0 && value!=0;
        }

        // A borderless slide show or canvas may not have a caption.
        static string Untitled(int pid)
        {
            try {
                using(var process=Process.GetProcessById(pid))
                    return process.ProcessName+"（无标题窗口）";
            } catch(ArgumentException){} catch(InvalidOperationException){}
              catch(System.ComponentModel.Win32Exception){}
            return "无标题应用窗口";
        }

        // Some accessibility providers run in a signed meeting helper. Keep
        // the verified snapshot, checking process lifetimes on each match.
        internal bool AllowsControlProcess(int pid)
        {
            long born;
            return controlHosts.TryGetValue(pid,out born) && born!=0 && Created(pid)==born;
        }

        ZoomWindow(IntPtr hwnd, int pid, uint thread, long born, int number, string app, MeetingProcesses processes)
        {
            App=app;
            Handle=hwnd;
            ProcessId=pid;
            threadId=thread;
            creation=born;
            string image="";
            controlHosts=new Dictionary<int,long>{{pid,born}};
            if(processes!=null){
                image=processes.Items[pid].Image;
                int root=processes.Root(pid);
                foreach(var item in processes.Items.Values)
                    if(MeetingProcesses.Helper(item.Image) && processes.Root(item.Id)==root)
                        controlHosts[item.Id]=item.Created;
            }
            windowClass=ClassName(hwnd);
            var caption=new StringBuilder(512);
            GetWindowText(hwnd,caption,caption.Capacity);
            Title=Regex.Replace(caption.ToString(),@"[\s\p{Cc}\p{Cf}]+"," ").Trim();
            meeting=app!="window" && MeetingApp.IsMeeting(app,windowClass,Title,image);
            string text=Title.Length!=0?Title:app=="window"?Untitled(pid):MeetingApp.Name(app)+(meeting?" 会议":" 窗口（无标题）");
            if(text.Length>36)text=text.Substring(0,char.IsHighSurrogate(text[35])?35:36)+"…";
            Label=number+" · "+text.Replace('&','＆')+(Minimized?"（已最小化）":"");
        }

        internal bool IsValid()
        {
            // Sharing may change the title. Minimization may temporarily hide
            // the original surface. Neither is permission to bind another HWND.
            int pid;
            return Handle!=IntPtr.Zero && threadId!=0 && creation!=0 &&
                GetWindowThreadProcessId(Handle,out pid)==threadId && pid==ProcessId &&
                windowClass!="" && ClassName(Handle)==windowClass && Created(pid)==creation;
        }

        internal static Dictionary<int,long> ZoomProcesses(string app="zoom")
        {
            return MeetingProcesses.Scan(app).Items.ToDictionary(k=>k.Key,k=>k.Value.Created);
        }

        // Ambient audio never uses this list for process capture or mute detection.
        // Call only for an explicit picker request. Nothing is auto-selected.
        static ZoomWindow ApplicationWindow(IntPtr hwnd, int exclude, int number)
        {
            int pid;
            uint thread=GetWindowThreadProcessId(hwnd,out pid);
            if(thread==0 || pid<=0 || pid==exclude || !IsWindowVisible(hwnd) ||
               hwnd==GetShellWindow() || Cloaked(hwnd))return null;
            string kind=ClassName(hwnd);
            switch(kind){
                case "": case "Progman": case "WorkerW": case "Shell_TrayWnd":
                case "Shell_SecondaryTrayWnd": case "NotifyIconOverflowWindow":
                case "tooltips_class32": case "#32768": case "MultitaskingViewFrame":
                case "TaskListThumbnailWnd": case "Windows.UI.Composition.DesktopWindowContentBridge":
                    return null;
            }
            // WS_EX_TOOLWINDOW normally describes palettes and system overlays.
            // PowerPoint's borderless slide renderer can also use that style.
            if((GetWindowLong(hwnd,-20)&0x80)!=0 && kind!="screenClass")return null;
            Rect rect;
            if(!IsIconic(hwnd) && (!GetWindowRect(hwnd,out rect) || rect.Right-rect.Left<96 ||
                                   rect.Bottom-rect.Top<64))return null;
            long born=Created(pid);
            if(born==0)return null;
            var item=new ZoomWindow(hwnd,pid,thread,born,number,"window",null);
            return item.IsValid() && !item.Hidden?item:null;
        }

        internal static ZoomWindow[] ListApplications()
        {
            var windows=new List<ZoomWindow>();
            int self;
            using(var current=Process.GetCurrentProcess())self=current.Id;
            EnumWindows(delegate(IntPtr hwnd,IntPtr unused){
                var item=ApplicationWindow(hwnd,self,windows.Count+1);
                if(item!=null)windows.Add(item);
                return true;
            },IntPtr.Zero);
            return windows.OrderBy(w=>w.Minimized).ToArray();
        }

        internal static ZoomWindow[] List(string app="zoom")
        {
            var owners=MeetingProcesses.Scan(app);
            var windows=new List<ZoomWindow>();
            if(owners.Items.Count==0)return windows.ToArray();
            EnumWindows(delegate(IntPtr hwnd,IntPtr unused){
                int pid;
                MeetingProcesses.Entry owner;
                uint thread=GetWindowThreadProcessId(hwnd,out pid);
                if(thread==0 || !owners.Items.TryGetValue(pid,out owner) || !IsWindowVisible(hwnd))return true;
                if(!IsIconic(hwnd)){
                    Rect rect;
                    if(!GetWindowRect(hwnd,out rect) || rect.Right-rect.Left<240 || rect.Bottom-rect.Top<140)return true;
                    if(Cloaked(hwnd))return true;
                }
                if(Created(pid)!=owner.Created)return true;
                var item=new ZoomWindow(hwnd,pid,thread,owner.Created,windows.Count+1,app,owners);
                if(item.IsValid())windows.Add(item);
                return true;
            },IntPtr.Zero);
            return windows.OrderByDescending(w=>w.IsMeeting).ThenBy(w=>w.Minimized).ToArray();
        }

#if MEETINGAI_WINDOW_FIXTURE
        internal static ZoomWindow ApplicationForTest(IntPtr hwnd, bool excludeSelf=false)
        {
            int pid;
            using(var self=Process.GetCurrentProcess())
                if(GetWindowThreadProcessId(hwnd,out pid)==0 || pid!=self.Id)
                    throw new ArgumentException("Only this test process can supply a window.");
            return ApplicationWindow(hwnd,excludeSelf?pid:0,1);
        }

        internal static ZoomWindow ForTest(IntPtr hwnd,string app="zoom")
        {
            int pid;
            uint thread=GetWindowThreadProcessId(hwnd,out pid);
            using(var self=Process.GetCurrentProcess())
                if(thread==0 || pid!=self.Id)throw new ArgumentException("Only this test process can supply a window.");
            return new ZoomWindow(hwnd,pid,thread,Created(pid),1,app,null);
        }
#endif
    }
}
