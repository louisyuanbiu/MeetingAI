using System;
using System.IO;
using System.Diagnostics;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace MeetingAI
{
    internal class Session
    {
        internal static readonly string Root = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, ".."));
        internal static string Library = Path.Combine(Root, "录音记录");
        internal static readonly string Preferences = Path.Combine(Root, "devices.txt");
        internal static readonly string Backend = Path.Combine(Root, "bin", "meetingai-backend.exe");
        internal static readonly string ModelDownloader = Path.Combine(Root, "模型下载管理器.exe");
        internal static bool HasAsr {
            get { return File.Exists(Path.Combine(Root,"models","model.int8.onnx")) &&
                         File.Exists(Path.Combine(Root,"models","tokens.txt")) &&
                         File.Exists(Path.Combine(Root,"models","silero_vad.onnx")) &&
                         File.Exists(Path.Combine(Root,"engine","onnxruntime.dll")) &&
                         File.Exists(Path.Combine(Root,"engine","sherpa-onnx-c-api.dll")); }
        }
        internal static bool HasLocalModel {
            get { return File.Exists(Path.Combine(Root,"llama","llama-completion.exe")) &&
                         (File.Exists(Path.Combine(Root,"models","Qwen3-1.7B-Q4_K_M.gguf")) ||
                          File.Exists(Path.Combine(Root,"models","Qwen3-4B-Instruct-2507-Q4_K_M.gguf"))); }
        }
        internal static string LocalLabel {
            get { return !HasAsr ? "仅本机整理 · 仅保存录音和录像，不上传" :
                HasLocalModel ? "仅本机整理 · 不发送会议内容" : "仅本机整理 · 转写与摘录，不上传"; }
        }
        internal readonly string Folder;
        internal readonly string WorkFolder;
        internal bool ArchiveOnly {get;private set;}
        const string DataName = "会议数据";
        const string Marker = ".layout-v1";
        static readonly byte[] Layout = Encoding.UTF8.GetBytes("MeetingAI/1");
        internal readonly DateTime When;
        internal const string Note = "会议纪要.md";
        internal const string Html = "会议纪要.html";
        internal static string OverviewPath {get{return Path.Combine(Library,"会议纪要总览.html");}}
        internal const string Transcript = "transcript.md";
        internal const string Extract = "draft.md";
        internal const string AudioStatus = "relisten-status.txt";

        // A history window can be closed and reopened while the child is starting.
        // Track the job on the UI thread, including the interval before it takes the lock.
        sealed class AudioJob
        {
            internal Process Child;
            internal DateTime Previous,StateStamp;
            internal bool Restore;
            internal string Failure;
        }
        static readonly Dictionary<string,AudioJob> audioJobs=
            new Dictionary<string,AudioJob>(StringComparer.OrdinalIgnoreCase);

        [StructLayout(LayoutKind.Sequential)]
        struct FileInformation
        {
            public uint Attributes;
            public System.Runtime.InteropServices.ComTypes.FILETIME Created,Accessed,Written;
            public uint Volume,High,Low,Links,IndexHigh,IndexLow;
        }
        [DllImport("kernel32.dll")]
        static extern bool GetFileInformationByHandle(Microsoft.Win32.SafeHandles.SafeFileHandle h,out FileInformation info);
        static string FindWorkFolder(string folder)
        {
            string data=Path.Combine(folder,DataName);
            try { RequireDirectory(data); }
            catch(FileNotFoundException){return folder;}
            catch(DirectoryNotFoundException){return folder;}
            // Once this name exists, don't silently treat a broken layout
            // as a flat session. The backend uses the same marker check.
            string marker=Path.Combine(data,Marker);
            if((File.GetAttributes(marker)&(FileAttributes.Directory|FileAttributes.ReparsePoint))!=0)
                throw new IOException("会议数据的目录标记无效。");
            using(var stream=new FileStream(marker,FileMode.Open,FileAccess.Read,FileShare.Read)){
                FileInformation info;
                using(var input=new BinaryReader(stream)){
                    if(!GetFileInformationByHandle(stream.SafeFileHandle,out info) || info.Links!=1 ||
                       stream.Length!=Layout.Length || !input.ReadBytes(Layout.Length).SequenceEqual(Layout))
                        throw new IOException("会议数据的目录标记无效。");
                }
            }
            return data;
        }
        internal Session(string folder)
        {
            Folder = folder;
            if(Directory.Exists(folder))RequireDirectory(folder);
            WorkFolder = FindWorkFolder(folder);
            string name = Path.GetFileName(folder);
            if (name.Length < 19 || !DateTime.TryParseExact(name.Substring(0,19), "yyyy-MM-dd_HH-mm-ss",
                CultureInfo.InvariantCulture, DateTimeStyles.None, out When))
                When = Directory.GetCreationTime(folder);
        }
        // Only these exports are public. All work files, locks, backups and
        // original audio share one folder, also passed to the backend.
        internal string FileAt(string file)
        {
            if(WorkFolder!=Folder){
                if(file==Transcript)return Path.Combine(Folder,"逐字稿.md");
                if(file==Html || file=="会议录音.m4a" || file=="会议录像.mp4")return Path.Combine(Folder,file);
            }
            return Path.Combine(WorkFolder,file);
        }
        static void RequireDirectory(string path)
        {
            if((File.GetAttributes(path)&(FileAttributes.ReparsePoint|FileAttributes.Directory))!=FileAttributes.Directory)
                throw new IOException("会议目录不能是链接。");
        }
        static Session Existing(string folder)
        {
            try{
                RequireDirectory(Library);
                RequireDirectory(folder);
                var session=new Session(folder);
                return session.Has("session.txt") || session.Has(@"audio\000000.ready")?session:null;
            }catch(IOException){return null;}
             catch(UnauthorizedAccessException){return null;}
        }
        internal bool Has(string file) { return File.Exists(FileAt(file)); }
        internal string Read(string file) { return ReadText(FileAt(file)); }
        internal static string ReadText(string path, bool roomSetting=false)
        {
            if (!File.Exists(path)) return "";
            try {
                if(roomSetting){
                    RequireDirectory(Library);
                    if((File.GetAttributes(path)&(FileAttributes.Directory|FileAttributes.ReparsePoint))!=0)return "";
                }
                using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read,
                        roomSetting?FileShare.Read:FileShare.ReadWrite|FileShare.Delete)){
                    if(roomSetting){
                        FileInformation info;
                        if(stream.Length>32 || !GetFileInformationByHandle(stream.SafeFileHandle,out info) || info.Links!=1)return "";
                    }
                    // Room markers are UTF-8, optionally with a UTF-8 BOM.
                    using (var reader = new StreamReader(stream, Encoding.UTF8, !roomSetting)) return reader.ReadToEnd().Trim();
                }
            } catch (IOException) { return ""; }
              catch (UnauthorizedAccessException) { return ""; }
        }
        internal void Put(string file, string content)
        {
            File.WriteAllText(FileAt(file),content,new UTF8Encoding(false));
        }
        internal static Session Create()
        {
            Directory.CreateDirectory(Library);
            RequireDirectory(Library);
            string path = Path.Combine(Library, DateTime.Now.ToString("yyyy-MM-dd_HH-mm-ss"));
            string unique = path;
            for (int i=2; Directory.Exists(unique) || File.Exists(unique); ++i) unique = path + "_" + i;
            string folder=Directory.CreateDirectory(unique).FullName;
            RequireDirectory(folder);
            string data=Directory.CreateDirectory(Path.Combine(folder,DataName)).FullName;
            RequireDirectory(data);
            File.SetAttributes(data,File.GetAttributes(data)|FileAttributes.Hidden);
            using(var marker=new FileStream(Path.Combine(data,Marker),FileMode.CreateNew,FileAccess.Write))
                marker.Write(Layout,0,Layout.Length);
            return new Session(folder);
        }
        internal static Session[] History()
        {
            if (!Directory.Exists(Library) || (File.GetAttributes(Library)&FileAttributes.ReparsePoint)!=0)
                return new Session[0];
            return Directory.GetDirectories(Library)
                .Where(d => Regex.IsMatch(Path.GetFileName(d), @"^\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(_\d+)?$"))
                .Select(Existing).Where(s=>s!=null).OrderByDescending(s => s.When).ThenByDescending(s => s.Folder).ToArray();
        }
        internal bool IsRoom {get{return Read("audio-mode.txt")=="room";}}
        // These assistants receive a transcript and, only in visual mode, selected
        // frames after STOP. They never participate in the live audio workflow.
        internal static readonly string[] AgentModes={"workbuddy","workbuddy-visual","claude","claude-visual"};
        internal static bool IsAgent(string mode){return AgentModes.Contains(mode);}
        internal static string WithoutVideo(string mode)
        {
            switch(mode){
                case "combined":return "audio";
                case "visual":return "codex";
                case "workbuddy-visual":return "workbuddy";
                case "claude-visual":return "claude";
                default:return mode;
            }
        }
        internal static string AssistantName(string mode)
        {
            switch(WithoutVideo(mode)){
                case "workbuddy":return "WorkBuddy";
                case "claude":return "Claude Code";
                default:return "Codex";
            }
        }
        internal static bool UsesTranscriptImages(string mode)
        {
            return mode=="visual" || mode=="workbuddy-visual" || mode=="claude-visual";
        }
        internal static string AgentHint(string mode)
        {
            string name=AssistantName(mode);
            return "需在本机登录 "+name+" 命令行。会后发送逐字稿"+(UsesTranscriptImages(mode)?"和筛选出的关键截图":"")+"，不发送原音或整段录像。";
        }
        internal bool AutoAudio {get{string mode=Read("summary-mode.txt");return mode=="audio" || mode=="combined";}}
        internal bool AutoAgent {get{return IsAgent(Read("summary-mode.txt"));}}
        internal bool AwaitingClick {get{return State=="audio_waiting";}}
        static bool IsWindowMode(string mode){return mode=="window" || MeetingApp.IsClient(mode);}
        // Match session_layout.room_video. A recording file by itself never
        // enables pictures for a room meeting, including older recordings.
        internal bool HasRoomVideo {get{
            string source=ReadText(FileAt("room-video.txt"),true);
            return (IsWindowMode(source) || source=="desktop" || Regex.IsMatch(source,@"\A\\\\\.\\DISPLAY[0-9]+\z")) &&
                ReadText(FileAt("audio-mode.txt"),true)=="room" && ReadText(FileAt("video-mode.txt"),true)==source;
        }}
        internal bool HasRoomWindow {get{return HasRoomVideo && WindowVideo;}}
        internal bool WindowVideo {get{return IsWindowMode(Read("video-mode.txt"));}}
        internal bool VideoAllowed {get{
            string mode=Read("video-mode.txt");
            if(IsRoom || Has("room-video.txt") || mode=="window" || mode=="desktop")return HasRoomVideo;
            return mode!="" && mode!="off";
        }}
        internal bool HasRecordedScreen {get{return VideoAllowed && Has("会议录像.mp4");}}
        internal string ScreenshotScope {get{
            string mode=Read("video-mode.txt");
            if(mode=="window")return "指定应用窗口截图";
            if(mode=="desktop")return "整个桌面截图（所有显示器）";
            if(MeetingApp.IsClient(mode))return MeetingApp.Name(mode)+" 窗口截图";
            return IsRoom?"所选显示器截图":"整屏截图";
        }}
        internal bool AudioHtmlReady {get{return State=="done" && Has(Html) && Read("summary-source.txt")=="audio";}}
        internal bool FinalHtmlReady {get{
            if(State!="done" || !Has(Html))return false;
            string source=Read("summary-source.txt");
            return source=="audio" || (IsAgent(source) && source==WithoutVideo(Read("summary-mode.txt")));
        }}
        internal string ViewerSignal {get{return @"Local\MeetingAI-Report-"+Path.GetFileName(Folder);}}
        internal bool NotifyRecorder()
        {
            try {using(var signal=EventWaitHandle.OpenExisting(ViewerSignal))return signal.Set();}
            catch(WaitHandleCannotBeOpenedException){return false;}
            catch(UnauthorizedAccessException){return false;}
        }
        // A library link can point at a saved extract, too. This does not
        // change the stricter completion gate used for automatic opening.
        internal static bool RegularDocument(string path)
        {
            try{
                RequireDirectory(Library);
                if((File.GetAttributes(path)&(FileAttributes.Directory|FileAttributes.ReparsePoint))!=0)return false;
                using(var file=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete)){
                    FileInformation info;
                    return GetFileInformationByHandle(file.SafeFileHandle,out info) && info.Links==1 && file.Length>0;
                }
            }catch(IOException){return false;}
             catch(UnauthorizedAccessException){return false;}
        }
        static Session SavedReport(string name,bool allowArchive)
        {
            if(!Regex.IsMatch(name,@"\A\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(_\d+)?\z"))return null;
            var s=Existing(Path.Combine(Library,name));
            if(s!=null)return s.Has("STOP") && s.Has("session.txt") && RegularDocument(s.FileAt(Html))?s:null;
            // The library also lists copied, standalone HTML exports. Only an
            // explicit link can open these. Never treat them as recordings.
            DateTime when;
            if(!allowArchive || !DateTime.TryParseExact(name.Substring(0,19),"yyyy-MM-dd_HH-mm-ss",
                    CultureInfo.InvariantCulture,DateTimeStyles.None,out when))return null;
            try{
                string dir=Path.Combine(Library,name);
                RequireDirectory(Library);
                RequireDirectory(dir);
                if(!RegularDocument(Path.Combine(dir,Html)) ||
                    Directory.EnumerateFileSystemEntries(dir).Take(2).Count()!=1)return null;
                return new Session(dir){ArchiveOnly=true};
            }catch(IOException){return null;}
             catch(UnauthorizedAccessException){return null;}
        }
        internal static Session FromOverview(string name){return SavedReport(name,true);}
        internal static Session ForReport(string name)
        {
            var s=SavedReport(name,false);
            return s!=null && s.State=="done"?s:null;
        }
        internal string Label { get {
            string mode=Read("audio-mode.txt");
            return When.ToString("MM月dd日  HH:mm") + "    " + Read("duration.txt") +
                (MeetingApp.IsClient(mode) || mode=="room" || mode=="device"?"   ·   "+MeetingApp.Name(mode):"");
        } }
        // The published HTML contains the same title as the library, before
        // any styles, turns or inline pictures. Never load a full report here.
        long topicStamp=long.MinValue;
        internal string Topic {get;private set;}
        string PublishedTopic(string path)
        {
            if(!RegularDocument(path))return "";
            var bytes=new byte[8192];
            int count;
            using(var input=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete))
                count=input.Read(bytes,0,bytes.Length);
            var match=Regex.Match(Encoding.UTF8.GetString(bytes,0,count),@"<title(?:\s[^>]*)?>(.*?)</title\s*>",
                RegexOptions.IgnoreCase|RegexOptions.Singleline);
            if(!match.Success)return "";
            string title=System.Net.WebUtility.HtmlDecode(match.Groups[1].Value);
            title=Regex.Replace(title.Replace("\0",""),@"\s+"," ").Trim();
            const string suffix=" · 会议录音笔";
            return title.EndsWith(suffix,StringComparison.Ordinal)?title.Substring(0,title.Length-suffix.Length).Trim():title;
        }
        internal bool RefreshTopic()
        {
            string path=FileAt(Html);
            bool report=File.Exists(path);
            string title="";
            try{
                long stamp=report?File.GetLastWriteTimeUtc(path).Ticks:-File.GetLastWriteTimeUtc(FileAt("state.txt")).Ticks;
                if(stamp==topicStamp)return false;
                if(report)title=PublishedTopic(path);
                topicStamp=stamp;
            }catch(IOException){}catch(UnauthorizedAccessException){}
            if(title=="" || title=="会议纪要" || title=="会议发言摘录"){
                string state=State;
                if(state=="recorded")title="录音回放";
                else if(!report)title=state=="audio_waiting" || state=="agent_waiting"?"待整理":state.EndsWith("failed")?"整理失败":
                    Processing?"整理中":Has(Note)?"会议纪要":"尚无纪要";
                else if(title=="")title=state=="fallback"?"会议发言摘录":"会议纪要";
                string mode=Read("audio-mode.txt");
                if(mode!="")title=(mode=="device"?"设备录音":MeetingApp.Name(mode))+" · "+title;
            }
            if(Topic==title)return false;
            Topic=title;
            return true;
        }
        public override string ToString()
        {
            return (String.IsNullOrEmpty(Topic)?"":Topic+"   ")+When.ToString("yyyy-MM-dd   HH:mm:ss");
        }
        internal static string Clock(TimeSpan elapsed)
        {
            return String.Format("{0:00}:{1:00}:{2:00}", (int)elapsed.TotalHours, elapsed.Minutes, elapsed.Seconds);
        }
        internal string State { get { return Read("state.txt"); } }
        internal bool HasOriginalAudio { get {
            if(!Has("STOP") || !Has(@"audio\000000.ready") || !Has(@"audio\000000.mic.wav"))return false;
            string mode=Read("audio-mode.txt");
            return mode=="room" || ((MeetingApp.IsClient(mode) || mode=="device") && Has(@"audio\000000.out.wav"));
        } }
        internal bool HasBackup { get {
            string root=FileAt("纪要备份");
            if(!Has("STOP") || !Directory.Exists(root))return false;
            try {
                string latest=Directory.EnumerateDirectories(root)
                    .Where(d=>Regex.IsMatch(Path.GetFileName(d),@"^[0-9]{8}-[0-9]{6}-[0-9]{6}$"))
                    .OrderByDescending(d=>d,StringComparer.Ordinal).FirstOrDefault();
                return latest!=null && File.Exists(Path.Combine(latest,"manifest.json")) &&
                    (File.Exists(Path.Combine(latest,Note)) || File.Exists(Path.Combine(latest,Html)));
            } catch(IOException) { return false; }
              catch(UnauthorizedAccessException) { return false; }
        } }
        internal bool Processing { get {
            return Running || (State=="starting" &&
                DateTime.UtcNow-File.GetLastWriteTimeUtc(FileAt("state.txt"))<TimeSpan.FromSeconds(10));
        } }
        internal bool Running
        {
            get {
                AudioJob job;
                if(audioJobs.TryGetValue(Folder,out job) && job.Child!=null && !job.Child.HasExited)return true;
                if (!Has("worker.lock")) return false;
                try {
                    using (var f = new FileStream(FileAt("worker.lock"), FileMode.Open, FileAccess.ReadWrite, FileShare.ReadWrite)) {
                        f.Lock(0,1);
                        f.Unlock(0,1);
                    }
                    return false;
                } catch (IOException) { return true; }
                  catch (UnauthorizedAccessException) { return false; }
            }
        }
        internal ProcessStartInfo RelistenCommand(bool restore,bool combined=false)
        {
            return new ProcessStartInfo {
                FileName=Backend,
                Arguments="relisten \""+WorkFolder+"\" "+(restore?"--restore":combined?"--send-combined":"--send-audio"),
                WorkingDirectory=Root, UseShellExecute=false, CreateNoWindow=true
            };
        }
        internal void StartRelisten(bool restore,bool combined=false)
        {
            if(Processing || !(restore?HasBackup:HasOriginalAudio))
                throw new InvalidOperationException("所选记录正在处理，或所需文件已不可用。");
            var job=new AudioJob{Restore=restore,Previous=File.GetLastWriteTimeUtc(FileAt(AudioStatus)),
                StateStamp=File.GetLastWriteTimeUtc(FileAt("state.txt"))};
            job.Child=Process.Start(RelistenCommand(restore,combined));
            if(job.Child==null)throw new InvalidOperationException("无法启动原音整理程序。");
            audioJobs[Folder]=job;
        }
        internal string RelistenMessage()
        {
            DateTime stamp=File.GetLastWriteTimeUtc(FileAt(AudioStatus));
            AudioJob job;
            if(audioJobs.TryGetValue(Folder,out job)){
                if(job.Child!=null && job.Child.HasExited){
                    int code=job.Child.ExitCode;
                    job.Child.Dispose();
                    job.Child=null;
                    stamp=File.GetLastWriteTimeUtc(FileAt(AudioStatus));
                    if(code!=0 && stamp==job.Previous)job.Failure=code==3?
                        "会议忙，未启动本次操作，请稍后重试。":"原音操作失败，请检查本机整理程序。";
                }
                if(job.Child==null){
                    if(job.Failure!=null && stamp==job.Previous &&
                        job.StateStamp==File.GetLastWriteTimeUtc(FileAt("state.txt")))return job.Failure;
                    audioJobs.Remove(Folder);
                } else if(stamp==job.Previous){
                    return job.Restore?"正在恢复上一版纪要…":"正在启动 Codex 原音整理…";
                }
            }
            if(!Has(AudioStatus) || stamp<File.GetLastWriteTimeUtc(FileAt("state.txt")))return "";
            string text=Read(AudioStatus);
            if((text.StartsWith("正在") || text.StartsWith("Codex 正在")) && !Running)
                return "原音操作中断，请检查已有纪要后重试。";
            return text;
        }
        internal string Status(bool includeAudio=true)
        {
            string audio=includeAudio?RelistenMessage():"";
            if(audio!="")return audio;
            string state = State;
            string asr = Read("asr.txt");
            string summary = Read("minutes.txt");
            string issue = Has("warning.txt") ? "录音中断 · " : Has("audio-warning.txt") ? "会议声中断 · " : Has("screen-warning.txt") ? "录屏异常 · " :
                Read("mic-warning.txt")!="" ? "麦克风曾暂停 · " : Read("media-warning.txt")!="" ? "回放异常 · " : "";
            if (state == "media") return IsRoom && !HasRoomVideo?"正在合成现场录音…":"正在合成录音与录像…";
            if (state == "recorded") return issue+"录音已保存 · "+(HasAsr?"可重新整理":"可下载语音转写模型");
            if (state == "frames") return "正在从录屏中筛选关键画面…";
            if (state == "audio_failed") return issue+"原音整理未完成 · 请查看本场记录";
            if (state == "audio_waiting") return issue+"录音已保存 · 等待手动整理";
            if (state == "agent_waiting") return issue+(summary!=""?summary:"录音已保存 · 可从“重新整理”菜单重试");
            if (state == "audio" && Running) return issue+"Codex 正在整理原音…";
            if (state == "html") return "正在生成 HTML 会议文档…";
            if (state == "done" && Has(Note)) {
                string count=Read("visual-count.txt");
                string source=Read("summary-source.txt");
                string result=!Has(Html)?"会议纪要已生成":source=="audio"?
                    (count!="" && count!="0"?"Codex 原音图文纪要 · "+count+" 张图":"Codex 原音纪要已生成"):source=="codex" || IsAgent(source)?
                    AssistantName(source)+(count!="" && count!="0"?" 图文纪要 · "+count+" 张图":" 文字纪要已生成"):
                    Read("summary-warning.txt")!=""?"已改用本机整理":"本机纪要已生成";
                if (!IsRoom && asr.Contains("无会议声发言")) result+=" · 无会议声发言";
                if (!IsRoom && asr.Contains("无麦克风发言")) result+=" · 无麦克风发言";
                return issue+result;
            }
            if (state == "fallback") {
                if (summary.StartsWith("保留原纪要")) return issue + "本次整理失败 · 保留原纪要";
                if (asr.Contains("未识别出发言")) return issue + "未识别出发言，请检查设备";
                return issue + (!HasLocalModel && File.Exists(ModelDownloader)
                    ? "已保存摘录 · 可按需下载本地纪要模型" : "已保存摘录 · 可重新整理");
            }
            if (state == "asr_failed") return issue + (asr.StartsWith("转写失败") ? asr : "转写失败 · 可重试");
            if (state == "minutes_failed" || state == "failed") return issue + "整理失败 · 可查看已有内容并重试";
            if (!Running && (!Has("state.txt") || (DateTime.UtcNow - File.GetLastWriteTimeUtc(FileAt("state.txt"))).TotalSeconds > 10))
                return issue + "处理未完成 · 可重新整理";
            if (state == "queue") return issue + "已转写 · 排队整理中";
            if (state == "minutes") return issue + (summary.StartsWith("正在整理") ? summary : "正在整理会议纪要…");
            return issue + (asr == "" ? "正在准备本地转写…" : asr);
        }
        internal void StartWorker(bool follow)
        {
            if (Running) return;
            if (!follow) Put("STOP", "");
            Put("state.txt", "starting");
            string flags=follow?" --follow":"";
            if(follow && !Has("STOP") && AutoAudio && Has("live-mode.txt"))flags+=" --live";
#if !MEETINGAI_VIDEO_FIXTURE
            if(follow && (AutoAudio || AutoAgent))flags+=" --open-final";
#endif
            var start = new ProcessStartInfo {
                FileName = Backend,
                Arguments = "pipeline \"" + WorkFolder + "\"" + flags,
                WorkingDirectory = Root,
                UseShellExecute = false, CreateNoWindow = true
            };
            try {
                using (var worker = Process.Start(start))
                    if (worker == null) throw new InvalidOperationException("无法启动本地转写");
            } catch {
                Put("state.txt", "failed");
                throw;
            }
        }
    }
}
