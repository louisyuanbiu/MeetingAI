"""Exercise LivePanel offscreen with temporary sessions and no network."""
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CSC = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
SOURCE = r'''
using System;
using System.Drawing;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Windows.Forms;
using System.Web.Script.Serialization;
namespace MeetingAI {
    class CheckLivePanel {
        const BindingFlags Secret=BindingFlags.Instance | BindingFlags.NonPublic;
        static bool SendViewKey(Control target,Keys key) {
            return (bool)target.GetType().GetMethod("ProcessCmdKey",Secret).Invoke(
                target,new object[]{new Message(),key});
        }
        static Tile Command(LivePanel p,string name) {
            return p.Controls["liveTools"].Controls.OfType<Tile>().Single(b=>b.AccessibleName==name);
        }
        static void CheckTools(LivePanel p) {
            var tools=p.Controls["liveTools"];
            var buttons=tools.Controls.OfType<Tile>().ToArray();
            if(!p.ClientRectangle.Contains(tools.Bounds) || buttons.Length!=4)throw new Exception("Toolbar outside panel");
            foreach(var b in buttons){
                if(!b.Visible || !tools.ClientRectangle.Contains(b.Bounds) || b.Width<15 || b.Height<15)
                    throw new Exception("Button outside toolbar: "+b.AccessibleName);
                if(buttons.Any(other=>b!=other && b.Bounds.IntersectsWith(other.Bounds)))
                    throw new Exception("Overlapping buttons: "+b.AccessibleName);
            }
            if(p.Controls.OfType<Label>().Any(l=>l.Visible && l.Bounds.IntersectsWith(tools.Bounds)))
                throw new Exception("Toolbar covers the recording status");
            Command(p,"缩小"); Command(p,"放大"); Command(p,"恢复 100%");
            Command(p,p.IsFullScreen?"退出全屏":"全屏");
        }
        static void CheckPanelShortcuts(LivePanel p) {
            if(p.ZoomPercent!=100 || p.IsFullScreen)throw new Exception("Unexpected initial view");
            int toggles=0;
            p.ToggleFullScreen=delegate{toggles++;p.SetFullScreen(!p.IsFullScreen);};
            var dockTools=p.Controls["liveWindowTools"];
            var dock=dockTools.Controls.OfType<Tile>().Single();
            int moves=0;
            p.ToggleDock=delegate{moves++;p.SetDetached(moves%2==1,true);};
            CheckTools(p);
            Command(p,"放大").PerformClick();
            if(p.ZoomPercent!=110)throw new Exception("Zoom in button");
            if(!dockTools.Visible || !p.ClientRectangle.Contains(dockTools.Bounds) || dock.AccessibleName!="独立窗口")
                throw new Exception("Missing detach action");
            dock.PerformClick();
            if(moves!=1 || dock.AccessibleName!="放回右侧" || p.ZoomPercent!=110)
                throw new Exception("Lost zoom while detaching");
            dock.PerformClick();
            if(moves!=2 || dock.AccessibleName!="独立窗口" || p.ZoomPercent!=110)
                throw new Exception("Lost zoom while docking");
            p.SetDetached(true,false);
            if(dockTools.Visible)throw new Exception("No space for docking");
            p.SetDetached(false,true);
            Command(p,"缩小").PerformClick();
            Command(p,"缩小").PerformClick();
            if(p.ZoomPercent!=90)throw new Exception("Zoom out button");
            Command(p,"恢复 100%").PerformClick();
            if(p.ZoomPercent!=100 || !SendViewKey(p,Keys.Control|Keys.Oemplus) || p.ZoomPercent!=110 ||
               !SendViewKey(p,Keys.Control|Keys.Subtract) || p.ZoomPercent!=100)
                throw new Exception("Keyboard zoom");
            p.SetZoom(500);
            if(p.ZoomPercent!=200 || Command(p,"放大").Enabled)throw new Exception("Upper limit");
            Command(p,"全屏").PerformClick();
            if(!p.IsFullScreen || p.ZoomPercent!=200 || toggles!=1 || dockTools.Visible)
                throw new Exception("Fullscreen button");
            CheckTools(p);
            if(!SendViewKey(p,Keys.Escape) || p.IsFullScreen || toggles!=2 || p.ZoomPercent!=200)
                throw new Exception("Escape must only leave fullscreen");
            p.SetZoom(10);
            if(p.ZoomPercent!=70 || Command(p,"缩小").Enabled)throw new Exception("Lower limit");
            if(!SendViewKey(p,Keys.F11) || !p.IsFullScreen || toggles!=3)throw new Exception("Fullscreen shortcut");
            Command(p,"退出全屏").PerformClick();
            if(p.IsFullScreen || toggles!=4 || !dockTools.Visible ||
               !SendViewKey(p,Keys.Control|Keys.D0) || p.ZoomPercent!=100)
                throw new Exception("Leave fullscreen and reset zoom");
            CheckTools(p);
        }
        static void Capture(Control p,string name) {
            Application.DoEvents();
            using(var img=new Bitmap(p.Width,p.Height)){
                p.DrawToBitmap(img,p.ClientRectangle);
                img.Save(name+".png");
            }
        }
        [STAThread] static void Main() {
            Application.EnableVisualStyles();
            var json=new JavaScriptSerializer();
            foreach(float scale in new[]{1f,1.5f}){
                Session.Library=Directory.GetCurrentDirectory();
                var s=new Session(Path.Combine(Session.Library,"one"));
                File.Delete(s.FileAt("live-notes.json")); // reset between the two isolated DPI cases
                int clicks=0;
                using(var p=new LivePanel(scale,delegate{clicks++;})){
                    p.CreateControl();
                    s.Put("summary-mode.txt","combined");
                    s.Put("video-mode.txt","zoom");
                    s.Put("audio-mode.txt","zoom");
                    s.Put("live-visual.txt","on");
                    s.Put("live-state.txt","manual");
                    s.Put("live-status.txt","Codex 当前不可用。录音和逐字稿继续保存在本机，重新连接后请手动开启整理。");
                    p.RefreshSession(s);
                    var button=p.Controls.OfType<Button>().Single();
                    if(!button.Visible)throw new Exception("No manual action");
                    CheckPanelShortcuts(p);
                    if(clicks!=0 || !p.WaitingForResume || !button.Visible)throw new Exception("View changes resumed a meeting");
                    button.PerformClick();
                    if(clicks!=1)throw new Exception("Manual action not received");
                    Capture(p,"waiting");
                    s.Put("live-state.txt","listening");
                    s.Put("live-status.txt","Codex 正在整理 00:03:00 至 00:03:30 的发言。");
                    var items=new List<object>();
                    for(int i=0;i<6;i++){
                        items.Add(new {start="00:0"+(i/2)+(i%2==0?":00":":30"),end="00:0"+((i+1)/2)+(i%2==0?":30":":00"),
                            title=i==5?"RC-17 验收排期调整":i==4?"测试数据与发布条件":"边界测试安排",
                            summary=i==5?"测试清单还在更新，验收时间需要顺延。":i==4?"优化后 P95 延迟从 230 毫秒降至 146 毫秒，已低于 180 毫秒的上限。错误数仍待核实。":"同时满足延迟和错误数两项条件才能发布。需要补充临界值测试。",
                            decisions=i==5?new[]{"验收从周二上午调整到周五下午 3 点。"}:i==4?new[]{"核对错误数之前，暂缓发布。"}:new string[0],
                            actions=i==5?new[]{"小林在周四前提交测试清单和最新的延迟数据。"}:i==4?new string[0]:new[]{"补充边界测试，负责人待确认。"}});
                        s.Put("live-notes.json",json.Serialize(items));
                        p.RefreshSession(s);
                    }
                    if(button.Visible)throw new Exception("Unexpected manual action");
                    Capture(p,scale==1?"active":"highdpi");
                    var feed=p.Controls.OfType<ScrollableControl>().Single(c=>c.GetType().Name=="Feed");
                    if(feed.AutoScrollMinSize.Height<feed.Height)throw new Exception("No scrolling");
                    int normalHeight=feed.AutoScrollMinSize.Height;
                    var wheel=(Action<int>)feed.GetType().GetProperty("ZoomRequested",Secret).GetValue(feed,null);
                    if(wheel==null)throw new Exception("Missing Ctrl+wheel listener");
                    wheel(1);
                    if(p.ZoomPercent!=110)throw new Exception("Ctrl+wheel up");
                    wheel(-1);
                    if(p.ZoomPercent!=100)throw new Exception("Ctrl+wheel down");
                    p.SetZoom(200);
                    if(feed.AutoScrollMinSize.Height<=normalHeight || feed.AutoScrollPosition.Y!=0)
                        throw new Exception("Text did not reflow at high zoom");
                    p.SetZoom(70);
                    if(feed.AutoScrollMinSize.Height>=normalHeight)throw new Exception("Text did not shrink");
                    p.SetZoom(100);
                    if(feed.AutoScrollMinSize.Height!=normalHeight)throw new Exception("Inexact reset");
                    feed.AutoScrollPosition=new Point(0,250);
                    int old=feed.AutoScrollPosition.Y+feed.AutoScrollMinSize.Height;
                    items.Add(items[0]);
                    s.Put("live-notes.json",json.Serialize(items));
                    p.RefreshSession(s);
                    if(feed.AutoScrollPosition.Y+feed.AutoScrollMinSize.Height!=old)throw new Exception("Reader lost anchor");
                    s.Put("live-notes.json","[");
                    p.RefreshSession(s);
                    if(feed.AutoScrollPosition.Y+feed.AutoScrollMinSize.Height!=old)throw new Exception("Invalid JSON changed preview");
                    string first=s.FileAt(@"live-frames\frame-0001.jpg");
                    var pics=new []{
                        new {id=1,clock="00:00:03",title="RC-17 验收排期",caption="页面原定周二上午 10 点验收。",discussion="讨论后改为周五下午 3 点，以最新口头安排为准。"},
                        new {id=2,clock="00:00:13",title="发布检查条件",caption="代码检查 P95 延迟和错误数。",discussion="两项都通过才能发布。"},
                        new {id=3,clock="00:00:23",title="延迟优化结果",caption="优化后 P95 延迟降至 146 毫秒。",discussion="低于 180 毫秒的阈值。"}
                    };
                    s.Put("live-status.txt","已整理至 00:00:30。");
                    s.Put("live-state.txt","live");
                    s.Put("live-notes.json",json.Serialize(new[]{
                        new {start="00:00:00",end="00:00:30",title="蓝鲸七号 · 发布评审",summary="验收改期。延迟已经达标，错误数仍需复核。",pictures=pics}
                    }));
                    feed.AutoScrollPosition=Point.Empty;
                    p.RefreshSession(s);
                    Capture(p,scale==1?"screens":"screens-hidpi");
                    if(scale==1){
                        var compact=p.Size;
                        p.SetFullScreen(true);
                        p.Size=new Size(1440,1080);
                        p.SetZoom(120);
                        Capture(p,"fullscreen");
                        p.SetZoom(100);
                        p.SetFullScreen(false);
                        p.Size=compact;
                        Capture(p,"restored");
                        if(feed.AutoScrollPosition.Y!=0)throw new Exception("Top of feed shifted");
                    }
                    var type=feed.GetType();
                    var cache=(Dictionary<int,Bitmap>)type.GetField("thumbs",Secret).GetValue(feed);
                    if(!cache.ContainsKey(1))throw new Exception("Missing first thumbnail");
                    var alias=first+".new";
                    File.Move(first,alias);File.Move(alias,first);
                    var hit=type.GetMethod("Hit",Secret);
                    var picture=hit.Invoke(feed,new object[]{new Point((int)(130*scale),(int)(249*scale))});
                    if(picture==null)throw new Exception("Invalid thumbnail click target");
                    feed.AutoScrollPosition=new Point(0,(int)(350*scale));
                    Capture(p,"code"+(int)(100*scale));
                    picture=hit.Invoke(feed,new object[]{new Point((int)(130*scale),(int)(249*scale))});
                    if(picture==null || (int)picture.GetType().GetProperty("id").GetValue(picture,null)!=2)
                        throw new Exception("Incorrect scrolled thumbnail target");
                    if(!cache.ContainsKey(2))throw new Exception("Missing code thumbnail");
                    var decode=typeof(LivePanel).GetMethod("Decode",BindingFlags.NonPublic|BindingFlags.Static);
                    foreach(int id in new int[]{ -1,0,4,5,6,7,Int32.MaxValue }){
                        if(decode.Invoke(null,new object[]{s,id,0})!=null)throw new Exception("Unsafe frame "+id);
                    }
                    using(var held=new FileStream(first,FileMode.Open,FileAccess.ReadWrite,FileShare.None)){
                        if(decode.Invoke(null,new object[]{s,1,0})!=null)throw new Exception("Locked file opened");
                    }
                    var large=(Bitmap)decode.Invoke(null,new object[]{s,2,0});
                    if(large==null || large.Width<900)throw new Exception("No full-resolution image");
                    int anchor=feed.AutoScrollPosition.Y;
                    var viewer=typeof(LivePanel).GetNestedType("Enlargement",BindingFlags.NonPublic);
                    using(var f=(Form)Activator.CreateInstance(viewer,Secret,null,new object[]{picture,large,new Rectangle(0,0,1024,768)},null)){
                        f.Opacity=0;f.ShowInTaskbar=false;f.StartPosition=FormStartPosition.Manual;f.Location=new Point(-29000,-29000);
                        f.Show();
                        Capture(f,"viewer");
                        var bar=f.Controls.OfType<ToolStrip>().Single();
                        var canvas=f.Controls.OfType<ScrollableControl>().Single(c=>!(c is ToolStrip));
                        foreach(string name in new[]{"原始大小","放大","适应窗口"}){
                            bar.Items.Cast<ToolStripItem>().Single(item=>item.Text==name).PerformClick();
                            Application.DoEvents();
                            if((name=="适应窗口")!=canvas.AutoScrollMinSize.IsEmpty)throw new Exception("Zoom command failed");
                        }
                        var before=f.Bounds;
                        var frameStyle=f.FormBorderStyle;
                        var full=bar.Items.Cast<ToolStripItem>().Single(item=>item.Text=="全屏");
                        full.PerformClick();
                        Application.DoEvents();
                        if(f.FormBorderStyle!=FormBorderStyle.None || full.Text!="退出全屏" || !bar.Visible ||
                           !canvas.AutoScrollMinSize.IsEmpty)throw new Exception("Screenshot fullscreen");
                        if(!SendViewKey(f,Keys.Control|Keys.Oemplus) || canvas.AutoScrollMinSize.IsEmpty)
                            throw new Exception("Fullscreen image zoom");
                        if(!SendViewKey(f,Keys.Escape) || f.IsDisposed || full.Text!="全屏" ||
                           f.FormBorderStyle!=frameStyle || f.Bounds!=before || canvas.AutoScrollMinSize.IsEmpty)
                            throw new Exception("Screenshot fullscreen restore");
                        if(!SendViewKey(f,Keys.Control|Keys.D0) || !canvas.AutoScrollMinSize.IsEmpty)
                            throw new Exception("Reset image to fit");
                        if(!SendViewKey(f,Keys.F11) || f.FormBorderStyle!=FormBorderStyle.None ||
                           !SendViewKey(f,Keys.F11) || f.FormBorderStyle!=frameStyle)
                            throw new Exception("Screenshot fullscreen shortcut");
                        var imageWheel=(Action<int,Point>)canvas.GetType().GetField("WheelZoom",Secret).GetValue(canvas);
                        var zoom=canvas.GetType().GetField("Zoom",Secret);
                        float original=(float)zoom.GetValue(canvas);
                        var center=new Point(canvas.ClientSize.Width/2,canvas.ClientSize.Height/2);
                        imageWheel(120,center);
                        if((float)zoom.GetValue(canvas)<=original)throw new Exception("Screenshot wheel zoom");
                        imageWheel(-120,center);
                        if(Math.Abs((float)zoom.GetValue(canvas)-original)>.0001f)throw new Exception("Screenshot wheel reset");
                        canvas.GetType().GetMethod("OnMouseDoubleClick",Secret).Invoke(canvas,
                            new object[]{new MouseEventArgs(MouseButtons.Left,2,center.X,center.Y,0)});
                        if(f.FormBorderStyle!=FormBorderStyle.None || !SendViewKey(f,Keys.Escape) || f.IsDisposed)
                            throw new Exception("Double-click image fullscreen");
                        if(!SendViewKey(f,Keys.Escape) || !f.IsDisposed)throw new Exception("Escape did not close screenshot");
                    }
                    if(feed.AutoScrollPosition.Y!=anchor)throw new Exception("Scroll position changed after preview");
                    if(!LivePanel.Preview(s).Contains("最新口头安排"))throw new Exception("Missing saved screenshot notes");
                    foreach(string key in new[]{"live-visual.txt","audio-mode.txt","summary-mode.txt","video-mode.txt"}){
                        var prev=s.Read(key);
                        s.Put(key,key=="audio-mode.txt"?"room":"off");p.RefreshSession(s);
                        if(cache.Count!=0 || LivePanel.Preview(s).Contains("最新口头安排") ||
                           feed.AutoScrollMinSize.Height>feed.Height)throw new Exception("Images in disabled session "+key);
                        s.Put(key,prev);p.RefreshSession(s);
                    }
                    s.Put("audio-mode.txt","room");
                    foreach(string mode in new[]{"zoom","teams","tencent","feishu","window","desktop",@"\\.\DISPLAY12"}){
                        s.Put("video-mode.txt",mode);
                        s.Put("room-video.txt",mode=="window"?"desktop":"window");
                        p.RefreshSession(s);
                        if(s.HasRoomVideo || cache.Count!=0 || LivePanel.Preview(s).Contains("最新口头安排"))
                            throw new Exception("Wrong consent scope allowed: "+mode);
                        s.Put("room-video.txt",mode);
                        p.RefreshSession(s);
                        bool window=mode!="desktop" && !mode.StartsWith(@"\");
                        if(!s.HasRoomVideo || s.HasRoomWindow!=window || s.WindowVideo!=window ||
                           !LivePanel.Preview(s).Contains("最新口头安排"))
                            throw new Exception("Missing room pictures: "+mode);
                    }
                    foreach(string invalid in new[]{"","off","window-1","Desktop",@"\\.\DISPLAY",
                        @"\\.\display2",@"\\.\DISPLAY７",@"\\.\DISPLAY1.exe",@"\\.\DISPLAY"+new string('1',24)}){
                        s.Put("video-mode.txt",invalid);
                        s.Put("room-video.txt",invalid);
                        p.RefreshSession(s);
                        if(s.HasRoomVideo || LivePanel.Preview(s).Contains("最新口头安排"))
                            throw new Exception("Invalid room recording scope: "+invalid);
                    }
                    string marker=s.FileAt("room-video.txt");
                    s.Put("video-mode.txt","desktop");
                    File.WriteAllText(marker,"desktop",System.Text.Encoding.UTF8);
                    if(!s.HasRoomVideo)throw new Exception("UTF-8 BOM marker rejected");
                    File.WriteAllText(marker,"desktop",System.Text.Encoding.Unicode);
                    if(s.HasRoomVideo)throw new Exception("Non-UTF-8 marker accepted");
                    File.Delete(marker);
                    string linked=s.FileAt("linked.txt");
                    File.Move(linked,marker);
                    if(s.HasRoomVideo || LivePanel.Preview(s).Contains("最新口头安排"))
                        throw new Exception("Linked recording marker accepted");
                    File.Move(marker,linked);
                    s.Put("video-mode.txt","zoom");
                    s.Put("audio-mode.txt","zoom");
                    p.RefreshSession(s);
                    // A three-hour timeline exceeds a 16-bit scroll position.
                    // IDs may have gaps when a candidate was not retained.
                    var longMeeting=new List<object>();
                    for(int i=1;i<=360;i++){
                        int id=i==360?10001:i;
                        var page=pics[id%3];
                        longMeeting.Add(new {
                            start=TimeSpan.FromSeconds((i-1)*30).ToString(),end=TimeSpan.FromSeconds(i*30).ToString(),
                            title="发布评审 · 第 "+i+" 段",summary=page.title,
                            pictures=new[]{new {id=id,clock=TimeSpan.FromSeconds(i*30-25).ToString(),
                                title="画面 "+id,caption=page.caption,discussion=page.discussion}}
                        });
                    }
                    feed.AutoScrollPosition=Point.Empty;
                    s.Put("live-notes.json",json.Serialize(longMeeting.Take(300)));
                    s.Put("live-status.txt","已整理至 02:30:00。");
                    p.RefreshSession(s);
                    var tops=(List<int>)type.GetField("tops",Secret).GetValue(feed);
                    if(tops.Count!=300 || tops[263]<65536)throw new Exception("Short or truncated timeline");
                    foreach(int id in new int[]{300,44,43,42,41,40,39,38,37,10001}){
                        if(id==10001){
                            int before=feed.AutoScrollMinSize.Height+feed.AutoScrollPosition.Y;
                            s.Put("live-notes.json",json.Serialize(longMeeting));
                            s.Put("live-status.txt","已整理至 03:00:00。");
                            p.RefreshSession(s);
                            if(tops.Count!=360 || before!=feed.AutoScrollMinSize.Height+feed.AutoScrollPosition.Y)
                                throw new Exception("Reader lost anchor after late append");
                            var anchored=hit.Invoke(feed,new object[]{new Point((int)(130*scale),(int)(249*scale))});
                            if(anchored==null || (int)anchored.GetType().GetProperty("id").GetValue(anchored,null)!=37)
                                throw new Exception("Wrong target after append");
                        }
                        feed.AutoScrollPosition=new Point(0,id==10001?0:tops[300-id]);
                        if(id==37 || id==300 || id==10001)Capture(p,"long-"+id+"-"+(int)(scale*100));
                        else using(var img=new Bitmap(p.Width,p.Height))p.DrawToBitmap(img,p.ClientRectangle);
                        picture=hit.Invoke(feed,new object[]{new Point((int)(130*scale),(int)(249*scale))});
                        if(picture==null || (int)picture.GetType().GetProperty("id").GetValue(picture,null)!=id ||
                           !cache.ContainsKey(id) || cache.Count>6)throw new Exception("Long meeting thumbnail "+id);
                        if(id!=37 && id!=300 && id!=10001)continue;
                        large=(Bitmap)decode.Invoke(null,new object[]{s,id,0});
                        if(large==null || large.Width<900)throw new Exception("Missing large image "+id);
                        using(var f=(Form)Activator.CreateInstance(viewer,Secret,null,new object[]{picture,large,new Rectangle(0,0,1024,768)},null)){
                            f.Opacity=0;f.ShowInTaskbar=false;f.StartPosition=FormStartPosition.Manual;f.Location=new Point(-29000,-29000);
                            f.Show();
                            var bar=f.Controls.OfType<ToolStrip>().Single();
                            bar.Items.Cast<ToolStripItem>().Single(item=>item.Text=="原始大小").PerformClick();
                            Application.DoEvents();
                            if(!f.Text.Contains("画面 "+id))throw new Exception("Wrong large image "+id);
                            f.Close();
                        }
                    }
                    if(cache.ContainsKey(300) || !LivePanel.Preview(s).Contains("画面 10001"))
                        throw new Exception("Unbounded or truncated long meeting");
                    // Reading a late card must survive a full redraw. The cursor and
                    // viewport move with it, including when the card is centered.
                    int row=tops.Count-37;
                    feed.AutoScrollPosition=new Point(0,tops[row]+(int)(24*scale));
                    var cardAt=type.GetMethod("CardAt",Secret);
                    Func<int> currentRow=()=>(int)cardAt.Invoke(feed,new object[]{-feed.AutoScrollPosition.Y});
                    Action ensureTarget=()=>{
                        CheckTools(p);
                        if(currentRow()!=row)throw new Exception("Anchor changed at zoom "+p.ZoomPercent+" width "+p.Width);
                        bool found=false;
                        for(int y=2;y<feed.ClientSize.Height;y+=8){
                            var point=new Point(feed.ClientSize.Width/2,y);
                            var pic=hit.Invoke(feed,new object[]{point});
                            if(pic!=null && (int)pic.GetType().GetProperty("id").GetValue(pic,null)==37){
                                found=true;
                                if(hit.Invoke(feed,new object[]{new Point(1,y)})!=null)
                                    throw new Exception("Screenshot hit beyond card bounds");
                                break;
                            }
                        }
                        if(!found)throw new Exception("Lost screenshot hit at zoom "+p.ZoomPercent);
                    };
                    var initial=p.Size;
                    p.Size=new Size((int)(380*scale),(int)(700*scale));
                    p.SetZoom(200);
                    Capture(p,"narrow-big-"+(int)(100*scale));
                    ensureTarget();
                    if(feed.HorizontalScroll.Visible || cache.Count>6)throw new Exception("Overflow on narrow panel");
                    p.SetFullScreen(true);
                    p.Size=new Size((int)(1420*scale),(int)(850*scale));
                    p.SetZoom(130);
                    Capture(p,"wide-"+(int)(100*scale));
                    ensureTarget();
                    if(!cache.ContainsKey(37) || cache[37].Width<(int)(480*scale) || cache.Count>6)
                        throw new Exception("Stale or missing thumbnail after fullscreen");
                    p.SetZoom(70);
                    ensureTarget();
                    longMeeting.Add(longMeeting[0]);
                    s.Put("live-notes.json",json.Serialize(longMeeting));
                    p.RefreshSession(s);
                    row++;
                    ensureTarget();
                    if(!p.IsFullScreen || p.ZoomPercent!=70 || clicks!=1)throw new Exception("New notes changed view");
                    p.SetFullScreen(false);
                    p.Size=initial;
                    p.SetZoom(100);
                    ensureTarget();
                    s=new Session(Directory.CreateDirectory("next").FullName);
                    p.RefreshSession(s);
                    if(feed.AutoScrollMinSize.Height!=0 || cache.Count!=0)throw new Exception("Previous session content remained");
                }
            }
            Console.WriteLine("Live and image fullscreen, mouse/keyboard zoom, resize, anchors, manual resume, invalid files, session isolation, DPI and 3-hour replay (IDs 37, 300, 10001) passed");
        }
    }
}
'''

