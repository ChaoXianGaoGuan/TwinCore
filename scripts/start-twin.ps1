[CmdletBinding()]
param(
    [ValidateRange(1,65535)][int]$Port = 8000,
    [string]$Database
)
$ErrorActionPreference = 'Stop'
$previousDatabase = $env:TWIN_DB_PATH
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    if (-not (Test-Path -LiteralPath frontend/node_modules/.bin/vite.cmd)) {
        npm.cmd --prefix frontend ci
        if ($LASTEXITCODE -ne 0) { throw "安装前端依赖失败" }
    }
    npm.cmd --prefix frontend run build
    if ($LASTEXITCODE -ne 0) { throw "构建工作台失败" }
    if ($Database) { $env:TWIN_DB_PATH = $Database }
    & .\.venv\Scripts\python.exe -m uvicorn scripts.workbench:app --host 127.0.0.1 --port $Port
    if ($LASTEXITCODE -ne 0) { throw "TwinCore exited with code $LASTEXITCODE" }
} finally {
    $env:TWIN_DB_PATH = $previousDatabase
    Pop-Location
}
