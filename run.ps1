# Democrare 启动脚本
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "=== Democrare 双相机帧同步录制 ===" -ForegroundColor Cyan

# 检查 MVS DLL
$mvsCandidates = @(
  "${env:ProgramFiles(x86)}\Common Files\MVS\Runtime\Win64_x64\MvCameraControl.dll",
  "${env:ProgramFiles}\Common Files\MVS\Runtime\Win64_x64\MvCameraControl.dll",
  "${env:ProgramFiles(x86)}\MVS\Development\Samples\Python\MvImport\MvCameraControl.dll"
)
$found = $false
foreach ($p in $mvsCandidates) {
  if (Test-Path $p) {
    Write-Host "找到 MVS: $p" -ForegroundColor Green
    $dir = Split-Path $p -Parent
    $env:PATH = "$dir;$env:PATH"
    $env:HIK_CAMERA_SDK_MVS_LIBRARY = $p
    $found = $true
    break
  }
}
if (-not $found) {
  Write-Host "警告: 未找到 MvCameraControl.dll。请先安装海康 MVS Client/SDK。" -ForegroundColor Yellow
  Write-Host "下载: https://www.hikrobotics.com/cn/machinevision/service/download"
  Write-Host "也可临时开启 mock 模式: 编辑 config.yaml 设 mock: true"
}

python -m pip install -r requirements.txt -q
python -m backend.main
