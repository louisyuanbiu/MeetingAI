using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using NAudio.CoreAudioApi;
using NAudio.Dsp;
using NAudio.Wave;

namespace MeetingAI
{
    // Both WASAPI clients live on the same worker. Packet timestamps are in
    // the common QueryPerformanceCounter time base, converted to 100 ns units.
    internal sealed class Capture : IDisposable
    {
        const int Rate = 16000;
        const int Chunk = Rate * 30;
        const long Units = 10000000;
        readonly ManualResetEvent started = new ManualResetEvent(false);
        readonly ManualResetEvent finish = new ManualResetEvent(false);
        readonly Action<string> warning;
        readonly string folder;
        readonly bool scoped, room, followMute, viaToolbar;
        readonly string appId;
        readonly ZoomWindow target;
        readonly MicGate gate;
        volatile int micStatus;
#if MEETINGAI_LIVE_CHECK
        internal volatile int MicStarts,MicStops;
        internal int MicPackets {get{return probeSink==null?0:probeSink.MicPackets;}}
        volatile Chunks probeSink;
        readonly bool probeOutput;
        internal string SampleOutput()
        {
            var sink=probeSink;
            return sink==null?"packets=0 peak=0.000000 tone=0.000000":sink.SampleOutput();
        }
#endif
        public int MicrophoneState {get{return micStatus;}}
        public bool MicHeld {get{return gate!=null && gate.Held;}}
        public void HoldMic(bool hold){if(gate!=null)gate.Hold(hold);}
        public string MicWarning {get;private set;}
        volatile bool disconnected;
        public bool SourceDisconnected {get{return disconnected;}}
        Thread thread;
        Exception error;
        volatile float outputLevel, inputLevel;
        bool disposed;

        public float OutputLevel { get { return outputLevel; } }
        public float InputLevel { get { return inputLevel; } }
        public string Error { get { return error == null ? null : error.Message; } }
        public string OutputName { get; private set; }
        public string InputName { get; private set; }

        public static string[] Devices(bool mic)
        {
            var names = new List<string>();
            using (var e = new MMDeviceEnumerator())
                foreach (var device in e.EnumerateAudioEndPoints(
                    mic ? DataFlow.Capture : DataFlow.Render, DeviceState.Active))
                    using (device) names.Add(device.FriendlyName);
            return names.ToArray();
        }

        public static string DefaultName(bool mic)
        {
            var flow = mic ? DataFlow.Capture : DataFlow.Render;
            using (var e = new MMDeviceEnumerator())
            {
                if (!e.HasDefaultAudioEndpoint(flow, Role.Multimedia)) return "";
                using (var device = e.GetDefaultAudioEndpoint(flow, Role.Multimedia))
                    return device.FriendlyName;
            }
        }

        static MMDevice Find(MMDeviceEnumerator e, bool mic, string name)
        {
            var flow = mic ? DataFlow.Capture : DataFlow.Render;
            if (String.IsNullOrEmpty(name))
            {
                if (!e.HasDefaultAudioEndpoint(flow, Role.Multimedia))
                    throw new InvalidOperationException(mic ? "未检测到默认麦克风" : "未检测到默认扬声器");
                return e.GetDefaultAudioEndpoint(flow, Role.Multimedia);
            }
            foreach (var d in e.EnumerateAudioEndPoints(flow, DeviceState.Active))
            {
                if (d.FriendlyName == name) return d;
                d.Dispose();
            }
            throw new InvalidOperationException("设备已断开，请重新选择 " + name);
        }

