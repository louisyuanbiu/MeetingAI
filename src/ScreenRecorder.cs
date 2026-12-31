using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32.SafeHandles;

namespace MeetingAI
{
    // One independent, video-only recording. Start directly after Capture.Start().
    // The process gets no network input, microphone, graph or path from user text.
    internal sealed class ScreenRecorder : IDisposable
    {
        readonly string folder;
        readonly Screen display;
        readonly bool desktop;
        readonly ZoomWindow window;
        internal Action<WindowCapture> ReviewToolbar {get;set;}
        readonly Action<string> warning;
        readonly ManualResetEvent started = new ManualResetEvent(false);
        readonly ManualResetEvent stop = new ManualResetEvent(false);
        readonly Stopwatch clock = new Stopwatch();
        Thread worker;
        volatile string error;
        bool disposed;
        long lastFrame, reportedTime;
        long origin;

        public string Error { get { return error; } }
        volatile bool paused, missing;
        volatile bool lost;
        ZoomWindow requested;
        public bool Paused { get { return paused; } }
        public bool MissedWindow { get { return missing; } }
        public bool LostWindow { get { return lost; } }
        public void SelectZoomWindow(ZoomWindow target)
        {
            if(window==null || disposed || worker==null || !worker.IsAlive || target==null ||
               target.App!=window.App || !target.IsValid() || target.Minimized || target.Hidden)
                throw new InvalidOperationException("请恢复并选择可用的窗口。");
            Interlocked.Exchange(ref requested,target);
        }

        public ScreenRecorder(string folder, Screen screen, Action<string> warning)
            : this(folder,screen,warning,false) {}

        // A missing single-monitor selection must never expand to the entire desktop.
        internal static ScreenRecorder ForDesktop(string folder, Action<string> warning)
        {
            return new ScreenRecorder(folder,null,warning,true);
        }

        ScreenRecorder(string folder, Screen screen, Action<string> warning, bool desktop)
        {
            this.folder = Path.GetFullPath(folder);
            this.display = screen;
            this.warning = warning;
            this.desktop = desktop;
        }

        public ScreenRecorder(string folder, ZoomWindow target, Action<string> warning)
        {
            if(target==null)throw new ArgumentNullException("target");
            this.folder=Path.GetFullPath(folder);
            this.window=target;
            this.warning=warning;
        }

        public void Start()
        {
            if (disposed || worker != null) throw new InvalidOperationException("请新建录屏会话。");
            origin = DateTime.UtcNow.Ticks;
            clock.Start();
            worker = new Thread(window==null ? new ThreadStart(Run) : new ThreadStart(RunWindow)) {
                IsBackground = true, Name = "MeetingAI Screen" };
            worker.Start();
            started.WaitOne();
            if (error != null) throw new InvalidOperationException(error);
        }

        public void Stop()
        {
            if (disposed || worker == null) return;
            stop.Set();
            if (worker != Thread.CurrentThread) worker.Join();
        }

        public void Dispose()
        {
            if (disposed) return;
            Stop();
            disposed = true;
            started.Dispose();
            stop.Dispose();
        }

        // WinForms may be DPI-virtualized on a mixed-DPI desktop. Read the
        // selected display's desktop coordinates in physical pixels instead.
        [StructLayout(LayoutKind.Explicit, Size = 220)]
        struct DisplayMode
        {
            [FieldOffset(68)] public ushort Size;
            [FieldOffset(76)] public int X;
            [FieldOffset(80)] public int Y;
            [FieldOffset(172)] public int Width;
            [FieldOffset(176)] public int Height;
        }

        [DllImport("user32.dll", CharSet=CharSet.Unicode)]
        static extern bool EnumDisplaySettings(string name, int index, ref DisplayMode mode);

        [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]
        struct MonitorInfo
        {
            public int Size;
            public Rectangle Bounds,WorkArea;
            public int Flags;
            [MarshalAs(UnmanagedType.ByValTStr,SizeConst=32)] public string Name;
        }
        delegate bool MonitorVisitor(IntPtr monitor,IntPtr dc,IntPtr bounds,IntPtr state);
        [DllImport("user32.dll")] static extern bool EnumDisplayMonitors(IntPtr dc,IntPtr clip,MonitorVisitor visit,IntPtr state);
        [DllImport("user32.dll",CharSet=CharSet.Unicode)]
        static extern bool GetMonitorInfo(IntPtr handle,ref MonitorInfo info);

