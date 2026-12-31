using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;

namespace MeetingAI
{
    // This parser never sends shortcuts. They identify a self-action on a live
    // button, distinct from host/participant actions with the same short name.
    internal static class ZoomMuteLabel
    {
        static readonly Regex Suffix=new Regex(
            @"(?:\s+with\s+|\s*[,，:：]\s*|\s+|(?=\())(?<key>\([^()]+\)|(?:alt|ctrl|control)\s*\+.+)\z");
        static readonly Regex HoldToTalk=new Regex(
            @"\s+or press and hold (?:the )?space(?:bar| key)? to temporarily unmute(?: yourself)?\.?\z");
        static readonly Regex WhiteSpace=new Regex(@"\s+");
        static readonly Regex Plus=new Regex(@" *\+ *");
        static readonly string[] PersonalMute={
            "mute my audio","mute my microphone","mute my mic","mute myself",
            "将我静音","将我的音频静音","将我的麦克风静音","静音我的音频","静音我的麦克风","关闭我的麦克风",
            "將我靜音","將我的音訊靜音","將我的麥克風靜音","靜音我的音訊","靜音我的麥克風","關閉我的麥克風"
        };
        static readonly string[] PersonalUnmute={
            "unmute my audio","unmute my microphone","unmute my mic","unmute myself",
            "解除我的静音","解除我的音频静音","解除我的麦克风静音","取消我的静音","取消我的音频静音",
            "取消我的麦克风静音","开启我的麦克风","打开我的麦克风",
            "解除我的靜音","解除我的音訊靜音","解除我的麥克風靜音","取消我的靜音","取消我的音訊靜音",
            "取消我的麥克風靜音","開啟我的麥克風","打開我的麥克風"
        };
        static readonly string[] Mute={
            "mute","mute audio","mute microphone","mute mic","turn off microphone","turn off mic",
            "mute your microphone","mute your mic",
            "静音","靜音","关闭麦克风","關閉麥克風","将麦克风静音","將麥克風靜音"
        };
        static readonly string[] Unmute={
            "unmute","unmute audio","unmute microphone","unmute mic","turn on microphone","turn on mic",
            "unmute your microphone","unmute your mic",
            "解除静音","取消静音","解除靜音","取消靜音","开启麦克风","打开麦克风","開啟麥克風","打開麥克風",
            "取消麦克风静音","解除麦克风静音","取消麥克風靜音","解除麥克風靜音"
        };
        static readonly string[] Audio={
            "audio","mic","microphone","音频","音訊","音訊控制","麦克风","麥克風"
        };
        static readonly string[] MutedState={
            "muted","you are muted","your microphone is muted","your mic is muted","microphone off",
            "已静音","已靜音","麦克风已静音","麥克風已靜音","麦克风已关闭","麥克風已關閉"
        };

        static string Key(string app)
        {
            switch(app){
                case "zoom":case "tencent":return "alt+a";
                case "teams":return "ctrl+shift+m";
                case "feishu":return "ctrl+shift+d";
                default:return null;
            }
        }
        static string Clean(string value)
        {
            return WhiteSpace.Replace((value??"").Trim()," ").ToLowerInvariant()
                .Replace('（','(').Replace('）',')').Replace('＋','+');
        }
        static bool CorrectKey(string value,string expected)
        {
            if(value.StartsWith("(") && value.EndsWith(")"))
                value=value.Substring(1,value.Length-2).Trim();
            return Plus.Replace(value,"+").Replace("control+","ctrl+")==expected;
        }

        // For Feishu, the OS filters by exact audio button name before returning
        // any cached property. Unsupported spelling/spacing must stay closed.
        internal static IEnumerable<string> FeishuAudioNames()
        {
            foreach(var words in new[]{PersonalMute,PersonalUnmute,Audio,Mute,Unmute})
                foreach(string name in words)yield return name;
            string key=Key("feishu"),spaced=key.Replace("+"," + ");
            foreach(var words in new[]{Mute,Unmute}){
                foreach(string name in words){
                    yield return name+" ("+key+")";
                    yield return name+"("+key+")";
                    yield return name+"（"+key+"）";
                    yield return name+" ("+spaced+")";
                    yield return name+"（"+spaced+"）";
                }
            }
        }

