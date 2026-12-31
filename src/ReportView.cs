using System;
using System.Drawing;
using System.IO;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace MeetingAI
{
    // The report has a strict CSP. The native host also confines navigation and
    // resource requests to this exact document and its two local playback files.
    internal sealed class ReportView : WebView2
    {
        readonly string document;
        readonly Action<string> failed;
        readonly Action<Session> selectMeeting;
        bool errorReported;
        // Apply only to the embedded view. Archive files also use these controls.
        const string ReportControls=@"(() => {
            for (const player of document.querySelectorAll('audio[controls], video[controls]'))
                player.controlsList?.add('nodownload');
            const turns = document.querySelector('#source ol#turns');
            const option = document.querySelector('.tools label input#all-text');
            if (turns && !turns.childElementCount && option)
                option.closest('label').hidden = true;
        })()";

        // Older minutes may lack playback controls. Keep the archive unchanged and use
        // the same self-contained script that the HTML generator includes today.
        static readonly string ViewerScript = LoadViewerScript();
        static string LoadViewerScript()
        {
            using(var stream=typeof(ReportView).Assembly.GetManifestResourceStream("MeetingAI.PlaybackSeek.js")){
                if(stream==null)return ReportControls;
                using(var reader=new StreamReader(stream))return ReportControls+";\n"+reader.ReadToEnd();
            }
        }

        internal ReportView(Session session, Action<string> failure, Action<Session> follow=null)
        {
            selectMeeting=follow;
            document=Path.GetFullPath(follow==null?session.FileAt(Session.Html):Session.OverviewPath);
            failed=failure;
            DefaultBackgroundColor=Color.White;
            AllowExternalDrop=false;
            CreationProperties=new CoreWebView2CreationProperties {
                UserDataFolder=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                            "MeetingAI","ReportView")
            };
        }
        bool LocalFile(string url, bool includeMedia)
        {
            Uri uri;
            if(!Uri.TryCreate(url,UriKind.Absolute,out uri) || !uri.IsFile || uri.IsUnc)return false;
            try {
                string name=Path.GetFullPath(uri.LocalPath);
                if(!String.Equals(Path.GetDirectoryName(name),Path.GetDirectoryName(document),
                    StringComparison.OrdinalIgnoreCase))return false;
                if(!String.Equals(name,document,StringComparison.OrdinalIgnoreCase) &&
                    !(selectMeeting==null && includeMedia && (Path.GetFileName(name)=="会议录音.m4a" || Path.GetFileName(name)=="会议录像.mp4")))return false;
                return (File.GetAttributes(name) & (FileAttributes.Directory|FileAttributes.ReparsePoint))==0;
            }catch(Exception){return false;}
        }
        // Never navigate the overview WebView to a different file. A link
        // names an existing meeting; the reader opens its own confined view.
        void FollowMeeting(string url)
        {
            Uri uri;
            if(selectMeeting==null || !Uri.TryCreate(url,UriKind.Absolute,out uri) ||
               !uri.IsFile || uri.IsUnc || uri.Query!="" || uri.Fragment!="")return;
            try{
                string path=Path.GetFullPath(uri.LocalPath),dir=Path.GetDirectoryName(path);
                if(Path.GetFileName(path)!=Session.Html ||
                   !String.Equals(Path.GetDirectoryName(dir),Path.GetDirectoryName(document),
                       StringComparison.OrdinalIgnoreCase))return;
                string name=Path.GetFileName(dir);
                BeginInvoke(new Action(delegate{
                    if(!IsDisposed && !Disposing)selectMeeting(Session.FromOverview(name));
                }));
            }catch(ArgumentException){}catch(IOException){}catch(NotSupportedException){}
        }
        void Failure()
        {
            if(IsDisposed || errorReported)return;
            errorReported=true;
            if(IsHandleCreated)BeginInvoke(new Action(delegate{
                if(!IsDisposed)failed("内置阅读页无法加载，已显示文字版。请检查 WebView2 运行时和本地纪要文件。");
            }));
        }
        internal async void OpenDocument()
        {
            try{
                await EnsureCoreWebView2Async(null);
                if(IsDisposed || Disposing)return;
                var core=CoreWebView2;
                core.Settings.AreDevToolsEnabled=false;
                core.Settings.AreHostObjectsAllowed=false;
                core.Settings.IsWebMessageEnabled=false;
                core.Settings.IsStatusBarEnabled=false;
                core.Settings.AreDefaultContextMenusEnabled=false;
                core.Settings.AreDefaultScriptDialogsEnabled=false;
                core.Settings.IsPasswordAutosaveEnabled=false;
                core.Settings.IsGeneralAutofillEnabled=false;
                core.NewWindowRequested+=(s,e)=>e.Handled=true;
                core.DownloadStarting+=(s,e)=>e.Cancel=true;
                core.PermissionRequested+=(s,e)=>e.State=CoreWebView2PermissionState.Deny;
                core.FrameNavigationStarting+=(s,e)=>e.Cancel=true;
                core.NavigationStarting+=(s,e)=>{
                    if(LocalFile(e.Uri,false))return;
                    e.Cancel=true;
                    if(!IsDisposed && !Disposing)FollowMeeting(e.Uri);
                };
                core.AddWebResourceRequestedFilter("*",CoreWebView2WebResourceContext.All);
                core.WebResourceRequested+=(s,e)=>{
                    string link=e.Request.Uri;
                    if(!link.StartsWith("data:image/",StringComparison.OrdinalIgnoreCase) && !LocalFile(link,true))
                        e.Response=core.Environment.CreateWebResourceResponse(null,403,"Blocked","Content-Length: 0");
                };
                if(selectMeeting==null)core.DOMContentLoaded+=async (s,e)=>{
                    if(IsDisposed || Disposing)return;
                    try{
                        if(LocalFile(core.Source,false))await core.ExecuteScriptAsync(ViewerScript);
                    }catch(Exception){ /* Switching tabs can dispose the view during this optional update. */ }
                };
                core.NavigationCompleted+=(s,e)=>{
                    if(!e.IsSuccess && e.WebErrorStatus!=CoreWebView2WebErrorStatus.OperationCanceled)Failure();
                };
                core.ProcessFailed+=(s,e)=>{if(e.ProcessFailedKind==CoreWebView2ProcessFailedKind.RenderProcessExited ||
                    e.ProcessFailedKind==CoreWebView2ProcessFailedKind.BrowserProcessExited)Failure();};
                var address=new Uri(document).AbsoluteUri;
                if(!LocalFile(address,false) || (selectMeeting!=null && !Session.RegularDocument(document))){Failure();return;}
                core.Navigate(address);
            }catch(Exception){Failure();}
        }
    }
}
