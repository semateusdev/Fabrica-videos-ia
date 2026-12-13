"""Local publication planning primitives. No network or publishing side effects."""
import json
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from dateutil.tz import gettz

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.events import now
from backend.persistence import connect
from backend.publishing_policy import serialize_operation


class ConfigurationError(ValueError):
    pass


class RevisionConflict(ValueError):
    pass


class PlatformSettings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: bool = False
    automatic: bool = False
    account_id: str | None = Field(default=None, max_length=200)
    mode: str = Field(default='APPROVAL_REQUIRED', pattern='^(MANUAL|APPROVAL_REQUIRED|AUTOMATIC)$')

    def effective_mode(self) -> str:
        # `automatic` predates the explicit per-platform mode. Preserve an
        # already-granted automatic consent rather than silently changing it.
        return 'AUTOMATIC' if self.automatic else self.mode


class PublishingSettings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: bool = False
    timezone: str = 'America/Bogota'
    days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6], min_length=1, max_length=7)
    window_start: int = Field(default=9, ge=0, le=23)
    window_end: int = Field(default=18, ge=1, le=24)
    minimum_interval_hours: int = Field(default=24, ge=0, le=720)
    maximum_daily_posts: int = Field(default=1, ge=1, le=100)
    horizon_days: int = Field(default=14, ge=1, le=90)
    missed_policy: str = Field(default='manual', pattern='^(manual|recalculate|grace)$')
    grace_minutes: int = Field(default=15, ge=1, le=1440)
    manual_reminders: bool = True
    publishing_language: str = Field(default='',max_length=35,pattern=r'^(?:[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*)?$')
    target_countries: list[str] = Field(default_factory=list,max_length=20)
    metadata_instructions: dict[str,str] = Field(default_factory=lambda: {name:'' for name in ('youtube','facebook','tiktok')})
    youtube_auto_category: str = Field(default='22',pattern=r'^[0-9]{1,5}$')
    youtube_auto_synthetic: bool | None = None
    facebook_auto_synthetic: bool | None = None
    agent_mode: str = Field(default='local', pattern='^(local|off)$')
    remote_fallback_enabled: bool = False
    remote_fallback_project_limit: float = Field(default=0,ge=0,le=1000,allow_inf_nan=False)
    audience_classification: str = Field(default='unset', pattern='^(unset|made_for_kids|not_made_for_kids)$')
    platforms: dict[str, PlatformSettings] = Field(default_factory=lambda: {name: PlatformSettings() for name in ('youtube', 'facebook', 'tiktok')})

    @field_validator('timezone')
    @classmethod
    def valid_timezone(cls, value):
        if not re.fullmatch(r'[A-Za-z_+-]+(?:/[A-Za-z0-9_+.-]+)+', value) or gettz(value) is None:
            raise ValueError('Unknown time zone')
        return value

    @field_validator('days')
    @classmethod
    def valid_days(cls, value):
        if any(day < 0 or day > 6 for day in value) or len(set(value)) != len(value):
            raise ValueError('Days must be unique weekdays from 0 to 6')
        return value

    @field_validator('target_countries')
    @classmethod
    def valid_countries(cls, value):
        countries=[country.strip().upper() for country in value]
        if any(not re.fullmatch(r'[A-Z]{2}',country) for country in countries) or len(set(countries))!=len(countries):
            raise ValueError('Countries must be unique two-letter codes')
        return countries

    @field_validator('metadata_instructions')
    @classmethod
    def valid_instructions(cls, value):
        if set(value)!={'youtube','facebook','tiktok'} or any(len(text)>1000 for text in value.values()):
            raise ValueError('Expected bounded instructions for each platform')
        return value

    @field_validator('window_end')
    @classmethod
    def valid_window(cls, value, info):
        if value <= info.data.get('window_start', 9): raise ValueError('End must be after start')
        return value

    @field_validator('platforms')
    @classmethod
    def valid_platforms(cls, value):
        if set(value) != {'youtube', 'facebook', 'tiktok'}: raise ValueError('Expected the three supported platforms')
        for platform, options in value.items():
            if options.mode == 'AUTOMATIC' and platform not in ('youtube', 'facebook'):
                raise ValueError('Automatic publication is not available for this platform')
            if options.mode == 'AUTOMATIC' and not options.automatic:
                options.automatic = True
            if options.mode != 'AUTOMATIC' and options.automatic:
                # Legacy automatic=True without a mode keeps automatic consent.
                options.mode = 'AUTOMATIC'
        return value


