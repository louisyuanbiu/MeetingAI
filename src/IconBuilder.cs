using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
namespace MeetingAI
{
    static class IconBuilder
    {
        static void Main(string[] args)
        {
            using(var output = new BinaryWriter(File.Create(args[0]))) {
                int[] sizes={16,24,32,48,64,128,256};
                output.Write((ushort)0); output.Write((ushort)1); output.Write((ushort)sizes.Length);
                int offset=6+sizes.Length*16;
                var data=new MemoryStream();
                foreach(int n in sizes) {
                    using (var bmp=new Bitmap(n,n,PixelFormat.Format32bppArgb))
                    using (var g=Graphics.FromImage(bmp))
                    using (var buf=new MemoryStream()) {
                        g.Clear(Color.Transparent);
                        Art.Quality(g,1);
                        Art.Logo(g,n*.02f,n*.02f,n*.96f);
                        bmp.Save(buf,ImageFormat.Png);
                        output.Write((byte)n); output.Write((byte)n); output.Write((ushort)0);
                        output.Write((ushort)1); output.Write((ushort)32);
                        output.Write((int)buf.Length); output.Write(offset);
                        offset+=(int)buf.Length;
                        buf.WriteTo(data);
                    }
                }
                output.Write(data.ToArray());
            }
        }
    }
}
