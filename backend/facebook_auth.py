"""Official Meta Page authorization, direct Page token validation and status.

The OAuth code flow requires a user-provided HTTPS callback. The direct token
flow never needs a callback or public backend: it verifies an existing Page
access token with /me and /debug_token, then stores it with Windows DPAPI.
Tokens are write-only and are never returned by the API or written to logs.
"""
import json
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import requests
from backend import credential_vault
from backend.events import now
from backend.persistence import connect
from backend.publishing_policy import serialize_operation

VERSION='v27.0'
GRAPH=f'https://graph.facebook.com/{VERSION}'
SCOPES=('pages_show_list','pages_read_engagement','pages_manage_posts')
EXPIRING_WINDOW=timedelta(days=7)
_lock=threading.RLock()
_flow=None


class FacebookError(ValueError):
    def __init__(self,message='Meta request failed',reason='meta_error',temporary=False):
        super().__init__(message)
        self.reason=reason
        self.temporary=temporary


def initialize():
    with connect() as db:
        db.executescript('''CREATE TABLE IF NOT EXISTS facebook_app (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1),revision INTEGER NOT NULL,
            app_id BLOB NOT NULL,app_secret BLOB NOT NULL,redirect_uri TEXT NOT NULL,updated_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS facebook_page_apps (
            app_id TEXT PRIMARY KEY,app_secret_cipher BLOB NOT NULL,updated_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS facebook_pages (
            page_id TEXT PRIMARY KEY,page_name TEXT NOT NULL,app_revision INTEGER NOT NULL,
            token_cipher BLOB,scopes TEXT NOT NULL,tasks TEXT NOT NULL,state TEXT NOT NULL,verified_at TEXT NOT NULL,
            user_token_cipher BLOB,connection_method TEXT NOT NULL DEFAULT 'oauth',app_id TEXT,
            application_name TEXT,token_type TEXT,token_expires_at INTEGER,data_access_expires_at INTEGER,
            permission_state TEXT NOT NULL DEFAULT 'unknown',publishing_ready INTEGER NOT NULL DEFAULT 0,
            last_checked_at TEXT,last_check_error TEXT,next_check_at TEXT,
            check_failures INTEGER NOT NULL DEFAULT 0,connection_alert TEXT);''')
        columns={row['name'] for row in db.execute('PRAGMA table_info(facebook_pages)')}
        for name,declaration in (
            ('connection_method',"TEXT NOT NULL DEFAULT 'oauth'"),('app_id','TEXT'),('application_name','TEXT'),
            ('token_type','TEXT'),('token_expires_at','INTEGER'),('data_access_expires_at','INTEGER'),
            ('permission_state',"TEXT NOT NULL DEFAULT 'unknown'"),('publishing_ready','INTEGER NOT NULL DEFAULT 0'),
            ('last_checked_at','TEXT'),('last_check_error','TEXT'),('next_check_at','TEXT'),
            ('check_failures','INTEGER NOT NULL DEFAULT 0'),('connection_alert','TEXT')):
            if name not in columns:
                db.execute(f'ALTER TABLE facebook_pages ADD COLUMN {name} {declaration}')
        db.execute("UPDATE facebook_pages SET connection_method='oauth' WHERE connection_method IS NULL")
        db.execute("""UPDATE facebook_pages SET state='limited',publishing_ready=0
            WHERE connection_method='oauth' AND state='connected' AND user_token_cipher IS NULL""")
        db.execute("""UPDATE facebook_pages SET publishing_ready=1
            WHERE connection_method='oauth' AND state='connected' AND token_cipher IS NOT NULL
            AND user_token_cipher IS NOT NULL""")


def _redirect(value):
    try:
        p=urlsplit(value)
        if (p.scheme!='https' or not p.hostname or p.username or p.password or p.query or p.fragment
            or p.port not in (None,443) or p.hostname in ('localhost','127.0.0.1','::1')
            or len(value)>2048): raise ValueError()
        return urlunsplit(('https',p.netloc,p.path or '/', '', ''))
    except ValueError: raise FacebookError('An existing HTTPS callback URL is required','invalid_callback') from None