def initialize():
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('''CREATE TABLE IF NOT EXISTS publishing_settings (
            channel_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, settings TEXT NOT NULL, updated_at TEXT NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS publications (
            id TEXT PRIMARY KEY, channel_id TEXT NOT NULL, project_id TEXT NOT NULL,
            platform TEXT NOT NULL, account_id TEXT, artifact_hash TEXT NOT NULL,
            artifact_path TEXT NOT NULL, configuration_revision INTEGER NOT NULL,
            publication_revision INTEGER NOT NULL DEFAULT 1, state TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            UNIQUE(channel_id, project_id, platform, publication_revision))''')
        columns = {row['name'] for row in db.execute('PRAGMA table_info(publications)')}
        for name, declaration in (
            ('metadata', 'TEXT'), ('metadata_revision', 'INTEGER NOT NULL DEFAULT 0'),
            ('recommended_at', 'TEXT'), ('recommendation_timezone', 'TEXT'), ('rationale', 'TEXT'),
            ('media_report', 'TEXT'), ('analysis_state', "TEXT NOT NULL DEFAULT 'none'"),
            ('metadata_source', "TEXT NOT NULL DEFAULT 'fallback'"), ('editorial_snapshot','TEXT'),
            ('published_at', 'TEXT'), ('public_url', 'TEXT'), ('remote_id', 'TEXT'), ('remote_scheduled_at', 'TEXT'),
            ('authorization_source', 'TEXT'), ('authorized_at', 'TEXT'), ('blocked_reason', 'TEXT'),
            ('last_error', 'TEXT'), ('destination_name', 'TEXT'), ('source_job_id', 'TEXT'),
            ('publication_visibility', "TEXT NOT NULL DEFAULT 'public'")):
            if name not in columns:
                db.execute(f'ALTER TABLE publications ADD COLUMN {name} {declaration}')
        db.executescript('''CREATE TABLE IF NOT EXISTS publication_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,publication_id TEXT NOT NULL,
            previous_state TEXT,state TEXT NOT NULL,created_at TEXT NOT NULL);
          CREATE TRIGGER IF NOT EXISTS publication_event_created AFTER INSERT ON publications
            BEGIN INSERT INTO publication_events(publication_id,previous_state,state,created_at)
                 VALUES(NEW.id,NULL,NEW.state,strftime('%Y-%m-%dT%H:%M:%fZ','now')); END;
          CREATE TRIGGER IF NOT EXISTS publication_event_state AFTER UPDATE OF state ON publications
            WHEN OLD.state != NEW.state
            BEGIN INSERT INTO publication_events(publication_id,previous_state,state,created_at)
                 VALUES(NEW.id,OLD.state,NEW.state,strftime('%Y-%m-%dT%H:%M:%fZ','now')); END;''')
        db.execute('''CREATE TABLE IF NOT EXISTS publication_authorizations (
            id TEXT PRIMARY KEY, publication_id TEXT NOT NULL, platform TEXT NOT NULL,
            account_id TEXT, artifact_hash TEXT NOT NULL, metadata_revision INTEGER NOT NULL,
            configuration_revision INTEGER NOT NULL, metadata_digest TEXT NOT NULL,
            visibility TEXT, schedule_intent TEXT, source TEXT NOT NULL, created_at TEXT NOT NULL)''')
        db.execute('CREATE INDEX IF NOT EXISTS publication_authorizations_pub ON publication_authorizations(publication_id,created_at)')


def events_after(cursor,limit=100):
    with connect() as db:
        rows=db.execute('''SELECT id,publication_id,previous_state,state,created_at FROM publication_events
            WHERE id>? ORDER BY id LIMIT ?''',(cursor,limit)).fetchall()
    return [dict(row) for row in rows]


def event_cursor():
    with connect() as db:return db.execute('SELECT COALESCE(MAX(id),0) FROM publication_events').fetchone()[0]


def settings_for(channel):
    initialize()
    with connect() as db:
        row = db.execute('SELECT * FROM publishing_settings WHERE channel_id=?', (channel,)).fetchone()
    return {'revision': row['revision'], **json.loads(row['settings'])} if row else {'revision': 0, **PublishingSettings().model_dump()}


