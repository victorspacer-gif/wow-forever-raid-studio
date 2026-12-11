# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

root = Path(SPECPATH)
exporter = root / 'exporter'
name = 'WoW Forever Raid Studio'

# Keep the allowlist explicit: never pick up caches, .env files or user data.
datas = [(str(exporter / 'audit_config.json'), '.')]
datas += [(str(exporter / 'data' / filename), 'data') for filename in (
    'forever_catalog.json', 'forever_enchants.json', 'legacy_colors.json',
    'legacy_rules.json', 'tbc_catalog.json', 'WoWSims-LICENSE.txt',
)]

analysis = Analysis(
    [str(root / 'app.py')],
    pathex=[str(exporter)],
    datas=datas,
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    [],
    name=name,
    exclude_binaries=True,
    contents_directory='_internal',
    console=False,
    upx=False,
)
bundle = COLLECT(exe, analysis.binaries, analysis.datas, name=name, upx=False)