        public Capture(string folder, string output, string input, Action<string> warning,
                       bool scoped=false,ZoomWindow target=null,string sourceId=null,bool manual=false,bool selectedVideo=false)
        {
            this.folder = folder;
            this.scoped=scoped;
            appId=sourceId??(scoped?"zoom":"device");
#if MEETINGAI_LIVE_CHECK
            // Only the explicit sourceId CLI uses the output meter. The older
            // mic-toggle checker continues to discard both streams unread.
            probeOutput=sourceId!=null;
#endif
            room=appId=="room";
            if((scoped?!MeetingApp.IsClient(appId):(!room && appId!="device")) ||
               (target!=null && target.App!=appId) || (manual && !scoped))
                throw new ArgumentException("会议来源不匹配，请重选。");
            followMute=scoped && !manual;
#if MEETINGAI_VISUAL_MIC
            viaToolbar=followMute && selectedVideo && target!=null &&
                (appId=="tencent" || appId=="feishu");
#else
            viaToolbar=false;
#endif
            if(scoped || room){
                gate=new MicGate(viaToolbar);
                if(manual)gate.Hold(true);
            }
            this.target=target;
            OutputName = output;
            InputName = input;
            this.warning = warning;
        }

#if MEETINGAI_VISUAL_MIC
        long identityChecked,lastReview;
        internal void ReviewToolbar(WindowCapture picture)
        {
            if(!viaToolbar || gate.Held)return;
            long now=Now();
            // Sparse source updates are normal. A stalled sampling loop is
            // different: frames (including a mute) could have been missed.
            if(lastReview!=0 && now-lastReview>MicGate.Margin)gate.Invalidate();
            lastReview=now;
            long version=gate.Revision;
            if(picture==null || picture.Target.Handle!=target.Handle || picture.Paused || picture.Resizing || disconnected ||
               !target.IsValid() || target.Hidden || target.Minimized){gate.Invalidate();return;}
            long frame=picture.FreshTime;
            if(frame==0)return; // the last valid state will automatically expire
            if(now<frame || now-frame>MicGate.MaxAge){gate.Invalidate();return;}
            int result=0;
            try {
                if(appId=="feishu"){
                    if(!target.IsMeeting || target.Title!="飞书会议"){gate.Invalidate();return;}
                    result=FeishuMic.Inspect(picture.Pixels,picture.Width,picture.Height,picture.ToolbarScale);
                } else {
                    if(identityChecked==0 || now-identityChecked>Units*2){
                        var root=System.Windows.Automation.AutomationElement.FromHandle(target.Handle);
                        if(root==null || root.Current.ProcessId!=target.ProcessId ||
                           root.Current.AutomationId!="QApplication.wemeet://page/inmeeting_revision"){
                            gate.Invalidate();return;
                        }
                        identityChecked=Now();
                    }
                    result=TencentMic.Inspect(picture.Pixels,picture.Width,picture.Height);
                }
            } catch(Exception){result=0;}
            gate.Observe(result,frame,Now(),version);
        }
#endif
        public void Start()
        {
            if (disposed || thread != null) throw new InvalidOperationException("请新建录音会话");
            thread = new Thread(Run) { IsBackground = true, Name = "MeetingAI WASAPI" };
            thread.SetApartmentState(ApartmentState.MTA);
            thread.Start();
            started.WaitOne();
            if (error != null) throw error;
        }

        public void Stop()
        {
            if (disposed || thread == null) return;
            finish.Set();
            if (thread != Thread.CurrentThread) thread.Join();
        }

        public void Dispose()
        {
            if (disposed) return;
            Stop();
            disposed = true;
            started.Dispose();
            finish.Dispose();
        }

        static long Now()
        {
            return (long)(Stopwatch.GetTimestamp() * ((double)Units / Stopwatch.Frequency));
        }

