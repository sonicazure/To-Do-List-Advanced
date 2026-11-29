using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyTitle("桌面待办与翻译")]
[assembly: AssemblyDescription("桌面待办与翻译便携入口")]
[assembly: AssemblyProduct("桌面待办与翻译")]
[assembly: AssemblyVersion("2.1.0.0")]
[assembly: AssemblyFileVersion("2.1.0.0")]

internal static class Launcher
{
    // Windows quoting: preserve spaces, embedded quotes, and final backslashes.
    private static string Quote(string value)
    {
        var result = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in value)
        {
            if (c == '\\') { slashes++; continue; }
            if (c == '"') { result.Append('\\', slashes * 2 + 1); result.Append('"'); }
            else { result.Append('\\', slashes); result.Append(c); }
            slashes = 0;
        }
        result.Append('\\', slashes * 2); result.Append('"');
        return result.ToString();
    }

    [STAThread]
    private static int Main(string[] args)
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string executable = Path.Combine(root, "runtime", "pythonw.exe");
        string entry = Path.Combine(root, "app", "launch.py");
        try
        {
            if (!File.Exists(executable) || !File.Exists(entry) || !File.Exists(Path.Combine(root, "product.json")))
                throw new FileNotFoundException("程序文件不完整。请移动完整文件夹，入口 EXE 需要与 app、runtime、resources、config 放在一起。");
            var command = new StringBuilder("-B -X utf8 ");
            command.Append(Quote(entry));
            foreach (string argument in args) { command.Append(' '); command.Append(Quote(argument)); }
            var start = new ProcessStartInfo(executable, command.ToString());
            start.WorkingDirectory = root;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.WindowStyle = ProcessWindowStyle.Hidden;
            start.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
            start.EnvironmentVariables["PYTHONUTF8"] = "1";
            start.EnvironmentVariables["STICKY_TRANSLATOR_ENTRY"] = Assembly.GetExecutingAssembly().Location;
            Process process = Process.Start(start);
            if (process == null) throw new InvalidOperationException("无法启动运行环境。");
            if (Array.IndexOf(args, "--diagnose") >= 0)
            {
                process.WaitForExit(); int code = process.ExitCode; process.Dispose(); return code;
            }
            process.Dispose();
            return 0;
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "桌面待办与翻译", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
