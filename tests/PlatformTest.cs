// No application, desktop, audio endpoint or user content is queried.
using System;
using System.Linq;
using Entry=MeetingAI.MeetingProcesses.Entry;

namespace MeetingAI
{
    static class PlatformTest
    {
        static void Check(bool ok,string label)
        {
            if(!ok)throw new Exception(label);
        }
        static void Reject(Action run,string label)
        {
            try {run();}
            catch(InvalidOperationException){return;}
            throw new Exception("Unexpected capture allowed: "+label);
        }
        static void Platforms()
        {
            string[] apps={"zoom","teams","tencent","feishu","room","device"};
            string[] labels={"Zoom","Teams","腾讯会议","飞书会议","现场讨论","其他会议"};
            Check(apps.Select(MeetingApp.Name).SequenceEqual(labels),"Platform labels");
            Check(apps.Where(MeetingApp.IsClient).SequenceEqual(apps.Take(4)),"Platform types");
            Check(!MeetingApp.IsClient("Teams") && !MeetingApp.IsClient(null),"Exact ids only");
            Check(MeetingApp.Matches("zoom","zoomhybridconf.exe","Zoom","Zoom Communications, Inc."),"Zoom host");
            Check(!MeetingApp.Matches("zoom","cpthost.exe","Zoom","Zoom Communications, Inc."),"Outgoing share helper");
            Check(MeetingApp.Matches("teams","ms-teams.exe","Microsoft Teams","Microsoft Corporation"),"Teams");
            Check(!MeetingApp.Matches("teams","ms-teams.exe","Zoom","Microsoft Corporation"),"Wrong product");
            Check(!MeetingApp.Matches("teams","ms-teams.exe","Microsoft Teams","Other"),"Wrong publisher");
            Check(MeetingApp.Matches("tencent","wemeetapp.exe","腾讯会议","Tencent Technology (Shenzhen) Company Limited"),"WeMeet");
            Check(MeetingApp.Matches("feishu","video_conference_sdk.exe",null,"Beijing Feishu Technology Co.,Ltd."),"Feishu SDK without version metadata");
            Check(!MeetingApp.Candidate("feishu","msedgewebview2.exe"),"No other app renderer");
            Check(!MeetingApp.Candidate("room","zoom.exe"),"Room has no system audio");
        }
        static void Windows()
        {
            Check(MeetingApp.IsMeeting("zoom","ZPContentViewWndClass","Custom title","zoom.exe"),"Zoom dedicated class");
            Check(!MeetingApp.IsMeeting("teams","ZPContentViewWndClass","Zoom Meeting","ms-teams.exe"),"Cross-app class");
            Check(MeetingApp.IsMeeting("teams","","Meeting with A | Microsoft Teams","ms-teams.exe"),"Teams call");
            Check(MeetingApp.IsMeeting("teams","","同步 | 会议 | Microsoft Teams","ms-teams.exe"),"Teams local call");
            Check(MeetingApp.IsMeeting("teams","","与 A 会面 | Microsoft Teams","ms-teams.exe"),"Teams instant call");
            Check(MeetingApp.IsMeeting("teams","","与 李 明 会面 | Microsoft Teams","ms-teams.exe"),"Teams display name with a space");
            Check(!MeetingApp.IsMeeting("teams","","会议加入 | 与 A 会面 | Microsoft Teams","ms-teams.exe"),"Teams join preview");
            Check(!MeetingApp.IsMeeting("teams","","与 A 会面 | 聊天 | Microsoft Teams","ms-teams.exe"),"Teams instant call chat");
            Check(!MeetingApp.IsMeeting("teams","","与  会面 | Microsoft Teams","ms-teams.exe"),"Teams missing name");
            Check(!MeetingApp.IsMeeting("teams","","Meeting with A | Chat | Microsoft Teams","ms-teams.exe"),"Teams chat");
            Check(!MeetingApp.IsMeeting("teams","","Microsoft Teams","ms-teams.exe"),"Teams home");
            Check(MeetingApp.IsMeeting("tencent","","腾讯会议：123-456-789","wemeetapp.exe"),"WeMeet numbered meeting");
            Check(MeetingApp.IsMeeting("tencent","","A的快速会议","wemeetapp.exe"),"WeMeet instant call");
            Check(MeetingApp.IsMeeting("tencent","","李明的快速会议","wemeetapp.exe"),"WeMeet Chinese name");
            Check(!MeetingApp.IsMeeting("tencent","","A的快速会议","other.exe"),"WeMeet wrong process");
            Check(!MeetingApp.IsMeeting("tencent","","A的快速会议",""),"WeMeet unknown process");
            Check(!MeetingApp.IsMeeting("tencent","","的快速会议","wemeetapp.exe"),"WeMeet missing name");
            Check(!MeetingApp.IsMeeting("tencent","","预览：A的快速会议","wemeetapp.exe"),"WeMeet preview");
            Check(!MeetingApp.IsMeeting("tencent","","A的快速会议 | 设置","wemeetapp.exe"),"WeMeet settings suffix");
            Check(!MeetingApp.IsMeeting("tencent","","腾讯会议","wemeetapp.exe"),"WeMeet home");
            Check(!MeetingApp.IsMeeting("tencent","","腾讯会议：设置","wemeetapp.exe"),"WeMeet settings");
            Check(MeetingApp.IsMeeting("feishu","Chrome_WidgetWin_0","飞书会议","feishu.exe"),"Feishu call surface");
            Check(!MeetingApp.IsMeeting("feishu","Chrome_WidgetWin_1","飞书会议","feishu.exe"),"Other Feishu window");
            Check(!MeetingApp.IsMeeting("feishu","Chrome_WidgetWin_0","飞书会议 - 文档","feishu.exe"),"Feishu document");
            Check(MeetingApp.IsMeeting("feishu","","飞书会议：视频","video_conference_sdk.exe"),"Feishu conference");
            Check(!MeetingApp.IsMeeting("feishu","","飞书会议：聊天","feishu.exe"),"Feishu nonmeeting surface");
            Check(!MeetingApp.IsMeeting("feishu","","A的快速会议","video_conference_sdk.exe"),"No WeMeet title in Feishu");
            Check(!MeetingApp.IsMeeting("feishu","","与 A 会面 | Microsoft Teams","video_conference_sdk.exe"),"No Teams title in Feishu");
        }
        static void Routes()
        {
            const string web="msedgewebview2.exe", teams="ms-teams.exe";
            var tree=new MeetingProcesses("teams",new[]{
                new Entry(1,0,10,teams),new Entry(2,1,11,teams),new Entry(3,1,11,web),
                new Entry(4,3,13,web),new Entry(5,3,12,web),new Entry(6,999,14,web),
                new Entry(7,6,16,web),new Entry(8,1,8,web),new Entry(9,0,10,teams),
                new Entry(10,9,11,web),new Entry(11,1,18,"other.exe"),new Entry(12,11,19,web)
            });
            Check(tree.Root(4)==1 && tree.Root(10)==9,"Nested WebView2s");
            foreach(int rejected in new[]{6,7,8,11,12})
                Check(!tree.Items.ContainsKey(rejected),"Broken parent chain "+rejected);
            Check(ZoomAudio.Route(2,tree,new[]{4,6,7,10})==4,"WebView audio from same Teams tree");
            Check(ZoomAudio.Route(2,tree,new[]{6,8,10})==1,"Silent call binds only to its own Teams root");
            Reject(()=>ZoomAudio.Route(6,tree,new[]{4}),"Foreign owner");
            Reject(()=>ZoomAudio.Route(2,tree,new[]{4,5}),"Ambiguous renderers");
            Reject(()=>ZoomAudio.Route(0,tree,new[]{4}),"No meeting window");
            var we=new MeetingProcesses("tencent",new[]{
                new Entry(1,0,3,"wemeetapp.exe"),new Entry(2,1,5,"wemeetapp.exe"),new Entry(3,0,8,"wemeetapp.exe")
            });
            Check(ZoomAudio.Route(1,we,new[]{2,3})==2,"WeMeet child renderer");
            Check(ZoomAudio.Route(1,we,new[]{3})==1,"Ignore separate WeMeet instance");
            var fei=new MeetingProcesses("feishu",new[]{
                new Entry(1,0,3,"feishu.exe"),new Entry(2,1,5,"feishu.exe"),
                new Entry(3,2,8,"video_conference_sdk.exe"),new Entry(4,999,9,"video_conference_sdk.exe")
            });
            Check(ZoomAudio.Route(1,fei,new[]{2,3,4})==3,"Prefer dedicated call host");
            Check(ZoomAudio.Route(3,fei,new[]{2})==3,"Ignore notifications during silence");
            Check(!fei.Items.ContainsKey(4),"Ignore standalone SDK");
            var zoom=new MeetingProcesses("zoom",new[]{
                new Entry(1,0,3,"zoom.exe"),new Entry(2,1,8,"zoomhybridconf.exe")
            });
            Check(ZoomAudio.Route(1,zoom,new[]{2,999})==2,"Zoom renderer");
            Check(ZoomAudio.Route(0,zoom,new[]{2,999})==2,"Zoom audio-only");
            Reject(()=>ZoomAudio.Route(0,zoom,new[]{999}),"Never global loopback");
            Reject(()=>ZoomAudio.Select(null,null,"room"),"Room does not select an app");
        }
        static void Main()
        {
            Platforms();
            Windows();
            Routes();
            Console.WriteLine("Platform metadata, window selection and process routing PASS");
        }
    }
}
