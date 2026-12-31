using System;
using System.Threading;
using System.Windows.Forms;
using System.Runtime.InteropServices;

namespace MeetingAI
{
    static class Program
    {
        [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr handle);
        [STAThread]
        static void Main(string[] args)
        {
            if(args.Length!=0){
                if(args.Length!=2 || args[0]!="--report")return;
                try {
                    Session meeting=Session.ForReport(args[1]);
                    if(meeting==null)return;
                    if(meeting.NotifyRecorder())return;
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                    using(var icon=System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath))
                    using(var view=new Reader(icon)){
                        view.Shown+=delegate { view.LoadList(meeting,null); };
                        Application.Run(view);
                    }
                }catch(Exception){MessageBox.Show("请从录音笔的“全部记录”中查看已生成的纪要。","会议录音笔");}
                return;
            }
            bool first;
            using(var signal=new EventWaitHandle(false,EventResetMode.AutoReset,@"Local\MeetingAI-Open-4E924E63",out first)){
                if(!first){ signal.Set(); return; }
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                try{
                    using(var main=new Recorder()){
                        var listener=ThreadPool.RegisterWaitForSingleObject(signal,delegate(object arg,bool timeout){
                            if(!main.IsDisposed && main.IsHandleCreated)
                                main.BeginInvoke(new Action(delegate{
                                    if(main.WindowState==FormWindowState.Minimized)main.WindowState=FormWindowState.Normal;
                                    main.Show();main.Activate();SetForegroundWindow(main.Handle);
                                }));
                        },null,Timeout.Infinite,false);
                        Application.Run(main);
                        listener.Unregister(null);
                    }
                }catch(Exception ex){
                    MessageBox.Show("请检查本地录音目录和音频设备。\n"+ex.Message,"会议录音笔",MessageBoxButtons.OK,MessageBoxIcon.Error);
                }
            }
        }
    }
}
