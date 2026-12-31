using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Threading;
using System.Windows.Automation;

namespace MeetingAI
{
    // All times use the same 100 ns QPC units as the WASAPI packet timestamps.
    // Permission expires without any help from the UIA thread, even if a
    // cross-process call blocks indefinitely.
    internal sealed class MicGate
    {
        const long Millisecond=10000;
        internal const long MaxAge=400*Millisecond;
        internal const long Margin=350*Millisecond;
        internal const long WriteDelay=1500*Millisecond;
        readonly object sync=new object();
        readonly long expiry;
        // A static meeting window may produce only one changed frame per
        // second. Never advance the approved sample boundary between frames.
        internal MicGate(bool toolbar=false){expiry=toolbar?1400*Millisecond:MaxAge;}
        long seen, revision;
        int state, positive;
        bool held;

        internal static long Now()
        {
            return (long)(Stopwatch.GetTimestamp() * (10000000.0 / Stopwatch.Frequency));
        }

        internal long Revision { get { lock(sync)return revision; } }
        internal bool Held { get { lock(sync)return held; } }

        void Close(int value)
        {
            state=value;
            positive=0;
            seen=0;
            revision++;
        }
        internal void Hold(bool value)
        {
            lock(sync){held=value;Close(0);}
        }
        internal void Invalidate()
        {
            lock(sync)Close(0);
        }
        internal void Observe(int raw,long started,long finished,long expected)
        {
            lock(sync){
                // An event, manual lock or expiry during a read invalidates its result.
                if(held || expected!=revision)return;
                if(started<=0 || finished<started || finished-started>MaxAge || raw==0){
                    Close(0);return;
                }
                if(raw!=1){
                    Close(raw==-1?-1:0);
                    seen=started;
                    return;
                }
                if(seen==0 || started<=seen || started-seen>expiry)Close(0);
                seen=started;
                if(positive<2)positive++;
                state=positive>=2?1:0;
            }
        }
        // Only 1 permits input. -1 is client-muted, -2 is manually locked,
        // 0 includes unsupported, ambiguous, stale or not yet confirmed.
        internal int Read(long now,out long evidence,out long epoch)
        {
            lock(sync){
                if(seen!=0 && (now<seen || now-seen>expiry))Close(0);
                evidence=seen;
                epoch=revision;
                return held?-2:state;
            }
        }
    }

    // Runs only during an online recording. No synthetic input, app changes,
    // desktop scanning, clipboard, screenshots or persistence of UI text.
    internal sealed class ZoomMute : IDisposable
    {
        readonly ZoomWindow window;
        readonly MicGate gate;
        readonly Thread worker;
        volatile bool stopped;
        AutomationElement watched;
        AutomationPropertyChangedEventHandler changed;
        static readonly Condition Buttons=new OrCondition(
            new PropertyCondition(AutomationElement.ControlTypeProperty,ControlType.Button),
            new PropertyCondition(AutomationElement.ControlTypeProperty,ControlType.SplitButton));

        internal ZoomMute(ZoomWindow window,MicGate gate)
        {
            this.window=window;
            this.gate=gate;
            if(window==null)return;
            worker=new Thread(Watch){Name="MeetingAI meeting mute",IsBackground=true};
            worker.SetApartmentState(ApartmentState.MTA);
            worker.Start();
        }

        Condition ButtonFilter()
        {
            if(window.App!="feishu")return Buttons;
            var names=new List<Condition>();
            foreach(string name in ZoomMuteLabel.FeishuAudioNames())
                names.Add(new PropertyCondition(AutomationElement.NameProperty,name,PropertyConditionFlags.IgnoreCase));
            return new AndCondition(Buttons,new OrCondition(names.ToArray()));
        }