        void Run()
        {
            long origin = 0, elapsed = 0;
            Chunks audio = null;
            MicTimeline timeline=null;
            string stage = "创建录音文件夹";
            try
            {
                string name=MeetingApp.Name(appId);
                audio = new Chunks(folder,gate!=null,room,viaToolbar);
#if MEETINGAI_LIVE_CHECK
                if(!followMute || target==null || !target.IsValid() ||
                   (!probeOutput && (appId!="zoom" || !target.IsMeeting)))
                    throw new InvalidOperationException("需要一个明确的会议窗口。");
                audio.ProbeOutput=probeOutput;
                probeSink=audio;
#endif
                stage = scoped?"连接 "+name+" 独立音频":room?"连接现场麦克风":"打开扬声器";
                using (var e = new MMDeviceEnumerator())
                {
                    var selected=scoped?ZoomAudio.Select(target,e,appId):null;
                    using (var app = scoped?new ProcessAudio(selected.ProcessId):null)
                    using (var speaker = scoped || room?null:Find(e, false, OutputName))
                    using (var speakerClient = speaker==null?null:speaker.AudioClient)
                    {
                        if(scoped && !selected.Alive)throw new InvalidOperationException(name+" 音频进程已退出。");
                        OutputName = room?"不采集电脑声音":scoped?"仅 "+name+" 进程音频":speaker.FriendlyName;
                        var output=scoped?app.Client:speakerClient;
                        var loopback = room?null:new Source(output, false,scoped?app.Format:null);
                        stage = "打开麦克风（请检查系统麦克风权限）";
                        using (var mic = Find(e, true, InputName))
                        using (var input = mic.AudioClient)
                        using (var monitor=followMute && !viaToolbar?new ZoomMute(selected.Controls,gate):null)
                        {
                            InputName = mic.FriendlyName;
                            var voice = new Source(input, true);
                            if(gate==null){input.Start();micStatus=1;}
                            if(output!=null){
                                stage = scoped?"启动 "+name+" 独立音频":"启动扬声器回录";
                                output.Start();
                            }
                            if(scoped && !selected.Alive)throw new InvalidOperationException(name+" 音频进程已退出。");
                            origin = Now();
                            if(gate!=null)timeline=new MicTimeline(gate,audio,origin,followMute,name);
                            started.Set();
                            long nextCheck=0, micStarted=0;
                            bool stopping;
                            do
                            {
                                stopping = finish.WaitOne(10);
#if MEETINGAI_LIVE_CHECK
                                if(Now()-origin>=100*Units || !target.IsValid() || disconnected)stopping=true;
#endif
                                long now = Now();
                                stage = "录音中断";
                                if (now - origin - elapsed > 10 * Units)
                                    throw new InvalidOperationException("电脑可能已休眠，已保存中断前的录音。");
                                elapsed = now - origin;
                                stage = "读取会议声 " + OutputName;
                                if(scoped && !disconnected && elapsed>=nextCheck){
                                    nextCheck=elapsed+Units/2;
                                    disconnected=!selected.Alive;
                                }
                                try {
                                    outputLevel = room || disconnected?0:Math.Max(outputLevel * 0.93f, loopback.Drain(audio, origin));
                                } catch(COMException) {
                                    if(!scoped)throw;
                                    disconnected=true;
                                    outputLevel=0;
                                }
                                stage = "读取麦克风 " + InputName;
                                if(timeline!=null){
                                    bool wasOpen=timeline.Open;
                                    int state=timeline.Tick(Now(),!disconnected,!stopping);
                                    if(wasOpen && !timeline.Open){
                                        input.Stop();
#if MEETINGAI_LIVE_CHECK
                                        MicStops=MicStops+1;
#endif
                                        input.Reset();
                                        voice.ClearMic();
                                        inputLevel=0;
                                    }else if(!wasOpen && timeline.Open){
                                        input.Start();
#if MEETINGAI_LIVE_CHECK
                                        MicStarts=MicStarts+1;
#endif
                                        micStarted=Now();
                                    }
                                    micStatus=state;
                                }
                                if(timeline==null || timeline.Open)
                                    inputLevel = Math.Max(inputLevel * 0.93f, voice.Drain(audio, origin,micStarted));
                                stage = "保存录音";
                                audio.Flush(elapsed, false);
                            } while (!stopping);
                            stage = "关闭音频设备";
                            if(timeline==null)input.Stop();
                            try {if(output!=null)output.Stop();} catch(COMException) {if(!disconnected)throw;}
                        }
                    }
                }
            }
            catch (Exception ex)
            {
                error = new InvalidOperationException(stage + "失败，" + ex.Message, ex);
            }
            finally
            {
                if (origin != 0)
                {
                    if(timeline!=null){
                        timeline.Finish();
                        MicWarning=timeline.Warning;
                    }
                    try { audio.Flush(elapsed, true); }
                    catch (Exception ex) { error = new IOException("无法保存录音，" + ex.Message, ex); }
                }
                micStatus=0;
                outputLevel = inputLevel = 0;
                started.Set();
                if (origin != 0 && error != null && warning != null)
                    ThreadPool.QueueUserWorkItem(delegate
                    {
                        try { warning(error.Message); }
                        catch (InvalidOperationException) { /* UI already closed. */ }
                    });
            }
        }

