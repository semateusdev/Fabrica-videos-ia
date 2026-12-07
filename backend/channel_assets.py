"""Bounded, content-addressed images in dedicated local asset directories."""
import hashlib
import io
import json
import math
import os
import re
import subprocess
import tempfile
import warnings
from pathlib import Path

from PIL import Image, UnidentifiedImageError
from fastapi import HTTPException
from backend.config import ROOT

ASSET_ROOT = ROOT / 'channel_assets' / 'covers'
REFERENCE_ROOT = ROOT / 'channel_assets' / 'references'
WATERMARK_ROOT = ROOT / 'channel_assets' / 'watermarks'
SOUND_ROOT = ROOT / 'channel_assets' / 'sounds'
MAX_BYTES = 10 * 1024 * 1024
MAX_SOUND_BYTES = 25 * 1024 * 1024
MAX_PIXELS = 25_000_000
FORMATS = {'PNG': '.png', 'JPEG': '.jpg', 'WEBP': '.webp'}
NAME = re.compile(r'^[a-f0-9]{64}\.(?:png|jpg|webp)$')
SOUND_NAME = re.compile(r'^[a-f0-9]{64}\.(?:wav|mp3|flac)$')


def _root(kind='covers'):
    if kind not in ('covers', 'references', 'watermarks', 'sounds'):
        raise HTTPException(422, 'Invalid asset type')
    root = {'covers': ASSET_ROOT, 'references': REFERENCE_ROOT, 'watermarks': WATERMARK_ROOT, 'sounds': SOUND_ROOT}[kind].resolve()
    if not root.is_relative_to(ROOT.resolve()):
        raise HTTPException(422, 'Invalid asset directory')
    return root


def image_path(name, kind='covers'):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise HTTPException(422, 'Invalid cover identifier')
    root = _root(kind)
    target = (root / name).resolve()
    if not target.is_relative_to(root) or not target.is_file() or target.stat().st_size > MAX_BYTES:
        raise HTTPException(404, 'Cover not found')
    if hashlib.sha256(target.read_bytes()).hexdigest() != name[:64]:
        raise HTTPException(409, 'Cover has changed')
    return target


def cover_path(name): return image_path(name, 'covers')
def reference_path(name): return image_path(name, 'references')


def default_colombia_watermark():
    branding_root = (ROOT / 'branding').resolve()
    path = (branding_root / 'colombia_antano.png').resolve()
    if not branding_root.is_relative_to(ROOT.resolve()) or not path.is_relative_to(branding_root) or not path.is_file() or path.stat().st_size > MAX_BYTES:
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest() + '.png'


def watermark_path(name):
    try:
        return image_path(name, 'watermarks')
    except HTTPException as exc:
        if exc.status_code != 404 or name != default_colombia_watermark():
            raise
        return (ROOT / 'branding' / 'colombia_antano.png').resolve()


def sound_path(name):
    if not isinstance(name, str) or not SOUND_NAME.fullmatch(name):
        raise HTTPException(422, 'Invalid sound identifier')
    root = _root('sounds')
    target = (root / name).resolve()
    if not target.is_relative_to(root) or not target.is_file() or target.stat().st_size > MAX_SOUND_BYTES:
        raise HTTPException(404, 'Sound not found')
    if hashlib.sha256(target.read_bytes()).hexdigest() != name[:64]:
        raise HTTPException(409, 'Sound has changed')
    return target


def list_assets(kind, after=None, limit=50):
    """List a bounded page of intact assets without exposing local paths."""
    root = _root(kind)
    pattern = SOUND_NAME if kind == 'sounds' else NAME
    if after is not None and not pattern.fullmatch(after):
        raise HTTPException(422, 'Invalid asset cursor')
    names = {path.name for path in root.iterdir() if pattern.fullmatch(path.name) and not path.is_symlink()} if root.is_dir() else set()
    if kind == 'watermarks':
        default = default_colombia_watermark()
        if default: names.add(default)
    result = []
    for name in sorted(names):
        if after is not None and name <= after: continue
        try:
            if kind == 'sounds': sound_path(name)
            elif kind == 'watermarks': watermark_path(name)
            else: image_path(name, kind)
        except (HTTPException, OSError): continue
        result.append(name)
        if len(result) > limit: break
    return {'items':result[:limit], 'next_cursor':result[limit-1] if len(result)>limit else None}


