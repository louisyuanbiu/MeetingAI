using System;

namespace MeetingAI
{
    static class PlatformMuteTest
    {
        static int count;
        static void Check(int expected,string app,string name,string key=null,string help=null)
        {
            int actual=ZoomMuteLabel.Parse(app,name,key,help);
            if(actual!=expected)throw new Exception(String.Format(
                "{0}: {1}, {2}, {3}: expected {4}, got {5}",app,name,key,help,expected,actual));
            count++;
        }

        static void Exercise(string app,string key,string wrong)
        {
            Check(1,app,"Mute ("+key+")");
            Check(-1,app,"Unmute ("+key+")");
            Check(1,app,"静音（"+key+"）");
            Check(-1,app,"解除静音（"+key+"）");
            Check(1,app,"Mute mic",key);
            Check(-1,app,"Unmute mic",key);
            Check(1,app,"Mute my microphone");
            Check(-1,app,"Unmute myself");
            Check(1,app,"关闭我的麦克风");
            Check(-1,app,"打开我的麦克风");
            Check(1,app,"音频",null,"静音 ("+key+")");
            Check(-1,app,"Microphone",null,"Unmute microphone ("+key+")");
            Check(1,app,"Mute",null,"Mute ("+key+")");
            Check(-1,app,"解除静音",null,"取消静音 ("+key+")");
            foreach(string generic in new[]{"Mute","Unmute","静音","取消静音","关闭麦克风","打开麦克风"}){
                Check(0,app,generic);
                Check(0,app,generic,wrong);
                Check(0,app,generic+" ("+wrong+")",key);
            }
            Check(0,app,"Mute my microphone",wrong);
            Check(0,app,"Mute ("+key+")",wrong);
            Check(0,app,"Mute ("+key+")",null,"Unmute");
            Check(0,app,"Unmute ("+key+")",null,"Mute");
            Check(0,app,"Mute",null,"Unmute ("+key+")");
            Check(0,app,"Mute ("+key+")",null,"Unmute ("+key+")");
            Check(0,app,"Mute ("+key+")",null,"Unmute ("+wrong+")");
            Check(0,app,"Mute ("+key+")",null,"Your microphone is muted.");
            Check(0,app,"关闭麦克风",key,"麦克风已关闭");
            Check(0,app,"Mute",key,new string('x',257));
            Check(1,app,"Mute your mic",key);
            Check(-1,app,"Unmute your microphone",key);
            Check(0,app,"关闭麦克风",null,"打开麦克风 ("+key+")");
            Check(0,app,"Audio",null,"Mute");
            Check(0,app,"",key,"Mute");
            Check(0,app,"Open mic menu",key,"Mute");
            Check(0,app,"静音",key+"+A");
            foreach(string label in new[]{"Muted","Unmuted","Microphone on","Microphone off","Mute everyone",
                "Mute participant","Mute Alice","Mute/Unmute","Turn on camera","Mute notification",
                "麦克风已静音","已静音","麦克风静音","取消全体静音","全体静音","静音某某","静音/解除静音",
                "开关麦克风","静音中","会议静音设置","关闭扬声器","飞书消息静音"})
                Check(0,app,label,key);
        }

        static void ZoomWorkplaceChinese()
        {
            const string live="静音, 当前已解除静音",muted="解除静音, 当前已静音";
            const string muteTip="静音(Alt+A)",unmuteTip="解除静音(Alt+A)。或按住SPACE键暂时解除静音。";
            const string noiseOn="噪音消除已开启。 "+muteTip,noiseOff="噪音消除已关闭。 "+muteTip;
            const string liveButton=live+", Alt+A, "+noiseOn,mutedButton=muted+", Alt+A, "+unmuteTip;

            // Zoom Workplace can expose the entire description as the button name.
            Check(1,"zoom",liveButton);
            Check(1,"zoom",live+", Alt+A, "+noiseOff);
            Check(1,"zoom",live+", Alt+A, "+muteTip);
            Check(-1,"zoom",mutedButton);
            Check(1,"zoom","静音，当前已解除静音，Alt＋A，噪音消除已开启。\r\n静音（Alt＋A）");
            Check(-1,"zoom","解除静音，当前已静音，Alt+A，解除静音（Alt+A）。或按住Space键暂时解除静音。");
            Check(0,"zoom",liveButton,"Alt+M");
            Check(0,"zoom",mutedButton,"Alt+M");
            Check(0,"zoom",liveButton,null,unmuteTip);
            Check(0,"zoom",mutedButton,null,muteTip);
            Check(0,"zoom",live+", Alt+M, "+noiseOn);
            Check(0,"zoom",live+", Alt+A, 静音(Alt+M)");
            Check(0,"zoom",live+", "+noiseOn);
            Check(0,"zoom",live+", Alt+A, "+unmuteTip);
            Check(0,"zoom",muted+", Alt+A, "+muteTip);
            Check(0,"zoom","静音, 当前已静音, Alt+A, "+noiseOn);
            Check(0,"zoom",liveButton+" 参会者");

            // Alternatively, the shortcut and hint arrive as separate UIA fields.
            Check(1,"zoom",live,"Alt+A",noiseOn);
            Check(1,"zoom",live,null,noiseOff);
            Check(1,"zoom",live,"Alt+A");
            Check(1,"zoom",live,null,muteTip);
            Check(-1,"zoom",muted,"Alt+A",unmuteTip);
            Check(-1,"zoom",muted,null,unmuteTip);
            Check(-1,"zoom",muted,"Alt+A");
            Check(-1,"zoom",muted,null,"解除静音(Alt+A)");
            Check(0,"zoom",live);
            Check(0,"zoom",muted);
            Check(0,"zoom",live,"Alt+M",noiseOn);
            Check(0,"zoom",muted,"Alt+M",unmuteTip);
            Check(0,"zoom",live,"Alt+A",unmuteTip);
            Check(0,"zoom",muted,"Alt+A",muteTip);
            Check(0,"zoom",live,"Alt+A","静音(Alt+M)");
            Check(0,"zoom",live,null,"噪音消除已开启。 静音");
            Check(0,"zoom","静音, 当前已静音","Alt+A",muteTip);
            foreach(string app in new[]{"tencent","teams","feishu"}){
                Check(0,app,liveButton);
                Check(0,app,mutedButton);
                Check(0,app,live,"Alt+A",noiseOn);
            }
        }

        static void Main()
        {
            Exercise("zoom","Alt+A","Ctrl+Shift+M");
            ZoomWorkplaceChinese();
            Exercise("teams","Ctrl+Shift+M","Alt+A");
            Exercise("tencent","Alt+A","Ctrl+Shift+D");
            Exercise("feishu","Ctrl+Shift+D","Ctrl+Shift+M");
            Check(1,"teams","Mute mic (Control + Shift + M)");
            Check(-1,"teams","取消麦克风静音（Ctrl＋Shift＋M）");
            Check(1,"tencent","静音(Alt+A)");
            Check(-1,"tencent","解除静音","ALT+A");
            Check(1,"feishu","关闭麦克风（Ctrl + Shift + D）");
            Check(-1,"feishu","开启麦克风（Ctrl+Shift+D）");
            foreach(string unknown in new[]{"room","device","",null}){
                Check(0,unknown,"Mute my audio");
                Check(0,unknown,"Mute","Alt+A");
            }
            Console.WriteLine("Platform mute parser PASS, "+count+" checks");
        }
    }
}