        // Mic samples after the last fresh, positive observation are provisional.
        // Do not publish them to WAV, the ASR worker or the merged media. Retire
        // the pending tail on every interruption, shutdown and exception.
        internal sealed class MicTimeline
        {
            readonly MicGate gate;
            readonly Chunks audio;
            readonly long origin;
            readonly bool follow;
            readonly string name;
            long epoch,approved,uncertain,previous;
            bool everOpen,known;
            internal bool Open {get;private set;}
            internal string Warning {get{
                if(!follow)return "";
                if(!everOpen && !known)return "未能确认 "+name+" 静音状态，麦克风全程暂停，仅保留会议声。";
                if(uncertain>=Units*2)return "部分时段无法确认 "+name+" 静音状态，这些时段的麦克风已暂停。";
                return "";
            }}
            internal MicTimeline(MicGate gate,Chunks audio,long origin,bool follow=true,string name="Zoom")
            {
                this.follow=follow;this.name=name;
                this.gate=gate;this.audio=audio;this.origin=origin;previous=origin;
            }
            internal int Tick(long now,bool connected,bool running)
            {
                long evidence,version;
                int state=gate.Read(now,out evidence,out version);
                // Manual and in-room recording use the same pause and stale-packet
                // protections. No accessibility monitor is created in those modes.
                if(!follow && state!=-2){state=1;evidence=now;}
                if(!connected || !running){
                    if(!follow && Open && connected && state==1 && version==epoch)
                        approved=Math.Max(0,now-origin);
                    state=0;
                }
                if(state==0)uncertain+=Math.Max(0,now-previous);
                else known=true;
                previous=now;
                if(Open && (state!=1 || version!=epoch)){
                    Finish();
                    if(state==1)return 0;
                }
                if(state==1){
                    epoch=version;
                    approved=Math.Max(0,evidence-origin-MicGate.Margin);
                    Open=everOpen=true;
                }
                return state;
            }
            internal void Finish()
            {
                if(Open)audio.EraseMicAfter(approved);
                Open=false;
            }
        }

        sealed class Source
        {
#if MEETINGAI_LIVE_CHECK
            readonly bool processOutput;
#endif
            readonly AudioCaptureClient capture;
            readonly int frameBytes, rate;
            Track track;
            readonly WaveFormat format;
            byte[] data = new byte[0];

            public Source(AudioClient client, bool mic,WaveFormat initializedFormat=null)
            {
#if MEETINGAI_LIVE_CHECK
                processOutput=!mic && initializedFormat!=null;
#endif
                format = initializedFormat??client.MixFormat;
                track = new Track(format, mic);
                rate = format.SampleRate;
                frameBytes = format.BlockAlign;
                if(initializedFormat==null)
                    client.Initialize(AudioClientShareMode.Shared,
                        mic ? AudioClientStreamFlags.None : AudioClientStreamFlags.Loopback,
                        Units / 3, 0, format, Guid.Empty);
                capture = client.AudioCaptureClient;
            }

            public void ClearMic()
            {
                Array.Clear(data,0,data.Length);
                track=new Track(format,true);
            }

            public float Drain(Chunks audio, long origin,long notBefore=0)
            {
                float peak = 0;
                while (capture.GetNextPacketSize() > 0)
                {
                    int frames;
                    long devicePosition, time;
                    AudioClientBufferFlags flags;
                    var p = capture.GetBuffer(out frames, out flags, out devicePosition, out time);
                    if (frames == 0) break;
                    bool silent = (flags & AudioClientBufferFlags.Silent) != 0;
                    try
                    {
#if MEETINGAI_LIVE_CHECK
                        // No mic samples are read. For process output only,
                        // reduce PCM in place to counters, then discard.
                        if(processOutput && audio.ProbeOutput)
                            audio.Observe(silent?IntPtr.Zero:p,frames);
                        silent=true;
#endif
                        if (!silent)
                        {
                            int bytes = frames * frameBytes;
                            if (data.Length < bytes) data = new byte[bytes];
                            Marshal.Copy(p, data, 0, bytes);
                        }
                    }
                    finally { capture.ReleaseBuffer(frames); }
                    long now = Now();
                    if ((flags & AudioClientBufferFlags.TimestampError) != 0 ||
                        time < now - Units || time > now + Units / 5)
                        time = now - frames * Units / rate;
                    // Discard a driver packet straddling the confirmed start rather
                    // than carrying any pre-unmute samples into the resampler.
                    if(notBefore!=0 && time<notBefore)continue;
                    peak = Math.Max(peak, track.Add(audio, time - origin, silent ? null : data, frames));
                }
                return peak;
            }
        }

