"""Locate FFmpeg tools without embedding machine-specific paths."""
import os
import shutil
from pathlib import Path


def _project_media_dir():
    return Path(__file__).resolve().parent / 'tools' / 'ffmpeg'


def resolve_media_tool(name, configured=None):
    if name not in ('ffmpeg', 'ffprobe'):
        raise ValueError('Unsupported media tool')
    explicit = configured if configured and configured != name else os.environ.get(name.upper() + '_PATH')
    if explicit:
        candidate = shutil.which(str(explicit))
        if candidate:
            return candidate
        raise FileNotFoundError(f'Configured {name} executable is unavailable: {explicit}')
    candidate = shutil.which(name)
    if candidate:
        return candidate
    project_tool = _project_media_dir() / (name + ('.exe' if os.name == 'nt' else ''))
    if project_tool.is_file():
        return str(project_tool)
    local = os.environ.get('LOCALAPPDATA')
    if local:
        packages = Path(local)/'Microsoft'/'WinGet'/'Packages'
        try:
            candidates = sorted(packages.glob(f'*FFmpeg*/*/bin/{name}.exe'), reverse=True)
            for path in candidates:
                if path.is_file():
                    return str(path)
        except OSError as exc:
            raise FileNotFoundError(f'Cannot access WinGet packages while locating {name}') from exc
    raise FileNotFoundError(f'{name} not found; configure {name.upper()}_PATH or pass an explicit executable path')
