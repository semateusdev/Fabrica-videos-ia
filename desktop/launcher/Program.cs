using System;
using System.Diagnostics;
using System.Windows.Forms;

namespace FabricaLauncher
{
    internal static class Program
    {
        internal const string ProductName = "Fábrica de Videos";
        internal const string FrontendUrl = "http://127.0.0.1:4200/";
        internal const string HealthUrl = "http://127.0.0.1:8765/api/health";
        internal const string ComfyUrl = "http://127.0.0.1:8188/system_stats";
        internal const string ComfyStartUrl = "http://127.0.0.1:8765/api/services/comfyui/start";
        internal static bool SuppressBrowser;

        [STAThread]
        private static int Main(string[] args)
        {
            try
            {
                return Run(args);
            }
            catch (Exception exception)
            {
                DebugChecks.Crash(exception, GetArgument(args, "--result", null));
                return 99;
            }
        }

        private static int Run(string[] args)
        {
            SuppressBrowser = HasFlag(args, "--no-browser");
            string rootArgument = GetArgument(args, "--root", null);
            string resultPath = GetArgument(args, "--result", null);
            string rootError;
            string root = RootLocator.Find(rootArgument, out rootError);

            if (HasFlag(args, "--check")) return DebugChecks.Check(root, rootError, resultPath);
            if (HasFlag(args, "--smoke")) return DebugChecks.Smoke(root, rootError, resultPath);

            if (root == null)
            {
                MessageBox.Show(rootError, ProductName, MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 2;
            }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new LauncherForm(root));
            return 0;
        }

        internal static bool HasFlag(string[] args, string flag)
        {
            foreach (string argument in args)
            {
                if (string.Equals(argument, flag, StringComparison.OrdinalIgnoreCase)) return true;
            }
            return false;
        }

        private static string GetArgument(string[] args, string name, string fallback)
        {
            for (int index = 0; index < args.Length; index++)
            {
                if (string.Equals(args[index], name, StringComparison.OrdinalIgnoreCase))
                {
                    if (index + 1 < args.Length) return args[index + 1];
                    return fallback;
                }
            }
            return fallback;
        }

        internal static void OpenInterface(IWin32Window owner)
        {
            if (SuppressBrowser) return;
            try
            {
                ProcessStartInfo info = new ProcessStartInfo(FrontendUrl);
                info.UseShellExecute = true;
                Process.Start(info);
            }
            catch (Exception exception)
            {
                MessageBox.Show(owner, "No se pudo abrir el navegador. Ábrelo manualmente:\n" +
                    FrontendUrl + "\n\n" + exception.Message,
                    ProductName, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }
    }
}
