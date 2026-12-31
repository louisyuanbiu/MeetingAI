using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text;
using System.Text.RegularExpressions;

namespace MeetingAI
{
    internal static class MeetingApp
    {
        internal static bool IsClient(string app)
        {
            return app=="zoom" || app=="teams" || app=="tencent" || app=="feishu";
        }

        internal static string Name(string app)
        {
            switch(app){
                case "zoom": return "Zoom";
                case "teams": return "Teams";
                case "tencent": return "腾讯会议";
                case "feishu": return "飞书会议";
                case "room": return "现场讨论";
                default: return "其他会议";
            }
        }

        // A caption can rank a window only after we have verified its owner.
        // Generic main windows and custom topics stay available for manual selection.
        internal static bool IsMeeting(string app,string kind,string title,string image)
        {
            const RegexOptions options=RegexOptions.IgnoreCase | RegexOptions.CultureInvariant;
            // Match only the participant name in a default instant-meeting title.
            // A join preview, chat or settings prefix must not become part of it.
            const string person=@"[\p{L}\p{N}]+(?:[ .·_-][\p{L}\p{N}]+)*";
            switch(app){
                case "zoom":
                    return kind=="ZPContentViewWndClass" || kind=="ZPMeetingWindowClass" ||
                        Regex.IsMatch(title,@"^Zoom\s*(Meeting|Webinar|会议|會議|网络研讨会|網路研討會)(?:$|\s*[:：\-–—|])",options);
                case "teams":
                    return Regex.IsMatch(title,@"\A与 "+person+@" 会面 \| Microsoft Teams\z",options) ||
                        Regex.IsMatch(title,
                        @"^(?:(?:Microsoft )?Teams (?:Meeting|会议|會議)|Meeting (?:with|in) [^|]+|与[^|]+的会议|[^|]+ \| (?:Meeting|会议|會議)) \| Microsoft Teams$",options);
                case "tencent":
                    return (image=="wemeetapp.exe" && Regex.IsMatch(title,@"\A"+person+@"的快速会议\z",options)) ||
                        Regex.IsMatch(title,@"^(?:腾讯会议|Tencent Meeting)\s*[:：\-–—|]\s*(?:会议中|In Meeting|\d{3}[- ]?\d{3}[- ]?\d{3,5})(?:$|\s*[\-–—|])",options);
                case "feishu":
                    return (image=="feishu.exe" && kind=="Chrome_WidgetWin_0" && title=="飞书会议") ||
                        image=="video_conference_sdk.exe" &&
                        Regex.IsMatch(title,@"^(?:飞书(?:视频)?会议|Feishu Meeting|视频会议)(?:$|\s*[:：\-–—|])",options);
                default: return false;
            }
        }

        internal static bool Candidate(string app,string image)
        {
            switch(app){
                case "zoom": return image=="zoom.exe" || image=="zoomhybridconf.exe";
                case "teams": return image=="ms-teams.exe" || image=="teams.exe" || image=="msedgewebview2.exe";
                case "tencent": return image=="wemeetapp.exe";
                case "feishu": return image=="feishu.exe" || image=="video_conference_sdk.exe";
                default: return false;
            }
        }

        internal static bool Matches(string app,string image,string product,string signer)
        {
            if(!Candidate(app,image) || String.IsNullOrEmpty(signer))return false;
            string publisher=signer.Replace(" ","").ToLowerInvariant();
            switch(app){
                case "zoom":
                    return product=="Zoom" && (publisher=="zoomcommunications,inc." ||
                        publisher=="zoomvideocommunications,inc.");
                case "teams":
                    return publisher=="microsoftcorporation" &&
                        product==(image=="msedgewebview2.exe"?"Microsoft Edge WebView2":"Microsoft Teams");
                case "tencent":
                    // Local WeMeet builds have a product but an empty CompanyName.
                    return (product=="腾讯会议" || product=="Tencent Meeting") &&
                        publisher=="tencenttechnology(shenzhen)companylimited";
                case "feishu":
                    // The signed conference host has no version resource.
                    return (product=="Feishu" || image=="video_conference_sdk.exe") &&
                        publisher=="beijingfeishutechnologyco.,ltd.";
                default: return false;
            }
        }
    }