        // 1 = mute action, so mic currently on. -1 = unmute action, mic off.
        // A generic action without self evidence can veto conflicting evidence,
        // but must never grant access on its own.
        // Null means an invalid shortcut or malformed evidence. Veto the
        // entire sample even if the other field would permit recording.
        static int? Action(string app,string value,string key,bool hasKey,out bool personal)
        {
            personal=false;
            if(value!=null && value.Length>256)return null;
            if(String.IsNullOrWhiteSpace(value))return 0;
            string text=Clean(value);
            if(app=="zoom" && text.StartsWith("unmute ",StringComparison.Ordinal))
                text=HoldToTalk.Replace(text,"");
            Match suffix=Suffix.Match(text);
            if(suffix.Success){
                if(!CorrectKey(suffix.Groups["key"].Value,key))return null;
                text=text.Substring(0,suffix.Index).TrimEnd();
                hasKey=true;
            }
            if(Array.IndexOf(PersonalMute,text)>=0){personal=true;return 1;}
            if(Array.IndexOf(PersonalUnmute,text)>=0){personal=true;return -1;}
            if(Array.IndexOf(Mute,text)>=0){personal=hasKey;return 1;}
            if(Array.IndexOf(Unmute,text)>=0){personal=hasKey;return -1;}
            if(Array.IndexOf(MutedState,text.TrimEnd('.','。'))>=0)return null;
            return 0;
        }

        internal static int Parse(string name,string accelerator)
        {
            return Parse("zoom",name,accelerator,null);
        }
        internal static int Parse(string app,string name,string accelerator,string help=null)
        {
            string key=Key(app);
            if(key==null || String.IsNullOrWhiteSpace(name) || name.Length>256 ||
               (accelerator!=null && accelerator.Length>40))return 0;
            string shortcut=Clean(accelerator);
            bool hasKey=shortcut.Length>0;
            if(hasKey && !CorrectKey(shortcut,key))return 0;
            // Zoom Workplace CN includes the current state in its own action name.
            // Require the action, state, personal shortcut and hint to agree.
            if(app=="zoom"){
                string label=Clean(name).Replace('，',',').Replace(", ",",");
                string tip=Clean(help);
                if(tip==""){
                    if(label=="解除静音,当前已静音,alt+a,解除静音(alt+a)。或按住space键暂时解除静音。")return -1;
                    if(label=="静音,当前已解除静音,alt+a,噪音消除已开启。 静音(alt+a)" ||
                       label=="静音,当前已解除静音,alt+a,噪音消除已关闭。 静音(alt+a)" ||
                       label=="静音,当前已解除静音,alt+a,静音(alt+a)")return 1;
                }
                if(label=="静音,当前已解除静音" || label=="解除静音,当前已静音"){
                    bool live=label.StartsWith("静音,",StringComparison.Ordinal);
                    string action=live?"静音(alt+a)":"解除静音(alt+a)";
                    if(!hasKey && !tip.Contains(action))return 0;
                    if(tip!="" && tip!=action && !(live &&
                       (tip=="噪音消除已开启。 "+action || tip=="噪音消除已关闭。 "+action)) &&
                       !(!live && tip==action+"。或按住space键暂时解除静音。"))return 0;
                    return live?1:-1;
                }
            }
            bool personal,personalHint;
            int? direct=Action(app,name,key,hasKey,out personal);
            if(direct==null || (direct==0 && Array.IndexOf(Audio,Clean(name))<0))return 0;
            int? hint=Action(app,help,key,hasKey,out personalHint);
            if(hint==null || (direct!=0 && hint!=0 && hint!=direct))return 0;
            if(personal)return direct.Value;
            return personalHint?hint.Value:0;
        }
    }
}
