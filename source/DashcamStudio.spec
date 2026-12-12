from pathlib import Path
import os
from PyInstaller.utils.hooks import collect_data_files

a = Analysis([str(Path(SPECPATH) / 'viewer.py')], pathex=[], binaries=[],
             datas=collect_data_files('imageio_ffmpeg'), hiddenimports=[],
             hookspath=[], hooksconfig={}, runtime_hooks=[], excludes=[], noarchive=False)
# Windows 10/11 already supply API-set DLLs and Universal CRT. Never bundle
# older compatibility DLLs found on a build machine's PATH.
system = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32'
binaries = []
for name, origin, kind in a.binaries:
    base = Path(name).name.lower()
    if base.startswith(('api-ms-', 'ext-ms-')) or base in ('ucrtbase.dll', 'icuuc.dll', 'icuin.dll'):
        continue
    if base.startswith('msvcp140') and (system / base).exists():
        origin = str(system / base)
    binaries.append((name, origin, kind))
a.binaries = binaries
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name='DashcamStudio',
          debug=False, bootloader_ignore_signals=False, strip=False,
          upx=False, console=False, disable_windowed_traceback=False)
