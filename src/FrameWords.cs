// Offline Windows OCR, with no file or screen access. stdin contains a count,
// then a 32-bit length and JPEG bytes per page. stdout is a UTF-8 JSON array.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using AsyncStatus=Windows.Foundation.AsyncStatus;
using Windows.Globalization;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;

namespace MeetingAI
{
    internal static class FrameWords
    {
        [ComImport, Guid("5B0D3235-4DBA-4D44-865E-8F1D0E4FD04D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IMemoryBufferByteAccess
        {
            void GetBuffer(out IntPtr address,out uint length);
        }
        [DllImport("kernel32.dll",EntryPoint="RtlMoveMemory")]
        static extern void Copy(IntPtr destination,IntPtr source,UIntPtr length);

        // Bound decoded dimensions before asking GDI+ to allocate a bitmap.
        static Size Dimensions(byte[] data)
        {
            if(data.Length<16 || data[0]!=255 || data[1]!=216 ||
               data[data.Length-2]!=255 || data[data.Length-1]!=217)throw new InvalidDataException();
            for(int p=2;p+9<data.Length;){
                if(data[p++]!=255)break;
                while(p<data.Length && data[p]==255)p++;
                if(p+8>=data.Length)break;
                int type=data[p++],size=data[p]*256+data[p+1];
                if(size<2 || p+size>data.Length || type==218)break;
                if(type>=192 && type<=194 && size>=8){
                    int h=data[p+3]*256+data[p+4],w=data[p+5]*256+data[p+6];
                    if(w<8 || h<8 || w>4096 || h>4096 || w*h>9000000 ||
                       Math.Max(w,h)>OcrEngine.MaxImageDimension)break;
                    return new Size(w,h);
                }
                p+=size;
            }
            throw new InvalidDataException();
        }

        static void Decode(byte[] data,Size size,SoftwareBitmap bitmap)
        {
            using(var stream=new MemoryStream(data,false))
            using(var source=new Bitmap(stream,false))
            using(var buffer=bitmap.LockBuffer(BitmapBufferAccessMode.Write))
            using(var reference=buffer.CreateReference()){
                if(source.Size!=size || source.RawFormat.Guid!=ImageFormat.Jpeg.Guid)throw new InvalidDataException();
                IntPtr ptr;
                uint length;
                ((IMemoryBufferByteAccess)reference).GetBuffer(out ptr,out length);
                var plane=buffer.GetPlaneDescription(0);
                int bytes=size.Width*size.Height*4;
                if(plane.StartIndex!=0 || plane.Stride!=size.Width*4 || length<bytes)throw new InvalidDataException();
                var bits=source.LockBits(new Rectangle(Point.Empty,size),ImageLockMode.ReadOnly,PixelFormat.Format32bppArgb);
                try {
                    if(bits.Stride!=plane.Stride)throw new InvalidDataException();
                    Copy(ptr,bits.Scan0,(UIntPtr)bytes);
                } finally { source.UnlockBits(bits); }
            }
        }

        static int Luma(IntPtr pixels,int w,int x,int y)
        {
            int i=4*(y*w+x);
            return (Marshal.ReadByte(pixels,i)+2*Marshal.ReadByte(pixels,i+1)+Marshal.ReadByte(pixels,i+2))/4;
        }

        // Windows OCR can split an identifier at an underscore. Rejoin only
        // when a contrasting short horizontal stroke is visible at the baseline.
        static bool Underscore(IntPtr pixels,Size size,OcrWord left,OcrWord right)
        {
            if(!Char.IsLetterOrDigit(left.Text[left.Text.Length-1]) || !Char.IsLetterOrDigit(right.Text[0]))return false;
            var a=left.BoundingRect;
            var b=right.BoundingRect;
            double h=Math.Max(a.Height,b.Height);
            int x1=(int)Math.Ceiling(a.Right),x2=(int)b.Left,gap=x2-x1;
            if(x1<0 || x2>size.Width || gap<5 || gap>h*1.3 || gap>120)return false;
            int step=Math.Max(2,(int)Math.Ceiling(h*.16));
            int top=Math.Max(step,(int)(Math.Min(a.Bottom,b.Bottom)-h*.1));
            int end=Math.Min(size.Height-step,(int)(Math.Max(a.Bottom,b.Bottom)+h*.35));
            for(int y=top;y<end;y++){
                int run=0;
                for(int x=x1;x<x2;x++){
                    int here=Luma(pixels,size.Width,x,y);
                    int above=here-Luma(pixels,size.Width,x,y-step);
                    int below=here-Luma(pixels,size.Width,x,y+step);
                    if((above>60 && below>60) || (above< -60 && below< -60))run++;
                    else run=0;
                    if(run>=Math.Max(4,gap*.56))return true;
                }
            }
            return false;
        }

        static string Line(OcrLine line,IntPtr pixels,Size size)
        {
            // Chinese OCR inserts spaces between individual characters.
            // Use actual glyph spacing so technical identifiers stay intact.
            var text=new StringBuilder();
            OcrWord previous=null;
            foreach(var word in line.Words){
                if(String.IsNullOrEmpty(word.Text))continue;
                if(previous!=null){
                    var a=previous.BoundingRect;
                    var b=word.BoundingRect;
                    if(b.Left-a.Right>Math.Max(2,.26*Math.Max(a.Height,b.Height)))
                        text.Append(Underscore(pixels,size,previous,word)?'_':' ');
                }
                text.Append(word.Text);
                previous=word;
            }
            return text.ToString().Trim();
        }

        static List<string> Read(OcrEngine engine,byte[] data)
        {
            Size size=Dimensions(data);
            using(var bitmap=new SoftwareBitmap(BitmapPixelFormat.Bgra8,size.Width,size.Height,BitmapAlphaMode.Ignore)){
                Decode(data,size,bitmap);
                var op=engine.RecognizeAsync(bitmap);
                var timer=Stopwatch.StartNew();
                try {
                    while(op.Status==AsyncStatus.Started){
                        if(timer.ElapsedMilliseconds>6000){op.Cancel();throw new TimeoutException();}
                        Thread.Sleep(5);
                    }
                    var result=op.GetResults();
                    using(var buffer=bitmap.LockBuffer(BitmapBufferAccessMode.Read))
                    using(var reference=buffer.CreateReference()){
                        IntPtr ptr;
                        uint length;
                        ((IMemoryBufferByteAccess)reference).GetBuffer(out ptr,out length);
                        var plane=buffer.GetPlaneDescription(0);
                        if(plane.StartIndex!=0 || plane.Stride!=size.Width*4 || length<size.Width*size.Height*4)
                            throw new InvalidDataException();
                        var lines=new List<string>();
                        int chars=0;
                        foreach(var line in result.Lines){
                            string text=Line(line,ptr,size);
                            if(text.Length==0)continue;
                            chars+=text.Length;
                            if(lines.Count>=256 || chars>32768 || text.Length>2048)throw new InvalidDataException();
                            lines.Add(text);
                        }
                        return lines;
                    }
                } finally { if(op.Status!=AsyncStatus.Started)op.Close(); }
            }
        }

        [MTAThread]
        static int Main(string[] args)
        {
            try {
                if(args.Length!=0 || !Console.IsInputRedirected || !Console.IsOutputRedirected)return 2;
                var engine=OcrEngine.TryCreateFromLanguage(new Language("zh-Hans-CN")) ??
                           OcrEngine.TryCreateFromLanguage(new Language("en-US"));
                if(engine==null)return 3;
                var pages=new List<List<string>>();
                using(var input=new BinaryReader(Console.OpenStandardInput())){
                    int count=input.ReadInt32();
                    if(count<1 || count>8)return 2;
                    for(int i=0;i<count;i++){
                        int size=input.ReadInt32();
                        if(size<16 || size>5*1024*1024)return 2;
                        byte[] data=input.ReadBytes(size);
                        if(data.Length!=size)return 2;
                        pages.Add(Read(engine,data));
                    }
                }
                byte[] json=Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(pages));
                using(var output=Console.OpenStandardOutput())output.Write(json,0,json.Length);
                return 0;
            } catch(Exception) {return 4;}
        }
    }
}
