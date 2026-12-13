"""Inspect immutable delivery files against documented, observable media constraints."""
import hashlib
import json
import math
import secrets
import subprocess
from fractions import Fraction

from backend.adapters.projects import media_path, project_path
from backend.events import now
from backend.persistence import connect


class MediaValidationError(ValueError):
    pass

FACEBOOK_REEL_MIN_SECONDS = 3
FACEBOOK_REEL_MAX_SECONDS = 90
FACEBOOK_REEL_REQUIRED_CHECKS = (
    'decode', 'video_audio', 'reel_dimensions', 'reel_aspect',
    'reel_duration', 'reel_frame_rate', 'reel_codec')


def facebook_reels_ready(report, artifact_hash):
    # Upstream Meta guidance differs between 3-90 and 4-60 seconds. A stale
    # unknown duration is acceptable only when the measured value is inside
    # the documented 3-90 second Reels range.
    if not isinstance(report, dict) or report.get('artifact_hash') != artifact_hash:
        return False
    checks = {item.get('code'): item.get('status') for item in report.get('checks', [])
              if isinstance(item, dict)}
    if any(checks.get(code) != 'pass' for code in FACEBOOK_REEL_REQUIRED_CHECKS
           if code != 'reel_duration'):
        return False
    status = checks.get('reel_duration')
    if status == 'pass':
        return True
    if status != 'unknown':
        return False
    duration = (report.get('observed') or {}).get('duration_seconds')
    return (isinstance(duration, (int, float)) and not isinstance(duration, bool)
            and math.isfinite(duration)
            and FACEBOOK_REEL_MIN_SECONDS <= duration <= FACEBOOK_REEL_MAX_SECONDS)


def digest_file(path):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''): digest.update(chunk)
    return digest.hexdigest()


def _fps(value):
    try:
        result = float(Fraction(value))
        return result if math.isfinite(result) and result > 0 else None
    except (ValueError, TypeError, ZeroDivisionError, OverflowError): return None


