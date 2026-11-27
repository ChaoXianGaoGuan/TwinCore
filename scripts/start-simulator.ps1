param([ValidateRange(1, 65535)][int]$Port = 8790)
$ErrorActionPreference = 'Stop'
$projectPath = Split-Path $PSScriptRoot -Parent
$pythonPath = Join-Path $projectPath '.venv/Scripts/python.exe'
if (!(Test-Path -LiteralPath $pythonPath)) {
    throw '请先按 README.md 创建 .venv 并安装 requirements.txt。'
}
Push-Location -LiteralPath $projectPath
try {
    & $pythonPath -m tools.kuyuan_simulator --host 127.0.0.1 --port $Port
    $simulatorExitCode = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $simulatorExitCode
