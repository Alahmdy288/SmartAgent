# -*- mode: python ; coding: utf-8 -*-
# Windows onedir build recipe; paths are resolved from the spec directory.
from pathlib import Path
from importlib.util import find_spec
from PyInstaller.utils.hooks import collect_all

root = Path(SPECPATH).parent
datas = [(str(root / 'webui'), 'webui'), (str(root / 'workflow_preview.png'), '.')]
binaries = []
hiddenimports = []
# These optional tool dependencies load lazily at run time.
for package in ('playwright', 'requests', 'bs4', 'pyautogui', 'PIL'):
    package_datas, package_bins, package_hidden = collect_all(package)
    if package == 'playwright':
        # PLAYWRIGHT_BROWSERS_PATH=0 installs in the driver's package directory.
        # Include the full browser tree, including executables and data.
        browser_cache = Path(find_spec('playwright').origin).parent / 'driver' / 'package' / '.local-browsers'
        if not browser_cache.is_dir():
            raise RuntimeError('Missing bundled browser cache; run build profile Chromium install first.')
        package_datas = [row for row in package_datas if '.local-browsers' not in row[0]]
        datas.append((str(browser_cache), 'playwright/driver/package/.local-browsers'))
    datas += package_datas
    binaries += package_bins
    hiddenimports += package_hidden

a = Analysis(
    [str(root / 'main.py')],
    pathex=[str(root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['faster_whisper', 'av', 'ctranslate2'],
    noarchive=False,
)
pyz = PYZ(a.pure)
# Console is intentional: the user must see startup errors and Ctrl+C shutdown.
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name='SmartAgent',
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=True, icon=str(root / 'packaging' / 'SmartAgent.ico'),
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='SmartAgent')