def _valid_app_id(value):
    return isinstance(value,str) and bool(re.fullmatch(r'[0-9]{5,32}',value))


def _valid_app_secret(value):
    return isinstance(value,str) and bool(re.fullmatch(r'[A-Za-z0-9_-]{12,256}',value))


def _valid_token(value):
    return isinstance(value,str) and bool(re.fullmatch(r'[A-Za-z0-9._|~+/=-]{12,4096}',value))


def _encrypt_app(app_id,app_secret):
    if not _valid_app_id(app_id) or not _valid_app_secret(app_secret):
        raise FacebookError('Invalid Meta application credentials','invalid_app_credentials')
    return credential_vault.protect(app_id),credential_vault.protect(app_secret)


@serialize_operation
def configure(app_id,app_secret,redirect_uri):
    global _flow
    encrypted_id,encrypted_secret=_encrypt_app(app_id,app_secret)
    redirect_uri=_redirect(redirect_uri)
    initialize()
    with _lock,connect() as db:
        db.execute('BEGIN IMMEDIATE')
        old=db.execute('SELECT revision FROM facebook_app WHERE singleton=1').fetchone()
        revision=(old['revision'] if old else 0)+1
        db.execute('''INSERT INTO facebook_app VALUES(1,?,?,?,?,?) ON CONFLICT(singleton) DO UPDATE SET
            revision=excluded.revision,app_id=excluded.app_id,app_secret=excluded.app_secret,
            redirect_uri=excluded.redirect_uri,updated_at=excluded.updated_at''',(revision,encrypted_id,encrypted_secret,redirect_uri,now()))
        db.execute("""UPDATE facebook_pages SET token_cipher=NULL,user_token_cipher=NULL,state='disconnected',
            publishing_ready=0,last_check_error=NULL,connection_alert=NULL WHERE connection_method='oauth'""")
        _flow=None
    return {'configured':True,'revision':revision,'redirect_uri':redirect_uri}


def _iso_timestamp(value):
    if type(value) is not int or value<=0: return None
    try:return datetime.fromtimestamp(value,timezone.utc).isoformat()
    except (OSError,OverflowError,ValueError): return None


def _expiration_state(value,current=None):
    if type(value) is not int or value<=0:return 'unknown'
    current=current or datetime.now(timezone.utc)
    instant=datetime.fromtimestamp(value,timezone.utc)
    if instant<=current:return 'expired'
    if instant<=current+EXPIRING_WINDOW:return 'expiring'
    return 'valid'


def _page_dict(row):
    item=dict(row)
    for key in ('scopes','tasks'):
        try:item[key]=json.loads(item[key])
        except (TypeError,ValueError):item[key]=[]
    item['publishing_ready']=bool(item['publishing_ready'])
    item['has_page_token']=bool(item.get('has_page_token'))
    item.pop('token_cipher',None);item.pop('user_token_cipher',None)
    item['token_expires_at']=_iso_timestamp(item.get('_token_expires_epoch'))
    item['data_access_expires_at']=_iso_timestamp(item.get('_data_access_expires_epoch'))
    item['token_expiration']=_expiration_state(item.get('_token_expires_epoch'))
    item['data_access_expiration']=_expiration_state(item.get('_data_access_expires_epoch'))
    item.pop('_token_expires_epoch',None);item.pop('_data_access_expires_epoch',None)
    return item


