using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.Windows.Forms;

namespace MeetingAI
{
    static class Art
    {
        internal static readonly Color Paper = H("F4F7F7"), Ink = H("152C31"), Muted = H("586D72"),
            Line = H("DFE8E8"), Teal = H("007B68"), Pale = H("E3F3EF"), Coral = H("C73C4B"),
            White=Color.White, Periwinkle=H("5263BE");

        internal static Color H(string hex) { return ColorTranslator.FromHtml("#" + hex); }
        internal static void Quality(Graphics g, float scale)
        {
            g.ScaleTransform(scale,scale);
            g.SmoothingMode=SmoothingMode.AntiAlias;
            g.TextRenderingHint=TextRenderingHint.AntiAliasGridFit;
        }

        internal static GraphicsPath PathRound(float x,float y,float w,float h,float r)
        {
            var path=new GraphicsPath();
            path.AddArc(x,y,r*2,r*2,180,90);
            path.AddArc(x+w-r*2,y,r*2,r*2,270,90);
            path.AddArc(x+w-r*2,y+h-r*2,r*2,r*2,0,90);
            path.AddArc(x,y+h-r*2,r*2,r*2,90,90);
            path.CloseFigure();
            return path;
        }

        internal static void Box(Graphics g,Color fill,float x,float y,float w,float h,float r,Color? edge=null)
        {
            using(var path=PathRound(x,y,w,h,r))
            using(var b=new SolidBrush(fill)) {
                g.FillPath(b,path);
                if(edge.HasValue) using(var p=new Pen(edge.Value,1)) g.DrawPath(p,path);
            }
        }
        internal static void Dot(Graphics g,Color c,float x,float y,float r)
        {
            using(var b=new SolidBrush(c)) g.FillEllipse(b,x-r,y-r,r*2,r*2);
        }
        internal static void Label(Graphics g,string msg,float px,Color c,float x,float y,float w,float h,
                                   bool bold=false,bool center=false,string name="Microsoft YaHei UI")
        {
            using(var font=new Font(name,px,bold?FontStyle.Bold:FontStyle.Regular,GraphicsUnit.Pixel))
            using(var ink=new SolidBrush(c))
            using(var sf=new StringFormat(StringFormatFlags.NoWrap)){
                sf.Trimming=StringTrimming.EllipsisCharacter;
                sf.Alignment=center?StringAlignment.Center:StringAlignment.Near;
                sf.LineAlignment=StringAlignment.Center;
                g.DrawString(msg,font,ink,new RectangleF(x,y,w,h),sf);
            }
        }
        internal static void Logo(Graphics g,float x,float y,float size)
        {
            var old=g.Save();
            g.TranslateTransform(x,y); g.ScaleTransform(size/40,size/40);
            Box(g,Teal,0,0,40,40,12);
            int[] heights={8,17,26,13,7};
            for(int i=0;i<heights.Length;i++)
                Box(g,i==3?H("8EF0CD"):White,7.25f+i*5.6f,20-heights[i]*.5f,3.1f,heights[i],1.52f);
            g.Restore(old);
        }
        internal static Pen Stroke(Color color,float width)
        {
            return new Pen(color,width){StartCap=LineCap.Round,EndCap=LineCap.Round,LineJoin=LineJoin.Round};
        }
        internal static void DeviceGlyph(Graphics g,bool mic,Color ink)
        {
            using(var p=Stroke(ink,1.8f)){
                if(mic) {
                    using(var capsule=PathRound(25,16,9,15,4.45f)) g.DrawPath(p,capsule);
                    g.DrawArc(p,21,19,17,16,0,180);
                    g.DrawLine(p,29.5f,35,29.5f,39);
                    g.DrawLine(p,25.5f,39,33.5f,39);
                } else {
                    g.DrawArc(p,19,17,20,20,180,180);
                    using(var left=PathRound(19,27,5.6f,10,2.7f))g.DrawPath(p,left);
                    using(var right=PathRound(33.4f,27,5.6f,10,2.7f))g.DrawPath(p,right);
                }
            }
        }
        internal static void RightArrow(Graphics g,Color ink,int x,int y)
        {
            using(var p=Stroke(ink,1.6f)) {
                g.DrawLine(p,x-3,y-5,x+2,y);
                g.DrawLine(p,x+2,y,x-3,y+5);
            }
        }
    }

    internal sealed class Tile : Button
    {
        bool hover;
        readonly float scale;
        readonly Action<Graphics,bool> render;
        internal Tile(Control parent,float scale,int x,int y,int w,int h,string title,Action<Graphics,bool> render,Action click)
        {
            this.render=render;
            this.scale=scale;
            SetStyle(ControlStyles.AllPaintingInWmPaint|ControlStyles.OptimizedDoubleBuffer|
                     ControlStyles.UserPaint|ControlStyles.ResizeRedraw,true);
            SetBounds((int)Math.Round(x*scale),(int)Math.Round(y*scale),(int)Math.Round(w*scale),(int)Math.Round(h*scale));
            BackColor=parent.BackColor;
            Cursor=Cursors.Hand;
            AccessibleName=title;
            Click+=delegate { click(); };
            parent.Controls.Add(this);
        }
        protected override void OnMouseEnter(EventArgs e) { base.OnMouseEnter(e); hover=true; Invalidate(); }
        protected override void OnMouseLeave(EventArgs e) { base.OnMouseLeave(e); hover=false; Invalidate(); }
        protected override void OnPaint(PaintEventArgs e)
        {
            var g=e.Graphics;
            g.Clear(BackColor);
            Art.Quality(g,scale);
            render(g,hover && Enabled);
            if(Focused && ShowFocusCues)
                using(var p=new Pen(Art.Teal,1){DashStyle=DashStyle.Dot})
                using(var path=Art.PathRound(2,2,Width/scale-4,Height/scale-4,10))g.DrawPath(p,path);
        }
    }
}