        // Enumerate an uncached snapshot. A detached monitor or a rearranged
        // layout must not silently change the pixels covered by a fixed gdigrab rect.
        Dictionary<string,Rectangle> Screens()
        {
            var screens=new Dictionary<string,Rectangle>();
#if MEETINGAI_VIDEO_FIXTURE
            if(desktop){
                screens.Add("left",new Rectangle(-480,0,480,540));
                screens.Add("right",new Rectangle(0,0,480,540));
            }else screens.Add("screen",new Rectangle(0,0,960,540));
#else
            if(!desktop && display==null)throw new InvalidOperationException("请先选择显示器。");
            bool ok=EnumDisplayMonitors(IntPtr.Zero,IntPtr.Zero,delegate(IntPtr handle,IntPtr dc,IntPtr rect,IntPtr unused){
                var info=new MonitorInfo{Size=Marshal.SizeOf(typeof(MonitorInfo))};
                if(!GetMonitorInfo(handle,ref info) || String.IsNullOrEmpty(info.Name))return false;
                if(!desktop && !String.Equals(info.Name,display.DeviceName,StringComparison.OrdinalIgnoreCase))return true;
                var mode = new DisplayMode { Size = (ushort)Marshal.SizeOf(typeof(DisplayMode)) };
                if(!EnumDisplaySettings(info.Name,-1,ref mode) || mode.Width<2 || mode.Height<2)return false;
                screens[info.Name+"#"+handle.ToInt64()]=new Rectangle(mode.X,mode.Y,mode.Width,mode.Height);
                return true;
            },IntPtr.Zero);
            if(!ok || screens.Count==0 || (!desktop && screens.Count!=1))
                throw new InvalidOperationException("选中的屏幕不可用，请检查显示器。");
#endif
            return screens;
        }

        internal static Rectangle CaptureBounds(IEnumerable<Rectangle> screens)
        {
            var area=Rectangle.Empty;
            foreach(var screen in screens){
                if(screen.Width<2 || screen.Height<2)throw new InvalidOperationException("显示器尺寸无效。");
                area=area.IsEmpty?screen:Rectangle.Union(area,screen);
            }
            if(area.IsEmpty)throw new InvalidOperationException("没有可用的显示器。");
            return area;
        }

        internal static void CheckLayout(Dictionary<string,Rectangle> original,Dictionary<string,Rectangle> current)
        {
            Rectangle actual;
            foreach(var pair in original){
                if(original.Count!=current.Count || !current.TryGetValue(pair.Key,out actual) || actual!=pair.Value)
                    throw new InvalidOperationException("显示器已断开或布局发生变化，请重新选择录制范围。");
            }
        }

        static string Arguments(Rectangle area)
        {
            const string common = "-hide_banner -loglevel info -nostats -progress pipe:1 -stats_period 0.2 -n ";
#if MEETINGAI_VIDEO_FIXTURE
            const string input = "-f lavfi -i testsrc2=size=960x540:rate=10,realtime ";
#else
            string input = String.Format(CultureInfo.InvariantCulture,
                "-f gdigrab -framerate 10 -draw_mouse 1 -show_region 0 -probesize 32 " +
                "-offset_x {0} -offset_y {1} -video_size {2}x{3} -i desktop ",
                area.X, area.Y, area.Width, area.Height);
#endif
            double scale = Math.Min(1.0, Math.Min(1920.0 / area.Width, 1080.0 / area.Height));
            int w = Math.Max(2, (int)Math.Round(area.Width * scale / 2) * 2);
            int h = Math.Max(2, (int)Math.Round(area.Height * scale / 2) * 2);
            // VFR keeps time even if the desktop stalls. Short Matroska
            // clusters keep previously written frames usable after interruption.
            return common + input + "-map 0:v:0 -an -vf scale=" + w + ":" + h +
                ":flags=fast_bilinear,setsar=1 -c:v libx264 -preset ultrafast -tune zerolatency " +
                "-threads:v 3 -pix_fmt yuv420p -g 20 -crf 21 -maxrate 6M -bufsize 12M " +
                "-fps_mode vfr -cluster_time_limit 1000 -flush_packets 1 screen.mkv";
        }