def status():
    initialize()
    with connect() as db:
        app=db.execute('SELECT revision,redirect_uri FROM facebook_app WHERE singleton=1').fetchone()
        apps=[row['app_id'] for row in db.execute('SELECT app_id FROM facebook_page_apps ORDER BY app_id').fetchall()]
        rows=db.execute('''SELECT page_id,page_name,app_revision,scopes,tasks,state,verified_at,connection_method,
            app_id,application_name,token_type,token_expires_at AS _token_expires_epoch,
            data_access_expires_at AS _data_access_expires_epoch,permission_state,publishing_ready,
            last_checked_at,last_check_error,next_check_at,check_failures,connection_alert,
            token_cipher IS NOT NULL AS has_page_token FROM facebook_pages ORDER BY page_name,page_id''').fetchall()
    pages=[_page_dict(row) for row in rows]
    return {'configured':bool(app) or bool(apps),'revision':app['revision'] if app else 0,
            'redirect_uri':app['redirect_uri'] if app else None,
            'oauth_configured':bool(app),'direct_app_ids':apps,'pages':pages}


def _graph_reason(error):
    if not isinstance(error,dict):return 'meta_error',False
    code=error.get('code');subcode=error.get('error_subcode')
    if code==190:
        return ('token_expired' if subcode==463 else 'token_invalid'),False
    if code in (10,200,294) or subcode in (458,459,460,463,464,467,492):
        return ('token_expired' if subcode==463 else ('token_invalid' if subcode in (458,459,460,464,467,492) else 'permissions_revoked')),False
    if code in (1,2,4,17,32,341,613) or (isinstance(code,int) and code>=500):
        return 'temporary_api_error',True
    return 'meta_error',False


def _response_error(response):
    try:value=response.json()
    except ValueError:return 'meta_error',False
    return _graph_reason(value.get('error') if isinstance(value,dict) else None)


def _get(path,params=None,token=None):
    try:
        response=requests.get(GRAPH+path,params=params,headers={'Authorization':'Bearer '+token} if token else {},
                              timeout=(5,20),allow_redirects=False)
        if response.status_code!=200:
            reason,temporary=_response_error(response)
            raise FacebookError('Meta could not verify this request',reason,temporary)
        value=response.json()
        if not isinstance(value,dict): raise FacebookError('Invalid Meta response','meta_error')
        if 'error' in value:
            reason,temporary=_graph_reason(value.get('error'))
            raise FacebookError('Meta rejected this request',reason,temporary)
        return value
    except FacebookError:raise
    except (requests.RequestException,ValueError): raise FacebookError('Meta request failed','temporary_api_error',True) from None


def _debug(token,app_id,secret,expected_type):
    data=_get('/debug_token',{'input_token':token},app_id+'|'+secret).get('data')
    if not isinstance(data,dict) or data.get('is_valid') is not True:
        reason='token_invalid'
        if isinstance(data,dict):reason,_=_graph_reason(data.get('error'))
        raise FacebookError('Meta token identity or permissions could not be verified',reason)
    if str(data.get('app_id'))!=app_id:
        raise FacebookError('Meta token belongs to another application','app_mismatch')
    if data.get('type')!=expected_type:
        reason='user_token_not_page' if expected_type=='PAGE' else 'token_type_mismatch'
        raise FacebookError('Meta token type did not match',reason)
    if not isinstance(data.get('scopes'),list) or any(not isinstance(scope,str) for scope in data['scopes']):
        raise FacebookError('Meta token permissions could not be verified','permissions_unknown')
    return data


def _covers(info,page_id):
    granular=info.get('granular_scopes',[])
    if granular is None:return True
    if not isinstance(granular,list):return False
    for entry in granular:
        if not isinstance(entry,dict):return False
        if entry.get('scope') in SCOPES and 'target_ids' in entry:
            targets=entry['target_ids']
            if not isinstance(targets,list) or page_id not in {str(target) for target in targets}:return False
    return True


def _can_create(tasks):
    return bool({'CREATE_CONTENT','PROFILE_PLUS_CREATE_CONTENT'}.intersection(tasks))


def _permission_state(scopes,info,page_id):
    missing=set(SCOPES)-set(scopes)
    if missing:return 'revoked'
    if not _covers(info,page_id):return 'restricted'
    return 'granted'


