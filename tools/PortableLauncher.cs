using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

// Keep the same bin/ layout as a source build. No installation or registry writes.
static class PortableLauncher
{
    [STAThread]
    static int Main(string[] args)
    {
        bool check = args.Length == 1 && args[0] == "--check";
        string root = AppDomain.CurrentDomain.BaseDirectory;
        try
        {
            string exe = Path.Combine(root, @"bin\MeetingAI.exe");
            foreach (string file in new[] { @"bin\MeetingAI.exe", @"bin\ffmpeg.exe",
                                           @"runtime\python.exe", @"src\pipeline.py",
                                           @"models\model.int8.onnx", @"models\tokens.txt",
                                           @"models\silero_vad.onnx" })
                if (!File.Exists(Path.Combine(root, file)))
                    throw new FileNotFoundException("缺少文件 " + file + "。请先完整解压 ZIP，再启动录音笔。");

            // Fail before recording if the destination is not writable.
            using (new FileStream(Path.Combine(root, Path.GetRandomFileName()), FileMode.CreateNew,
                                  FileAccess.Write, FileShare.None, 4096, FileOptions.DeleteOnClose)) {}
            if (!check)
                Process.Start(new ProcessStartInfo(exe) { WorkingDirectory = root, UseShellExecute = false });
            return 0;
        }
        catch (Exception ex)
        {
            if (!check)
                MessageBox.Show(ex.Message + "\n请把整个 MeetingAI 文件夹解压到可写的本地目录，例如“文档”。",
                                "会议录音笔", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return 1;
        }
    }
}