        void NoteInput(object sender, DataReceivedEventArgs evt)
        {
            // gdigrab normally exposes a Unix timestamp for the first frame.
            // Reject relative timestamps and clock changes. Fall back to the
            // instant the first input header was received.
            string line = evt.Data;
            if (line == null || !line.Contains("Duration:")) return;
            long ticks = clock.Elapsed.Ticks;
            const string token = "start: ";
            int p = line.IndexOf(token, StringComparison.Ordinal);
            double unix;
            if (p >= 0 && double.TryParse(line.Substring(p+token.Length).Split(',')[0],
                    NumberStyles.Float, CultureInfo.InvariantCulture, out unix))
            {
                double delta = unix - (origin - 621355968000000000L) / (double)TimeSpan.TicksPerSecond;
                if (delta >= 0 && delta < clock.Elapsed.TotalSeconds + 0.1)
                    ticks = (long)(delta * TimeSpan.TicksPerSecond);
            }
            Interlocked.CompareExchange(ref reportedTime, Math.Max(1, ticks), 0);
        }

        void Progress(object sender, DataReceivedEventArgs evt)
        {
            string line = evt.Data;
            long frames;
            if (line != null && line.StartsWith("frame=", StringComparison.Ordinal) &&
                long.TryParse(line.Substring(6), out frames) && frames > 0)
            {
                // FFmpeg may emit progress even after a stall. Only new frames count.
                if (frames > Interlocked.Read(ref previousFrame))
                {
                    Interlocked.Exchange(ref previousFrame, frames);
                    Interlocked.Exchange(ref lastFrame, clock.ElapsedMilliseconds + 1);
                }
            }
        }
        long previousFrame;