def _discover_pages(user_token):
    pages=_get('/me/accounts',{'fields':'id,name,access_token,tasks','limit':100},user_token)
    paging=pages.get('paging',{})
    if not isinstance(pages.get('data'),list) or not isinstance(paging,dict) or paging.get('next'):
        raise FacebookError('Page discovery requires review','page_discovery_incomplete')
    return pages['data']


def _known_app_rows():
    with connect() as db:
        direct=[(row['app_id'],credential_vault.unprotect(row['app_secret_cipher']),'direct')
            for row in db.execute('SELECT app_id,app_secret_cipher FROM facebook_page_apps ORDER BY app_id')]
        oauth=db.execute('SELECT app_id,app_secret FROM facebook_app WHERE singleton=1').fetchone()
    if oauth:
        value=(credential_vault.unprotect(oauth['app_id']),credential_vault.unprotect(oauth['app_secret']),'oauth')
        if value[0] not in {item[0] for item in direct}:direct.append(value)
    return direct


def _resolve_app_credentials(supplied_id,supplied_secret,existing_page_app):
    if supplied_id or supplied_secret:
        if not supplied_id or not supplied_secret:
            raise FacebookError('Provide both Meta App ID and App Secret or neither','incomplete_app_credentials')
        _encrypt_app(supplied_id,supplied_secret)
        return supplied_id,supplied_secret,'supplied'
    known=_known_app_rows()
    if existing_page_app:
        for app_id,secret,source in known:
            if app_id==existing_page_app:return app_id,secret,source
    if len(known)==1:return known[0]
    if not known:raise FacebookError('Meta App credentials are required to debug this token','app_credentials_required')
    raise FacebookError('Multiple Meta applications are stored; provide the App ID and Secret','ambiguous_app_credentials')


def _store_direct_app(app_id,secret):
    cipher=credential_vault.protect(secret)
    with connect() as db:
        db.execute('''INSERT INTO facebook_page_apps VALUES(?,?,?) ON CONFLICT(app_id) DO UPDATE SET
            app_secret_cipher=excluded.app_secret_cipher,updated_at=excluded.updated_at''',(app_id,cipher,now()))


def _direct_page_info(token,expected_page_id=None,supplied_app_id=None,supplied_app_secret=None):
    if not _valid_token(token):raise FacebookError('Invalid Page access token','invalid_token')
    identity=_get('/me',{'fields':'id,name'},token)
    page_id,page_name=identity.get('id'),identity.get('name')
    if (not isinstance(page_id,str) or not re.fullmatch(r'[0-9]{1,32}',page_id)
        or not isinstance(page_name,str) or not page_name.strip()):
        raise FacebookError('Meta did not return a Page identity','page_identity_missing')
    if expected_page_id and page_id!=expected_page_id:
        raise FacebookError('The token represents a different Page','wrong_page')
    with connect() as db:
        row=db.execute("SELECT app_id FROM facebook_pages WHERE page_id=? AND connection_method='page_token'",(page_id,)).fetchone()
    existing_app=row['app_id'] if row else None
    app_id,secret,source=_resolve_app_credentials(supplied_app_id,supplied_app_secret,existing_app)
    data=_debug(token,app_id,secret,'PAGE')
    if str(data.get('profile_id'))!=page_id:
        raise FacebookError('The token identity is not the intended Page','page_identity_mismatch')
    expires=data.get('expires_at');data_expires=data.get('data_access_expires_at')
    if expires is not None and type(expires) is not int:
        raise FacebookError('Meta token expiration could not be verified','token_expiration_unknown')
    if data_expires is not None and type(data_expires) is not int:
        raise FacebookError('Meta data access expiration could not be verified','data_access_expiration_unknown')
    current=datetime.now(timezone.utc)
    if _expiration_state(expires,current)=='expired':
        raise FacebookError('The Page access token has expired','token_expired')
    if _expiration_state(data_expires,current)=='expired':
        raise FacebookError('Meta data access has expired','data_access_expired')
    scopes=sorted(set(data['scopes']))
    permission_state=_permission_state(scopes,data,page_id)
    application=data.get('application')
    application_name=application.get('name') if isinstance(application,dict) and isinstance(application.get('name'),str) else None
    return {'page_id':page_id,'page_name':page_name[:200],'app_id':app_id,'app_secret':secret,
            'app_source':source,'application_name':application_name[:200] if application_name else None,
            'scopes':scopes,'tasks':[],'permission_state':permission_state,'token_type':'PAGE',
            'token_expires_at':expires if type(expires) is int and expires>0 else None,
            'data_access_expires_at':data_expires if type(data_expires) is int and data_expires>0 else None,
            'publishing_ready':permission_state=='granted'}


