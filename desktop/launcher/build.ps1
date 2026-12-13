$ErrorActionPreference = 'Stop'

$launcherDirectory = $PSScriptRoot
$projectRoot = Split-Path -Parent (Split-Path -Parent $launcherDirectory)
$compilerCandidates = @(
    'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe',
    'C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe'
)
$compiler = $compilerCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $compiler) {
    throw 'No se encontró el compilador de .NET Framework 4.x (csc.exe).'
}

$output = Join-Path $projectRoot 'Fabrica de Videos.exe'
$manifest = Join-Path $launcherDirectory 'app.manifest'
$sources = Get-ChildItem -LiteralPath $launcherDirectory -Filter '*.cs' | Sort-Object Name | ForEach-Object { $_.FullName }

$compilerArguments = @(
    '/nologo',
    '/codepage:65001',
    '/target:winexe',
    '/platform:anycpu',
    '/optimize+',
    ('/win32manifest:' + $manifest),
    ('/out:' + $output),
    '/reference:System.dll',
    '/reference:System.Core.dll',
    '/reference:System.Drawing.dll',
    '/reference:System.Windows.Forms.dll'
) + $sources

& $compiler @compilerArguments
if ($LASTEXITCODE -ne 0) {
    throw "La compilación falló con código $LASTEXITCODE."
}

Write-Host "Lanzador compilado: $output"
