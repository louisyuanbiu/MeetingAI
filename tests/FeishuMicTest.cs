// Synthetic BGRA pixels only. No client, display, microphone or files.
using System;

namespace MeetingAI
{
    internal static class FeishuMicTest
    {
        const int Width=1120,Height=824,Center=Height-32;
        const int Ink=0x282C34,Red=0xF54A45,White=0xFFFFFF;
        static int checks;

        static void Box(byte[] pixels,int x,int dy,int width,int height,int rgb)
        {
            for(int y=Center+dy;y<Center+dy+height;y++)
                for(int col=x;col<x+width;col++){
                    int i=(y*Width+col)*4;
                    pixels[i]=(byte)(rgb&255);
                    pixels[i+1]=(byte)((rgb>>8)&255);
                    pixels[i+2]=(byte)(rgb>>16);
                    pixels[i+3]=255;
                }
        }

        static void Label(byte[] pixels,int x)
        {
            foreach(int offset in new[]{-17,-3,13})Box(pixels,x+offset,-4,6,9,Ink);
        }

        static byte[] Toolbar(bool muted)
        {
            var pixels=new byte[Width*Height*4];
            Box(pixels,0,-Center,Width,Height,White);
            Box(pixels,770,-16,32,32,Red);
            Box(pixels,779,-1,14,3,White);
            Label(pixels,297);
            Label(pixels,408);
            Box(pixels,370,-6,16,12,Red);
            Box(pixels,483,-6,14,12,Ink);
            Box(pixels,583,-6,14,12,Ink);
            if(muted){
                Box(pixels,260,-6,13,12,Red);
            }else{
                Box(pixels,263,-7,7,10,Ink);
                Box(pixels,260,-2,1,6,Ink);
                Box(pixels,272,-2,1,6,Ink);
                Box(pixels,264,5,5,3,Ink);
            }
            return pixels;
        }

        static void Check(string name,int expected,byte[] pixels,int width=Width,int height=Height,double scale=1)
        {
            int got=FeishuMic.Inspect(pixels,width,height,scale);
            if(got!=expected)throw new Exception(name+" expected "+expected+", got "+got);
            checks++;
        }

        static void Main()
        {
            Check("open",1,Toolbar(false));
            Check("muted",-1,Toolbar(true));
            var noisy=Toolbar(false);
            Box(noisy,261,0,1,1,Red);
            Check("red interference",0,noisy);
            var activity=Toolbar(false);
            Box(activity,263,-2,7,5,0x18BA70);
            Check("green level meter",1,activity);
            var missing=Toolbar(false);
            Box(missing,770,-16,32,32,White);
            Check("missing hang-up button",0,missing);
            missing=Toolbar(false);
            Box(missing,779,-1,14,3,Red);
            Check("featureless red rectangle",0,missing);
            foreach(int label in new[]{297,408}){
                missing=Toolbar(false);
                Box(missing,label-17,-4,36,9,White);
                Check("missing label "+label,0,missing);
            }
            foreach(int icon in new[]{266,378,490,590}){
                missing=Toolbar(false);
                Box(missing,icon-10,-14,20,28,White);
                Check("missing icon "+icon,0,missing);
            }
            missing=Toolbar(false);
            Box(missing,264,5,5,3,White);
            Check("missing mic stand",0,missing);
            missing=Toolbar(false);
            Box(missing,260,-2,1,6,White);
            Check("asymmetric mic",0,missing);
            var blank=new byte[Width*Height*4];
            Box(blank,0,-Center,Width,Height,White);
            Check("blank toolbar",0,blank);
            Check("null frame",0,null);
            Check("truncated buffer",0,new byte[8]);
            Check("tiny frame",0,new byte[16],2,2);
            Check("negative width",0,blank,-1,Height);
            Check("zero height",0,blank,Width,0);
            Check("overflow",0,blank,Int32.MaxValue,Int32.MaxValue);
            var valid=Toolbar(false);
            Check("invalid scale",0,valid,Width,Height,0);
            Check("NaN scale",0,valid,Width,Height,Double.NaN);
            Check("infinite scale",0,valid,Width,Height,Double.PositiveInfinity);
            Console.WriteLine("FeishuMic synthetic tests PASS ({0} checks)",checks);
        }
    }
}
