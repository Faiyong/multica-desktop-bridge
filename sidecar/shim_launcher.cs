using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

class ShimLauncher
{
    static string QuoteArg(string arg)
    {
        if (string.IsNullOrEmpty(arg)) return "\"\"";
        bool needsQuote = false;
        foreach (char c in arg)
        {
            if (c == ' ' || c == '\t' || c == '\n' || c == '\v' || c == '"')
            {
                needsQuote = true;
                break;
            }
        }
        if (!needsQuote) return arg;

        var sb = new StringBuilder();
        sb.Append('"');
        int backslashes = 0;
        foreach (char c in arg)
        {
            if (c == '\\')
            {
                backslashes++;
            }
            else if (c == '"')
            {
                sb.Append('\\', backslashes * 2 + 1);
                sb.Append('"');
                backslashes = 0;
            }
            else
            {
                if (backslashes > 0)
                {
                    sb.Append('\\', backslashes);
                    backslashes = 0;
                }
                sb.Append(c);
            }
        }
        if (backslashes > 0)
        {
            sb.Append('\\', backslashes * 2);
        }
        sb.Append('"');
        return sb.ToString();
    }

    static bool IsWindowsAppsStub(string path)
    {
        return path.IndexOf(@"\Microsoft\WindowsApps\", StringComparison.OrdinalIgnoreCase) >= 0;
    }

    static string TryReadCommandFromSidecarJson(string baseDir)
    {
        try
        {
            string sidecarPath = Path.Combine(baseDir, "sidecar.json");
            if (!File.Exists(sidecarPath)) return null;
            string json = File.ReadAllText(sidecarPath, Encoding.UTF8);
            Match m = Regex.Match(json, "\"command\"\\s*:\\s*\"((?:\\\\.|[^\"\\\\])*)\"");
            if (!m.Success) return null;
            string cmd = m.Groups[1].Value;
            cmd = Regex.Replace(cmd, "\\\\([\\\\\"/])", "$1");
            if (!string.IsNullOrWhiteSpace(cmd) && File.Exists(cmd) && !IsWindowsAppsStub(cmd))
            {
                return cmd;
            }
        }
        catch { }
        return null;
    }

    static string FindPythonInPath()
    {
        try
        {
            string pathEnv = Environment.GetEnvironmentVariable("PATH");
            if (string.IsNullOrEmpty(pathEnv)) return null;
            foreach (string rawDir in pathEnv.Split(';'))
            {
                string dir = (rawDir ?? "").Trim().Trim('"');
                if (dir.Length == 0) continue;
                if (IsWindowsAppsStub(dir + @"\")) continue;
                try
                {
                    string candidate = Path.Combine(dir, "python.exe");
                    if (File.Exists(candidate) && !IsWindowsAppsStub(candidate))
                    {
                        return candidate;
                    }
                }
                catch { }
            }
        }
        catch { }
        return null;
    }

    static string ResolvePythonExe(string baseDir)
    {
        string envPython = Environment.GetEnvironmentVariable("MULTICA_BRIDGE_PYTHON");
        if (!string.IsNullOrWhiteSpace(envPython) && File.Exists(envPython))
        {
            return envPython;
        }

        string sidecarPython = TryReadCommandFromSidecarJson(baseDir);
        if (!string.IsNullOrEmpty(sidecarPython))
        {
            return sidecarPython;
        }

        string pathPython = FindPythonInPath();
        if (!string.IsNullOrEmpty(pathPython))
        {
            return pathPython;
        }

        return "python.exe";
    }

    static int Main(string[] args)
    {
        string baseDir = AppDomain.CurrentDomain.BaseDirectory;
        string scriptPath = Path.Combine(baseDir, "agy-desktop-shim.py");
        if (!File.Exists(scriptPath))
        {
            Console.Error.WriteLine("Error: agy-desktop-shim.py not found at: " + scriptPath);
            return 1;
        }

        string pythonExe = ResolvePythonExe(baseDir);

        var argBuilder = new StringBuilder();
        argBuilder.Append("-u ");
        argBuilder.Append(QuoteArg(scriptPath));
        foreach (string a in args)
        {
            argBuilder.Append(' ');
            argBuilder.Append(QuoteArg(a));
        }

        var psi = new ProcessStartInfo
        {
            FileName = pythonExe,
            Arguments = argBuilder.ToString(),
            UseShellExecute = false,
            CreateNoWindow = false
        };
        psi.EnvironmentVariables["PYTHONUTF8"] = "1";
        psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";

        using (var proc = Process.Start(psi))
        {
            if (proc == null) return 1;
            Console.CancelKeyPress += (sender, e) =>
            {
                e.Cancel = true;
                try
                {
                    if (!proc.HasExited) proc.Kill();
                }
                catch { }
            };
            proc.WaitForExit();
            return proc.ExitCode;
        }
    }
}
