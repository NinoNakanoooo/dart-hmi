# Create desktop shortcut for DART HMI.
# WScript.Shell 在本机 ANSI 代码页下无法直接保存中文文件名，故先建 ASCII 名再重命名。
$ErrorActionPreference = 'Stop'

$py  = (Get-Command python).Source
$pyw = Join-Path (Split-Path $py) 'pythonw.exe'
if (-not (Test-Path $pyw)) { throw "pythonw.exe not found: $pyw" }

$desktop = [Environment]::GetFolderPath('Desktop')

# "Fei Biao Ji Qi Ren Shang Wei Ji" by Unicode code points (keeps script ASCII-only)
$codePoints = 0x98DE, 0x9556, 0x673A, 0x5668, 0x4EBA, 0x4E0A, 0x4F4D, 0x673A
$name = -join ($codePoints | ForEach-Object { [char]$_ })
$finalPath = Join-Path $desktop ($name + '.lnk')
$tmpPath   = Join-Path $desktop 'DART_HMI_build.lnk'

if (Test-Path $tmpPath) { Remove-Item $tmpPath -Force }
if (Test-Path $finalPath) { Remove-Item $finalPath -Force }

$icon = 'C:\Users\12440\Documents\Trae-CN\temp_20261228_01\dart_hmi\assets\dart_hmi.ico'
if (-not (Test-Path $icon)) { $icon = "$pyw,0" }

$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut($tmpPath)
$lnk.TargetPath       = $pyw
$lnk.Arguments        = '-m dart_hmi'
$lnk.WorkingDirectory = 'C:\Users\12440\Documents\Trae-CN\temp_20261228_01'
$lnk.IconLocation     = $icon
$lnk.Description      = 'DART HMI - RoboMaster Dart Upper Computer'
$lnk.WindowStyle      = 1
$lnk.Save()

[System.IO.File]::Move($tmpPath, $finalPath)

$fi = New-Object System.IO.FileInfo($finalPath)
Write-Output ("created : " + ($fi.Exists))
Write-Output ("size    : " + $fi.Length)
Write-Output ("target  : " + $pyw)
Write-Output ("args    : -m dart_hmi")
Write-Output ("full    : " + $finalPath)

# 清理诊断用的临时快捷方式
$test = Join-Path $desktop 'DART_HMI_test.lnk'
if (Test-Path $test) { Remove-Item $test -Force; Write-Output "removed test shortcut" }
