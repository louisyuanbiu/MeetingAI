#if !MEETINGAI_WINDOW_FIXTURE
#error WindowTest requires MEETINGAI_WINDOW_FIXTURE
#endif
using System;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace MeetingAI
{
    // Two synthetic windows only. Never give the capture code a monitor or an external HWND.
    static class WindowTest
    {
        sealed class Swatch : Form
        {
            protected override bool ShowWithoutActivation { get { return true; } }
            protected override CreateParams CreateParams {
                get {
                    CreateParams p = base.CreateParams;
                    p.ExStyle |= 0x08000000 | 0x80; // WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
                    return p;
                }
            }
            internal Swatch(Rectangle area, Color color)
            {
                FormBorderStyle = FormBorderStyle.None;
                StartPosition = FormStartPosition.Manual;
                ShowInTaskbar = false;
                AutoScaleMode = AutoScaleMode.None;
                DoubleBuffered = true;
                Bounds = area;
                BackColor = color;
            }
        }

        [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h, int mode);
        [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr h, int cmd);
        [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int w, int height, uint flags);

        static void Pump(int ms)
        {
            var elapsed = Stopwatch.StartNew();
            do {
                Application.DoEvents();
                Thread.Sleep(10);
            } while (elapsed.ElapsedMilliseconds < ms);
        }

        static void Behind(Swatch target, Swatch cover, Color color)
        {
            // Place only our two windows at the *bottom*, cover first, target second.
            foreach (var form in new[]{cover,target})
                if (!SetWindowPos(form.Handle, new IntPtr(1), 0, 0, 0, 0, 0x13))
                    throw new Exception("Cannot position synthetic swatches");
            Pump(100);
            if (!cover.Bounds.Contains(target.Bounds) || !cover.Visible || !target.Visible)
                throw new Exception("Synthetic cover does not contain target");
            IntPtr h = cover.Handle;
            for (int i = 0; i < 2000 && h != IntPtr.Zero && h != target.Handle; i++)
                h = GetWindow(h, 2); // GW_HWNDNEXT
            if (h != target.Handle) throw new Exception("Target not behind cover");
            target.BackColor = color;
            target.Refresh();
            Pump(950);
        }

        static void Check(string folder)
        {
            var desktop = Screen.PrimaryScreen.WorkingArea;
            var box = new Rectangle(desktop.Left+8, desktop.Bottom-214, 334, 200);
            var small = new Rectangle(box.X+8, box.Y+8, 224, 126);
            using (var target = new Swatch(small, Color.FromArgb(36,192,98)))
            using (var cover = new Swatch(box, Color.Magenta))
            {
                target.Show();
                Pump(300);
                var window = ZoomWindow.ForTest(target.Handle);
                if (!window.IsValid() || window.Minimized) throw new Exception("Bad synthetic target");
                using (var recorder = new ScreenRecorder(folder, window, delegate(string message) { }))
                {
                    var timer = Stopwatch.StartNew();
                    var started = Task.Factory.StartNew(recorder.Start);
                    while (!started.IsCompleted && timer.ElapsedMilliseconds < 12000) Pump(20);
                    if (!started.IsCompleted) throw new Exception("Window start timed out");
                    started.GetAwaiter().GetResult();
                    double offset = double.Parse(File.ReadAllText(Path.Combine(folder,"screen-offset.txt")), CultureInfo.InvariantCulture);
                    if (offset < 0 || offset > timer.Elapsed.TotalSeconds+.1) throw new Exception("Bad time offset");
                    Pump(750);
                    cover.Show();
                    Behind(target, cover, Color.FromArgb(36,110,220));
                    target.Location = new Point(box.X+28, box.Y+16);
                    Behind(target, cover, Color.FromArgb(235,186,40));
                    target.Size = new Size(288,176);
                    Behind(target, cover, Color.FromArgb(204,78,42));
                    ShowWindow(target.Handle, 7); // SW_SHOWMINNOACTIVE
                    Pump(1200);
                    if (!window.Minimized) throw new Exception("Synthetic target did not minimize");
                    ShowWindow(target.Handle, 4); // SW_SHOWNOACTIVATE
                    Pump(250);
                    if (window.Minimized) throw new Exception("Synthetic target did not restore");
                    Behind(target, cover, Color.FromArgb(12,195,190));
                    if (!String.IsNullOrEmpty(recorder.Error)) throw new Exception("Early failure: " + recorder.Error);
                    target.Close();
                    for (int i=0; i<100 && String.IsNullOrEmpty(recorder.Error); i++) Pump(50);
                    if (window.IsValid() || String.IsNullOrEmpty(recorder.Error))
                        throw new Exception("Closed window was not reported");
                    Pump(550);
                    if(!recorder.LostWindow || !recorder.MissedWindow)
                        throw new Exception("Target loss did not pause capture");
                    using(var share=new Swatch(small,Color.FromArgb(119,48,164)))
                    using(var alt=new Swatch(small,Color.FromArgb(156,66,66))){
                        share.Show();alt.Show();Pump(150);
                        recorder.SelectZoomWindow(ZoomWindow.ForTest(share.Handle));
                        Behind(share,cover,share.BackColor);
                        if(recorder.LostWindow || !String.IsNullOrEmpty(recorder.Error))
                            throw new Exception("Manual recovery failed");
                        recorder.SelectZoomWindow(ZoomWindow.ForTest(alt.Handle));
                        Behind(alt,cover,alt.BackColor);
                        recorder.Stop();
                        if(!String.IsNullOrEmpty(recorder.Error))throw new Exception(recorder.Error);
                    }
                }
            }
        }

        [STAThread]
        static int Main(string[] args)
        {
            if (args.Length != 1) return 2;
            try {
                var folder = new DirectoryInfo(args[0]);
                if (!folder.Exists || !folder.Name.StartsWith("window-test-") ||
                    folder.Parent.FullName != new DirectoryInfo(AppDomain.CurrentDomain.BaseDirectory).FullName.TrimEnd('\\') ||
                    folder.GetFileSystemInfos().Length != 0) return 2;
                Application.EnableVisualStyles();
                Check(folder.FullName);
                Console.WriteLine("Covered move, resize, minimize, restore, loss, recovery and explicit switch passed");
                return 0;
            } catch (Exception ex) {
                Console.Error.WriteLine(ex);
                return 1;
            }
        }
    }
}