        bool Valid()
        {
            return !stopped && window!=null && window.IsValid() && !window.Minimized && !window.Hidden;
        }
        void Detach()
        {
            if(watched==null)return;
            try {Automation.RemoveAutomationPropertyChangedEventHandler(watched,changed);}
            catch(Exception){}
            watched=null;
        }
        void WatchButton(AutomationElement button)
        {
            if(watched!=null && Automation.Compare(watched,button))return;
            if(watched!=null)gate.Invalidate();
            Detach();
            // Use events for short mute transitions where supported. Polling
            // always re-reads the actual button, never trusting a cached value.
            try {
                Automation.AddAutomationPropertyChangedEventHandler(button,TreeScope.Element,changed,
                    AutomationElement.NameProperty,AutomationElement.IsEnabledProperty,
                    AutomationElement.IsOffscreenProperty,AutomationElement.HelpTextProperty,
                    AutomationElement.AcceleratorKeyProperty);
                watched=button;
            } catch(Exception){watched=null;}
        }
        bool followButton;
        // Restrict the single-button fast path to Zoom's explicit statement
        // of the current personal mute state. Parse still requires the action,
        // shortcut and hint to agree. Shorter labels require a full scan.
        bool ExplicitState(string name)
        {
            return window.App=="zoom" && name!=null && name.Contains("当前已");
        }
        int Inspect(CacheRequest cache,Condition filter)
        {
            if(!Valid())return 0;
            // Full Zoom/WebView accessibility scans can take seconds. Once an
            // unambiguous button is found, read its live properties by identity.
            // A missing or invalidated element forces full discovery again.
            if(followButton && watched!=null){
                var current=watched.GetUpdatedCache(cache).Cached;
                if(current.IsPassword || current.IsOffscreen || !current.IsEnabled || !ExplicitState(current.Name) ||
                    !window.AllowsControlProcess(current.ProcessId) || !Valid())return 0;
                return ZoomMuteLabel.Parse(window.App,current.Name,current.AcceleratorKey,current.HelpText);
            }
            long scanStart=MicGate.Now();
            var root=AutomationElement.FromHandle(window.Handle);
            if(root==null || root.Current.ProcessId!=window.ProcessId)return 0;
            AutomationElementCollection buttons;
            using(cache.Activate())buttons=root.FindAll(TreeScope.Descendants,filter);
            AutomationElement match=null;
            int status=0;
            foreach(AutomationElement button in buttons){
                var info=button.Cached;
                if(info.IsPassword || info.IsOffscreen)continue;
                int action=ZoomMuteLabel.Parse(window.App,info.Name,info.AcceleratorKey,info.HelpText);
                if(action==0)continue;
                if(match!=null || !info.IsEnabled || !window.AllowsControlProcess(info.ProcessId))return 0;
                match=button;
                status=action;
            }
            if(match==null || !Valid())return 0;
            WatchButton(match);
            followButton=watched!=null && ExplicitState(match.Cached.Name) && MicGate.Now()-scanStart>MicGate.MaxAge/2;
            return status;
        }
        void Watch()
        {
            try {
                changed=delegate {gate.Invalidate();};
                Condition filter=ButtonFilter();
                var cache=new CacheRequest();
                cache.TreeScope=TreeScope.Element;
                foreach(var property in new[]{AutomationElement.NameProperty,AutomationElement.AcceleratorKeyProperty,
                    AutomationElement.HelpTextProperty,AutomationElement.ProcessIdProperty,AutomationElement.IsEnabledProperty,
                    AutomationElement.IsOffscreenProperty,AutomationElement.IsPasswordProperty})cache.Add(property);
                while(!stopped){
                    long token=gate.Revision,start=MicGate.Now();
                    int value=0;
                    try { if(!gate.Held)value=Inspect(cache,filter); }
                    catch(Exception){value=0;}
                    if(stopped)break;
                    gate.Observe(value,start,MicGate.Now(),token);
                    // Removing a UIA event subscription while its provider
                    // is hidden can block the worker for seconds. Events can
                    // only revoke permission. Keep the subscription until the
                    // next distinct match or shutdown, and rediscover first.
                    if(value==0)followButton=false;
                    Thread.Sleep(value==0?140:80);
                }
            } catch(Exception){/* an unavailable provider must never open the microphone */}
            finally {gate.Invalidate();Detach();}
        }
        public void Dispose()
        {
            stopped=true;
            gate.Invalidate();
            // A hung provider must not prevent audio/video from finalizing.
            if(worker!=null)worker.Join(260);
        }
    }
}