@serialize_operation
def save_settings(channel, settings, expected_revision, automatic_consent=False, facebook_automatic_consent=False, remote_fallback_consent=False):
    initialize()
    from backend import youtube_auth, facebook_auth, tiktok_auth, manual_reminders, publishing_policy
    youtube_auth.initialize()
    facebook_auth.initialize()
    tiktok_auth.initialize()
    manual_reminders.initialize()
    publishing_policy.initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT revision FROM publishing_settings WHERE channel_id=?', (channel,)).fetchone()
        revision = row['revision'] if row else 0
        if revision != expected_revision: raise RevisionConflict('Settings revision conflict')
        if settings.remote_fallback_enabled and (remote_fallback_consent is not True or not settings.enabled or settings.agent_mode!='local' or settings.remote_fallback_project_limit<=0):
            raise ConfigurationError('Explicit remote fallback consent and a positive project limit are required')
        for platform, options in settings.platforms.items():
            mode = options.effective_mode()
            if mode == 'AUTOMATIC' and platform not in ('youtube','facebook'): raise ConfigurationError('Automatic publication is not available for this platform')
            consent=automatic_consent if platform=='youtube' else facebook_automatic_consent
            disclosure=settings.youtube_auto_synthetic if platform=='youtube' else settings.facebook_auto_synthetic
            if mode == 'AUTOMATIC' and (consent is not True or not settings.enabled or not options.enabled
                or not options.account_id or disclosure is None or settings.audience_classification=='unset'):
                raise ConfigurationError('Explicit automatic publication consent and complete platform settings are required')
            if mode == 'AUTOMATIC':
                channel_row=db.execute('''SELECT c.archived,r.config FROM channels c JOIN channel_revisions r
                    ON r.channel_id=c.id AND r.revision=c.revision WHERE c.id=?''',(channel,)).fetchone()
                if not channel_row or channel_row['archived']: raise ConfigurationError('Channel is unavailable')
                from backend.channel_registry import normalized_config
                required=normalized_config(channel,json.loads(channel_row['config'])).get('publication_audience_required')
                if required and settings.audience_classification!=required: raise ConfigurationError('Channel audience policy does not match')
            if not options.account_id:
                continue
            if platform == 'facebook':
                account=db.execute('''SELECT p.state,p.token_cipher,p.user_token_cipher,p.app_revision,
                    p.connection_method,p.publishing_ready,a.revision FROM facebook_pages p
                    LEFT JOIN facebook_app a ON a.singleton=1 WHERE p.page_id=?''',(options.account_id,)).fetchone()
                if account and account['connection_method']=='page_token':
                    if account['state']!='connected' or not account['token_cipher'] or not account['publishing_ready']:
                        raise ConfigurationError('The selected Facebook Page token is not safe for publication')
                elif (not account or account['state']!='connected' or not account['token_cipher']
                      or not account['user_token_cipher'] or account['app_revision']!=account['revision']):
                    raise ConfigurationError('The selected Facebook Page is not connected with required permissions')
                continue
            if platform == 'tiktok':
                account=db.execute('''SELECT a.state,a.scopes,a.app_revision,p.revision FROM tiktok_accounts a
                    JOIN tiktok_apps p ON p.environment=a.environment WHERE a.open_id=?''',(options.account_id,)).fetchone()
                if not account or account['state']!='connected' or account['app_revision']!=account['revision']:
                    raise ConfigurationError('The selected TikTok account is not connected')
                continue
            if platform != 'youtube':
                raise ConfigurationError('This platform does not support account connections yet')
            account = db.execute('''SELECT a.state,a.refresh_token,a.app_revision,a.scopes,p.revision
                FROM youtube_accounts a JOIN youtube_app p ON p.singleton=1 WHERE a.channel_id=?''',
                                 (options.account_id,)).fetchone()
            if (not account or account['state'] != 'connected' or not account['refresh_token']
                    or account['app_revision'] != account['revision']
                    or youtube_auth.READ_SCOPE not in json.loads(account['scopes'])):
                raise ConfigurationError('The selected YouTube channel is not connected')
            if options.automatic and youtube_auth.UPLOAD_SCOPE not in json.loads(account['scopes']):
                raise ConfigurationError('YouTube upload permission is required for automatic publication')
        db.execute('INSERT INTO publishing_settings VALUES(?,?,?,?) ON CONFLICT(channel_id) DO UPDATE SET revision=excluded.revision,settings=excluded.settings,updated_at=excluded.updated_at',
                   (channel, revision + 1, settings.model_dump_json(), now()))
        previous=db.execute('SELECT * FROM youtube_auto_authorizations WHERE channel_id=?',(channel,)).fetchone()
        if previous:
            db.execute('''INSERT INTO youtube_auto_authorization_history(channel_id,configuration_revision,account_id,action,settings_snapshot,occurred_at)
                VALUES(?,?,?,'revoked',NULL,?)''',(channel,previous['configuration_revision'],previous['account_id'],now()))
        db.execute('DELETE FROM youtube_auto_authorizations WHERE channel_id=?',(channel,))
        if settings.platforms['youtube'].effective_mode() == 'AUTOMATIC':
            db.execute('INSERT INTO youtube_auto_authorizations VALUES(?,?,?,?)',
                       (channel,revision+1,settings.platforms['youtube'].account_id,now()))
            db.execute('''INSERT INTO youtube_auto_authorization_history(channel_id,configuration_revision,account_id,action,settings_snapshot,occurred_at)
                VALUES(?,?,?,'authorized',?,?)''',(channel,revision+1,settings.platforms['youtube'].account_id,settings.model_dump_json(),now()))
        previous_fb=db.execute('SELECT * FROM facebook_auto_authorizations WHERE channel_id=?',(channel,)).fetchone()
        if previous_fb:
            db.execute('''INSERT INTO facebook_auto_authorization_history(channel_id,configuration_revision,account_id,action,settings_snapshot,occurred_at)
                VALUES(?,?,?,'revoked',NULL,?)''',(channel,previous_fb['configuration_revision'],previous_fb['account_id'],now()))
        db.execute('DELETE FROM facebook_auto_authorizations WHERE channel_id=?',(channel,))
        if settings.platforms['facebook'].effective_mode() == 'AUTOMATIC':
            db.execute('INSERT INTO facebook_auto_authorizations VALUES(?,?,?,?)',(channel,revision+1,settings.platforms['facebook'].account_id,now()))
            db.execute('''INSERT INTO facebook_auto_authorization_history(channel_id,configuration_revision,account_id,action,settings_snapshot,occurred_at)
                VALUES(?,?,?,'authorized',?,?)''',(channel,revision+1,settings.platforms['facebook'].account_id,settings.model_dump_json(),now()))
        if not settings.enabled or not settings.platforms['tiktok'].enabled or not settings.manual_reminders:
            db.execute('''UPDATE manual_publication_reminders SET state='cancelled',updated_at=? WHERE state='pending'
                AND publication_id IN (SELECT id FROM publications WHERE channel_id=? AND platform='tiktok')''',(now(),channel))
    return settings_for(channel)


