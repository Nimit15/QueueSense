#Requires -Version 7.0
$ErrorActionPreference = 'Stop'
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    if (-not (Test-Path .venv/Scripts/python.exe)) { throw 'Install the project in .venv first.' }
    if (-not (Test-Path frontend/dist/index.html)) {
        if (-not (Test-Path frontend/node_modules)) {
            npm --prefix frontend ci
            if ($LASTEXITCODE) { throw 'Frontend installation failed.' }
        }
        npm --prefix frontend run build
        if ($LASTEXITCODE) { throw 'Frontend build failed.' }
    }
    $wifi = Get-NetAdapter | Where-Object { $_.Status -eq 'Up' -and $_.InterfaceType -eq 71 }
    $address = $wifi | ForEach-Object {
        Get-NetIPAddress -InterfaceIndex $_.ifIndex -AddressFamily IPv4 -AddressState Preferred
    } | Where-Object { -not $_.SkipAsSource -and $_.IPAddress -notlike '169.254.*' } |
        Select-Object -First 1 -ExpandProperty IPAddress
    Write-Host 'Desktop: http://127.0.0.1:8000'
    if ($address) {
        Write-Host "Mobile (same Wi-Fi): http://${address}:8000"
    } else {
        Write-Warning 'No active Wi-Fi IPv4 address. Connect to Wi-Fi for phone access.'
    }
    & .\.venv\Scripts\python.exe -m uvicorn src.queuesense.api.server:app --host 0.0.0.0 --port 8000 --timeout-graceful-shutdown 5
} finally {
    Pop-Location
}
