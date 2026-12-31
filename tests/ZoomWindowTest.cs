// Compile together with src\ZoomWindow.cs and /define:MEETINGAI_WINDOW_FIXTURE.
// Tests only window metadata. No desktop pixels or user input are read.
using System;
using System.Diagnostics;
using System.Drawing;
using System.Linq;
using System.Windows.Forms;

namespace MeetingAI
{
    static class ZoomWindowTest
    {
        sealed class MockForm : Form
        {
            protected override bool ShowWithoutActivation { get { return true; } }
        }
        static void Check(bool condition, string message)
        {
            if(!condition)throw new Exception(message);
        }
        [STAThread]
        static void Main()
        {
            using(var form=new MockForm {StartPosition=FormStartPosition.Manual,Location=new Point(-20000,-20000),
                    Size=new Size(800,450),ShowInTaskbar=false,Text="Zoom Meeting"}){
                form.Show();
                Application.DoEvents();
                var target=ZoomWindow.ForTest(form.Handle);
                Check(target.IsValid() && target.IsMeeting && !target.Minimized,"Valid meeting");
                Check(!ZoomWindow.List().Any(w=>w.Handle==form.Handle),"Reject non-Zoom owner");
                form.Text="Zoom Workplace";
                Check(!ZoomWindow.ForTest(form.Handle).IsMeeting,"Ignore main client");
                form.Text="Zoom Meetings & Resources";
                Check(!ZoomWindow.ForTest(form.Handle).IsMeeting,"Ignore a similarly named chat");
                form.Text="Zoom 会议：测试 ＆ 共享";
                Check(ZoomWindow.ForTest(form.Handle).IsMeeting,"Recognize localized meeting");
                Check(target.IsValid(),"Changing a meeting title preserves target identity");
                form.WindowState=FormWindowState.Minimized;
                Application.DoEvents();
                Check(target.IsValid() && target.Minimized,"Minimized window");
                form.WindowState=FormWindowState.Normal;
                Application.DoEvents();
                Check(target.IsValid() && !target.Minimized,"Restored window");
                form.Close();
                Check(!target.IsValid(),"Closed target");
                try {
                    ZoomWindow.ForTest(IntPtr.Zero);
                    throw new Exception("Invalid target accepted");
                } catch(ArgumentException) { }
            }
            Console.WriteLine("ZoomWindow fixture PASS");
        }
    }
}