def conflict_reason(settings, current, existing=()):
    """Return the channel rule that rejects an instant, or None if allowed.

    The reason is stable English because it selects an operator-facing message;
    it is not itself shown to users.
    """
    if current.tzinfo is None: raise ValueError('Current time must be timezone-aware')
    zone = gettz(settings.timezone)
    current = current.astimezone(timezone.utc)
    occupied = [value.astimezone(timezone.utc) for value in existing]
    local = current.astimezone(zone)
    if local.weekday() not in settings.days:
        return 'weekday'
    if not (settings.window_start <= local.hour < settings.window_end):
        return 'window'
    same_day = sum(value.astimezone(zone).date() == local.date() for value in occupied)
    if same_day >= settings.maximum_daily_posts:
        return 'daily_limit'
    if any(abs(current - value) < timedelta(hours=settings.minimum_interval_hours) for value in occupied):
        return 'interval'
    if current in occupied:
        return 'existing_slot'
    return None


def choose_time(settings, current, existing=()):
    """Choose an allowed slot; initial windows are hypotheses, not analytics."""
    if current.tzinfo is None: raise ValueError('Current time must be timezone-aware')
    current = current.astimezone(timezone.utc)
    occupied = [value.astimezone(timezone.utc) for value in existing]
    candidate = current
    end = current + timedelta(days=settings.horizon_days)
    while candidate <= end:
        if conflict_reason(settings, candidate, occupied) is None:
            return candidate
        candidate = candidate.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    return None