@serialize_operation
def connect_page_token(token,app_id=None,app_secret=None,expected_page_id=None):
    """Verify and store a direct Page token; no redirect URI is involved."""
    initialize()
    info=_direct_page_info(token,expected_page_id,app_id,app_secret)
    _store_direct_app(info['app_id'],info['app_secret'])
    cipher=credential_vault.protect(token)
    stamp=now()
    next_check=(datetime.now(timezone.utc)+timedelta(hours=6)).isoformat()
    state='connected' if info['publishing_ready'] else 'limited'
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('''INSERT INTO facebook_pages(page_id,page_name,app_revision,token_cipher,scopes,tasks,state,
            verified_at,user_token_cipher,connection_method,app_id,application_name,token_type,token_expires_at,
            data_access_expires_at,permission_state,publishing_ready,last_checked_at,last_check_error,next_check_at,
            check_failures,connection_alert)
            VALUES(?,?,0,?,?,?,?,?,NULL,'page_token',?,?,?,?,?,?,?,?,NULL,?,0,NULL)
            ON CONFLICT(page_id) DO UPDATE SET page_name=excluded.page_name,app_revision=0,
            token_cipher=excluded.token_cipher,scopes=excluded.scopes,tasks=excluded.tasks,state=excluded.state,
            verified_at=excluded.verified_at,user_token_cipher=NULL,connection_method='page_token',app_id=excluded.app_id,
            application_name=excluded.application_name,token_type='PAGE',token_expires_at=excluded.token_expires_at,
            data_access_expires_at=excluded.data_access_expires_at,permission_state=excluded.permission_state,
            publishing_ready=excluded.publishing_ready,last_checked_at=excluded.last_checked_at,
            last_check_error=NULL,next_check_at=excluded.next_check_at,check_failures=0,connection_alert=NULL''',
            (info['page_id'],info['page_name'],cipher,json.dumps(info['scopes']),json.dumps(info['tasks']),state,
             stamp,info['app_id'],info['application_name'],info['token_type'],info['token_expires_at'],
             info['data_access_expires_at'],info['permission_state'],int(info['publishing_ready']),stamp,next_check))
    return status()


def _next_check(state):
    delay={'invalid':timedelta(hours=12),'expired':timedelta(hours=12),'limited':timedelta(hours=12)}.get(state,timedelta(hours=6))
    return (datetime.now(timezone.utc)+delay).isoformat()


def _update_direct_failure(page_id,error):
    state={'token_expired':'expired','data_access_expired':'expired','permissions_revoked':'limited',
           'permissions_unknown':'limited'}.get(error.reason,'invalid')
    stamp=now()
    with connect() as db:
        if error.temporary:
            db.execute('''UPDATE facebook_pages SET last_checked_at=?,last_check_error=?,check_failures=check_failures+1,
                next_check_at=? WHERE page_id=?''',(stamp,error.reason,_next_check('connected'),page_id))
        else:
            db.execute('''UPDATE facebook_pages SET state=?,publishing_ready=0,last_checked_at=?,last_check_error=?,
                next_check_at=? WHERE page_id=?''',(state,stamp,error.reason,_next_check(state),page_id))


