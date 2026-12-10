from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from backend.config import ORIGINS
from backend.jobs import Manager
from backend.routes.api import router
from backend.routes.publishing import router as publishing_router
from backend.routes.integrations import router as integrations_router
from backend.routes.tiktok_callback import router as tiktok_callback_router
from backend.publishing import PreparationManager
from backend.notifications import NotificationManager
from backend.publishing_agent import AgentManager
from backend.youtube_upload_state import recover as recover_youtube_uploads
from backend.tiktok_upload_service import recover as recover_tiktok_uploads
from backend.publishing_scheduler import SchedulerManager
from backend.youtube_status_monitor import StatusMonitor
from backend.facebook_reels import recover as recover_facebook_reels
from backend.facebook_status_monitor import FacebookStatusMonitor
from backend.facebook_connection_monitor import FacebookConnectionMonitor
from backend.manual_reminders import ReminderManager
from backend.manual_media import ManualMediaManager
from backend.youtube_automatic import AutomaticManager
from backend.facebook_automatic import FacebookAutomaticManager
from backend.publishing_metrics import MetricsRetentionManager
from backend.telegram_publication import TelegramPublicationManager

def acquire_instance():
    from backend.config import DATABASE
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    handle = open(str(DATABASE) + '.lock', 'a+b')
    handle.seek(0)
    if __import__('os').name == 'nt':
        import msvcrt
        try: msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError: handle.close(); raise RuntimeError('Another backend is already running')
    else:
        import fcntl
        try: fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError: handle.close(); raise RuntimeError('Another backend is already running')
    return handle

@asynccontextmanager
async def lifespan(app):
    instance = acquire_instance()
    manager = Manager(); manager.start()
    recover_youtube_uploads()
    recover_facebook_reels()
    recover_tiktok_uploads()
    preparation = PreparationManager(); preparation.start()
    notifications = NotificationManager(); notifications.start()
    agent = AgentManager(); agent.start()
    scheduler = SchedulerManager(); scheduler.start()
    status_monitor = StatusMonitor(); status_monitor.start()
    facebook_monitor = FacebookStatusMonitor(); facebook_monitor.start()
    facebook_connection_monitor = FacebookConnectionMonitor(); facebook_connection_monitor.start()
    reminders = ReminderManager(); reminders.start()
    manual_media = ManualMediaManager(); manual_media.start()
    automatic = AutomaticManager(); automatic.start()
    facebook_automatic = FacebookAutomaticManager(); facebook_automatic.start()
    metrics_retention = MetricsRetentionManager(); metrics_retention.start()
    telegram_publication = TelegramPublicationManager(); telegram_publication.start()
    try: yield
    finally: telegram_publication.close(); metrics_retention.close(); facebook_automatic.close(); automatic.close(); manual_media.close(); reminders.close(); facebook_connection_monitor.close(); facebook_monitor.close(); status_monitor.close(); scheduler.close(); agent.close(); notifications.close(); preparation.close(); manager.close(); instance.close()

app = FastAPI(title='Local AI Video Factory', version='1.0.0', lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=['GET', 'POST', 'PUT'], allow_headers=['Content-Type', 'Range'])

@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # Invalid input can contain credentials; never echo the submitted values.
    return JSONResponse(status_code=422, content={'detail': [
        {'loc': error['loc'], 'msg': error['msg'], 'type': error['type']}
        for error in exc.errors()
    ]})

@app.middleware('http')
async def local_only(request: Request, call_next):
    if request.client and request.client.host not in ('127.0.0.1', '::1', 'testclient'):
        return JSONResponse({'detail': 'Local clients only'}, status_code=403)
    origin = request.headers.get('origin')
    if origin and origin not in ORIGINS:
        return JSONResponse({'detail': 'Origin not allowed'}, status_code=403)
    if request.headers.get('host', '').split(':')[0] not in ('localhost', '127.0.0.1', '[', 'testserver'):
        return JSONResponse({'detail': 'Host not allowed'}, status_code=403)
    return await call_next(request)

app.include_router(router)
app.include_router(publishing_router)
app.include_router(integrations_router)
app.include_router(tiktok_callback_router)
