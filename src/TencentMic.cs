using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using Windows.Foundation;
using Windows.Globalization;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;

namespace MeetingAI
{
    // Stateless verdict per frame. The caller supplies a verified in-meeting
    // window and handles frame freshness. Never OCR the meeting body or names.
    internal static class TencentMic
    {
        [ComImport, Guid("5B0D3235-4DBA-4D44-865E-8F1D0E4FD04D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IMemoryBufferByteAccess
        {
            void GetBuffer(out IntPtr address, out uint length);
        }
        [ThreadStatic] static OcrEngine engine;
        static readonly double[] scales={1.5,1,1.25,1.75,2,2.25,2.5};
        static int Px(double n) {return (int)Math.Round(n);}

        // Foreground width is an independent check against an OCR result
        // dropping the first two characters of 解除静音.
        static int Label(byte[] p,int w,int cx,int cy,double s)
        {
            int dx=Px(32*s),dy=Px(9*s),dark=0,light=0,left=dx,right=-dx;
            for(int y=cy-dy;y<cy+dy;y++){
                for(int x=-dx;x<dx;x++){
                    int i=4*(y*w+cx+x);
                    int hi=Math.Max(p[i+1],Math.Max(p[i],p[i+2]));
                    int lo=Math.Min(p[i+1],Math.Min(p[i],p[i+2]));
                    if(lo>=208)light++;
                    if(hi<167 && hi-lo<60){
                        left=Math.Min(left,x);right=Math.Max(right,x);dark++;
                    }
                }
            }
            if(light<dx*dy*2.4 || dark<18*s*s || Math.Abs(left+right)>7*s)return 0;
            double width=(right-left+1)/s;
            if(width>=18 && width<=29)return 2;
            if(width>=39 && width<=56)return 4;
            return 0;
        }

        // The centered microphone must have a dark stem/body. Accept a red
        // slash only for a muted label. A stray red pixel vetoes opening.
        static int Glyph(byte[] p,int w,int x,int y,double s)
        {
            int red=0,ink=0,light=0,n=0,top=0,bottom=0;
            for(int dy=-Px(10*s);dy<=Px(9*s);dy++){
                for(int dx=-Px(12*s);dx<=Px(12*s);dx++){
                    int i=4*((y+dy)*w+x+dx);
                    int b=p[i],g=p[i+1],r=p[i+2];
                    n++;
                    if(Math.Min(b,Math.Min(g,r))>=205)light++;
                    if(r>155 && r-g>45 && r-b>35)red++;
                    if((Math.Max(b,Math.Max(g,r))<150 || (g>100 && g-r>35 && g-b>15)) && Math.Abs(dx)<=8*s){
                        ink++;
                        if(dy<0 && Math.Abs(dx)<=5*s)top++;
                        if(dy>0)bottom++;
                    }
                }
            }
            if(light<n/2 || ink<12*s*s || ink>210*s*s)return 0;
            if(red>0)return red>=4*s*s?-1:0;
            return top>=5*s*s && bottom>=4*s*s?1:0;
        }

        static bool Read(byte[] p,int w,int x,int y,double s,int expected)
        {
            if(engine==null)engine=OcrEngine.TryCreateFromLanguage(new Language("zh-Hans-CN"));
            if(engine==null)return false;
            int y0=y-Px(9*s),k=Math.Max(2,Px(4/s)),pad=20;
            int first=Px((expected==1?15:27)*s),other=Px(27*s);
            // Place the mic action and first two characters of each neighboring
            // control next to each other. Repeat to stabilize short-line OCR.
            int width=(4*first+4*other)*k+2*pad,height=Px(18*s)*k+2*pad;
            var strip=new byte[width*height*4];
            for(int row=0;row<height;row++){
                for(int col=0;col<width;col++){
                    int dst=4*(row*width+col);
                    byte gray=255;
                    if(row>=pad && row<height-pad && col>=pad && col<width-pad){
                        int local=((col-pad)/k)%(2*first+2*other);
                        int srcx=local<2*first?x-first+local:
                            local<2*first+other?x+Px(72*s)-other+local-2*first:
                            x+Px(144*s)-other+local-2*first-other;
                        int src=4*((y0+(row-pad)/k)*w+srcx)+1;
                        int fx=(col-pad)%k,fy=(row-pad)%k,bottom=src+4*w;
                        gray=(byte)(((p[src]*(k-fx)+p[src+4]*fx)*(k-fy)+
                            (p[bottom]*(k-fx)+p[bottom+4]*fx)*fy)/(k*k));
                    }
                    strip[dst]=strip[dst+1]=strip[dst+2]=gray;
                    strip[dst+3]=255;
                }
            }
            using(var image=new SoftwareBitmap(BitmapPixelFormat.Bgra8,width,height,BitmapAlphaMode.Ignore)){
                using(var buffer=image.LockBuffer(BitmapBufferAccessMode.Write))
                using(var reference=buffer.CreateReference()){
                    IntPtr ptr;
                    uint count;
                    ((IMemoryBufferByteAccess)reference).GetBuffer(out ptr,out count);
                    var plane=buffer.GetPlaneDescription(0);
                    if(plane.StartIndex!=0 || plane.Stride!=4*width || count<strip.Length)return false;
                    Marshal.Copy(strip,0,ptr,strip.Length);
                }
                var op=engine.RecognizeAsync(image);
                var clock=Stopwatch.StartNew();
                try {
                    while(op.Status==AsyncStatus.Started){
                        if(clock.ElapsedMilliseconds>=240){op.Cancel();return false;}
                        Thread.Sleep(1);
                    }
                    if(op.Status!=AsyncStatus.Completed)return false;
                    var text=new StringBuilder();
                    foreach(var line in op.GetResults().Lines)
                        foreach(var word in line.Words)text.Append(word.Text.Replace(" ",""));
                    string mic=expected==1?"静音":"解除静音";
                    return text.ToString()==mic+"开启共享"+mic+"开启共享" ||
                        text.ToString()==mic+"关闭共享"+mic+"关闭共享";
                } finally { if(op.Status!=AsyncStatus.Started)op.Close(); }
            }
        }

        internal static int Inspect(byte[] pixels,int width,int height)
        {
            if(pixels==null || width<560 || height<480 || width>16384 || height>16384 ||
                pixels.Length!=4L*width*height)return 0;
            try {
                foreach(double s in scales){
                    int x=Px(width/2.0-262*s),y=height-Px(18*s),icon=height-Px(38*s);
                    if(x<=Px(33*s) || x+Px(177*s)>=width || (height-icon+Px(10*s))*10>height)continue;
                    int length=Label(pixels,width,x,y,s);
                    if(length==0 || Label(pixels,width,x+Px(72*s),y,s)!=4 ||
                        Label(pixels,width,x+Px(144*s),y,s)!=4)continue;
                    int state=Glyph(pixels,width,x,icon,s);
                    if(state==0 || (length==2)!=(state==1))return 0;
                    return Read(pixels,width,x,y,s,state)?state:0;
                }
            } catch(Exception){engine=null;}
            return 0;
        }
    }
}