        sealed class Track
        {
            readonly bool mic, floating;
            readonly int channels, bits;
            readonly WdlResampler resampler = new WdlResampler();
            readonly float[] converted;
            long next = -1;

            public Track(WaveFormat format, bool mic)
            {
                this.mic = mic;
                channels = format.Channels;
                bits = format.BitsPerSample;
                var extended = format as WaveFormatExtensible;
                var encoding = extended == null ? format.Encoding : extended.ToStandardWaveFormat().Encoding;
                floating = encoding == WaveFormatEncoding.IeeeFloat && bits == 32;
                if (!floating && !(encoding == WaveFormatEncoding.Pcm && (bits == 16 || bits == 24 || bits == 32)))
                    throw new NotSupportedException("不支持此音频格式 " + format);
                resampler.SetMode(true, 2, false);
                resampler.SetFeedMode(true);
                resampler.SetRates(format.SampleRate, Rate);
                converted = new float[Rate];
            }

            float Sample(byte[] data, int p)
            {
                if (floating) return BitConverter.ToSingle(data, p);
                if (bits == 16) return BitConverter.ToInt16(data, p) / 32768f;
                if (bits == 32) return BitConverter.ToInt32(data, p) / 2147483648f;
                return ((data[p] << 8) | (data[p+1] << 16) | (data[p+2] << 24)) / 2147483648f;
            }

            public float Add(Chunks audio, long time, byte[] data, int frames)
            {
                long position = time * Rate / Units;
                // Ignore packet timing jitter. Re-anchor after missing periods
                // (e.g. the speaker goes idle) and correct independent clocks.
                if (next == -1 || Math.Abs(next - position) > Rate / 125)
                {
                    resampler.Reset();
                    next = position;
                }
                float[] samples;
                int index;
                resampler.ResamplePrepare(frames, 1, out samples, out index);
                if (data == null) Array.Clear(samples, index, frames);
                else for (int i = 0, p = 0; i < frames; i++)
                {
                    float sum = 0;
                    for (int ch = 0; ch < channels; ch++, p += bits / 8)
                        sum += Sample(data, p);
                    samples[index+i] = sum / channels;
                }
                int count = resampler.ResampleOut(converted, 0, frames, converted.Length, 1);
                float peak = audio.Write(mic, next, converted, count);
                next += count;
                return peak;
            }
        }

        internal sealed class Chunks
        {
#if MEETINGAI_LIVE_CHECK
            // Standalone opt-in test: no paths, files, audio backlog, workers or upload.
            internal int MicPackets;
            internal bool ProbeOutput;
            readonly object stats=new object();
            int packets;
            long frames;
            double peak,u,v;
            // ProcessAudio requests 48 kHz 16-bit interleaved stereo. Only
            // two oscillator states are needed for the 997 Hz measurement.
            static readonly double k997=2*Math.Cos(2*Math.PI*997/48000);
            internal void Observe(IntPtr stereo,int count)
            {
                lock(stats){
                    packets++;
                    frames+=count;
                    for(int i=0;i<count;i++){
                        double a=0,b=0;
                        if(stereo!=IntPtr.Zero){
                            a=Marshal.ReadInt16(stereo,i*4)/32768.0;
                            b=Marshal.ReadInt16(stereo,i*4+2)/32768.0;
                            peak=Math.Max(peak,Math.Max(Math.Abs(a),Math.Abs(b)));
                        }
                        double next=(a+b)*.5+k997*u-v;
                        v=u;u=next;
                    }
                }
            }
            internal string SampleOutput()
            {
                lock(stats){
                    double tone=frames==0?0:2*Math.Sqrt(Math.Max(0,u*u+v*v-k997*u*v))/frames;
                    string s=string.Format(System.Globalization.CultureInfo.InvariantCulture,
                        "packets={0} peak={1:F6} tone={2:F6}",packets,peak,tone);
                    packets=0;frames=0;peak=u=v=0;
                    return s;
                }
            }
            public Chunks(string unused,bool protectedMic=false,bool micOnly=false,bool toolbar=false) { }
            public float Write(bool mic,long start,float[] samples,int count)
            {
                if(mic && count>0)Interlocked.Increment(ref MicPackets);
                Array.Clear(samples,0,count);
                return 0;
            }
            internal void EraseMicAfter(long time) { }
            public void Flush(long elapsed,bool final) { }
#else
            readonly string path;
            readonly byte[] bytes = new byte[2 * Chunk];
            // Zero-initialized buffers preserve silent intervals on both clocks.
            readonly Dictionary<long, short[][]> pending = new Dictionary<long, short[][]>();
            long first;
            readonly long delay;
            readonly bool micOnly;
            public Chunks(string folder,bool protectedMic=false,bool micOnly=false,bool toolbar=false)
            {
                this.micOnly=micOnly;
                delay=toolbar?3*Units:protectedMic?MicGate.WriteDelay:Units/2;
                path = Directory.CreateDirectory(Path.Combine(folder, "audio")).FullName;
                if (Directory.GetFiles(path, "000000.*").Length != 0)
                    throw new IOException("此目录已有录音，请使用新目录。");
            }

