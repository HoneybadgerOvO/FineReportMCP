<#
.SYNOPSIS
FineReport MCP Windows 一键安装与配置脚本。
用法：
  .\setup.ps1
  .\setup.ps1 -WithDb
  .\setup.ps1 -WithDb -WithBrowser
#>
param(
    [switch]$WithDb,
    [switch]$WithBrowser,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$SetupArgs
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

function Find-Python310Plus {
    $candidates = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($ver in @("-3.12", "-3.11", "-3.10")) {
            try {
                $exe = & py $ver -c "import sys; print(sys.executable)" 2>$null
                if ($LASTEXITCODE -eq 0 -and $exe) { $candidates += $exe.Trim() }
            } catch {}
        }
    }
    foreach ($cmd in @("python", "python3")) {
        $found = Get-Command $cmd -ErrorAction SilentlyContinue
        if ($found) { $candidates += $found.Source }
    }
    foreach ($exe in $candidates | Select-Object -Unique) {
        try {
            $ok = & $exe -c "import sys; print(int(sys.version_info >= (3, 10)))" 2>$null
            if ($LASTEXITCODE -eq 0 -and $ok.Trim() -eq "1") {
                return $exe
            }
        } catch {}
    }
    return $null
}

$VenvPy = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    $SysPy = Find-Python310Plus
    if (-not $SysPy) {
        Write-Error "未检测到 Python 3.10+。请先安装 Python 3.10/3.11/3.12 后重试。"
        exit 1
    }
    Write-Host "[1/3] 使用 $SysPy 创建虚拟环境 .venv ..." -ForegroundColor Cyan
    & $SysPy -m venv (Join-Path $ProjectRoot ".venv")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} else {
    Write-Host "[1/3] 复用已有虚拟环境: $VenvPy" -ForegroundColor Cyan
}

$Extras = @()
if ($WithDb) { $Extras += "db" }
if ($WithBrowser) { $Extras += "browser" }
$Target = if ($Extras.Count -gt 0) { ".[{0}]" -f ($Extras -join ",") } else { "." }

Write-Host "[2/3] 安装 finereport-mcp ($Target) ..." -ForegroundColor Cyan
& $VenvPy -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $VenvPy -m pip install -e $Target
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if ($WithBrowser) {
    Write-Host "[+] 安装 Playwright Chromium ..." -ForegroundColor Cyan
    & $VenvPy -m playwright install chromium
}

Write-Host "[3/3] 启动一键配置向导 ..." -ForegroundColor Cyan
& $VenvPy -B -m finereport_mcp.setup_cli --python $VenvPy @SetupArgs
exit $LASTEXITCODE