def save_sound(data):
    """Validate a bounded audio file with ffprobe and preserve it by digest."""
    from media_tools import resolve_media_tool
    if not data or len(data) > MAX_SOUND_BYTES:
        raise HTTPException(413, 'Sound must be at most 25 MB')
    if data[:4] == b'fLaC': extension, expected = '.flac', 'flac'
    elif data[:4] == b'RIFF' and data[8:12] == b'WAVE': extension, expected = '.wav', 'wav'
    elif data[:3] == b'ID3' or (len(data) > 1 and data[0] == 0xff and data[1] & 0xe0 == 0xe0): extension, expected = '.mp3', 'mp3'
    else: raise HTTPException(422, 'Sound must be WAV, MP3 or FLAC')
    root = _root('sounds'); root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=root, suffix=extension, delete=False) as tmp:
        temporary = Path(tmp.name)
        try:
            tmp.write(data); tmp.flush(); os.fsync(tmp.fileno())
        except Exception:
            temporary.unlink(missing_ok=True); raise
    try:
        try:
            result = subprocess.run([resolve_media_tool('ffprobe'), '-v', 'error', '-protocol_whitelist', 'file,pipe',
                                     '-show_format', '-show_streams', '-of', 'json', str(temporary)],
                                    capture_output=True, text=True, timeout=20, check=True)
            info = json.loads(result.stdout); duration = float(info['format']['duration'])
            streams = info['streams']; formats = info['format']['format_name'].split(',')
            if (expected not in formats or not math.isfinite(duration) or not 0 < duration <= 300 or
                    len(streams) != 1 or streams[0].get('codec_type') != 'audio'):
                raise ValueError('Unsupported sound')
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            raise HTTPException(422, 'Sound must contain one valid audio stream of at most five minutes') from None
        name = hashlib.sha256(data).hexdigest() + extension
        target = root / name
        if target.is_symlink() or not target.resolve().is_relative_to(root):
            raise HTTPException(422, 'Invalid asset target')
        try: os.link(temporary, target)
        except FileExistsError:
            if target.is_symlink() or hashlib.sha256(target.read_bytes()).hexdigest() != name[:64]:
                raise HTTPException(409, 'Existing sound does not match its identifier')
        return name
    finally:
        temporary.unlink(missing_ok=True)


def save_image(data, kind='covers'):
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(413, 'Cover must be at most 10 MB')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as img:
                if img.format not in FORMATS or img.width * img.height > MAX_PIXELS:
                    raise ValueError('Unsupported image or dimensions')
                extension = FORMATS[img.format]
                img.verify()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise HTTPException(422, 'Cover must be a valid PNG, JPEG or WebP image of at most 25 megapixels') from None
    name = hashlib.sha256(data).hexdigest() + extension
    root = _root(kind)
    root.mkdir(parents=True, exist_ok=True)
    target = root / name
    if target.is_symlink() or not target.resolve().is_relative_to(root):
        raise HTTPException(422, 'Invalid asset target')
    if target.exists():
        if hashlib.sha256(target.read_bytes()).hexdigest() != name[:64]:
            raise HTTPException(409, 'Existing cover does not match its identifier')
        return name
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as tmp:
        temporary = Path(tmp.name)
        try:
            tmp.write(data); tmp.flush(); os.fsync(tmp.fileno())
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
    try:
        try: os.link(temporary, target)
        except FileExistsError:
            if target.is_symlink() or hashlib.sha256(target.read_bytes()).hexdigest() != name[:64]:
                raise HTTPException(409, 'Existing cover does not match its identifier')
    finally:
        temporary.unlink(missing_ok=True)
    return name


def save_cover(data): return save_image(data, 'covers')