if __name__ == "__main__":
    with TemporaryDirectory(dir=HERE, prefix="live-panel-") as tmp:
        work = Path(tmp)
        frames = work/"one/live-frames"
        frames.mkdir(parents=True)
        original = HERE/"combined-fixture/录音记录/2026-12-28_10-00-00/frames"
        for n in range(1,4):
            name = f"frame-{n:04d}.jpg"
            shutil.copyfile(original/name,frames/name)
        (frames/"frame-0004.jpg").write_bytes(b"invalid image"*100)
        (frames/"frame-0005.jpg").write_bytes(b"\xff\xd8\xff"+b"invalid"*100+b"\xff\xd9")
        shutil.copyfile(frames/"frame-0001.jpg",work/"outside.jpg")
        os.link(work/"outside.jpg",frames/"frame-0006.jpg")
        (work/"marker.txt").write_text("desktop", encoding="utf-8")
        os.link(work/"marker.txt", work/"one/linked.txt")
        for n in [*range(37,45), 300, 10001]:
            shutil.copyfile(frames/f"frame-{n % 3 + 1:04d}.jpg",frames/f"frame-{n:04d}.jpg")
        (work / "Test.cs").write_text(SOURCE, encoding="utf-8")
        subprocess.run([CSC, "/nologo", "/platform:x64", "/codepage:65001", "/r:System.Drawing.dll",
                       "/r:System.Windows.Forms.dll", "/r:System.Web.Extensions.dll", "/out:test.exe",
                       ROOT / "src/Design.cs", ROOT / "src/LivePanel.cs",
                       ROOT / "src/Session.cs", ROOT / "src/MeetingApp.cs", "Test.cs"],
                       cwd=work, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        result = subprocess.run([work / "test.exe"], cwd=work, timeout=45, capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        print((result.stdout + result.stderr).decode("utf-8", errors="replace").strip())
        result.check_returncode()
        for screenshot in work.glob("*.png"):
            shutil.copyfile(screenshot, HERE / ("live-panel-" + screenshot.name))
