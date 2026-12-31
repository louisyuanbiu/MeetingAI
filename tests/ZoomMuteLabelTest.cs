using System;

namespace MeetingAI
{
    static class ZoomMuteLabelTest
    {
        static int count;
        static void Check(int expected,string name,string accelerator=null)
        {
            int result=ZoomMuteLabel.Parse(name,accelerator);
            if(result!=expected)throw new Exception("Label mismatch for "+name+" / "+accelerator+": "+result);
            count++;
        }
        static void Main()
        {
            Check(1,"Mute My Audio");
            Check(1,"Mute my microphone with (Alt+A)");
            Check(1,"MUTE (Alt + A)");
            Check(1," Mute,  \u00a0Alt+A  ");
            Check(1,"Mute", "Alt+A");
            Check(1,"Mute audio", "Alt + A");
            Check(1,"将我静音");
            Check(1,"静音（Alt ＋ A）");
            Check(1,"靜音(Alt+A)");
            Check(1,"將我的音訊靜音");
            Check(1,"静音", "ALT+A");
            Check(-1,"Unmute my audio");
            Check(-1,"Unmute my audio with (Alt+A) or press and hold the SPACE key to temporarily unmute.");
            Check(-1,"解除静音 (Alt + A)");
            Check(-1,"解除靜音", "Alt + A");
            Check(-1,"取消静音，Alt+A");
            Check(-1,"取消靜音（Alt+A）");
            Check(-1,"Unmute (Alt+A)","Alt+A");
            Check(0,null,null);
            Check(0,"","Alt+A");
            Check(0,"   ","Alt+A");
            Check(0,new String(' ',500)+"Mute (Alt+A)");
            Check(0,"Mute my audio","Alt+M");
            Check(0,"Mute (Alt+A)","Ctrl+Alt+A");
            Check(0,"Mute (Alt+M)","Alt+A");
            Check(0,"Mute", "Alt+AA");
            Check(0,"Mute", "Alt+A,Alt+M");
            Check(0,"Mute", "Alt+Shift+A");
            Check(0,"Mute","Alt-A");
            Check(0,"Mute","");
            Check(0,"Mute audio");
            Check(0,"静音");
            Check(0,"靜音");
            Check(0,"解除静音");
            foreach(string invalid in new[]{
                "Muted","Unmuted","You are muted","Your microphone is muted",
                "Mute everyone","Mute all","Mute Alice","Ask to Unmute",
                "Mute/Unmute my audio","Unmute/Mute","Unmute my audio (Alt+A) Mute",
                "Mute my audio (Alt+A) or unmute","Mute my audio: OFF","Audio","Mute chat",
                "将所有人静音","将李四静音","静音/解除静音","已静音","未静音","取消静音中",
                "已靜音","麥克風靜音","音頻","麦克风静音","静音我的音频 (Alt+M)",
                "Un\u200bmute","Mute\nUnmute","Mute\u0000","Mute with","MuteAlt+A"
            })Check(0,invalid,"Alt+A");
            Console.WriteLine("Zoom mute action parser PASS, "+count+" checks");
        }
    }
}
