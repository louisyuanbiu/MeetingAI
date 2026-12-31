using System;
using System.Drawing;
using System.Diagnostics;
using System.Windows.Forms;
using System.IO;
using System.Linq;
using System.Reflection;
using Microsoft.Web.WebView2.WinForms;
using Microsoft.Web.WebView2.Core;

// Uses a generated report beneath tests/ as a disposable, separate library.
internal static class EmbeddedReportTest
{
    const BindingFlags Flags=BindingFlags.NonPublic|BindingFlags.Instance|BindingFlags.Public;
    static void Wait(Func<bool> done, int ms=12000)
    {
        var elapsed=Stopwatch.StartNew();
        do{
            Application.DoEvents();
            System.Threading.Thread.Sleep(40);
            if(done())return;
        }while(elapsed.ElapsedMilliseconds<ms);
        throw new Exception("Timed out");
    }
    static string Eval(WebView2 view,string script){
        var call=view.ExecuteScriptAsync(script);
        Wait(()=>call.IsCompleted);
        return call.Result;
    }
    static void Check(WebView2 view,string script){
        var result=Eval(view,script);
        if(result!="true")throw new Exception(script+" => "+result);
    }
    [STAThread]
    static int Main(string[] args){
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        try{
            var path=Path.GetFullPath(args[1]);
            if(!path.StartsWith(Path.GetFullPath("tests")+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))throw new Exception("Fixture required");
            var app=Assembly.LoadFrom(Path.GetFullPath(args[0]));
            var session=app.GetType("MeetingAI.Session",true);
            session.GetField("Library",BindingFlags.NonPublic|BindingFlags.Static).SetValue(null,Path.GetDirectoryName(path));
            var get=session.GetMethod("ForReport",BindingFlags.NonPublic|BindingFlags.Static);
            if(get.Invoke(null,new object[]{"../outside"})!=null)throw new Exception("Invalid report accepted");
            var item=get.Invoke(null,new object[]{Path.GetFileName(path)});
            if(item==null)throw new Exception("Missing report");
            var reader=app.GetType("MeetingAI.Reader",true);
            using(var window=(Form)Activator.CreateInstance(reader,Flags,null,new object[]{null},null)){
                window.ShowInTaskbar=false;
                window.Opacity=0;
                window.StartPosition=FormStartPosition.Manual;
                window.Location=new Point(-29000,-29000);
                Func<WebView2> current=()=>window.Controls.OfType<WebView2>().FirstOrDefault();
                if(args.Length>2)window.Show();
                reader.GetMethod("LoadList",Flags).Invoke(window,new[]{item,null});
                if(!window.Visible)window.Show();
                try {Wait(()=>current()!=null && current().CoreWebView2!=null && current().CoreWebView2.Source.StartsWith("file:"));}
                catch{Console.WriteLine("Report state "+String.Join(" ",window.Controls.OfType<Label>().Select(x=>x.Text)));throw;}
                WebView2 view=current();
                view.CoreWebView2.IsMuted=true;
                Wait(()=>Eval(view,"document.readyState==='complete' && !!document.querySelector('#open-source')")=="true");
                Wait(()=>Eval(view,"Array.from(document.querySelectorAll('audio,video')).every(p=>p.controlsList.contains('nodownload'))")=="true");
                Check(view,"(getComputedStyle(document.querySelector('#all-text').closest('label')).display==='none') === (document.querySelector('#turns').childElementCount === 0)");
                Console.WriteLine("Native report: "+Eval(view,"JSON.stringify([document.images.length,document.querySelector('video')?.duration,document.querySelector('audio')?.duration,innerWidth,innerHeight])"));
                if(File.Exists(Path.Combine(path,"会议录像.mp4"))){
                    if(args.Length>2 && args[2]=="long"){
                        Check(view,"document.querySelectorAll('.shot img').length===300");
                        foreach(int id in new[]{37,300}){
                            string image="document.querySelector('#frame-"+id+" .shot img')";
                            Eval(view,image+".scrollIntoView({behavior:'instant',block:'center'})");
                            Wait(()=>Eval(view,image+".naturalWidth>600")=="true");
                            Check(view,image+".click();document.querySelector('dialog').open");
                            Eval(view,"document.querySelector('dialog').close()");
                        }
                        Console.WriteLine("Passed late screenshot navigation and zoom");
                    } else {
                        Check(view,"document.querySelectorAll('.shot img').length===3");
                        // Lazy-loaded shots may be several pages below the fold.
                        for(int i=0;i<3;i++){
                            string image="document.querySelectorAll('.shot img')["+i+"]";
                            Eval(view,image+".scrollIntoView({behavior:'instant',block:'center'})");
                            Wait(()=>Eval(view,image+".naturalWidth>600")=="true");
                        }
                        Console.WriteLine("Verified embedded pictures");
                    }
                    Eval(view,"document.querySelector('.shot').closest('figure').scrollIntoView({behavior:'instant',block:'center'})");
                    var paint=Stopwatch.StartNew();
                    Wait(()=>paint.ElapsedMilliseconds>=350);
                    using(var output=File.Create(Path.Combine(path,"内置阅读截图.png"))){
                        var capture=view.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,output);
                        Wait(()=>capture.IsCompleted);
                        capture.GetAwaiter().GetResult();
                    }
                    Check(view,"document.querySelector('.shot').click();document.querySelector('dialog').open");
                    Check(view,"document.querySelector('#actual').click();document.querySelector('#more').click();document.querySelector('#ratio').textContent==='150%'");
                    Eval(view,"document.querySelector('dialog').close();document.querySelectorAll('[data-frame-time]')[1].click()");
                    Wait(()=>Eval(view,"document.querySelector('video').currentTime>12 && !document.querySelector('video').error && !document.querySelector('video').paused")=="true");
                    Eval(view,"document.querySelector('#close-source').click()");
                }
                Eval(view,"document.querySelector('[data-audio-time]').click()");
                Wait(()=>Eval(view,"!document.querySelector('audio').error && !document.querySelector('audio').paused && document.querySelector('#source').offsetHeight>0")=="true");
                Eval(view,"document.querySelector('#close-source').click()");
                window.Controls.OfType<Button>().Single(x=>x.Text=="逐字稿").PerformClick();
                Wait(()=>current()==null && view.IsDisposed);
                window.Controls.OfType<Button>().Single(x=>x.Text=="会议纪要").PerformClick();
                Wait(()=>current()!=null && current().CoreWebView2!=null && current().CoreWebView2.Source.StartsWith("file:"));
                Console.WriteLine("Passed native playback and tabs");
                window.Close();
            }
            return 0;
        }catch(Exception ex){Console.Error.WriteLine(ex);return 1;}
    }
}
