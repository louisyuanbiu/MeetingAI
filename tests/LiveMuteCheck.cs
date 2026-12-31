#if !MEETINGAI_LIVE_CHECK
#error This application requires the discard-only build of Capture.
#endif
using System;
using System.Diagnostics;
using System.Drawing;
using System.Linq;
using System.Windows.Forms;

namespace MeetingAI
{
    internal sealed class LiveMuteCheck : Form
    {
        readonly Label status, counts, note;
        readonly Button start, stop;
        readonly Timer timer=new Timer{Interval=120};
        readonly Stopwatch elapsed=new Stopwatch();
        Capture probe;
        ZoomWindow meeting;
        Label Line(int y,int height,string text)
        {
            var l=new Label{Top=y,Left=16,Width=461,Height=height,Text=text,
                TextAlign=ContentAlignment.MiddleLeft};
            Controls.Add(l);
            return l;
        }
        LiveMuteCheck()
        {
            Text="MeetingAI · Zoom 静音联动测试";
            Font=new Font("Microsoft YaHei UI",10);
            AutoScaleMode=AutoScaleMode.Dpi;
            BackColor=Color.White;
            ClientSize=new Size(494,268);
            FormBorderStyle=FormBorderStyle.FixedDialog;
            MaximizeBox=false;
            StartPosition=FormStartPosition.CenterScreen;
            Line(10,28,"仅检测 Zoom 和麦克风开关，不保存声音，不转写、不上传。");
            status=Line(44,38,"尚未开始");
            status.Font=new Font(Font.FontFamily,14,FontStyle.Bold);
            counts=Line(88,28,"麦克风启动 0 次，停止 0 次，收到 0 个数据包");
            note=Line(118,72,"请加入一场单人 Zoom 测试会议。点击开始后 100 秒自动停止。");
            start=new Button{Left=16,Top=207,Width=219,Height=42,Text="开始测试"};
            stop=new Button{Left=248,Top=207,Width=219,Height=42,Text="停止测试",Enabled=false};
            Controls.Add(start);Controls.Add(stop);
            start.Click+=delegate{BeginCheck();};
            stop.Click+=delegate{EndCheck("已手动停止");};
            timer.Tick+=delegate{RefreshCheck();};
            FormClosing+=delegate{EndCheck("已关闭");};
            FormClosed+=delegate{timer.Dispose();};
        }
        void BeginCheck()
        {
            if(probe!=null)return;
            start.Enabled=false;
            try {
                var windows=ZoomWindow.List().Where(w=>w.IsMeeting && w.IsValid()).ToArray();
                if(windows.Length!=1 || windows[0].Minimized || windows[0].Hidden)
                    throw new InvalidOperationException("请保留一个展开的 Zoom 测试会议窗口。检测到 "+windows.Length+" 个会议窗口。");
                meeting=windows[0];
                probe=new Capture(null,null,null,null,true,meeting);
                probe.Start();
                elapsed.Restart();
                stop.Enabled=true;
                timer.Start();
                RefreshCheck();
            }catch(Exception ex){EndCheck("无法启动。"+ex.Message);}
        }
        void ReadCounts()
        {
            counts.Text=String.Format("麦克风启动 {0} 次，停止 {1} 次，收到 {2} 个数据包",
                probe.MicStarts,probe.MicStops,probe.MicPackets);
        }
        void RefreshCheck()
        {
            if(probe==null)return;
            if(probe.Error!=null){EndCheck(probe.Error);return;}
            if(elapsed.Elapsed.TotalSeconds>=100 || !meeting.IsValid() || probe.SourceDisconnected){
                EndCheck("测试到时或 Zoom 已断开");return;
            }
            int state=probe.MicrophoneState;
            status.Text=state==1?"Zoom 已解除静音 · 麦克风已启动":
                state==-1?"Zoom 已静音 · 麦克风已停止":"状态未确认 · 麦克风已停止";
            status.ForeColor=state==1?Color.SeaGreen:Color.DarkSlateBlue;
            ReadCounts();
            note.Text="请在 Zoom 切换静音和解除静音。剩余 "+(100-(int)elapsed.Elapsed.TotalSeconds)+" 秒。\n只统计开关和音频包数量，不保留音频内容。";
        }
        void EndCheck(string message)
        {
            timer.Stop();
            if(probe!=null){
                probe.Dispose();
                ReadCounts();
                probe=null;
            }
            status.Text="测试已停止";
            note.Text=message;
            start.Enabled=true;stop.Enabled=false;
        }
        [STAThread]
        static void Main()
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new LiveMuteCheck());
        }
    }
}
