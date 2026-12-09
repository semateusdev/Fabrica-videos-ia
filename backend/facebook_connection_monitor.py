'''Lightweight periodic validation for directly connected Facebook Pages.'''
import threading
from datetime import datetime,timedelta,timezone

from backend import facebook_auth,notifications,publishing_policy as policy
from backend.events import now
from backend.persistence import connect

INITIAL_DELAY=timedelta(minutes=10)
MAX_FAILURES=3


def initialize():
    facebook_auth.initialize();notifications.initialize()
    with connect() as db:
        db.execute("UPDATE facebook_pages SET next_check_at=? WHERE connection_method='page_token' "
                   "AND state!='disconnected' AND next_check_at IS NULL",
                   ((datetime.now(timezone.utc)+INITIAL_DELAY).isoformat(),))


def _alert(page,failures):
    state=page['state']
    if state=='expired':
        return 'token_expired','El token de página expiró. Reemplázalo antes de publicar.'
    if state=='invalid':
        return 'token_invalid','El token de página ya no es válido. Reemplázalo o desconecta la página.'
    if state=='limited' or not page['publishing_ready']:
        return 'publishing_unavailable','Faltan permisos o la capacidad de publicación. Verifica el token y la tarea de la página.'
    if page['data_access_expiration']=='expired':
        return 'data_access_expired','El acceso a datos de Meta expiró. Reemplaza el token.'
    if page['data_access_expiration']=='expiring':
        return 'data_access_expiring',f'El acceso a datos vence pronto: {page["data_access_expires_at"]}.'
    if page['token_expiration']=='expiring':
        return 'token_expiring',f'El token de página vence pronto: {page["token_expires_at"]}.'
    if failures>=MAX_FAILURES and page['last_check_error']=='temporary_api_error':
        return 'validation_unavailable','Meta no respondió durante varias comprobaciones. Revisa la conexión y el token.'
    return None


def _status(page_id):
    result=facebook_auth.status()
    return next((page for page in result['pages'] if page['page_id']==page_id),None)


@policy.serialize_operation
def process_one(current=None):
    initialize();current=current or datetime.now(timezone.utc)
    if current.utcoffset() is None:raise ValueError('A timezone-aware timestamp is required')
    current=current.astimezone(timezone.utc)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute("SELECT page_id FROM facebook_pages WHERE connection_method='page_token' "
                       "AND state!='disconnected' AND (next_check_at IS NULL OR next_check_at<=?) "
                       "ORDER BY next_check_at,page_id LIMIT 1",(current.isoformat(),)).fetchone()
        if not row:return False
        page_id=row['page_id']
    try:
        facebook_auth.validate(page_id)
    except facebook_auth.FacebookError:
        pass
    page=_status(page_id)
    if not page:return True
    alert=_alert(page,page['check_failures'])
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if alert:
            reason,message=alert
            expiry=page['token_expires_at'] if reason.startswith('token_') else (
                page['data_access_expires_at'] if reason.startswith('data_access_') else None)
            base=f'facebook-connection:{page_id}:{reason}:{expiry or ""}'
            previous=page['connection_alert'] or ''
            key=previous if previous.startswith(base) else f'{base}:{int(current.timestamp())}'
            if page['connection_alert']!=key:
                notifications.add_integration_alert(db,'facebook',page_id,page['page_name'],'connection_attention',
                    message,key)
                db.execute('UPDATE facebook_pages SET connection_alert=? WHERE page_id=?',(key,page_id))
            if page['last_check_error']=='temporary_api_error':
                retry=(current+timedelta(hours=1)).isoformat()
                db.execute('UPDATE facebook_pages SET next_check_at=? WHERE page_id=?',(retry,page_id))
        else:
            db.execute('UPDATE facebook_pages SET connection_alert=NULL WHERE page_id=?',(page_id,))
    return True


class FacebookConnectionMonitor:
    def __init__(self):self.stop=threading.Event()
    def start(self):
        initialize();self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
    def run(self):
        while not self.stop.wait(60):
            try:process_one()
            except Exception:self.stop.wait(300)
    def close(self):
        self.stop.set();self.thread.join(timeout=30)
