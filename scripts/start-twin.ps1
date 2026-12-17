[CmdletBinding()]
param(
    [ValidateRange(1,65535)][int]$Port = 8000,
    [string]$Database
)
$ErrorActionPreference = 'Stop'
$previousDatabase = $env:TWIN_DB_PATH
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    if ($Database) { $env:TWIN_DB_PATH = $Database }
    & .\.venv\Scripts\python.exe -m uvicorn twin_app.server:app --host 127.0.0.1 --port $Port
    if ($LASTEXITCODE -ne 0) { throw "TwinCore exited with code $LASTEXITCODE" }
} finally {
    $env:TWIN_DB_PATH = $previousDatabase
    Pop-Location
}
