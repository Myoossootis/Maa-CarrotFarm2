$ErrorActionPreference = 'Stop'
$projectDir = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectDir '.venv/Scripts/python.exe'
try {
    if (-not (Test-Path -LiteralPath $pythonExe)) { throw 'Project Python runtime missing. Run setup first.' }
    $result = & $pythonExe -B -X utf8 (Join-Path $projectDir 'tools/farm_hud.py') --launch --page lion 2>&1
    if ($LASTEXITCODE -ne 0) { throw ($result -join [Environment]::NewLine) }
} catch {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show($_.Exception.Message, 'Carrot Farm') | Out-Null
}