    // Snapshot only the selected application's signed processes in this logon
    // session. In particular a WebView2 process on its own is never a Teams PID.
    internal sealed class MeetingProcesses
    {
        internal sealed class Entry
        {
            internal readonly int Id,Parent;
            internal readonly long Created;
            internal readonly string Image;
            internal Entry(int id,int parent,long created,string image)
            { Id=id; Parent=parent; Created=created; Image=image; }
        }
        internal readonly string App;
        internal readonly Dictionary<int,Entry> Items;
        internal MeetingProcesses(string app,IEnumerable<Entry> verified)
        {
            App=app;
            Items=verified.Where(p=>p.Created>0 && p.Id>0 && MeetingApp.Candidate(app,p.Image))
                .ToDictionary(p=>p.Id);
            foreach(var item in Items.Values.ToArray()){
                if(!Helper(item.Image))continue;
                int root=Root(item.Id);
                if(Helper(Items[root].Image))Items.Remove(item.Id);
            }
        }

        internal static bool Helper(string image)
        {
            return image=="msedgewebview2.exe" || image=="video_conference_sdk.exe";
        }

        // A recycled parent PID cannot identify an ancestor of an older child.
        internal int Root(int pid)
        {
            Entry child,parent;
            if(!Items.TryGetValue(pid,out child))return 0;
            for(int i=0;i<32;i++){
                if(!Items.TryGetValue(child.Parent,out parent) || parent.Created>child.Created)
                    return child.Id;
                child=parent;
            }
            return pid; // malformed or too deep, do not widen the capture tree
        }