def evaluate(platform, info, size, decode):
    streams = info.get('streams', [])
    video = next((s for s in streams if s.get('codec_type') == 'video'), {})
    audio = next((s for s in streams if s.get('codec_type') == 'audio'), {})
    try:
        duration = float(info.get('format', {}).get('duration', 0))
        if not math.isfinite(duration) or duration <= 0: duration = None
    except (ValueError, TypeError): duration = None
    width, height = video.get('width'), video.get('height')
    width = width if type(width) is int and width > 0 else None
    height = height if type(height) is int and height > 0 else None
    frame_rate = _fps(video.get('avg_frame_rate'))
    formats = str(info.get('format', {}).get('format_name', '')).split(',')
    rotation = (video.get('tags') or {}).get('rotate', 0)
    for side in video.get('side_data_list') or []:
        if isinstance(side, dict) and 'rotation' in side: rotation = side['rotation']
    try: rotation = int(rotation) % 360
    except (TypeError, ValueError): rotation = 0
    dar = video.get('display_aspect_ratio')
    aspect = _fps(dar.replace(':', '/')) if isinstance(dar, str) else None
    if aspect is None and width and height: aspect = width / height
    if aspect and rotation in (90, 270): aspect = 1 / aspect
    observed = {'bytes':size, 'duration_seconds':duration, 'width':width, 'height':height,
                'display_aspect_ratio':aspect, 'rotation_degrees':rotation, 'frame_rate':frame_rate,
                'video_codec':video.get('codec_name'), 'audio_codec':audio.get('codec_name'),
                'audio_sample_rate':audio.get('sample_rate'), 'container':formats}
    checks = []
    def add(code, status, message): checks.append({'code':code, 'status':status, 'message':message})
    add('decode', decode, 'Decodificación de video y audio con FFmpeg.')
    add('video_audio', 'pass' if video and audio else 'fail', 'Se requieren pistas de video y audio en esta entrega.')
    if platform == 'youtube':
        add('upload_size', 'pass' if size <= 256 * 1024**3 else 'fail', 'Límite de tamaño de videos.insert: 256 GiB.')
        expected = None if duration is None or aspect is None else duration <= 180 and aspect <= 1.0
        add('shorts_format', 'unknown' if expected is None else 'pass' if expected else 'fail',
            'Formato esperado para Shorts: hasta tres minutos y relación cuadrada o vertical; YouTube decide la clasificación.')
        add('platform_acceptance', 'unknown', 'La aceptación, los permisos y la clasificación solo los confirma YouTube.')
    elif platform == 'facebook':
        display_width,display_height=(height,width) if rotation in (90,270) else (width,height)
        add('reel_dimensions','unknown' if not display_width or not display_height else 'pass' if display_width>=540 and display_height>=960 else 'fail',
            'Facebook indica al menos 540 × 960 píxeles para Reels.')
        add('reel_aspect','unknown' if aspect is None else 'pass' if abs(aspect-(9/16))<0.001 else 'fail',
            'La guía de Facebook indica una relación vertical 9:16.')
        duration_status='unknown' if duration is None else 'pass' if FACEBOOK_REEL_MIN_SECONDS<=duration<=FACEBOOK_REEL_MAX_SECONDS else 'fail'
        add('reel_duration',duration_status,
            'Las fuentes de Meta difieren; Meta acepta Reels de 3 a 90 segundos y los l?mites por cuenta los confirma Meta.')
        add('reel_frame_rate','unknown' if frame_rate is None else 'pass' if 24<=frame_rate<=60 else 'fail',
            'La guía de Reels indica de 24 a 60 fotogramas por segundo.')
        codec=video.get('codec_name')
        add('reel_codec','unknown' if not codec else 'pass' if codec in ('h264','hevc','vp9','av1') else 'fail',
            'Códecs de video indicados por Meta: H.264, H.265, VP9 o AV1.')
        add('platform_acceptance','unknown','La aceptación final y otros requisitos de codificación deben verificarse con Meta.')
    elif platform == 'tiktok':
        add('api_container', 'pass' if any(x in formats for x in ('mp4','mov','webm')) else 'unknown', 'Contenedor observado para la API de TikTok.')
        add('api_codec', 'unknown' if not video.get('codec_name') else 'pass' if video['codec_name'] in ('h264','hevc','vp8','vp9') else 'fail', 'Códecs de video admitidos por la API de TikTok.')
        add('api_frame_rate', 'unknown' if frame_rate is None else 'pass' if 23 <= frame_rate <= 60 else 'fail', 'Frecuencia admitida por la API de TikTok: 23 a 60 fps.')
        add('api_dimensions', 'unknown' if not width or not height else 'pass' if 360 <= width <= 4096 and 360 <= height <= 4096 else 'fail', 'Dimensiones admitidas por la API de TikTok: 360 a 4096 píxeles por lado.')
        add('api_duration', 'unknown' if duration is None else 'pass' if duration <= 600 else 'fail', 'La API de borradores admite hasta 10 minutos; el límite real depende de la cuenta.')
        add('api_size', 'pass' if size <= 4_000_000_000 else 'fail' if size > 4 * 1024**3 else 'unknown', 'La documentación indica un máximo de 4 GB para la API.')
        add('policy', 'unknown', 'Revisar marcas promocionales, divulgaciones y requisitos de consentimiento de TikTok.')
    else:
        add('platform_acceptance', 'unknown', 'La compatibilidad de Facebook Reels y los permisos de la Página requieren verificación adicional.')
    return {'platform':platform, 'observed':observed, 'checks':checks,
            'checked_at':now(), 'assessment':'partial', 'platform_confirmed':False}


def inspect(publication_id):
    from audio_production import probe
    from media_tools import resolve_media_tool
    with connect() as db:
        row = db.execute('SELECT channel_id,project_id,artifact_path,artifact_hash,platform FROM publications WHERE id=?', (publication_id,)).fetchone()
    if not row: raise LookupError('Publication not found')
    path = media_path(project_path(row['channel_id'], row['project_id']), row['artifact_path'])
    if not secrets.compare_digest(digest_file(path), row['artifact_hash']):
        raise MediaValidationError('Artifact integrity verification failed')
    info = probe(path)
    try:
        subprocess.run([resolve_media_tool('ffmpeg'), '-nostdin', '-v', 'error', '-i', str(path),
                        '-map', '0:v:0', '-map', '0:a:0?', '-f', 'null', '-'],
                       check=True, capture_output=True, timeout=600)
        decode = 'pass'
    except subprocess.CalledProcessError: decode = 'fail'
    except subprocess.TimeoutExpired: decode = 'unknown'
    if not secrets.compare_digest(digest_file(path), row['artifact_hash']):
        raise MediaValidationError('Artifact changed during verification')
    report = evaluate(row['platform'], info, path.stat().st_size, decode)
    report['artifact_hash'] = row['artifact_hash']
    with connect() as db:
        changed = db.execute('UPDATE publications SET media_report=? WHERE id=? AND artifact_hash=?',
            (json.dumps(report, ensure_ascii=False), publication_id, row['artifact_hash'])).rowcount
    if not changed: raise MediaValidationError('Publication changed during verification')
    return report
    'decode', 'video_audio', 'reel_dimensions', 'reel_aspect',
