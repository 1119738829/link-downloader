# 仅供 tools/build_agent.py 进行本机独立测试构建。这里不使用正式构建流程。
from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata

root = Path(SPECPATH)
skill = root / 'skills' / 'link-downloader'
datas = [
    (str(skill / 'SKILL.md'), 'skills/link-downloader'),
    (str(skill / 'agents/openai.yaml'), 'skills/link-downloader/agents'),
    (str(root / 'tools/ffmpeg.json'), 'manifest'),
]
for package in ('mcp', 'mcp-types', 'yt-dlp', 'pydantic', 'jsonschema', 'opentelemetry-api'):
    datas += copy_metadata(package)

a = Analysis(
    [str(root / 'agent_main.py')], pathex=[str(root)],
    datas=datas, binaries=[], hookspath=[str(root / 'tools/agent_hooks')],
    hiddenimports=['anyio._backends._asyncio'],
    excludes=['PySide6', 'PyQt6', 'PyQt5', 'tkinter', 'yt_dlp_ejs', 'curl_cffi',
              'zxingcpp', 'webview', 'tools', 'app.gui', 'app.main_window'],
)
a.binaries = [b for b in a.binaries if not Path(b[0]).name.lower().startswith(('api-ms-win-', 'ucrtbase'))]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='LinkDownloaderAgent',
          icon=str(root / 'app/icon.ico'), console=False, disable_windowed_traceback=True, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name='LinkDownloaderAgent', upx=False)
