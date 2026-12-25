[CmdletBinding()]
param(
    [ValidateRange(1,65535)][int]$Port = 8012,
    [ValidateRange(1,65535)][int]$AlgorithmPort,
    [string]$SdkPython,
    [switch]$WithTrainingExample,
    [switch]$OpenBrowser
)
$ErrorActionPreference = 'Stop'
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    if (-not (Test-Path -LiteralPath .\.venv\Scripts\python.exe)) {
        throw "缺少 Python 虚拟环境，请按照 docs/integrations/optical-tweezers/README.md 准备环境。"
    }
    if ($SdkPython) {
        $SdkPython = (Get-Item -LiteralPath $SdkPython -ErrorAction Stop).FullName
    }
    if (-not (Test-Path -LiteralPath frontend/node_modules/.bin/vite.cmd)) {
        npm.cmd --prefix frontend ci
        if ($LASTEXITCODE -ne 0) { throw "安装工作台依赖失败" }
    }
    npm.cmd --prefix frontend run build
    if ($LASTEXITCODE -ne 0) { throw "构建工作台失败" }
    $arguments = @('-m', 'scripts.optical_demo', '--port', $Port)
    if ($SdkPython) { $arguments += @('--sdk-python', $SdkPython) }
    if ($AlgorithmPort) { $arguments += @('--algorithm-port', $AlgorithmPort) }
    if ($WithTrainingExample) { $arguments += '--with-training-example' }
    if ($OpenBrowser) { $arguments += '--open-browser' }
    & .\.venv\Scripts\python.exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "光镊仿真工作台已退出，退出代码 $LASTEXITCODE" }
} finally {
    Pop-Location
}
