using System;
using System.IO;

namespace FabricaLauncher
{
    internal static class EnvironmentProbe
    {
        internal static bool Check(string root, out string reason)
        {
            reason = null;
            string python = Path.Combine(root, ".venv-lora", "Scripts", "python.exe");
            if (!File.Exists(python))
            {
                reason = "No se encontró el entorno Python del proyecto:\n" + python;
                return false;
            }

            string frontend = Path.Combine(root, "frontend");
            if (!File.Exists(Path.Combine(frontend, "package.json")))
            {
                reason = "No se encontró frontend/package.json.";
                return false;
            }

            if (!Directory.Exists(Path.Combine(frontend, "node_modules")))
            {
                reason = "Faltan las dependencias del frontend. Ejecuta npm install dentro de frontend.";
                return false;
            }

            if (FindOnPath("node.exe") == null || FindOnPath("npm.cmd") == null)
            {
                reason = "Node.js o npm no están disponibles en PATH.";
                return false;
            }

            return true;
        }

        internal static string FindOnPath(string fileName)
        {
            string path = Environment.GetEnvironmentVariable("PATH");
            if (string.IsNullOrEmpty(path)) return null;

            foreach (string entry in path.Split(';'))
            {
                string directory = entry.Trim().Trim('"');
                if (directory.Length == 0) continue;
                try
                {
                    string candidate = Path.Combine(directory, fileName);
                    if (File.Exists(candidate)) return candidate;
                }
                catch { }
            }
            return null;
        }
    }
}