@serialize_operation
def validate(page_id):
    initialize()
    with connect() as db:
        row=db.execute('''SELECT p.*,a.app_id AS oauth_app_id,a.app_secret AS oauth_app_secret,
            a.revision AS current_revision FROM facebook_pages p
            LEFT JOIN facebook_app a ON a.singleton=1 WHERE p.page_id=?''',(page_id,)).fetchone()
    if not row or not row['token_cipher'] or row['state']=='disconnected':
        raise FacebookError('Page authorization is unavailable','authorization_unavailable')
    if row['connection_method']=='page_token':
        token=credential_vault.unprotect(row['token_cipher'])
        with connect() as db:
            app=db.execute('SELECT app_secret_cipher FROM facebook_page_apps WHERE app_id=?',(row['app_id'],)).fetchone()
        secret=None
        if app:secret=credential_vault.unprotect(app['app_secret_cipher'])
        elif row['oauth_app_id'] and credential_vault.unprotect(row['oauth_app_id'])==row['app_id']:
            secret=credential_vault.unprotect(row['oauth_app_secret'])
        try:
            if not secret:raise FacebookError('Meta App credentials are unavailable','app_credentials_required')
            info=_direct_page_info(token,page_id,row['app_id'],secret)
        except FacebookError as error:
            _update_direct_failure(page_id,error)
            raise
        stamp=now();state='connected' if info['publishing_ready'] else 'limited'
        with connect() as db:
            db.execute('''UPDATE facebook_pages SET page_name=?,token_cipher=?,scopes=?,tasks=?,state=?,verified_at=?,
                app_id=?,application_name=?,token_type='PAGE',token_expires_at=?,data_access_expires_at=?,
                permission_state=?,publishing_ready=?,last_checked_at=?,last_check_error=NULL,next_check_at=?,
                check_failures=0 WHERE page_id=?''',
                (info['page_name'],credential_vault.protect(token),json.dumps(info['scopes']),json.dumps(info['tasks']),
                 state,stamp,info['app_id'],info['application_name'],info['token_expires_at'],info['data_access_expires_at'],
                 info['permission_state'],int(info['publishing_ready']),stamp,_next_check(state),page_id))
        return status()
    if not row['user_token_cipher'] or not row['oauth_app_id'] or row['app_revision']!=row['current_revision']:
        raise FacebookError('Page authorization is unavailable','authorization_unavailable')
    app_id=credential_vault.unprotect(row['oauth_app_id']);secret=credential_vault.unprotect(row['oauth_app_secret'])
    user_token=credential_vault.unprotect(row['user_token_cipher'])
    try:
        user=_debug(user_token,app_id,secret,'USER')
        if not set(SCOPES).issubset(user['scopes']) or not _covers(user,page_id):
            raise FacebookError('Page permissions changed','permissions_revoked')
        pages=_discover_pages(user_token)
        matches=[p for p in pages if isinstance(p,dict) and p.get('id')==page_id]
        if len(matches)!=1: raise FacebookError('Page access changed','page_access_changed')
        page=matches[0];token=page.get('access_token');tasks=page.get('tasks');name=page.get('name')
        if (not isinstance(token,str) or not token or not isinstance(tasks,list)
            or any(not isinstance(task,str) for task in tasks) or not _can_create(tasks)
            or not isinstance(name,str) or not name): raise FacebookError('Page task or identity changed','page_task_changed')
        info=_debug(token,app_id,secret,'PAGE');identity=_get('/'+page_id,{'fields':'id,name'},token)
        if str(info.get('profile_id',''))!=page_id or identity.get('id')!=page_id:
            raise FacebookError('Meta Page identity did not match','page_identity_mismatch')
    except FacebookError as error:
        with connect() as db:
            db.execute('''UPDATE facebook_pages SET state='limited',publishing_ready=0,last_checked_at=?,
                last_check_error=?,next_check_at=? WHERE page_id=?''',(now(),error.reason,_next_check('limited'),page_id))
        raise
    scopes=sorted(set(info['scopes']));permission_state=_permission_state(scopes,info,page_id)
    state='connected' if set(SCOPES).issubset(scopes) and _covers(info,page_id) and _can_create(tasks) else 'limited'
    if permission_state!='granted':state='limited'
    stamp=now()
    with connect() as db:
        db.execute('''UPDATE facebook_pages SET page_name=?,token_cipher=?,scopes=?,tasks=?,state=?,verified_at=?,
            app_id=?,application_name=?,token_type='PAGE',token_expires_at=?,data_access_expires_at=?,
            permission_state=?,publishing_ready=?,last_checked_at=?,last_check_error=NULL,next_check_at=?,
            check_failures=0 WHERE page_id=?''',
            (name[:200],credential_vault.protect(token),json.dumps(scopes),json.dumps(tasks),state,stamp,app_id,
             None,info.get('expires_at') if type(info.get('expires_at')) is int and info.get('expires_at')>0 else None,
             info.get('data_access_expires_at') if type(info.get('data_access_expires_at')) is int and info.get('data_access_expires_at')>0 else None,
             permission_state,int(state=='connected'),stamp,_next_check(state),page_id))
    return status()


