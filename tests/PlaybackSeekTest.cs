using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Windows.Forms;
using Microsoft.Web.WebView2.WinForms;

// Invoked by check_playback_seek.py, using only its disposable library.
internal sealed class PlaybackSeekTest : Form
{
    protected override bool ShowWithoutActivation { get { return true; } }
    const BindingFlags Flags=BindingFlags.NonPublic|BindingFlags.Instance|BindingFlags.Public;
    readonly string root=Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,".."));
    readonly Type session,report;
    WebView2 view;
    string failure;

    PlaybackSeekTest(Assembly app)
    {
        if(!Path.GetFileName(root).StartsWith("playback-") ||
           new DirectoryInfo(root).Parent.Name!="tests")throw new Exception("Disposable fixtures required");
        session=app.GetType("MeetingAI.Session",true);
        report=app.GetType("MeetingAI.ReportView",true);
        ShowInTaskbar=false;
        Opacity=0;
        StartPosition=FormStartPosition.Manual;
        Location=new Point(-29000,-29000);
        ClientSize=new Size(1150,760);
    }

    void Wait(Func<bool> ready,string message)
    {
        var elapsed=Stopwatch.StartNew();
        do{
            Application.DoEvents();
            if(failure!=null)throw new Exception(failure);
            if(ready())return;
            System.Threading.Thread.Sleep(25);
        }while(elapsed.ElapsedMilliseconds<12000);
        throw new Exception("Timeout: "+message);
    }

    const string Helpers=@"
        const q=s=>document.querySelector(s), a=q('audio'), v=q('video');
        const back=q('#skip-back'), next=q('#skip-forward'), step=q('#skip-seconds');
        const rate=q('select#playback-rate');
        const speed=n=>{
            rate.value=String(n);
            rate.dispatchEvent(new Event('change',{bubbles:true}));
        };
        const hasRate=(p,n)=>Number(rate.value)===n && p.playbackRate===n;
        const at=(p,t)=>Math.abs(p.currentTime-t)<0.08;
        const change=(value,how='change')=>{
            step.value=value;
            step.dispatchEvent(new Event('input',{bubbles:true}));
            // ShowWithoutActivation deliberately leaves keyboard focus with the user.
            if(how==='blur')step.dispatchEvent(new FocusEvent('blur'));
            else if(how==='Enter')step.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));
            else step.dispatchEvent(new Event('change',{bubbles:true}));
        };
    ";
    string Eval(string js)
    {
        var task=view.ExecuteScriptAsync("(()=>{try{"+Helpers+js+"}catch(e){return String(e)}})()");
        Wait(()=>task.IsCompleted,"ExecuteScriptAsync");
        return task.Result;
    }
    void Until(string condition){Wait(()=>Eval("return "+condition)=="true",condition);}
    void Check(string js)
    {
        string result=Eval(js);
        if(result!="true")throw new Exception(js+" => "+result);
    }

    void Open(string name,int expected,string expectedRate)
    {
        var item=Activator.CreateInstance(session,Flags,null,new object[]{Path.Combine(root,name)},null);
        view=(WebView2)Activator.CreateInstance(report,Flags,null,
            new object[]{item,new Action<string>(m=>failure=m),null},null);
        view.CreationProperties.UserDataFolder=Path.Combine(root,"profile");
        view.Dock=DockStyle.Fill;
        Controls.Add(view);
        view.BringToFront();
        report.GetMethod("OpenDocument",Flags).Invoke(view,null);
        Wait(()=>view.CoreWebView2!=null && view.CoreWebView2.Source.StartsWith("file:"),"loading "+name);
        view.CoreWebView2.IsMuted=true;
        Until("document.readyState==='complete'");
        if(expected==0){
            Check("return !q('audio,video,#playback-skip,#skip-seconds,#skip-forward,#skip-back,#playback-rate')");
            return;
        }
        Until("a && a.controlsList.contains('nodownload') && step && a.duration>49 && (!v || v.duration>49)");
        Check(@"return ['#playback-skip','#skip-back','#skip-forward','#skip-seconds','#playback-rate'].every(
                    s=>document.querySelectorAll(s).length===1)
                && q('#playback-skip button#skip-back') && q('#playback-skip button#skip-forward')
                && q('#playback-skip input#skip-seconds') && Number(step.value)==="+expected);
        Check("return [...rate.options].map(o=>o.value).join(',')==='0.5,1,1.25,1.5,2' && hasRate(a.hidden?v:a,"+expectedRate+")");
    }

    void RunChecks()
    {
        Open("audio",10,"1");
        Check("q('[data-audio-time]').click();return !v");
        Until("!a.paused && a.currentTime>=15 && !a.seeking && next.offsetWidth>0 && back.offsetWidth>0");
        Check("const t=a.currentTime;speed(0.5);return rate.offsetWidth>0 && !a.paused && at(a,t) && hasRate(a,0.5)");
        Until("a.currentTime>15.2 && hasRate(a,0.5)");
        Check("const t=a.currentTime;next.click();return !a.paused && at(a,t+10) && hasRate(a,0.5)");
        Until("!a.seeking");
        Check("const t=a.currentTime;speed(2);back.click();return !a.paused && at(a,t-10) && hasRate(a,2)");
        Check("a.pause();a.currentTime=3;back.click();return a.paused && at(a,0)");
        Check("speed(1);return a.paused && at(a,0) && hasRate(a,1)");
        Check("a.currentTime=a.duration-2;next.click();return a.paused && at(a,a.duration)");
        Check("change(0);return step.value==='1'");
        Check("change(601,'blur');return step.value==='600'");
        Check("change(7,'Enter');a.currentTime=20;next.click();return a.paused && at(a,27)");
        Check("change('');return step.value==='7'");
        Check("change('2.5','blur');return step.value==='7'");
        Check("speed(1.25);q('#close-source').click();q('#open-source').click();back.click();return a.paused && at(a,20) && hasRate(a,1.25)");
        Console.WriteLine("Audio: rate changes while playing and paused, bounds, step validation and drawer reopen passed");

        Open("both",7,"1.25");
        Check("q('[data-media=video]').click();v.currentTime=17;next.click();return !v.hidden && a.hidden && v.paused && at(v,24) && at(a,0)");
        Check("speed(1.5);return hasRate(v,1.5) && v.paused && at(v,24)");
        Check("q('[data-media=audio]').click();back.click();return !a.hidden && v.hidden && a.paused && at(a,17) && at(v,24) && hasRate(a,1.5)");
        Check("change(12,'blur');next.click();return at(a,29) && at(v,24)");
        Check("q('[data-media=video]').click();back.click();return at(v,17) && at(a,29) && hasRate(v,1.5)");
        Console.WriteLine("Audio/video: persisted step and rate, source switching and inactive track passed");

        Open("legacy",12,"1.5");
        Check("a.currentTime=17;next.click();return a.paused && at(a,29) && next.offsetWidth>0");
        Check("speed(2);change(8);back.click();return a.paused && at(a,21) && rate.offsetWidth>0 && hasRate(a,2)");
        Open("audio",8,"2");
        Open("empty",0,null);
        Console.WriteLine("Legacy: injected controls, round-trip settings and report without media passed");
    }

    [STAThread]
    static int Main(string[] args)
    {
        Console.OutputEncoding=new System.Text.UTF8Encoding(false);
        Application.EnableVisualStyles();
        try{
            Process browser;
            using(var window=new PlaybackSeekTest(Assembly.LoadFrom(Path.GetFullPath(args[0])))){
                window.Show();
                if(args.Length>1 && args[1]=="reopen"){
                    window.Open("both",8,"2");
                    Console.WriteLine("Fresh WebView2 process: saved 2x playback rate and 8-second step restored");
                }else window.RunChecks();
                browser=Process.GetProcessById((int)window.view.CoreWebView2.BrowserProcessId);
            }
            // Verify persistence on disk instead of sharing a still-running browser process.
            using(browser)if(!browser.WaitForExit(12000))throw new Exception("Test profile still in use");
            return 0;
        }catch(Exception ex){Console.Error.WriteLine(ex);return 1;}
    }
}
