using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace FabricaLauncher
{
    internal sealed class LauncherException : Exception
    {
        public LauncherException(string message) : base(message) { }
    }

    internal sealed class ServiceLauncher
    {
        private readonly string _root;
        private readonly object _sync = new object();
        private Process _backend;
        private Process _frontend;
        private bool _backendOwned;
        private bool _frontendOwned;
        private volatile bool _stopRequested;
        private volatile bool _reusedExistingServices = true;
        private volatile bool _comfyReady;
        private volatile string _comfyWarning;

        internal ServiceLauncher(string root)
        {
            _root = root;
            LogDirectory = Path.Combine(Path.GetTempPath(), "FabricaVideos");
            Directory.CreateDirectory(LogDirectory);
        }

        internal event Action<string> StatusChanged;
        internal string LogDirectory { get; private set; }
        internal bool ReusedExistingServices { get { return _reusedExistingServices; } }
        internal bool ComfyReady { get { return _comfyReady; } }
        internal string ComfyWarning { get { return _comfyWarning; } }

        internal void Start(TimeSpan timeout)
        {
            EnsureNotStopped();
            Report("Comprobando si la fábrica ya está en ejecución…");

            bool backendReady = Probe.HttpOk(Program.HealthUrl);
            bool frontendReady = Probe.HttpContains(Program.FrontendUrl, "<app-root");
            _reusedExistingServices = backendReady && frontendReady;

            if (!backendReady)
            {
                _reusedExistingServices = false;
                if (Probe.PortOpen(8765))
                {
                    throw new LauncherException("El puerto 8765 está ocupado por otro servicio. " +
                        "Cierra ese servicio o reinicia el equipo antes de abrir la fábrica.");
                }
                EnsureNotStopped();
                StartBackend();
            }

            if (!frontendReady)
            {
                _reusedExistingServices = false;
                if (Probe.PortOpen(4200))
                {
                    Stop();
                    throw new LauncherException("El puerto 4200 está ocupado por otro servicio. " +
                        "Cierra ese servicio antes de abrir la fábrica.");
                }
                EnsureNotStopped();
                StartFrontend();
            }

            DateTime deadline = DateTime.UtcNow.Add(timeout);
            while (DateTime.UtcNow < deadline)
            {
                EnsureNotStopped();

                if (!backendReady)
                {
                    if (ProcessExited(_backend))
                    {
                        throw new LauncherException("El backend se cerró durante el inicio. Consulta el registro.");
                    }
                    backendReady = Probe.HttpOk(Program.HealthUrl);
                }

                if (!frontendReady)
                {
                    if (ProcessExited(_frontend))
                    {
                        throw new LauncherException("La interfaz web se cerró durante el inicio. Consulta el registro.");
                    }
                    frontendReady = Probe.HttpContains(Program.FrontendUrl, "<app-root");
                }

                if (backendReady && frontendReady)
                {
                    PrepareComfyUI();
                    Report("Fábrica lista");
                    return;
                }

                Report(backendReady ? "Preparando la interfaz web…" : "Iniciando el backend…");
                Thread.Sleep(500);
            }

            Stop();
            throw new LauncherException("La fábrica no respondió dentro del tiempo esperado. Consulta el registro.");
        }

        internal void Stop()
        {
            Process backend = null;
            Process frontend = null;
            bool backendOwned;
            bool frontendOwned;

            lock (_sync)
            {
                _stopRequested = true;
                if (_frontendOwned) frontend = _frontend;
                if (_backendOwned) backend = _backend;
                frontendOwned = _frontendOwned;
                backendOwned = _backendOwned;
                _frontendOwned = false;
                _backendOwned = false;
            }

            StopService(frontend, 4200, frontendOwned);
            StopService(backend, 8765, backendOwned);
        }

        private void EnsureNotStopped()
        {
            if (_stopRequested) throw new LauncherException("Inicio de la fábrica cancelado.");
        }

        private void PrepareComfyUI()
        {
            EnsureNotStopped();
            Report("Comprobando ComfyUI…");
            if (Probe.HttpContains(Program.ComfyUrl, "\"devices\""))
            {
                _comfyReady = true;
                return;
            }

            Report("Iniciando ComfyUI…");
            HttpResult started = Probe.Post(Program.ComfyStartUrl);
            if (!started.Success)
            {
                _comfyWarning = "ComfyUI no pudo iniciarse. " + ShortText(started.Body);
                Report("ComfyUI no pudo iniciarse");
                return;
            }

            DateTime deadline = DateTime.UtcNow.Add(TimeSpan.FromSeconds(180));
            while (DateTime.UtcNow < deadline)
            {
                EnsureNotStopped();
                if (Probe.HttpContains(Program.ComfyUrl, "\"devices\""))
                {
                    _comfyReady = true;
                    Report("ComfyUI listo");
                    return;
                }
                Report("Esperando a que ComfyUI esté listo…");
                Thread.Sleep(2000);
            }

            _comfyWarning = "ComfyUI no respondió en 180 segundos. Revisa comfy_factory_start.log.";
            Report("ComfyUI todavía no responde");
        }

        private static string ShortText(string text)
        {
            if (string.IsNullOrEmpty(text)) return "Sin detalle.";
            text = text.Replace("\r", " ").Replace("\n", " ").Trim();
            if (text.Length <= 240) return text;
            return text.Substring(0, 240) + "…";
        }

        private void StartBackend()
        {
            string python = Path.Combine(_root, ".venv-lora", "Scripts", "python.exe");
            string wrapper = WriteWrapper("start-backend.cmd",
                "@echo off\r\nsetlocal\r\ncd /d " + Quote(_root) + "\r\n" +
                Quote(python) + " -m uvicorn backend.main:app --host 127.0.0.1 --port 8765 " +
                ">> " + Quote(Path.Combine(LogDirectory, "backend.log")) + " 2>&1\r\n");

            Process process = StartCommand(wrapper, _root);
            lock (_sync)
            {
                if (_stopRequested)
                {
                    StopTree(process);
                    throw new LauncherException("Inicio de la fábrica cancelado.");
                }
                _backend = process;
                _backendOwned = true;
            }
        }

        private void StartFrontend()
        {
            string frontend = Path.Combine(_root, "frontend");
            string wrapper = WriteWrapper("start-frontend.cmd",
                "@echo off\r\nsetlocal\r\ncd /d " + Quote(frontend) + "\r\n" +
                "npm.cmd start >> " + Quote(Path.Combine(LogDirectory, "frontend.log")) + " 2>&1\r\n");

            Process process = StartCommand(wrapper, frontend);
            lock (_sync)
            {
                if (_stopRequested)
                {
                    StopTree(process);
                    throw new LauncherException("Inicio de la fábrica cancelado.");
                }
                _frontend = process;
                _frontendOwned = true;
            }
        }

        private string WriteWrapper(string fileName, string content)
        {
            string path = Path.Combine(LogDirectory, fileName);
            File.WriteAllText(path, content, Encoding.Default);
            return path;
        }

        private static string Quote(string value)
        {
            return "\"" + value.Replace("\"", "\"\"") + "\"";
        }

        private static Process StartCommand(string wrapper, string workingDirectory)
        {
            string shell = Environment.GetEnvironmentVariable("ComSpec");
            if (string.IsNullOrEmpty(shell)) shell = "cmd.exe";

            ProcessStartInfo info = new ProcessStartInfo();
            info.FileName = shell;
            info.Arguments = "/d /s /c \"" + wrapper + "\"";
            info.WorkingDirectory = workingDirectory;
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.WindowStyle = ProcessWindowStyle.Hidden;

            Process process = new Process();
            process.StartInfo = info;
            try
            {
                if (!process.Start()) throw new InvalidOperationException("Process.Start returned false.");
            }
            catch (Exception exception)
            {
                throw new LauncherException("No se pudo iniciar el servicio: " + exception.Message);
            }
            return process;
        }

        private static bool ProcessExited(Process process)
        {
            if (process == null) return false;
            try { return process.HasExited; }
            catch { return true; }
        }

        private static void StopTree(Process process)
        {
            if (process == null) return;

            try
            {
                if (!process.HasExited)
                {
                    ProcessStartInfo info = new ProcessStartInfo();
                    info.FileName = "taskkill.exe";
                    info.Arguments = "/PID " + process.Id.ToString() + " /T /F";
                    info.UseShellExecute = false;
                    info.CreateNoWindow = true;
                    info.WindowStyle = ProcessWindowStyle.Hidden;
                    using (Process killer = Process.Start(info))
                    {
                        if (killer != null) killer.WaitForExit(5000);
                    }
                }
            }
            catch { }

            try { if (!process.HasExited) process.Kill(); }
            catch { }
            try { process.Dispose(); }
            catch { }
        }

        private static void StopService(Process process, int port, bool owned)
        {
            if (!owned) return;
            int rootId = 0;
            try { if (process != null) rootId = process.Id; }
            catch { }
            StopTree(process);

            int listenerId = ListeningProcess(port);
            if (listenerId > 0 && listenerId != rootId) StopPid(listenerId);
        }

        private static int ListeningProcess(int port)
        {
            try
            {
                ProcessStartInfo info = new ProcessStartInfo();
                info.FileName = Path.Combine(Environment.SystemDirectory, "netstat.exe");
                info.Arguments = "-ano -p tcp";
                info.UseShellExecute = false;
                info.CreateNoWindow = true;
                info.RedirectStandardOutput = true;
                using (Process process = Process.Start(info))
                {
                    string output = process.StandardOutput.ReadToEnd();
                    process.WaitForExit(3000);
                    string pattern = @"^\s*TCP\s+(?:127\.0\.0\.1|\[::1\]):" + port +
                        @"\s+\S+\s+\S+\s+(\d+)\s*$";
                    Match match = Regex.Match(output, pattern,
                        RegexOptions.Multiline | RegexOptions.IgnoreCase);
                    int pid;
                    if (match.Success && int.TryParse(match.Groups[1].Value, out pid)) return pid;
                }
            }
            catch { }
            return 0;
        }

        private static void StopPid(int pid)
        {
            try
            {
                ProcessStartInfo info = new ProcessStartInfo();
                info.FileName = "taskkill.exe";
                info.Arguments = "/PID " + pid.ToString() + " /T /F";
                info.UseShellExecute = false;
                info.CreateNoWindow = true;
                info.WindowStyle = ProcessWindowStyle.Hidden;
                using (Process killer = Process.Start(info))
                {
                    if (killer != null) killer.WaitForExit(5000);
                }
            }
            catch { }
        }

        private void Report(string status)
        {
            Action<string> handler = StatusChanged;
            if (handler != null) handler(status);
        }
    }
}
