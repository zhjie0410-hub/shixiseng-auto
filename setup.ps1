# 一键安装：建虚拟环境 -> 装依赖 -> 下载浏览器
# 用法：右键"使用 PowerShell 运行"，或在终端执行
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

function Find-Python {
    $candidates = @(
        'python',
        'py',
        'C:\Users\' + $env:USERNAME + '\AppData\Local\Programs\Python\Python313\python.exe',
        'C:\Users\' + $env:USERNAME + '\AppData\Local\Programs\Python\Python312\python.exe',
        'C:\Python313\python.exe',
        'C:\Python312\python.exe'
    )
    foreach ($candidate in $candidates) {
        try {
            if ($candidate -eq 'py') {
                $version = & py -3 -c "import sys; print(sys.version_info[:2])" 2>$null
            } else {
                $version = & $candidate -c "import sys; print(sys.version_info[:2])" 2>$null
            }
            if ($LASTEXITCODE -eq 0 -and $version) {
                Write-Host "找到 Python：$candidate ($version)"
                return $candidate
            }
        } catch { }
    }
    return $null
}

$python = Find-Python
if (-not $python) {
    Write-Host "没有找到可用的 Python。请先安装 Python 3.10+（安装时勾选 Add to PATH），再重新运行本脚本。" -ForegroundColor Red
    exit 1
}

$venvPython = Join-Path $here '.venv\Scripts\python.exe'
if (-not (Test-Path $venvPython)) {
    Write-Host "创建虚拟环境 .venv ..."
    if ($python -eq 'py') { & py -3 -m venv .venv } else { & $python -m venv .venv }
    if (-not (Test-Path $venvPython)) {
        Write-Host "虚拟环境创建失败。可尝试：python -m venv .venv" -ForegroundColor Red
        exit 1
    }
}

Write-Host "安装依赖 ..."
& $venvPython -m pip install --upgrade pip --quiet
& $venvPython -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) {
    if (Test-Path (Join-Path $here '.pkgs\playwright')) {
        Write-Host "pip 安装失败，但项目里已自带一份 playwright（.pkgs 目录），投递功能可以直接用。" -ForegroundColor Yellow
        Write-Host "采集功能本来就不需要任何第三方包。"
    } else {
        Write-Host "依赖安装失败。采集功能不需要这些包，可以先跑：" -ForegroundColor Yellow
        Write-Host "  python -m shixiseng collect --pages 1"
    }
}

Write-Host "下载浏览器（约 130MB，只需一次）..."
$env:PYTHONPATH = Join-Path $here '.pkgs'
& $venvPython -m playwright install chromium
if ($LASTEXITCODE -ne 0) {
    Write-Host "浏览器没下载成功也没关系：程序会自动改用本机已安装的 Edge。" -ForegroundColor Yellow
}

if (-not (Test-Path (Join-Path $here 'resume.md'))) {
    Copy-Item (Join-Path $here 'resume.example.md') (Join-Path $here 'resume.md')
    Write-Host "已生成 resume.md，请把里面的示例内容换成你的真实简历。" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "安装完成。接下来：" -ForegroundColor Green
Write-Host "  1. 编辑 resume.md 填自己的简历"
Write-Host "  2. 打开 config.json 改关键词、城市、技能权重"
Write-Host "  3. .venv\Scripts\python -m shixiseng collect --pages 2"
Write-Host "  4. .venv\Scripts\python -m shixiseng apply --confirm"
