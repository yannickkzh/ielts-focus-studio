# Create a Windows Desktop shortcut for IELTS Focus Studio using auto-detected pythonw.exe
$ErrorActionPreference = 'Stop'
$appDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $pythonw) {
    $pythonw = (Get-Command python.exe -ErrorAction Stop).Source -replace 'python\.exe$', 'pythonw.exe'
}
$desktop = [Environment]::GetFolderPath('Desktop')
$lnkPath = Join-Path $desktop 'IELTS Focus Studio.lnk'
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut($lnkPath)
$lnk.TargetPath = $pythonw
$lnk.Arguments = "`"$appDir\app_desktop.py`""
$lnk.WorkingDirectory = $appDir
$lnk.IconLocation = "$appDir\app_icon.ico,0"
$lnk.Description = 'IELTS Focus Studio - Minimalist local-first ADHD-friendly IELTS workbench'
$lnk.Save()
Write-Host "[OK] Desktop shortcut created: $lnkPath" -ForegroundColor Green
