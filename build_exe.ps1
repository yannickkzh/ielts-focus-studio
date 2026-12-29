# One-click standalone Windows EXE build script for IELTS Focus Studio (Public Edition v2.3.0)
$ErrorActionPreference = 'Stop'
$appDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $appDir

python -m PyInstaller `
  --noconfirm --clean --noconsole --onefile `
  --icon "$appDir\app_icon.ico" `
  --name "IELTS-Focus-Studio-v2.3.0" `
  --add-data "$appDir\ielts_focus_studio.html;." `
  --add-data "$appDir\probability_model.py;." `
  --add-data "$appDir\plan_generator.py;." `
  --add-data "$appDir\app_icon.ico;." `
  --hidden-import=app_backend `
  --hidden-import=numpy `
  "$appDir\app_desktop.py"

Write-Host "[OK] Built: $appDir\dist\IELTS-Focus-Studio-v2.3.0.exe" -ForegroundColor Green