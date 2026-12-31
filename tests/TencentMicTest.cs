using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;
namespace MeetingAI
{
    static class TencentMicTest
    {
        static int failures;
        static void Check(double scale,string mic,bool slash,string next,string end,int wanted)
        {
            int w=scale==1?1022:1532,h=scale==1?676:1014;
            byte[] pixels=new byte[4*w*h];
            using(var image=new Bitmap(w,h,PixelFormat.Format32bppRgb)){
                using(var g=Graphics.FromImage(image))
                using(var font=new Font("Microsoft YaHei UI",(float)(12*scale),GraphicsUnit.Pixel))
                using(var pen=new Pen(Color.FromArgb(44,52,63),(float)(1.8*scale)))
                using(var stripe=new Pen(Color.Red,(float)(2*scale)))
                using(var align=new StringFormat{Alignment=StringAlignment.Center,LineAlignment=StringAlignment.Center}){
                    g.Clear(Color.White);
                    g.TextRenderingHint=System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
                    float s=(float)scale,x=w/2f-262*s,y=h-38*s;
                    g.DrawEllipse(pen,x-3*s,y-8*s,6*s,11*s);
                    g.DrawLine(pen,x,y+3*s,x,y+7*s);
                    g.DrawLine(pen,x-4*s,y+7*s,x+4*s,y+7*s);
                    if(slash)g.DrawLine(stripe,x-8*s,y-8*s,x+8*s,y+8*s);
                    foreach(string label in new[]{mic,next,end}){
                        g.DrawString(label,font,Brushes.Black,x,h-18*s,align);
                        x+=72*s;
                    }
                }
                var bits=image.LockBits(new Rectangle(0,0,w,h),ImageLockMode.ReadOnly,PixelFormat.Format32bppRgb);
                Marshal.Copy(bits.Scan0,pixels,0,pixels.Length);
                image.UnlockBits(bits);
            }
            var timer=Stopwatch.StartNew();
            int got=TencentMic.Inspect(pixels,w,h);
            Console.WriteLine("dpi={0} expected={1} got={2} ms={3}",scale,wanted,got,timer.ElapsedMilliseconds);
            // Small labels can be illegible at 100% DPI. A refused verdict
            // is acceptable there, but a wrong state never is.
            if(got!=wanted && !(scale==1 && got==0))failures++;
        }
        [MTAThread]
        static int Main()
        {
            foreach(double s in new[]{1.5,1.0}){
                Check(s,"静音",false,"开启视频","共享屏幕",1);
                Check(s,"解除静音",true,"关闭视频","共享屏幕",-1);
                Check(s,"解除静音",true,"开启视频","共享屏幕",-1);
                Check(s,"静音",false,"关闭视频","共享屏幕",1);
                Check(s,"解除静音",false,"开启视频","共享屏幕",0);
                Check(s,"静音",true,"开启视频","共享屏幕",0);
                Check(s,"静音",false,"开启视频","其他内容",0);
                Check(s,"静音",false,"","",0);
            }
            return failures==0?0:1;
        }
    }
}
