$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
& .\.venv\Scripts\python.exe -m unittest discover -p 'test_*.py' -v
if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
& .\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean DashcamStudio.spec
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
Write-Host 'Portable EXE: dist\DashcamStudio.exe'
