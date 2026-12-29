# One-click standalone Windows EXE build script for IELTS Focus Studio (Public Edition v2.5.1)
$ErrorActionPreference = 'Stop'
$appDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $appDir

python -m PyInstaller `
  --noconfirm --clean --noconsole --onefile `
  --icon "$appDir\app_icon.ico" `
  --name "IELTS-Focus-Studio-v2.5.1" `
  --add-data "$appDir\ielts_focus_studio.html;." `
  --add-data "$appDir\probability_model.py;." `
  --add-data "$appDir\plan_generator.py;." `
  --add-data "$appDir\cloud_sync.py;." `
  --add-data "$appDir\score_importer.py;." `
  --add-data "$appDir\catalog.json;." `
  --add-data "$appDir\app_icon.ico;." `
  --hidden-import=app_backend `
  --hidden-import=numpy `
  --hidden-import=cryptography `
  "$appDir\app_desktop.py"

Write-Host "[OK] Built: $appDir\dist\IELTS-Focus-Studio-v2.5.1.exe" -ForegroundColor Green