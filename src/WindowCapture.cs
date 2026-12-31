using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.WindowsRuntime;
using System.Threading;
using Windows.Foundation;
using Windows.Graphics;
using Windows.Graphics.Capture;
using Windows.Graphics.DirectX;
using Windows.Graphics.DirectX.Direct3D11;
using Windows.Graphics.Imaging;

namespace MeetingAI
{
    // A window capture item has one immutable HWND. No display surfaces enter this path.
    internal sealed class WindowCapture : IDisposable
    {
        [ComImport, Guid("3628E81B-3CAC-4C60-B7F4-23CE0E0C3356"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IGraphicsCaptureItemInterop
        {
            IntPtr CreateForWindow(IntPtr window, ref Guid iid);
        }
        [ComImport, Guid("5B0D3235-4DBA-4D44-865E-8F1D0E4FD04D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IMemoryBufferByteAccess
        {
            void GetBuffer(out IntPtr address, out uint length);
        }
        [DllImport("d3d11.dll", ExactSpelling=true)]
        static extern int D3D11CreateDevice(IntPtr adapter, int type, IntPtr software, uint flags,
            IntPtr levels, uint count, uint sdk, out IntPtr device, out int level, out IntPtr context);
        [DllImport("d3d11.dll", ExactSpelling=true)]
        static extern int CreateDirect3D11DeviceFromDXGIDevice(IntPtr dxgi, out IntPtr result);

        static IDirect3DDevice CreateDevice()
        {
            IntPtr device=IntPtr.Zero, context=IntPtr.Zero, dxgi=IntPtr.Zero, result=IntPtr.Zero;
            try {
                int level;
                int hr=D3D11CreateDevice(IntPtr.Zero,1,IntPtr.Zero,0x20,IntPtr.Zero,0,7,out device,out level,out context);
                if(hr<0)Marshal.ThrowExceptionForHR(hr);
                var iid=new Guid("54EC77FA-1377-44E6-8C32-88FD5F44C84C");
                Marshal.ThrowExceptionForHR(Marshal.QueryInterface(device,ref iid,out dxgi));
                Marshal.ThrowExceptionForHR(CreateDirect3D11DeviceFromDXGIDevice(dxgi,out result));
                return (IDirect3DDevice)Marshal.GetObjectForIUnknown(result);
            } finally {
                foreach(var p in new[]{result,dxgi,context,device}) if(p!=IntPtr.Zero)Marshal.Release(p);
            }
        }

        static GraphicsCaptureItem CreateItem(IntPtr hwnd)
        {
            var factory=(IGraphicsCaptureItemInterop)WindowsRuntimeMarshal.GetActivationFactory(typeof(GraphicsCaptureItem));
            var iid=new Guid("79C3F95B-31F7-4EC2-A464-632EF5D30760");
            IntPtr item=factory.CreateForWindow(hwnd,ref iid);
            if(item==IntPtr.Zero)throw new InvalidOperationException("无法绑定所选窗口。");
            try { return (GraphicsCaptureItem)Marshal.GetObjectForIUnknown(item); }
            finally { Marshal.Release(item); }
        }

        const DirectXPixelFormat Format=DirectXPixelFormat.B8G8R8A8UIntNormalized;
        readonly ZoomWindow target;
        IDirect3DDevice device;
        GraphicsCaptureItem item;
        GraphicsCaptureSession session;
        Direct3D11CaptureFramePool pool;
        SizeInt32 size;
        volatile bool closed;
        internal readonly int Width, Height;
        internal readonly byte[] Pixels;
        internal bool Paused { get; private set; }
        internal bool Resizing { get; private set; }
        internal bool HasPicture { get; private set; }
        internal long FreshTime { get; private set; }
        internal ZoomWindow Target { get {return target;} }

        [DllImport("user32.dll")]
        static extern uint GetDpiForWindow(IntPtr hwnd);
        internal double ToolbarScale {
            get {
                // Do not read a letterboxed bottom edge after a resize.
                if(size.Width<=0 || size.Height<=0 ||
                    Math.Abs(Width*1.0/size.Width-Height*1.0/size.Height)>0.003)return 0;
                return (GetDpiForWindow(target.Handle)/96.0)*Math.Min((double)Width/size.Width,(double)Height/size.Height);
            }
        }

        internal WindowCapture(ZoomWindow window, int outputWidth=0, int outputHeight=0)
        {
            target=window;
            if(!window.IsValid() || window.Minimized || window.Hidden)throw new InvalidOperationException("请先恢复所选窗口。");
            if(!GraphicsCaptureSession.IsSupported())throw new InvalidOperationException("系统不支持单窗口录制。");
            try {
                item=CreateItem(window.Handle);
                Check();
                item.Closed+=OnClosed;
                size=item.Size;
                if(size.Width<2 || size.Height<2)throw new InvalidOperationException("所选窗口太小。");
                double scale=Math.Min(1,Math.Min(1920.0/size.Width,1080.0/size.Height));
                Width=outputWidth>0?outputWidth:Math.Max(2,(int)Math.Round(size.Width*scale/2)*2);
                Height=outputHeight>0?outputHeight:Math.Max(2,(int)Math.Round(size.Height*scale/2)*2);
                Pixels=new byte[Width*Height*4];
                device=CreateDevice();
                pool=Direct3D11CaptureFramePool.CreateFreeThreaded(device,Format,2,size);
                session=pool.CreateCaptureSession(item);
                session.IsCursorCaptureEnabled=false;
                session.IncludeSecondaryWindows=false;
                // Throttle at the compositor too, if the Windows build supports it.
                try { session.MinUpdateInterval=TimeSpan.FromMilliseconds(80); }
                catch(Exception) { }
                Check();
                session.StartCapture();
            } catch { Dispose(); throw; }
        }

        void Check()
        {
            if(closed || !target.IsValid())
                throw new InvalidOperationException("所选窗口已关闭或失效，窗口录制已停止。");
        }
        void OnClosed(GraphicsCaptureItem sender, object args) { closed=true; }

        // Drain the pool before converting the newest complete texture. Discard
        // transition frames on resize: their unused region is undefined.
        internal void Sample()
        {
            FreshTime=0;
            Resizing=false;
            Check();
            if(target.Minimized || target.Hidden){
                if(!Paused)Array.Clear(Pixels,0,Pixels.Length);
                Paused=true;
                return;
            }
            if(Paused){
                pool.Recreate(device,Format,2,size);
                Paused=false;
            }
            Direct3D11CaptureFrame frame=null;
            SizeInt32 next=size;
            try {
                for(int n=0;n<3;n++){
                    var newer=pool.TryGetNextFrame();
                    if(newer==null)break;
                    if(frame!=null)frame.Dispose();
                    frame=newer;
                }
                if(frame==null)return;
                next=frame.ContentSize;
                if(next.Width<2 || next.Height<2){Resizing=true;return;}
                if(next.Width==size.Width && next.Height==size.Height){
                    Copy(frame);
                    Check();
                    TimeSpan? stamp=frame.SystemRelativeTime;
                    FreshTime=stamp.HasValue?stamp.Value.Ticks:0;
                    HasPicture=true;
                }
            } finally { if(frame!=null)frame.Dispose(); }
            if(next.Width!=size.Width || next.Height!=size.Height){
                Resizing=true;
                pool.Recreate(device,Format,2,next);
                size=next;
            }
        }

        void Copy(Direct3D11CaptureFrame frame)
        {
            var op=SoftwareBitmap.CreateCopyFromSurfaceAsync(frame.Surface,BitmapAlphaMode.Ignore);
            var watch=Stopwatch.StartNew();
            try {
                while(op.Status==AsyncStatus.Started){
                    if(watch.ElapsedMilliseconds>2000){op.Cancel();throw new TimeoutException("等待窗口画面超时。");}
                    Thread.Sleep(1);
                }
                using(var bitmap=op.GetResults())
                using(var buffer=bitmap.LockBuffer(BitmapBufferAccessMode.Read))
                using(var reference=buffer.CreateReference()){
                    IntPtr address;
                    uint length;
                    ((IMemoryBufferByteAccess)reference).GetBuffer(out address,out length);
                    var plane=buffer.GetPlaneDescription(0);
                    int w=size.Width,h=size.Height;
                    if(bitmap.PixelWidth<w || bitmap.PixelHeight<h || plane.StartIndex<0 ||
                       plane.Stride<4*w || (long)plane.StartIndex+(long)plane.Stride*(h-1)+4*w>length)
                        throw new InvalidOperationException("窗口画面尺寸异常。");
                    address=IntPtr.Add(address,plane.StartIndex);
                    if(w==Width && h==Height && plane.Stride==w*4){
                        Marshal.Copy(address,Pixels,0,Pixels.Length);
                        return;
                    }
                    // Preserve aspect ratio for window moves between monitors and live resizes.
                    var pin=GCHandle.Alloc(Pixels,GCHandleType.Pinned);
                    try {
                        using(var source=new Bitmap(w,h,plane.Stride,PixelFormat.Format32bppRgb,address))
                        using(var canvas=new Bitmap(Width,Height,Width*4,PixelFormat.Format32bppRgb,pin.AddrOfPinnedObject()))
                        using(var g=Graphics.FromImage(canvas)){
                            double scale=Math.Min((double)Width/w,(double)Height/h);
                            int x=Math.Max(1,(int)Math.Round(w*scale)), y=Math.Max(1,(int)Math.Round(h*scale));
                            g.Clear(Color.Black);
                            g.CompositingMode=CompositingMode.SourceCopy;
                            g.InterpolationMode=InterpolationMode.Bilinear;
                            g.DrawImage(source,new Rectangle((Width-x)/2,(Height-y)/2,x,y),0,0,w,h,GraphicsUnit.Pixel);
                        }
                    } finally {pin.Free();}
                }
            } finally { if(op.Status!=AsyncStatus.Started)op.Close(); }
        }

        public void Dispose()
        {
            if(item!=null) { try { item.Closed-=OnClosed; } catch(Exception){} item=null; }
            try { if(session!=null)session.Dispose(); }
            finally {
                session=null;
                try { if(pool!=null)pool.Dispose(); }
                finally {pool=null;if(device!=null)device.Dispose();device=null;}
            }
        }
    }
}
