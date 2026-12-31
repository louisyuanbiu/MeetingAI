using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.InteropServices;
using NAudio.CoreAudioApi;
using NAudio.CoreAudioApi.Interfaces;

namespace MeetingAI
{
    // Select one verified application process tree for WASAPI loopback.
    // Session discovery reads only a PID and whether that PID is rendering.
    internal sealed class ZoomAudio
    {
        internal readonly int ProcessId;
        internal readonly ZoomWindow Controls;
        readonly ZoomWindow window;
        readonly long created;
        // Zoom can replace its sharing surface while the same renderer stays
        // active. Its microphone gate independently requires live controls.
        internal bool Alive {get{return created!=0 && ZoomWindow.Created(ProcessId)==created &&
            (window==null || window.App=="zoom" || window.IsValid());}}
        ZoomAudio(int pid,long born,ZoomWindow controls,ZoomWindow target)
        {ProcessId=pid;created=born;Controls=controls;window=target;}

        internal static int Pick(int windowOwner,int[] zoomPids,int[] playing)
        {
            return Pick(windowOwner,zoomPids,playing,"zoom");
        }

        static int Pick(int windowOwner,int[] allowed,int[] playing,string app)
        {
            string name=MeetingApp.Name(app);
            if(allowed.Length==0 || (windowOwner!=0 && !allowed.Contains(windowOwner)))
                throw new InvalidOperationException("请先加入 "+name+" 桌面会议并接入电脑音频。");
            var active=playing.Intersect(allowed).ToArray();
            if(active.Contains(windowOwner))return windowOwner;
            if(active.Length==1)return active[0];
            if(active.Length>1)throw new InvalidOperationException("有多个 "+name+" 进程在播放声音，请保留一场会议再开始。");
            if(windowOwner!=0)return windowOwner;
            throw new InvalidOperationException("未找到 "+name+" 会议音频，请接入电脑音频或选择会议窗口。");
        }

        internal static int Route(int owner,MeetingProcesses processes,IEnumerable<int> playing)
        {
            string app=processes.App;
            int root=processes.Root(owner);
            if(owner==0 && app!="zoom")
                throw new InvalidOperationException("请先选择 "+MeetingApp.Name(app)+" 的会议窗口。");
            if(owner!=0 && root==0)
                throw new InvalidOperationException("会议进程已更换，请重新选择窗口。");
            // Sibling renderers can service a meeting, but another signed
            // instance (or another application's WebView2) cannot.
            int[] allowed=processes.Items.Keys.Where(pid=>owner==0 || processes.Root(pid)==root).ToArray();
            var active=playing.Intersect(allowed).ToArray();
            if(app=="feishu"){
                // Prefer the dedicated call host over ordinary notification
                // sounds. Its own descendants are included by process loopback.
                var calls=allowed.Where(pid=>processes.Items[pid].Image=="video_conference_sdk.exe").ToArray();
                if(calls.Contains(owner))return owner;
                if(calls.Length==1)return calls[0];
                if(calls.Length>1)return Pick(0,calls,active,app);
            }
            // In a silent Teams meeting the WebView2 audio service may only
            // start after the first speaker. Bind to its verified Teams root.
            if(active.Length==0 && app=="teams")return root;
            return Pick(owner,allowed,active,app);
        }

        internal static ZoomAudio Select(ZoomWindow target, MMDeviceEnumerator endpoints,string app="zoom")
        {
            if(!MeetingApp.IsClient(app) || (target!=null && target.App!=app))
                throw new InvalidOperationException("会议来源不匹配，请重新选择。");
            string name=MeetingApp.Name(app);
            if(target==null){
                var meetings=ZoomWindow.List(app).Where(z=>z.IsMeeting).ToArray();
                if(meetings.Length==1)target=meetings[0];
                if(meetings.Length>1 || (meetings.Length==0 && app!="zoom"))
                    throw new InvalidOperationException("请先选择要记录的 "+name+" 会议窗口。");
            }
            if(target!=null && !target.IsValid())throw new InvalidOperationException(name+" 会议窗口已失效，请重选。");
            var processes=MeetingProcesses.Scan(app);
            var allowed=processes.Items;
            var playing=new HashSet<int>();
            if(allowed.Count>0)
            {
                foreach(var dev in endpoints.EnumerateAudioEndPoints(DataFlow.Render,DeviceState.Active))
                using(dev){
                    try {
                        var sessions=dev.AudioSessionManager.Sessions;
                        for(int i=0;i<sessions.Count;i++)
                        using(var session=sessions[i]){
                            int pid=(int)session.GetProcessID;
                            if(allowed.ContainsKey(pid) && session.State==AudioSessionState.AudioSessionStateActive)
                                playing.Add(pid);
                        }
                    } catch(COMException){ /* The device was unplugged or the session ended. */ }
                }
            }
            int selected=Route(target==null?0:target.ProcessId,processes,playing);
            // A separately selected Zoom sharing window may not host controls.
            // Custom meeting titles in other clients need their own controls.
            ZoomWindow controls=target;
            if(app=="zoom" && target!=null && !target.IsMeeting){
                var main=ZoomWindow.List(app).Where(z=>z.IsMeeting && z.ProcessId==target.ProcessId).ToArray();
                if(main.Length==1)controls=main[0];
                else if(main.Length>1)controls=null;
            }
            var result=new ZoomAudio(selected,allowed[selected].Created,controls,target);
            if(!result.Alive || (target!=null && !target.IsValid()))
                throw new InvalidOperationException(name+" 进程已更换，请重新开始。");
            return result;
        }
    }
}
