using System;
using System.Collections.Generic;
using System.IO;

namespace FabricaLauncher
{
    internal static class RootLocator
    {
        internal static string Find(string explicitRoot, out string error)
        {
            error = null;
            HashSet<string> visited = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            List<string> starts = new List<string>();

            if (!string.IsNullOrEmpty(explicitRoot)) starts.Add(explicitRoot);
            starts.Add(AppDomain.CurrentDomain.BaseDirectory);
            starts.Add(Environment.CurrentDirectory);

            foreach (string start in starts)
            {
                if (string.IsNullOrEmpty(start)) continue;
                string current;
                try { current = Path.GetFullPath(start); }
                catch { continue; }

                for (int depth = 0; depth < 6 && !string.IsNullOrEmpty(current); depth++)
                {
                    if (visited.Add(current) && IsProjectRoot(current))
                    {
                        return current.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
                    }
                    DirectoryInfo parent = Directory.GetParent(current);
                    current = parent == null ? null : parent.FullName;
                }
            }

            error = "No se encontró la carpeta de la fábrica. Coloca este ejecutable en la carpeta " +
                "del proyecto, junto a backend, frontend y .venv-lora.";
            return null;
        }

        private static bool IsProjectRoot(string path)
        {
            return File.Exists(Path.Combine(path, "backend", "main.py")) &&
                File.Exists(Path.Combine(path, "frontend", "package.json"));
        }
    }
}
