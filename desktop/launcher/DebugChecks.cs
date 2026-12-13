using System;
using System.IO;
using System.Text;

namespace FabricaLauncher
{
    internal static class DebugChecks
    {
        internal static void Crash(Exception exception, string resultPath)
        {
            string directory = Path.Combine(Path.GetTempPath(), "FabricaVideos");
            try
            {
                Directory.CreateDirectory(directory);
                File.WriteAllText(Path.Combine(directory, "launcher-crash.log"),
                    exception.ToString(), Encoding.UTF8);
            }
            catch { }
            WriteResult(resultPath, "FAIL_UNHANDLED " + exception);
        }

        internal static int Check(string root, string rootError, string resultPath)
        {
            if (root == null)
            {
                WriteResult(resultPath, "FAIL " + rootError);
                return 2;
            }

            string reason;
            if (!EnvironmentProbe.Check(root, out reason))
            {
                WriteResult(resultPath, "FAIL " + reason);
                return 3;
            }

            WriteResult(resultPath, "OK " + root);
            return 0;
        }

        internal static int Smoke(string root, string rootError, string resultPath)
        {
            if (root == null)
            {
                WriteResult(resultPath, "FAIL " + rootError);
                return 2;
            }

            string reason;
            if (!EnvironmentProbe.Check(root, out reason))
            {
                WriteResult(resultPath, "FAIL " + reason);
                return 3;
            }

            ServiceLauncher launcher = new ServiceLauncher(root);
            try
            {
                launcher.Start(TimeSpan.FromSeconds(150));
                WriteResult(resultPath, "OK " + Program.FrontendUrl + Environment.NewLine +
                    "backend=" + Program.HealthUrl + Environment.NewLine +
                    "comfy=" + (launcher.ComfyReady ? "ready" : "unavailable") + Environment.NewLine +
                    (launcher.ComfyWarning == null ? string.Empty : "warning=" + launcher.ComfyWarning + Environment.NewLine) +
                    "logs=" + launcher.LogDirectory + Environment.NewLine +
                    "reused=" + launcher.ReusedExistingServices);
                return 0;
            }
            catch (Exception exception)
            {
                WriteResult(resultPath, "FAIL " + exception.Message + Environment.NewLine +
                    "logs=" + launcher.LogDirectory);
                return 1;
            }
            finally
            {
                launcher.Stop();
            }
        }

        private static void WriteResult(string path, string content)
        {
            if (string.IsNullOrEmpty(path)) return;
            try { File.WriteAllText(path, content, Encoding.UTF8); } catch { }
        }
    }
}
