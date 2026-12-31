#if !MEETINGAI_WINDOW_FIXTURE
#error This test requires the synthetic window fixture
#endif
using System;
using System.Diagnostics;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace MeetingAI
{
    // UIA reads only buttons created by this test. No media, keyboard or mouse.
    static class ZoomMuteUiaTest
    {
        sealed class Toolbar : Form
        {
            protected override bool ShowWithoutActivation { get {return true;} }
            protected override CreateParams CreateParams
            {
                get {
                    var p=base.CreateParams;
                    p.ExStyle|=0x08000000|0x80|0x20; // no activate, tool window, transparent
                    return p;
                }
            }
            public Toolbar()
            {
                Text="Zoom Meeting";
                FormBorderStyle=FormBorderStyle.None;
                StartPosition=FormStartPosition.Manual;
                ShowInTaskbar=false;
                AutoScaleMode=AutoScaleMode.None;
                var area=Screen.PrimaryScreen.WorkingArea;
                Bounds=new Rectangle(area.Left+2,area.Bottom-68,120,62);
                BackColor=Color.WhiteSmoke;
            }
        }

        [DllImport("user32.dll")]
        static extern bool SetWindowPos(IntPtr h,IntPtr after,int x,int y,int w,int hgt,uint flags);
        [DllImport("user32.dll")]
        static extern uint MsgWaitForMultipleObjectsEx(uint count,IntPtr handles,uint timeout,uint mask,uint flags);

        static void Show(Toolbar toolbar)
        {
            toolbar.Show();
            if(!SetWindowPos(toolbar.Handle,new IntPtr(1),0,0,0,0,0x13))
                throw new Exception("Could not keep the synthetic toolbar at the bottom of z-order.");
            Application.DoEvents();
        }

        static int State(MicGate gate)
        {
            long evidence,epoch;
            int current=gate.Read(MicGate.Now(),out evidence,out epoch);
            if(current==1 && evidence<=0)throw new Exception("Open state without evidence.");
            return current;
        }

        static void Expect(MicGate gate,int expected,string name)
        {
            var total=Stopwatch.StartNew();
            long since=-1;
            int value=0;
            while(total.ElapsedMilliseconds<4000){
                Application.DoEvents();
                value=State(gate);
                if(value!=expected)since=-1;
                else if(since<0)since=total.ElapsedMilliseconds;
                else if(total.ElapsedMilliseconds-since>=270){
                    Console.WriteLine("{0}: {1}",name,expected);
                    return;
                }
                // UIA makes many synchronous calls into the test's own controls.
                // Wake as soon as a message arrives instead of sleeping through them.
                MsgWaitForMultipleObjectsEx(0,IntPtr.Zero,8,0x04FF,4);
            }
            throw new Exception(name+" expected "+expected+" but got "+value);
        }

        static Button MakeButton(string caption,int top)
        {
            return new Button{Bounds=new Rectangle(2,top,116,28),Text="Audio",
                AccessibleName=caption,TabStop=false};
        }

        static void ZoomWorkplaceChinese(Button action,MicGate gate)
        {
            const string live="静音, 当前已解除静音";
            const string muted="解除静音, 当前已静音, Alt+A, 解除静音(Alt+A)。或按住SPACE键暂时解除静音。";
            action.AccessibleName=muted;
            Expect(gate,-1,"Zoom combined label muted");
            action.AccessibleName=live+", Alt+A, 噪音消除已开启。 静音(Alt+A)";
            Expect(gate,1,"Zoom combined label unmuted");
            action.AccessibleName=live+", Alt+M, 静音(Alt+A)";
            Expect(gate,0,"Zoom wrong embedded accelerator");
            action.AccessibleName=live+", Alt+A, 噪音消除已关闭。 静音(Alt+A)";
            Expect(gate,1,"Zoom unmuted with noise suppression disabled");
            action.AccessibleName=live;
            Expect(gate,0,"Zoom missing accelerator and hint");
            action.AccessibleName=muted;
            Expect(gate,-1,"Zoom muted after missing evidence");
            action.AccessibleName=live+", Alt+A, 静音(Alt+A)";
            Expect(gate,1,"Zoom unmuted without noise suppression status");
        }

        static void Exercise(string app,string shortcut,string chineseOpen,string chineseMuted)
        {
            var gate=new MicGate();
            string open="Mute ("+shortcut+")",muted="Unmute ("+shortcut+")";
            Console.WriteLine("Synthetic "+app+" toolbar");
            using(var toolbar=new Toolbar())
            using(var action=MakeButton(muted,1))
            using(var other=MakeButton(open,32)){
                toolbar.Controls.Add(action);
                toolbar.Controls.Add(other);
                other.Visible=false;
                Show(toolbar);
                using(var monitor=new ZoomMute(ZoomWindow.ForTest(toolbar.Handle,app),gate)){
                    Expect(gate,-1,"Initially muted");
                    action.AccessibleName=open;
                    Expect(gate,1,"Unmuted");
                    action.AccessibleName=chineseMuted+"（"+shortcut+"）";
                    Expect(gate,-1,"Muted");
                    action.AccessibleName=chineseOpen+"（"+shortcut+"）";
                    Expect(gate,1,"Chinese action");
                    if(app=="zoom")ZoomWorkplaceChinese(action,gate);
                    other.Visible=true;
                    Expect(gate,0,"Duplicate commands");
                    other.Visible=false;
                    Expect(gate,1,"Unique action");
                    action.Enabled=false;
                    Expect(gate,0,"Disabled");
                    action.Enabled=true;
                    Expect(gate,1,"Enabled");
                    action.Visible=false;
                    Expect(gate,0,"Disappeared");
                    action.AccessibleName="Mute";
                    action.Visible=true;
                    Expect(gate,0,"Ambiguous participant command");
                    action.AccessibleName="Mute all (Alt+M)";
                    Expect(gate,0,"Host command");
                    action.Visible=false;
                    other.Visible=true;
                    Expect(gate,1,"Switched to a new button");
                    gate.Hold(true);
                    if(State(gate)!=-2)throw new Exception("Manual lock was not immediate.");
                    Expect(gate,-2,"Manual lock");
                    other.AccessibleName=muted;
                    Expect(gate,-2,"Manual lock overrides meeting controls");
                    gate.Hold(false);
                    if(State(gate)==1)throw new Exception("Manual release inherited stale permission.");
                    Expect(gate,-1,"Manual release while muted");
                    other.AccessibleName=open;
                    Expect(gate,1,"Unmuted after release");
                    toolbar.Hide();
                    Expect(gate,0,"Hidden window");
                    Show(toolbar);
                    Expect(gate,1,"Shown window");
                    toolbar.Close();
                    Expect(gate,0,"Closed window");
                }
                Expect(gate,0,"Disposed");
            }
        }

        [STAThread]
        static int Main()
        {
            try {
                Application.EnableVisualStyles();
                Exercise("zoom","Alt+A","静音","解除静音");
                Exercise("teams","Ctrl+Shift+M","将麦克风静音","取消麦克风静音");
                Exercise("tencent","Alt+A","静音","解除静音");
                Exercise("feishu","Ctrl+Shift+D","关闭麦克风","开启麦克风");
                Console.WriteLine("Synthetic meeting UIA integration PASS");
                return 0;
            } catch(Exception ex){Console.Error.WriteLine(ex);return 1;}
        }
    }
}