        // Only BGRA frames from the selected GraphicsCaptureItem enter this pipe.
        // No gdigrab source, desktop coordinates or untrusted window caption.
        void RunWindow()
        {
            bool active=false;
            WindowCapture source=null;
            try {
                if(File.Exists(Path.Combine(folder,"screen.mkv")))
                    throw new IOException("录屏文件已存在，已保留原文件。");
                source=new WindowCapture(window);
                int width=source.Width,height=source.Height;
                byte[] blank=null;
                using(var job=Job.Create())
                using(var child=new Process()){
                    child.StartInfo=new ProcessStartInfo {
                        FileName=Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"..","bin","ffmpeg.exe")),
                        WorkingDirectory=folder, UseShellExecute=false, CreateNoWindow=true,
                        WindowStyle=ProcessWindowStyle.Hidden, RedirectStandardInput=true,
                        RedirectStandardError=true, RedirectStandardOutput=true,
                        Arguments="-nostdin -hide_banner -loglevel error -nostats -progress pipe:1 -stats_period 0.2 -n "+
                            "-f rawvideo -pixel_format bgra -video_size "+source.Width+"x"+source.Height+
                            " -framerate 10 -use_wallclock_as_timestamps 1 -i pipe:0 -an -vf setsar=1 "+
                            "-c:v libx264 -preset ultrafast -tune zerolatency -threads:v 3 -pix_fmt yuv420p "+
                            "-g 20 -crf 21 -maxrate 6M -bufsize 12M -fps_mode vfr "+
                            "-cluster_time_limit 1000 -flush_packets 1 screen.mkv"
                    };
                    child.OutputDataReceived+=Progress;
                    if(!child.Start())throw new IOException("无法启动视频编码器。");
                    try {
                        if(!Job.AssignProcessToJobObject(job,child.Handle))
                            throw new IOException("无法安全管理视频编码器。");
                        child.BeginOutputReadLine();
                        child.BeginErrorReadLine();
                        var pipe=child.StandardInput.BaseStream;
                        long next=0, offset=-1;
                        using(var watchdog=new System.Threading.Timer(delegate{
                            try {if(!child.HasExited)child.Kill();} catch(Exception){}
                        },null,Timeout.Infinite,Timeout.Infinite)){
                            while(!stop.WaitOne(0)){
                                if(child.HasExited)throw new IOException("视频编码器已停止，请检查磁盘空间。");
                                if(!active && clock.ElapsedMilliseconds>6500)
                                    throw new TimeoutException("无法取得窗口画面，请还原窗口并检查录制权限。");
                                // A meeting can open a separate sharing window. Replace the
                                // target only on an explicit pick in the same-client menu.
                                var picked=Interlocked.Exchange(ref requested,null);
                                try {
                                    if(picked!=null){
                                        if(ReviewToolbar!=null)ReviewToolbar(null);
                                        if(source!=null)source.Dispose();
                                        source=null;
                                        source=new WindowCapture(picked,width,height);
                                        lost=false;
                                        error=null;
                                    }
                                    if(source!=null){
                                        source.Sample();
                                        if(ReviewToolbar!=null)ReviewToolbar(source);
                                    }
                                } catch(Exception ex) {
                                    if(ReviewToolbar!=null)ReviewToolbar(null);
                                    if(!active)throw;
                                    if(source!=null)source.Dispose();
                                    source=null;
                                    lost=true;
                                    error="所选窗口不可用，请点击录制来源重选。"+
                                        (ex is COMException?"":ex.Message);
                                }
                                paused=source!=null && source.Paused;
                                if(paused || lost)missing=true;
                                if(!active && (source==null || !source.HasPicture)){stop.WaitOne(15);continue;}
                                if(source==null && blank==null)blank=new byte[width*height*4];
                                byte[] pixels=source==null?blank:source.Pixels;
                                if(offset<0){
                                    offset=clock.ElapsedMilliseconds;
                                    next=offset;
                                    File.WriteAllText(Path.Combine(folder,"screen-offset.txt"),
                                        (offset/1000.0).ToString("0.000",CultureInfo.InvariantCulture),Encoding.ASCII);
                                }
                                watchdog.Change(6000,Timeout.Infinite);
                                try {pipe.Write(pixels,0,pixels.Length);}
                                finally {watchdog.Change(Timeout.Infinite,Timeout.Infinite);}
                                if(!active && Interlocked.Read(ref lastFrame)>0){
                                    active=true;
                                    started.Set();
                                }
                                next+=100;
                                long now=clock.ElapsedMilliseconds;
                                if(next<now)next=now;
                                stop.WaitOne((int)Math.Min(100,next-now));
                            }
                        }
                    } finally {
                        if(!child.HasExited){
                            try {child.StandardInput.BaseStream.Close();} catch(IOException){}
                            if(!child.WaitForExit(3500)){
                                child.Kill();
                                throw new TimeoutException("保存窗口录像超时。");
                            }
                        }
                    }
                    var file=new FileInfo(Path.Combine(folder,"screen.mkv"));
                    if(child.ExitCode!=0 || !file.Exists || file.Length<1)
                        throw new IOException("录像保存不完整，请检查磁盘空间。");
                    // A meeting often closes before the user clicks Stop. The saved
                    // report flags this gap, without leaving an obsolete retry prompt.
                    if(lost)error=null;
                }
            } catch(Exception ex){
                error=(active?"窗口录制中断。":"未能开始窗口录制。")+
                    (ex is COMException?"Windows 无法捕获所选窗口（"+ex.HResult.ToString("X8")+"）。":ex.Message);
            } finally {
                if(source!=null)try {source.Dispose();} catch(Exception){}
                paused=false;
                lost=false;
                started.Set();
                if(active && error!=null && warning!=null)
                    ThreadPool.QueueUserWorkItem(delegate{
                        try {warning(error);} catch(InvalidOperationException){}
                    });
            }
        }

        void Run()
        {
            bool active = false;
            try
            {
                string target = Path.Combine(folder, "screen.mkv");
                if (File.Exists(target)) throw new IOException("录屏文件已存在，已保留原文件。");
                var layout = Screens();
                var bounds = CaptureBounds(layout.Values);
                var info = new ProcessStartInfo {
                    FileName = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,
                                                            "..", "bin", "ffmpeg.exe")),
                    WorkingDirectory = folder,
                    Arguments = Arguments(bounds),
                    UseShellExecute = false, CreateNoWindow = true,
                    WindowStyle = ProcessWindowStyle.Hidden,
                    RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
                };
                if (!File.Exists(info.FileName)) throw new FileNotFoundException("缺少 bin\\ffmpeg.exe。");
                using (var job = Job.Create())
                using (var child = new Process { StartInfo = info })
                {
                    child.OutputDataReceived += Progress;
                    child.ErrorDataReceived += NoteInput;
                    if (!child.Start()) throw new InvalidOperationException("无法启动录屏进程。");
                    try
                    {
                        if (!Job.AssignProcessToJobObject(job, child.Handle))
                            throw new Win32Exception(Marshal.GetLastWin32Error(), "无法安全管理录屏进程。");
                        child.BeginErrorReadLine();
                        child.BeginOutputReadLine();
                        while (Interlocked.Read(ref lastFrame) == 0)
                        {
                            if (child.WaitForExit(25))
                                throw new IOException("未能取得画面，请检查显示器和磁盘空间。");
                            if (clock.ElapsedMilliseconds > 5000)
                                throw new TimeoutException("等待首帧超时，请检查显示器。");
                        }
                        CheckLayout(layout,Screens());
                        long offset = Interlocked.Read(ref reportedTime);
                        if (offset == 0) offset = Math.Max(0, clock.Elapsed.Ticks - TimeSpan.TicksPerMillisecond * 200);
                        File.WriteAllText(Path.Combine(folder, "screen-offset.txt"),
                            (offset / (double)TimeSpan.TicksPerSecond).ToString("0.000", CultureInfo.InvariantCulture),
                            Encoding.ASCII);
                        active = true;
                        started.Set();
                        while (!stop.WaitOne(150))
                        {
                            if (child.HasExited)
                                throw new IOException("录屏进程提前退出，请检查磁盘空间。");
                            CheckLayout(layout,Screens());
                            if (clock.ElapsedMilliseconds - Interlocked.Read(ref lastFrame) > 10000)
                                throw new TimeoutException("超过十秒未收到新画面。");
                        }
                    }
                    finally
                    {
                        if (!child.HasExited)
                        {
                            try
                            {
                                child.StandardInput.BaseStream.WriteByte((byte)'q');
                                child.StandardInput.BaseStream.Flush();
                            }
                            catch (IOException) { }
                            if (!child.WaitForExit(2800))
                            {
                                child.Kill();
                                throw new TimeoutException("录屏进程超时，最后一段画面可能不完整。");
                            }
                        }
                    }
                    if (child.ExitCode != 0 || !File.Exists(target) || new FileInfo(target).Length <= 0)
                        throw new IOException("录屏保存不完整，请检查磁盘空间。");
                }
            }
            catch (Exception ex)
            {
                error = (active ? "录屏中断。" : "未能开始录屏。") + ex.Message;
            }
            finally
            {
                started.Set();
                if (active && error != null && warning != null)
                    ThreadPool.QueueUserWorkItem(delegate {
                        try { warning(error); }
                        catch (InvalidOperationException) { /* The window has closed. */ }
                    });
            }
        }

        // A non-inheritable job handle belongs solely to the recorder. Windows
        // closes it on crash or forced exit and terminates the encoder with it.
        static class Job
        {
            [StructLayout(LayoutKind.Sequential)]
            struct Limits
            {
                public long ProcessTime, JobTime;
                public uint Flags;
                public UIntPtr MinWorkingSet, MaxWorkingSet;
                public uint ActiveProcessLimit;
                public UIntPtr Affinity;
                public uint PriorityClass, SchedulingClass;
                public ulong Reads, Writes, Other, BytesRead, BytesWritten, BytesOther;
                public UIntPtr ProcessMemory, JobMemory, ProcessPeak, JobPeak;
            }

            [DllImport("kernel32.dll", SetLastError=true, CharSet=CharSet.Unicode)]
            static extern SafeFileHandle CreateJobObject(IntPtr attributes, string name);
            [DllImport("kernel32.dll", SetLastError=true)]
            static extern bool SetInformationJobObject(SafeFileHandle job, int type, ref Limits limits, int length);
            [DllImport("kernel32.dll", SetLastError=true)]
            internal static extern bool AssignProcessToJobObject(SafeFileHandle job, IntPtr process);

            internal static SafeFileHandle Create()
            {
                var job = CreateJobObject(IntPtr.Zero, null);
                var limits = new Limits { Flags = 0x2000 };  // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                if (job.IsInvalid || !SetInformationJobObject(job, 9, ref limits, Marshal.SizeOf(typeof(Limits))))
                {
                    int code = Marshal.GetLastWin32Error();
                    job.Dispose();
                    throw new Win32Exception(code, "无法为录屏创建进程保护。");
                }
                return job;
            }
        }
    }
}
