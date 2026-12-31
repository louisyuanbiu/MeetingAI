// Build with the reader sources. The caller supplies an empty tests/index-reader-* directory.
using System;
using System.Drawing;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Windows.Forms;
using Microsoft.Web.WebView2.WinForms;

namespace MeetingAI
{
    static class IndexReaderTest
    {
        static void Wait(Func<bool> ready,string hint,int timeout=10000)
        {
            var elapsed=Stopwatch.StartNew();
            while(elapsed.ElapsedMilliseconds<timeout){
                Application.DoEvents();
                if(ready())return;
                System.Threading.Thread.Sleep(30);
            }
            throw new Exception(hint);
        }
        static string Eval(WebView2 view,string js){
            var task=view.ExecuteScriptAsync(js);
            Wait(()=>task.IsCompleted,"Script timeout");
            return task.Result;
        }
        static void Assert(bool pass,string message){if(!pass)throw new Exception(message);}
        static Session Add(string name,string title,string state,bool nested){
            string dir=Directory.CreateDirectory(Path.Combine(Session.Library,name)).FullName;
            if(nested){
                var data=Directory.CreateDirectory(Path.Combine(dir,"会议数据"));
                File.WriteAllText(Path.Combine(data.FullName,".layout-v1"),"MeetingAI/1");
            }
            Session session=new Session(dir);
            session.Put("session.txt","synthetic");
            session.Put("STOP","");
            session.Put("state.txt",state);
            session.Put(Session.Transcript,"# Synthetic text");
            session.Put(Session.Html,"<!doctype html><title>"+title+"</title><h1>"+title+"</h1>");
            return session;
        }
        static void Click(WebView2 view,string id){
            Eval(view,"setTimeout(()=>document.getElementById('"+id+"').click(),40)");
        }
        static void Toolbar(Reader reader,string name){
            var row=reader.Controls.OfType<Control>()
                .Where(c=>c.Visible && (c is Button || c is ComboBox)).OrderBy(c=>c.Left).ToArray();
            int right=0;
            foreach(var item in row){
                Assert(right<=item.Left && item.Right<=reader.ClientSize.Width,"Overlap at "+item.Text);
                right=item.Right;
            }
            int height=reader.Controls.OfType<Label>().Single().Bottom;
            using(var image=new Bitmap(reader.ClientSize.Width,height)){
                var corner=reader.PointToScreen(Point.Empty);
                using(var full=new Bitmap(reader.Width,reader.Height)){
                    reader.DrawToBitmap(full,new Rectangle(Point.Empty,reader.Size));
                    using(var g=Graphics.FromImage(image))g.DrawImageUnscaled(full,reader.Left-corner.X,reader.Top-corner.Y);
                }
                image.Save(Path.Combine(Session.Library,"..",name+".png"),System.Drawing.Imaging.ImageFormat.Png);
            }
        }
        static void TopicPicker(Reader reader,ComboBox list,Session first,Session second){
            const string title="芯片验证 & FPGA 联调进度与下周交付安排";
            const string suffix=" · 会议录音笔";
            second.Put(Session.Html,"<meta charset=utf-8><title>编译加速方案与构建缓存复盘"+suffix+"</title>");
            var pending=Add("2026-12-27_14-30-00","Pending","audio_waiting",true);
            pending.Put("audio-mode.txt","teams");
            File.Delete(pending.FileAt(Session.Html));
            var extract=Add("2026-12-26_09-30-00","会议发言摘录"+suffix,"fallback",false);
            extract.Put("audio-mode.txt","room");
            reader.LoadList(first,null);
            Func<int,string> label=i=>list.GetItemText(list.Items[i]);
            Assert(label(0).Contains("Zoom · 待整理") && label(1).Contains("Teams · 待整理") &&
                label(2).Contains("现场讨论 · 会议发言摘录"),"Missing context for untitled recordings");
            first.Put("state.txt","done");
            first.Put(Session.Html,"<!doctype html><meta charset=utf-8><title>芯片验证 &amp;  FPGA 联调进度与下周交付安排"+suffix+"</title>");
            Wait(()=>label(0).StartsWith(title),"New title did not appear automatically");
            Assert(label(0).Contains("2026-12-29") && label(0).Contains("11:00:00") &&
                !label(0).Contains("会议录音笔"),"Title or date incorrectly formatted");
            Assert(list.DropDownWidth>list.Width && list.DrawMode==DrawMode.OwnerDrawFixed,"Picker cannot expand");
            Toolbar(reader,"topic-narrow");
            reader.ClientSize=new Size(1160,590);
            Application.DoEvents();
            Toolbar(reader,"topic");
            // Exercise the actual WinForms draw handler without popping a menu onto the user's desktop.
            var draw=typeof(ComboBox).GetMethod("OnDrawItem",System.Reflection.BindingFlags.NonPublic|System.Reflection.BindingFlags.Instance);
            int width=list.DropDownWidth, height=list.ItemHeight;
            using(var image=new Bitmap(width,4*height,System.Drawing.Imaging.PixelFormat.Format24bppRgb))
            using(var g=Graphics.FromImage(image)){
                g.TextRenderingHint=System.Drawing.Text.TextRenderingHint.ClearTypeGridFit;
                for(int i=0;i<4;i++){
                    var state=i==0?DrawItemState.Selected:DrawItemState.None;
                    var args=new DrawItemEventArgs(g,list.Font,new Rectangle(0,i*height,width,height),i,state);
                    draw.Invoke(list,new object[]{args});
                }
                image.Save(Path.Combine(Session.Library,"..","topics.png"),System.Drawing.Imaging.ImageFormat.Png);
            }
            second.Put(Session.Html,"<title>替换后的会议主题</title>");
            typeof(ComboBox).GetMethod("OnDropDown",System.Reflection.BindingFlags.NonPublic|System.Reflection.BindingFlags.Instance)
                .Invoke(list,new object[]{EventArgs.Empty});
            Assert(label(3).StartsWith("替换后的会议主题") && list.SelectedIndex==0,"Stale title on reopening the picker");
        }
        [STAThread] static void Main(string[] args)
        {
            try{Run(args);}catch(Exception e){Console.Error.WriteLine(e);Environment.ExitCode=1;}
        }
        static void Run(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            var path=Path.GetFullPath(args[0]);
            Assert(path.StartsWith(Path.GetFullPath("tests/index-reader-"),StringComparison.OrdinalIgnoreCase) &&
                !Directory.EnumerateFileSystemEntries(path).Any(),"Use an empty test fixture");
            Session.Library=Directory.CreateDirectory(Path.Combine(path,"录音记录")).FullName;
            var first=Add("2026-12-29_11-00-00","Current","done",true);
            var second=Add("2026-12-25_00-00-00","Old","fallback",false);
            first.Put("audio-mode.txt","zoom");
            first.Put("summary-mode.txt","combined");
            first.Put("summary-source.txt","audio");
            first.Put("visual-count.txt","3");
            first.Put(Session.Note,"# first");
            Directory.CreateDirectory(first.FileAt("audio"));
            foreach(var name in new[]{@"audio\000000.ready",@"audio\000000.mic.wav",@"audio\000000.out.wav","会议录像.mp4"})
                first.Put(name,"synthetic");
            first.Put("video-mode.txt","zoom");
            File.Delete(second.FileAt(Session.Transcript));
            Assert(Session.ForReport(Path.GetFileName(second.Folder))==null,"Must not auto-open fallback");
            using(var reader=new Reader(null)){
                reader.ShowInTaskbar=false;
                reader.Opacity=0;
                reader.StartPosition=FormStartPosition.Manual;
                reader.Location=new Point(-29000,-29000);
                var controls=reader.Controls;
                Func<string,Button> button=name=>controls.OfType<Button>().Single(b=>b.Text==name);
                var list=controls.OfType<ComboBox>().Single();
                Func<WebView2> page=()=>controls.OfType<WebView2>().FirstOrDefault();
                Action<string> document=title=>Wait(()=>page()!=null && page().CoreWebView2!=null &&
                    page().CoreWebView2.DocumentTitle==title,"Missing "+title);
                reader.LoadList(null,null);
                reader.Show();
                document("Current");
                Assert(!button("总览").Visible && !controls.OfType<Button>().Any(b=>b.Text.Contains("HTML")),
                    "Missing index or duplicate HTML action");
                var large=reader.Size;
                foreach(var size in new[]{reader.MinimumSize,large}){
                    reader.Size=size;
                    Application.DoEvents();
                    Toolbar(reader,"no-index");
                }
                File.WriteAllText(Session.OverviewPath,"<!doctype html><meta charset=utf-8><title>Index</title>"+
                    "<a id='old' href='./2026-12-25_00-00-00/会议纪要.html'>Old</a>"+
                    "<a id='copy' href='./2026-12-24_00-00-00/会议纪要.html'>Archived copy</a>"+
                    "<a id='new' href='./2026-12-29_11-00-00/"+Uri.EscapeDataString(Session.Html)+"'>Current</a>"+
                    "<a id='other' href='./2026-12-25_00-00-00/transcript.md'>Not a report</a>"+
                    "<a id='missing' href='./2026-12-22_00-00-00/会议纪要.html'>Missing</a>");
                Wait(()=>button("总览").Enabled,"Missing new index");
                reader.LoadList(null,null);
                document("Index");
                Toolbar(reader,"overview");
                Assert(!button("会议纪要").Visible && !button("逐字稿").Visible && !button("开始整理").Visible &&
                    list.SelectedItem is string &&
                    !controls.OfType<Button>().Any(b=>b.Visible && b.Text.Contains("整理")) &&
                    button("录音目录").Visible,"Wrong in-index actions");
                Click(page(),"other");
                var elapsed=Stopwatch.StartNew();
                Wait(()=>elapsed.ElapsedMilliseconds>300,"Navigation delay");
                document("Index");
                Click(page(),"missing");
                Wait(()=>controls.OfType<Label>().Any(l=>l.Text.Contains("已移动")),"Missing file handling");
                Click(page(),"old");
                document("Old");
                Assert(((Session)list.SelectedItem).Folder==second.Folder,"Wrong session after fallback link");
                Assert(!button("逐字稿").Visible && button("会议纪要").Visible &&
                    !controls.OfType<Button>().Any(b=>b.Visible && b.Text.Contains("整理")),"Missing input exposed");
                button("总览").PerformClick();
                document("Index");
                Click(page(),"new");
                document("Current");
                Assert(((Session)list.SelectedItem).Folder==first.Folder,"Wrong session after encoded link");
                Assert(button("重新整理 ▼").Visible && button("打开目录").Visible,"Missing actions");
                Toolbar(reader,"meeting");
                reader.Size=reader.MinimumSize;
                Application.DoEvents();
                Toolbar(reader,"narrow");
                button("总览").PerformClick();
                document("Index");
                list.SelectedIndex=1;
                document("Current");
                button("逐字稿").PerformClick();
                Assert(page()==null && controls.OfType<RichTextBox>().Single().Text.Contains("Synthetic text"),
                    "Transcript handoff failed");
                File.Delete(first.FileAt(Session.Transcript));
                document("Current");
                Assert(!button("逐字稿").Visible,"Missing transcript stayed open");
                first.Put(Session.Transcript,"Restored transcript");
                File.Delete(first.FileAt(Session.Html));
                first.Put("state.txt","audio_waiting");
                reader.LoadList(first,null);
                Assert(page()==null && button("开始整理").Visible && button("其他方式 ▼").Visible,"Missing manual action");
                Toolbar(reader,"waiting");
                reader.LoadList(null,null);
                document("Index");
                list.SelectedIndex=1;
                Assert(page()==null && button("开始整理").Visible,"Missing pending meeting in library picker");
                string archive="2026-12-24_00-00-00";
                string dir=Directory.CreateDirectory(Path.Combine(Session.Library,archive)).FullName;
                File.WriteAllText(Path.Combine(dir,Session.Html),"<!doctype html><title>Archive</title>");
                Assert(Session.ForReport(archive)==null && Session.History().Length==2,"Archive entered automatic history");
                button("总览").PerformClick();
                document("Index");
                Click(page(),"copy");
                document("Archive");
                Assert(!button("逐字稿").Visible && button("打开目录").Visible &&
                    !controls.OfType<Button>().Any(b=>b.Visible && b.Text.Contains("整理")) &&
                    ((Session)list.SelectedItem).ArchiveOnly,"Actions on a read-only archive");
                File.WriteAllText(Path.Combine(dir,"session.txt"),"incomplete");
                Assert(Session.FromOverview(archive)==null,"Incomplete recording opened as archive");
                TopicPicker(reader,list,first,second);
                reader.Close();
            }
            Console.WriteLine("Passed overview, encoded and fallback links, missing reports, tabs and small-window layout");
        }
    }
}