            short[][] Get(long index)
            {
                short[][] pair;
                if (!pending.TryGetValue(index, out pair))
                    pending[index] = pair = new[] { micOnly?null:new short[Chunk], new short[Chunk] };
                return pair;
            }

            public float Write(bool mic, long start, float[] samples, int count)
            {
                if(micOnly && !mic)return 0;
                float peak = 0;
                int i = (int)Math.Max(0, first * Chunk - start);
                while (i < count)
                {
                    int offset = (int)((start + i) % Chunk);
                    var dst = Get((start + i) / Chunk)[mic ? 1 : 0];
                    while (i < count && offset < Chunk)
                    {
                        float value = Math.Max(-1, Math.Min(1, samples[i++]));
                        dst[offset++] = (short)(value * 32767);
                        peak = Math.Max(peak, Math.Abs(value));
                    }
                }
                return peak;
            }

            internal void EraseMicAfter(long time)
            {
                long cutoff=Math.Max(0,time)*Rate/Units;
                foreach(var entry in pending){
                    long relative=cutoff-entry.Key*Chunk;
                    if(relative>=Chunk)continue;
                    int from=(int)Math.Max(0,relative);
                    Array.Clear(entry.Value[1],from,Chunk-from);
                }
            }
            public void Flush(long elapsed, bool final)
            {
                // Allow late packets up to the negotiated WASAPI buffer duration.
                long end = (elapsed-(final?0:delay))*Rate/Units;
                while (end - first * Chunk >= (final ? 1 : Chunk))
                {
                    int count = (int)Math.Min(Chunk, end - first * Chunk);
                    string prefix = Path.Combine(path, first.ToString("D6"));
                    var pair = Get(first);
                    if(!micOnly)Save(prefix + ".out.wav", pair[0], count);
                    Save(prefix + ".mic.wav", pair[1], count);
                    using (File.Create(prefix + ".ready")) { }
                    pending.Remove(first++);
                }
            }

            void Save(string target, short[] samples, int count)
            {
                Buffer.BlockCopy(samples, 0, bytes, 0, count * 2);
                using (var writer = new WaveFileWriter(target + ".part", new WaveFormat(Rate, 16, 1)))
                    writer.Write(bytes, 0, count * 2);
                File.Move(target + ".part", target);
            }
#endif
        }

        // Offline self-test. Neither opens endpoints nor plays audio.
        public static void Simulate(string folder)
        {
            var audio = new Chunks(folder);
            var output = new Track(WaveFormat.CreateIeeeFloatWaveFormat(48000, 2), false);
            var input = new Track(new WaveFormat(44100, 16, 1), true);
            var stereo = new float[480 * 2];
            var mono = new short[441];
            var a = new byte[stereo.Length * 4];
            var b = new byte[mono.Length * 2];
            for (int i = 0; i < 480; i++)
                stereo[i*2] = stereo[i*2+1] = (float)(0.25 * Math.Sin(2 * Math.PI * 500 * i / 48000));
            for (int i = 0; i < 441; i++)
                mono[i] = (short)(4096 * Math.Sin(2 * Math.PI * 800 * i / 44100));
            Buffer.BlockCopy(stereo, 0, a, 0, a.Length);
            Buffer.BlockCopy(mono, 0, b, 0, b.Length);
            for (int i = 0; i < 3125; i++)
            {
                long time = i * (Units / 100);
                if (i < 200 || i >= 2900) output.Add(audio, time, a, 480);
                input.Add(audio, time, b, 441);
                audio.Flush(time, false);
            }
            audio.Flush(3125 * (Units / 100), true);
        }
    }
}
