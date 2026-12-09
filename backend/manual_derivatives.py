"""Bounded, non-destructive CPU derivatives for manual TikTok preparation."""
import json
import math
import secrets
import subprocess
import uuid
from pathlib import Path

from backend import publishing_media
from backend.adapters.projects import media_path,project_path
from backend.events import now
from backend.persistence import connect


def initialize():
    with connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS manual_video_derivatives (
            publication_id TEXT PRIMARY KEY,source_hash TEXT NOT NULL,relative_path TEXT NOT NULL,
            artifact_hash TEXT,state TEXT NOT NULL,report TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL)''')


def _plan(report):
    checks={item['code']:item['status'] for item in report.get('checks',[])}
    required=('decode','video_audio','api_codec','api_frame_rate','api_dimensions','api_duration','api_size')
    if any(checks.get(key) not in ('pass','fail') for key in required):return None
    if any(checks.get(key)!='pass' for key in ('decode','video_audio','api_duration','api_size')):return None
    if all(checks.get(key)=='pass' for key in ('api_codec','api_frame_rate','api_dimensions')):return None
    info=report.get('observed',{});width=info.get('width');height=info.get('height');fps=info.get('frame_rate')
    if not (type(width) is int and type(height) is int and width>0 and height>0 and isinstance(fps,(int,float)) and math.isfinite(fps) and fps>0):return None
    aspect=info.get('display_aspect_ratio')
    if info.get('rotation_degrees') not in (0,None) or not isinstance(aspect,(int,float)) or abs(aspect-width/height)>0.002:return None
    filters=[]
    if checks['api_dimensions']=='fail':
        factor=min(4096/max(width,height),max(1,360/min(width,height)))
        scaled_width=max(2,min(4096,int(width*factor)//2*2));scaled_height=max(2,min(4096,int(height*factor)//2*2))
        filters.append(f'scale={scaled_width}:{scaled_height}')
        filters.append(f'pad={max(360,scaled_width)}:{max(360,scaled_height)}:(ow-iw)/2:(oh-ih)/2')
    elif width%2 or height%2:
        filters.append('pad=ceil(iw/2)*2:ceil(ih/2)*2')
    if checks['api_frame_rate']=='fail':filters.append('fps=24' if fps<23 else 'fps=60')
    return filters


def get(publication_id):
    initialize()
    with connect() as db:
        row=db.execute('SELECT source_hash,artifact_hash,state,report,created_at,updated_at FROM manual_video_derivatives WHERE publication_id=?',(publication_id,)).fetchone()
    if not row:return None
    value=dict(row);value['report']=json.loads(value['report']) if value['report'] else None
    return value


def recover():
    initialize()
    with connect() as db:db.execute("UPDATE manual_video_derivatives SET state='failed',updated_at=? WHERE state='working'",(now(),))


def prepare(publication_id,report):
    """Create one derivative only for known repairable failures; never overwrite."""
    from audio_production import probe
    from media_tools import resolve_media_tool
    filters=_plan(report)
    if filters is None:return None
    initialize()
    with connect() as db:
        row=db.execute('SELECT channel_id,project_id,artifact_path,artifact_hash,platform,state FROM publications WHERE id=?',(publication_id,)).fetchone()
    if not row or row['platform']!='tiktok' or row['state']!='manual_action_required' or report.get('artifact_hash')!=row['artifact_hash']:return None
    root=project_path(row['channel_id'],row['project_id']).resolve()
    source=media_path(root,row['artifact_path'])
    if not secrets.compare_digest(publishing_media.digest_file(source),row['artifact_hash']):raise ValueError('Source integrity changed')
    folder=(root/'publishing'/'derivatives').resolve()
    if not folder.is_relative_to(root):raise ValueError('Invalid derivative location')
    folder.mkdir(parents=True,exist_ok=True)
    target=folder/(uuid.uuid4().hex+'.mp4');relative=target.relative_to(root).as_posix();stamp=now()
    with connect() as db:
        changed=db.execute("INSERT OR IGNORE INTO manual_video_derivatives VALUES(?,?,?,NULL,'working',NULL,?,?)",
                           (publication_id,row['artifact_hash'],relative,stamp,stamp)).rowcount
    if not changed:return get(publication_id)
    try:
        cmd=[resolve_media_tool('ffmpeg'),'-nostdin','-v','error','-n','-i',str(source),'-map','0:v:0','-map','0:a:0',
             '-map_metadata','-1','-threads','2']
        if filters:cmd+=['-vf',','.join(filters)]
        cmd+=['-c:v','libx264','-preset','medium','-crf','20','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-movflags','+faststart',str(target)]
        subprocess.run(cmd,check=True,capture_output=True,timeout=600)
        info=probe(target)
        subprocess.run([resolve_media_tool('ffmpeg'),'-nostdin','-v','error','-i',str(target),'-map','0:v:0','-map','0:a:0','-f','null','-'],
                       check=True,capture_output=True,timeout=600)
        if not secrets.compare_digest(publishing_media.digest_file(source),row['artifact_hash']):raise ValueError('Source integrity changed')
        digest=publishing_media.digest_file(target);result=publishing_media.evaluate('tiktok',info,target.stat().st_size,'pass')
        original_duration=report['observed'].get('duration_seconds');copy_duration=result['observed'].get('duration_seconds')
        original_fps=report['observed'].get('frame_rate')
        if (not isinstance(original_duration,(int,float)) or not isinstance(copy_duration,(int,float))
            or abs(original_duration-copy_duration)>max(0.15,2/original_fps)):
            raise ValueError('Derivative duration changed')
        statuses={check['code']:check['status'] for check in result['checks']}
        if any(statuses.get(key)!='pass' for key in ('decode','video_audio','api_container','api_codec','api_frame_rate','api_dimensions','api_duration','api_size')):
            raise ValueError('Derivative requires review')
        result['artifact_hash']=digest;result['source_hash']=row['artifact_hash']
        with connect() as db:
            db.execute("UPDATE manual_video_derivatives SET state='ready',artifact_hash=?,report=?,updated_at=? WHERE publication_id=? AND state='working'",
                (digest,json.dumps(result,ensure_ascii=False),now(),publication_id))
    except Exception:
        with connect() as db:db.execute("UPDATE manual_video_derivatives SET state='failed',updated_at=? WHERE publication_id=? AND state='working'",(now(),publication_id))
    return get(publication_id)


def verified_path(publication_id):
    initialize()
    with connect() as db:
        row=db.execute('''SELECT d.*,p.channel_id,p.project_id,p.artifact_path,p.artifact_hash AS current_source FROM manual_video_derivatives d
            JOIN publications p ON p.id=d.publication_id WHERE d.publication_id=?''',(publication_id,)).fetchone()
    if not row or row['state']!='ready' or row['source_hash']!=row['current_source']:raise ValueError('Derivative unavailable')
    root=project_path(row['channel_id'],row['project_id'])
    source=media_path(root,row['artifact_path'])
    if not secrets.compare_digest(publishing_media.digest_file(source),row['source_hash']):raise ValueError('Source integrity changed')
    path=media_path(root,row['relative_path'])
    if not row['artifact_hash'] or not secrets.compare_digest(publishing_media.digest_file(path),row['artifact_hash']):raise ValueError('Derivative integrity changed')
    return path
