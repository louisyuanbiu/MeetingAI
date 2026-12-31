using System;

namespace MeetingAI
{
    // Only the light Chinese in-call toolbar is supported. The two states
    // have the same caption. Never infer a live mic just from missing red.
    internal static class FeishuMic
    {
        struct Mark
        {
            public int Red,Dark,Light,Left,Right,Top,Bottom,Body,Foot,Sides;
            public bool Label {
                get {return Red==0 && Dark>=70 && Dark<=275 && Left<=-14 && Right>=14 &&
                    Top>=-9 && Bottom<=9 && Light>=590;}
            }
            public bool Icon {
                get {return Red+Dark>=80 && Red+Dark<=300 && Light>=210 &&
                    Left<=-5 && Right>=5 && Top>=-11 && Bottom<=11;}
            }
        }

        static Mark Read(byte[] p,int w,int h,double scale,int offset,int radius)
        {
            var m=new Mark{Left=radius,Right=-radius,Top=14,Bottom=-14};
            for(int y=-14;y<14;y++)for(int x=-radius;x<radius;x++){
                int col=(int)Math.Round(w/2.0+(offset+x)*scale);
                int row=h+(int)Math.Round((y-32)*scale);
                int k=4*(row*w+col);
                int b=p[k],g=p[k+1],r=p[k+2];
                bool red=r>160 && r-g>36 && r-b>23;
                bool dark=(r<153 && g<165 && b<190) || (g>100 && g-r>24 && g-b>5);
                if(r>217 && g>217 && b>217)m.Light++;
                if(!red && !dark)continue;
                if(red)m.Red++;else m.Dark++;
                m.Left=Math.Min(m.Left,x);m.Right=Math.Max(m.Right,x);
                m.Top=Math.Min(m.Top,y);m.Bottom=Math.Max(m.Bottom,y);
                if(Math.Abs(x)<=3 && y<=0 && y>=-8)m.Body++;
                if(Math.Abs(x)<=2 && y>=4)m.Foot++;
                if(Math.Abs(x)>=5 && y<4 && y>=-6)m.Sides++;
            }
            return m;
        }

        internal static int Inspect(byte[] pixels,int width,int height,double scale)
        {
            if(pixels==null || width<640 || height<400 || width>16384 || height>16384 ||
                pixels.Length!=4L*width*height || !(scale>=0.9 && scale<=3) ||
                width<900*scale || height<460*scale)return 0;
            // Locate the hang-up control and both labels before considering
            // the mic. A hidden, collapsed, shifted or partial toolbar fails.
            var end=Read(pixels,width,height,scale,226,10);
            if(end.Red<420 || end.Light<10 || end.Dark!=0 ||
                !Read(pixels,width,height,scale,-263,20).Label ||
                !Read(pixels,width,height,scale,-152,20).Label ||
                !Read(pixels,width,height,scale,-182,10).Icon ||
                !Read(pixels,width,height,scale,-70,10).Icon ||
                !Read(pixels,width,height,scale,30,10).Icon)return 0;
            var mic=Read(pixels,width,height,scale,-294,10);
            if(mic.Red!=0)return mic.Red>=45 && mic.Dark<20?-1:0;
            if(!mic.Icon || mic.Dark>165 || mic.Body<32 || mic.Foot<6 || mic.Sides<5 ||
                mic.Sides>34 || mic.Top> -5 || mic.Bottom<6 ||
                mic.Left< -8 || mic.Right>8 || Math.Abs(mic.Left+mic.Right)>3)return 0;
            return 1;
        }
    }
}
