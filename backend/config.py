import os
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = ROOT / 'proyectos'
DATABASE = Path(os.environ.get('VIDEO_FACTORY_JOBS_DB', ROOT / 'backend' / 'jobs.sqlite3'))
ORIGINS = [x.strip() for x in os.environ.get('VIDEO_FACTORY_FRONTEND_ORIGINS', 'http://localhost:4200,http://127.0.0.1:4200').split(',') if x.strip()]
if any(urlsplit(x).scheme not in ('http', 'https') or urlsplit(x).hostname not in ('localhost', '127.0.0.1', '::1') or urlsplit(x).username or urlsplit(x).password or urlsplit(x).path not in ('', '/') for x in ORIGINS):
    raise ValueError('Frontend origins must be explicit localhost origins')