        [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]
        struct ProcessInfo
        {
            internal uint Size,Usage;
            internal int Id;
            internal UIntPtr Heap;
            internal uint Module,Threads;
            internal int Parent,Priority;
            internal uint Flags;
            [MarshalAs(UnmanagedType.ByValTStr,SizeConst=260)] internal string Image;
        }
        [DllImport("kernel32.dll")] static extern IntPtr CreateToolhelp32Snapshot(uint flags,uint pid);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode)] static extern bool Process32First(IntPtr h,ref ProcessInfo info);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode)] static extern bool Process32Next(IntPtr h,ref ProcessInfo info);
        [DllImport("kernel32.dll")] static extern bool ProcessIdToSessionId(int pid,out int session);
        [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint access,bool inherit,int pid);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode)] static extern bool QueryFullProcessImageName(IntPtr h,uint flags,StringBuilder path,ref int size);
        [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
        [DllImport("kernel32.dll")] static extern bool GetProcessTimes(IntPtr process,out long born,out long end,out long kernel,out long user);

        internal static long Created(int pid)
        {
            IntPtr h=OpenProcess(0x1000,false,pid); // PROCESS_QUERY_LIMITED_INFORMATION
            if(h==IntPtr.Zero)return 0;
            try { return Created(h); }
            finally { CloseHandle(h); }
        }

        static long Created(IntPtr h)
        {
            long born,end,kernel,user;
            return GetProcessTimes(h,out born,out end,out kernel,out user)?born:0;
        }

        internal static MeetingProcesses Scan(string app)
        {
            var verified=new List<Entry>();
            if(!MeetingApp.IsClient(app))return new MeetingProcesses(app,verified);
            int current;
            using(var self=Process.GetCurrentProcess())current=self.SessionId;
            long snapshotTime=DateTime.UtcNow.ToFileTimeUtc();
            IntPtr snapshot=CreateToolhelp32Snapshot(2,0);
            if(snapshot==new IntPtr(-1))return new MeetingProcesses(app,verified);
            try {
                var path=new StringBuilder(32768);
                var p=new ProcessInfo{Size=(uint)Marshal.SizeOf(typeof(ProcessInfo))};
                for(bool more=Process32First(snapshot,ref p);more;more=Process32Next(snapshot,ref p)){
                    int session;
                    string image=p.Image.ToLowerInvariant();
                    if(!MeetingApp.Candidate(app,image) || !ProcessIdToSessionId(p.Id,out session) || session!=current)continue;
                    IntPtr handle=OpenProcess(0x1000,false,p.Id);
                    if(handle==IntPtr.Zero)continue;
                    try {
                        path.Clear();
                        int size=path.Capacity;
                        long born=Created(handle);
                        // A new process could have taken this PID since the snapshot.
                        if(born>0 && born<=snapshotTime && QueryFullProcessImageName(handle,0,path,ref size) &&
                            Verified(app,image,path.ToString()))
                            verified.Add(new Entry(p.Id,p.Parent,born,image));
                    } catch(IOException) { }
                      catch(UnauthorizedAccessException) { }
                      catch(CryptographicException) { }
                      catch(System.ComponentModel.Win32Exception) { }
                    finally { CloseHandle(handle); }
                }
            } finally { CloseHandle(snapshot); }
            return new MeetingProcesses(app,verified);
        }

        // Verify the embedded signature locally once per executable version.
        // Cache only successful checks. Do not contact a certificate server
        // during window discovery or while starting a meeting.
        static readonly Dictionary<string,long> trusted=new Dictionary<string,long>(StringComparer.OrdinalIgnoreCase);
        static bool Verified(string app,string image,string path)
        {
            if(!String.Equals(Path.GetFileName(path),image,StringComparison.OrdinalIgnoreCase))return false;
            long stamp=File.GetLastWriteTimeUtc(path).ToFileTimeUtc(), known;
            lock(trusted){
                if(stamp>0 && trusted.TryGetValue(path,out known) && known==stamp)return true;
                string product=FileVersionInfo.GetVersionInfo(path).ProductName;
                using(var signed=X509Certificate.CreateFromSignedFile(path))
                using(var cert=new X509Certificate2(signed)){
                    if(!MeetingApp.Matches(app,image,product,cert.GetNameInfo(X509NameType.SimpleName,false)) ||
                        !ValidSignature(path))return false;
                }
                trusted[path]=stamp;
                return true;
            }
        }

        [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]
        struct TrustFile
        {
            internal uint Size;
            internal string Path;
            internal IntPtr Handle,Subject;
        }
        [StructLayout(LayoutKind.Sequential)]
        struct TrustData
        {
            internal uint Size;
            internal IntPtr Policy,Sip;
            internal uint Ui,Revocation,Choice;
            internal IntPtr File;
            internal uint Action;
            internal IntPtr State,Url;
            internal uint Flags,Context;
            internal IntPtr Signature;
        }
        [DllImport("wintrust.dll",ExactSpelling=true)]
        static extern int WinVerifyTrust(IntPtr hwnd,ref Guid action,ref TrustData data);
        static bool ValidSignature(string path)
        {
            var file=new TrustFile{Size=(uint)Marshal.SizeOf(typeof(TrustFile)),Path=path};
            var data=new TrustData{Size=(uint)Marshal.SizeOf(typeof(TrustData)),Ui=2,Choice=1,Flags=0x1010};
            var action=new Guid("00AAC56B-CD44-11D0-8CC2-00C04FC295EE"); // GENERIC_VERIFY_V2
            data.File=Marshal.AllocHGlobal((int)file.Size);
            try {
                Marshal.StructureToPtr(file,data.File,false);
                try { return WinVerifyTrust(new IntPtr(-1),ref action,ref data)==0; }
                finally { Marshal.DestroyStructure(data.File,typeof(TrustFile)); }
            } finally { Marshal.FreeHGlobal(data.File); }
        }
    }
}