@serialize_operation
def begin():
    global _flow
    initialize()
    with _lock,connect() as db:
        row=db.execute('SELECT * FROM facebook_app WHERE singleton=1').fetchone()
        if not row: raise FacebookError('Meta application is not configured','application_not_configured')
        app_id=credential_vault.unprotect(row['app_id'])
        state=secrets.token_urlsafe(32)
        _flow={'state':state,'revision':row['revision'],'redirect_uri':row['redirect_uri'],'expires':time.monotonic()+600}
    url=f'https://www.facebook.com/{VERSION}/dialog/oauth?'+urlencode({'client_id':app_id,'redirect_uri':row['redirect_uri'],
        'state':state,'response_type':'code','scope':','.join(SCOPES)})
    return {'authorization_url':url,'expires_in':600}


@serialize_operation
def complete(callback_url):
    global _flow
    if not isinstance(callback_url,str) or len(callback_url)>8192: raise FacebookError('Invalid callback','invalid_callback')
    with _lock:
        flow=_flow;_flow=None
    if not flow or time.monotonic()>flow['expires']: raise FacebookError('Authorization expired; start again','authorization_expired')
    try:
        callback=urlsplit(callback_url);base=urlunsplit((callback.scheme,callback.netloc,callback.path or '/', '', ''))
        query=parse_qs(callback.query,strict_parsing=True)
        state=query.get('state',[]);code=query.get('code',[])
        if (base!=flow['redirect_uri'] or callback.fragment or len(state)!=1 or len(code)!=1
            or not secrets.compare_digest(state[0],flow['state']) or not 1<=len(code[0])<=4096): raise ValueError()
    except ValueError: raise FacebookError('Authorization callback did not match','callback_mismatch') from None
    initialize()
    with connect() as db: app=db.execute('SELECT * FROM facebook_app WHERE singleton=1').fetchone()
    if not app or app['revision']!=flow['revision']: raise FacebookError('Application configuration changed','application_changed')
    app_id=credential_vault.unprotect(app['app_id']);secret=credential_vault.unprotect(app['app_secret'])
    short=_get('/oauth/access_token',{'client_id':app_id,'client_secret':secret,'redirect_uri':flow['redirect_uri'],'code':code[0]}).get('access_token')
    if not isinstance(short,str) or not short: raise FacebookError('Meta did not return an access token','access_token_missing')
    long=_get('/oauth/access_token',{'grant_type':'fb_exchange_token','client_id':app_id,'client_secret':secret,'fb_exchange_token':short}).get('access_token')
    if not isinstance(long,str) or not long: raise FacebookError('Meta did not return a long-lived token','access_token_missing')
    user=_debug(long,app_id,secret,'USER')
    if not set(SCOPES).issubset(set(user['scopes'])): raise FacebookError('Required Page permissions were not granted','permissions_revoked')
    pages=_discover_pages(long)
    verified=[]
    for page in pages:
        if not isinstance(page,dict): raise FacebookError('Invalid Meta Page response','page_response_invalid')
        ident,name,token,tasks=page.get('id'),page.get('name'),page.get('access_token'),page.get('tasks')
        if (not isinstance(ident,str) or not re.fullmatch(r'[0-9]{1,32}',ident) or not isinstance(name,str)
            or not name or not isinstance(token,str) or not token or not isinstance(tasks,list)
            or any(not isinstance(task,str) for task in tasks)): raise FacebookError('Invalid Meta Page response','page_response_invalid')
        info=_debug(token,app_id,secret,'PAGE')
        if str(info.get('profile_id',''))!=ident: raise FacebookError('Meta Page identity did not match','page_identity_mismatch')
        identity=_get('/'+ident,{'fields':'id,name'},token)
        if identity.get('id')!=ident: raise FacebookError('Meta Page identity did not match','page_identity_mismatch')
        scopes=sorted(set(info['scopes']));permission_state=_permission_state(scopes,info,ident)
        state='connected' if set(SCOPES).issubset(scopes) and _covers(user,ident) and _covers(info,ident) and _can_create(tasks) else 'limited'
        if permission_state!='granted':state='limited'
        verified.append((ident,name[:200],credential_vault.protect(token),scopes,tasks,state,permission_state,
                         info.get('expires_at') if type(info.get('expires_at')) is int and info.get('expires_at')>0 else None,
                         info.get('data_access_expires_at') if type(info.get('data_access_expires_at')) is int and info.get('data_access_expires_at')>0 else None))
    if not verified: raise FacebookError('Meta returned no authorized Pages','page_discovery_empty')
    stamp=now()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        check=db.execute('SELECT revision FROM facebook_app WHERE singleton=1').fetchone()
        if not check or check['revision']!=flow['revision']: raise FacebookError('Application configuration changed','application_changed')
        for ident,name,cipher,scopes,tasks,state,permission_state,expires,data_expires in verified:
            db.execute('''INSERT INTO facebook_pages(page_id,page_name,app_revision,token_cipher,scopes,tasks,state,verified_at,
                user_token_cipher,connection_method,app_id,application_name,token_type,token_expires_at,data_access_expires_at,
                permission_state,publishing_ready,last_checked_at,last_check_error,next_check_at,check_failures,connection_alert)
                VALUES(?,?,?,?,?,?,?,?,?,'oauth',?,NULL,'PAGE',?,?,?,?,?,NULL,?,0,NULL)
                ON CONFLICT(page_id) DO UPDATE SET page_name=excluded.page_name,app_revision=excluded.app_revision,
                token_cipher=excluded.token_cipher,scopes=excluded.scopes,tasks=excluded.tasks,state=excluded.state,
                verified_at=excluded.verified_at,user_token_cipher=excluded.user_token_cipher,connection_method='oauth',
                app_id=excluded.app_id,application_name=NULL,token_type='PAGE',token_expires_at=excluded.token_expires_at,
                data_access_expires_at=excluded.data_access_expires_at,permission_state=excluded.permission_state,
                publishing_ready=excluded.publishing_ready,last_checked_at=excluded.last_checked_at,last_check_error=NULL,
                next_check_at=excluded.next_check_at,check_failures=0,connection_alert=NULL''',
                (ident,name,flow['revision'],cipher,json.dumps(scopes),json.dumps(tasks),state,stamp,
                 credential_vault.protect(long),app_id,expires,data_expires,permission_state,int(state=='connected'),stamp,
                 _next_check(state)))
    return status()


@serialize_operation
def disconnect(page_id):
    initialize()
    with connect() as db:
        if not db.execute('''UPDATE facebook_pages SET token_cipher=NULL,user_token_cipher=NULL,state='disconnected',
            publishing_ready=0,token_expires_at=NULL,data_access_expires_at=NULL,last_check_error=NULL,next_check_at=NULL,
            connection_alert=NULL,verified_at=? WHERE page_id=?''',(now(),page_id)).rowcount:
            raise FacebookError('Page was not found','page_not_found')
    return {'disconnected':True}