def process_delivery():
    """Consume one completion transactionally; never contact a platform."""
    initialize()
    from backend import notifications,manual_reminders,manual_media,youtube_automatic,facebook_automatic
    notifications.initialize()
    manual_reminders.initialize()
    manual_media.initialize()
    youtube_automatic.initialize()
    facebook_automatic.initialize()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        delivery = db.execute("SELECT * FROM production_delivery_outbox WHERE state='pending' ORDER BY created_at,job_id LIMIT 1").fetchone()
        if not delivery:
            return False
        row = db.execute('SELECT * FROM publishing_settings WHERE channel_id=?', (delivery['channel'],)).fetchone()
        settings = PublishingSettings.model_validate_json(row['settings']) if row else PublishingSettings()
        revision = row['revision'] if row else 0
        if settings.enabled:
            for platform, options in settings.platforms.items():
                if not options.enabled:
                    continue
                stamp = now()
                state = 'manual_action_required' if platform == 'tiktok' else 'awaiting_authorization'
                publication_id = uuid.uuid4().hex
                channel_name, title = delivery['channel'], delivery['project']
                job = db.execute('SELECT parameters FROM jobs WHERE id=?', (delivery['job_id'],)).fetchone()
                if job and job['parameters']:
                    try:
                        params = json.loads(job['parameters'])
                        channel_name = str((params.get('channel_snapshot') or {}).get('name') or channel_name)[:120]
                        title = str(params.get('text') or title).strip()[:100]
                    except (ValueError, TypeError, AttributeError): pass
                title = title.replace('<', '').replace('>', '').strip() or delivery['project'][:100]
                metadata = json.dumps({'title':title, 'description':'', 'hashtags':[]}, ensure_ascii=False)
                if options.account_id:
                    existing = db.execute('''SELECT recommended_at FROM publications WHERE platform=? AND account_id=?
                        AND recommended_at IS NOT NULL AND state != 'cancelled' ''', (platform, options.account_id)).fetchall()
                else:
                    existing = db.execute('''SELECT recommended_at FROM publications WHERE platform=? AND channel_id=?
                        AND account_id IS NULL AND recommended_at IS NOT NULL AND state != 'cancelled' ''', (platform, delivery['channel'])).fetchall()
                occupied = [datetime.fromisoformat(item['recommended_at']) for item in existing]
                slot = choose_time(settings, datetime.fromisoformat(stamp), occupied)
                rationale = 'Cold-start heuristic using configured windows; no audience analytics were available.'
                inserted = db.execute('''INSERT OR IGNORE INTO publications
                    (id,channel_id,project_id,platform,account_id,artifact_hash,artifact_path,configuration_revision,state,created_at,updated_at,
                     metadata,metadata_revision,recommended_at,recommendation_timezone,rationale,analysis_state,editorial_snapshot)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (publication_id, delivery['channel'], delivery['project'], platform, options.account_id,
                     delivery['artifact_hash'], delivery['artifact_path'], revision, state, stamp, stamp,
                     metadata, 1, slot.isoformat() if slot else None, settings.timezone, rationale,
                     'pending' if settings.agent_mode == 'local' else 'fallback',
                     json.dumps({'publishing_language':settings.publishing_language,'target_countries':settings.target_countries,
                                 'metadata_instruction':settings.metadata_instructions[platform],
                                 'remote_fallback_enabled':settings.remote_fallback_enabled,
                                 'remote_fallback_project_limit':settings.remote_fallback_project_limit},ensure_ascii=False))).rowcount
                if inserted:
                    notifications.add_preparation(db, publication_id, delivery['channel'], channel_name,
                                                  delivery['project'], title, platform, state)
                    if platform=='tiktok' and settings.manual_reminders:
                        manual_reminders.add_initial(db,publication_id,slot)
                    if platform=='tiktok':
                        manual_media.enqueue(db,publication_id)
                    if platform=='youtube' and options.effective_mode()=='AUTOMATIC' and options.account_id:
                        youtube_automatic.enqueue(db,publication_id,delivery['channel'],revision,options.account_id,delivery['job_id'])
                    if platform=='facebook' and options.effective_mode()=='AUTOMATIC' and options.account_id:
                        facebook_automatic.enqueue(db,publication_id,delivery['channel'],revision,options.account_id,delivery['job_id'])
        db.execute("UPDATE production_delivery_outbox SET state='processed' WHERE job_id=?", (delivery['job_id'],))
    # Queue outside the write transaction: initializing Telegram tables here
    # would wait for the still-open BEGIN IMMEDIATE lock.
    try:
        from backend import telegram_publication
        telegram_publication.queue_ready(delivery['channel'], delivery['project'])
    except Exception:
        pass
    return True


class PreparationManager:
    def __init__(self):
        self.stop = threading.Event()

    def start(self):
        initialize()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while not self.stop.wait(1):
            try: process_delivery()
            except Exception: self.stop.wait(5)  # Retain the durable event for later inspection/retry.

    def close(self):
        self.stop.set()
        self.thread.join(timeout=10)
