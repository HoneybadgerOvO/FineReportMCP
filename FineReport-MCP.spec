# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.hooks import collect_all
from PyInstaller.utils.hooks import copy_metadata

datas = []
binaries = []
hiddenimports = ['pymysql']
datas += collect_data_files('mcp')
datas += copy_metadata('fastmcp')
datas += copy_metadata('fastmcp-slim')
datas += copy_metadata('mcp')
datas += copy_metadata('mcp-types')
datas += copy_metadata('pydantic')
datas += copy_metadata('pydantic-settings')
datas += copy_metadata('starlette')
datas += copy_metadata('sse-starlette')
datas += copy_metadata('httpx2')
datas += copy_metadata('httpcore2')
datas += copy_metadata('anyio')
datas += copy_metadata('beartype')
datas += copy_metadata('cyclopts')
datas += copy_metadata('py-key-value-aio')
datas += copy_metadata('rich')
datas += copy_metadata('uvicorn')
datas += copy_metadata('finereport-mcp')
hiddenimports += collect_submodules('finereport_mcp')
hiddenimports += collect_submodules('mcp.server')
hiddenimports += collect_submodules('mcp.shared')
hiddenimports += collect_submodules('mcp.types')
hiddenimports += collect_submodules('sqlalchemy')
tmp_ret = collect_all('fastmcp')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['src/finereport_mcp/app_entry.py'],
    pathex=['src'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['mcp.cli'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='FineReport-MCP',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
