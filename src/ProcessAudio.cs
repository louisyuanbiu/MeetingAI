using System;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using NAudio.CoreAudioApi;
using NAudio.CoreAudioApi.Interfaces;
using NAudio.Wasapi.CoreAudioApi.Interfaces;
using NAudio.Wave;

namespace MeetingAI
{
    // This endpoint is bound to one process tree. There is deliberately no
    // activation path to a physical playback device in this class.
    public sealed class ProcessAudio : IDisposable
    {
        internal AudioClient Client { get; private set; }
        internal WaveFormat Format { get; private set; }

        // AUDIOCLIENT_ACTIVATION_PARAMS: PROCESS_LOOPBACK, pid, INCLUDE_TARGET_PROCESS_TREE.
        [StructLayout(LayoutKind.Sequential)]
        struct Activation { internal uint Type, ProcessId, Mode; }
        [StructLayout(LayoutKind.Explicit,Size=24)]
        struct Variant
        {
            [FieldOffset(0)] internal ushort Type;
            [FieldOffset(8)] internal uint BlobSize;
            [FieldOffset(16)] internal IntPtr BlobData;
        }

        [ComImport, ComVisible(true), Guid("94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90"),
         InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        public interface IAgileObject { }

        [ComVisible(true), ClassInterface(ClassInterfaceType.None)]
        public sealed class Completion : IActivateAudioInterfaceCompletionHandler, IAgileObject
        {
            internal readonly TaskCompletionSource<IAudioClient> Result=new TaskCompletionSource<IAudioClient>();
            public void ActivateCompleted(IActivateAudioInterfaceAsyncOperation op)
            {
                try {
                    object client;
                    int hr;
                    op.GetActivateResult(out hr,out client);
                    Marshal.ThrowExceptionForHR(hr);
                    var output=client as IAudioClient;
                    if(output==null)throw new InvalidOperationException("系统没有返回进程音频接口。");
                    Result.TrySetResult(output);
                } catch(Exception ex) { Result.TrySetException(ex); }
            }
        }

        [DllImport("Mmdevapi.dll",CharSet=CharSet.Unicode,ExactSpelling=true)]
        static extern int ActivateAudioInterfaceAsync(string device,ref Guid iid,ref Variant activation,
            IActivateAudioInterfaceCompletionHandler completion, out IActivateAudioInterfaceAsyncOperation operation);

        static IAudioClient Open(int processId)
        {
            if(processId<=0 || IntPtr.Size!=8)throw new ArgumentException("无效的会议进程。");
            var args=new Activation{Type=1,ProcessId=(uint)processId,Mode=0};
            int bytes=Marshal.SizeOf(typeof(Activation));
            var config=new Variant{Type=65,BlobSize=(uint)bytes,BlobData=Marshal.AllocCoTaskMem(bytes)};
            var callback=new Completion();
            IActivateAudioInterfaceAsyncOperation operation=null;
            try {
                Marshal.StructureToPtr(args,config.BlobData,false);
                var iid=typeof(IAudioClient).GUID;
                Marshal.ThrowExceptionForHR(ActivateAudioInterfaceAsync(@"VAD\Process_Loopback",
                    ref iid,ref config,callback,out operation));
                var task=callback.Result.Task;
                if(Task.WhenAny(task,Task.Delay(5000)).GetAwaiter().GetResult()!=task)
                    throw new TimeoutException("等待 Windows 进程音频接口超时。");
                return task.GetAwaiter().GetResult();
            } finally {
                GC.KeepAlive(callback);
                if(operation!=null)Marshal.ReleaseComObject(operation);
                Marshal.FreeCoTaskMem(config.BlobData);
            }
        }

        internal ProcessAudio(int processId)
        {
            // Unlike an endpoint loopback, the virtual client does not provide
            // a device mix format. Request PCM explicitly and let Windows convert.
            Format=new WaveFormat(48000,16,2);
            Client=new AudioClient(Open(processId));
            try {
                Client.Initialize(AudioClientShareMode.Shared,
                    AudioClientStreamFlags.Loopback|AudioClientStreamFlags.AutoConvertPcm,
                    1000000,0,Format,Guid.Empty);
            } catch { Dispose();throw; }
        }
        public void Dispose()
        {
            if(Client!=null)Client.Dispose();
            Client=null;
        }
    }
}
