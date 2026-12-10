param(
    [string]$TailscaleIp,
    [string]$TailscaleName,
    [int]$FrontendPort = 4201
)

$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$python = Join-Path $projectRoot '.venv-lora\Scripts\python.exe'
if (-not (Test-Path $python)) {
    throw 'No se encontro .venv-lora\Scripts\python.exe.'
}

function Test-TailscaleIp([string]$Value) {
    try {
        $ip = [System.Net.IPAddress]::Parse($Value)
        if ($ip.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) { return $false }
        $bytes = $ip.GetAddressBytes()
        return $bytes[0] -eq 100 -and $bytes[1] -ge 64 -and $bytes[1] -le 127
    } catch {
        return $false
    }
}

function Get-TailscaleIp {
    if ($TailscaleIp) {
        if (-not (Test-TailscaleIp $TailscaleIp)) { throw 'TailscaleIp debe ser una direccion 100.64.0.0/10.' }
        return $TailscaleIp
    }
    try {
        $value = (& tailscale ip -4 2>$null | Select-Object -First 1)
        if ($LASTEXITCODE -eq 0 -and $value) {
            $value = $value.Trim()
            if (Test-TailscaleIp $value) { return $value }
        }
    } catch { }
    $text = (ipconfig | Out-String)
    $section = [regex]::Match($text, '(?s)(Tailscale.*?)(?=\r?\n\s*\r?\n\s*Adaptador|\z)')
    if ($section.Success) {
        $match = [regex]::Match($section.Value, 'IPv4.*?:\s*(100\.\d+\.\d+\.\d+)')
        if ($match.Success -and (Test-TailscaleIp $match.Groups[1].Value)) { return $match.Groups[1].Value }
    }
    return $null
}

function Get-TailscaleName {
    if ($TailscaleName) { return $TailscaleName.TrimEnd('.') }
    try {
        $json = (& tailscale status --json 2>$null | Out-String)
        if ($LASTEXITCODE -eq 0 -and $json) {
            $status = $json | ConvertFrom-Json
            if ($status.Self -and $status.Self.DNSName) { return ([string]$status.Self.DNSName).TrimEnd('.') }
        }
    } catch { }
    return $null
}

function Test-Endpoint([string]$Url) {
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2
        return $response.StatusCode -eq 200
    } catch {
        return $false
    }
}
function Wait-Endpoint([string]$Url, [int]$Seconds) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    do {
        if (Test-Endpoint $Url) { return $true }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    return $false
}

function Test-PortBind([string]$Address, [int]$Port) {
    $listener = $null
    try {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Parse($Address), $Port)
        $listener.Start()
        return $true
    } catch {
        return $false
    } finally {
        if ($listener) { $listener.Stop() }
    }
}

$ip = Get-TailscaleIp
if (-not $ip) {
    throw 'No se encontro una IP de Tailscale. Inicia sesion en Tailscale o usa -TailscaleIp 100.x.y.z.'
}
$name = Get-TailscaleName

$backendUrl = 'http://127.0.0.1:8765/api/health'
if (-not (Test-Endpoint $backendUrl)) {
    Start-Process -FilePath $python -ArgumentList '-m', 'uvicorn', 'backend.main:app', '--host', '127.0.0.1', '--port', '8765' -WorkingDirectory $projectRoot -WindowStyle Hidden
    if (-not (Wait-Endpoint $backendUrl 45)) {
        throw 'No se pudo iniciar el backend local en 127.0.0.1:8765.'
    }
}

$selectedPort = $FrontendPort
$lastPort = $FrontendPort + 20
while ($selectedPort -le $lastPort -and -not (Test-PortBind $ip $selectedPort)) {
    $selectedPort++
}
if ($selectedPort -gt $lastPort) {
    throw "No hay un puerto libre entre $FrontendPort y $lastPort en $ip."
}

$origins = @("http://${ip}:${selectedPort}")
$hosts = @("${ip}:8765")
if ($name) {
    $origins += "http://${name}:${selectedPort}"
    $hosts += "${name}:8765"
}
$gatewayUrl = "http://${ip}:8765/api/health"
$gatewayProcess = $null
if (Test-Endpoint $gatewayUrl) {
    $check = Invoke-WebRequest -Uri $gatewayUrl -Method Options -Headers @{Origin=$origins[0]; 'Access-Control-Request-Method'='GET'} -UseBasicParsing -TimeoutSec 5
    $allow = $check.Headers['Access-Control-Allow-Origin']
    if ($allow -is [array]) { $allow = $allow[0] }
    if ($allow -ne $origins[0]) {
        throw "El gateway Tailscale activo no permite $($origins[0]). Deten el proceso anterior o elige otro FrontendPort."
    }
    Write-Host "Gateway Tailscale ya activo en ${ip}:8765."
} else {
    $gatewayArgs = @('-m', 'backend.lan_gateway', '--address', $ip, '--subnet', '100.64.0.0/10', '--tailscale')
    foreach ($origin in $origins) { $gatewayArgs += @('--frontend-origin', $origin) }
    foreach ($hostValue in $hosts) { $gatewayArgs += @('--allowed-host', $hostValue) }
    $gatewayProcess = Start-Process -FilePath $python -ArgumentList $gatewayArgs -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $projectRoot 'tailscale_gateway.log') `
        -RedirectStandardError (Join-Path $projectRoot 'tailscale_gateway_error.log')
    if (-not (Wait-Endpoint $gatewayUrl 20)) {
        throw 'No se pudo iniciar el gateway Tailscale. Revisa tailscale_gateway_error.log.'
    }
}

$npmArgs = @('run', 'start:tailscale', '--', '--host', $ip, '--port', "$selectedPort")

Write-Host "Modo local sin cambios: .\start-local.ps1 (http://127.0.0.1:4200)."
Write-Host "Tailscale: http://${ip}:${selectedPort}"
if ($name) { Write-Host "MagicDNS: http://${name}:${selectedPort}" }
Write-Host 'La interfaz queda expuesta solo por Tailscale; no se publica en la red local.'

Push-Location (Join-Path $projectRoot 'frontend')
try {
    & npm.cmd @npmArgs
} finally {
    Pop-Location
    if ($gatewayProcess -and -not $gatewayProcess.HasExited) {
        Stop-Process -Id $gatewayProcess.Id -Force
    }
}
