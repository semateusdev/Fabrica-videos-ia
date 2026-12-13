"""Explicit user-approved YouTube upload actions over durable attempts."""
import json
import secrets
from datetime import datetime, timedelta, timezone
from dateutil.tz import gettz
from pydantic import ValidationError
from backend import publishing, publishing_policy as policy, youtube_auth, youtube_upload_engine as engine, youtube_upload_state as attempts
from backend.adapters.projects import media_path, project_path
from backend.persistence import connect
from backend.publishing_media import digest_file
from backend.youtube_adapter import YouTubeMetadata


_APPROVAL_MESSAGES = {
    'Explicit approval is required': 'Confirma expl\u00edcitamente la carga de YouTube.',
    'Publication or destination requires review': 'La cuenta, el video o la configuraci\u00f3n de YouTube cambiaron. Vuelve a preparar la publicaci\u00f3n.',
    'YouTube upload permission is required': 'Vuelve a conectar YouTube y concede el permiso de carga de videos.',
    'Channel destination is not enabled': 'Habilita YouTube y selecciona la cuenta de destino en Canales - Publicaci\u00f3n.',
    'A time zone is required': 'La fecha de programaci\u00f3n debe incluir zona horaria.',
    'Native publication time requires review': 'La fecha debe estar dentro de la ventana permitida del canal y al menos cinco minutos en el futuro.',
    'Existing schedule requires review': 'No se pudo comprobar la programaci\u00f3n existente. Revisa las publicaciones programadas del canal.',
    'Native time conflicts with channel restrictions': 'La hora elegida no respeta la ventana, el intervalo o el l\u00edmite diario del canal.',
    'Audience classification requires review': 'Define la clasificaci\u00f3n de audiencia del canal en Canales - Publicaci\u00f3n antes de cargar en YouTube.',
    'Media validation requires review': 'La verificaci\u00f3n del video no est\u00e1 completa o fall\u00f3. Usa Verificar video antes de aprobar la carga.',
    'Publication metadata requires review': 'El t\u00edtulo, la descripci\u00f3n o los hashtags necesitan revisi\u00f3n.',
    'Metadata requires review': 'Revisa los hashtags: cada uno debe comenzar con #.',
    'YouTube title requires review': 'El t\u00edtulo de YouTube debe tener entre 1 y 100 caracteres y no puede incluir < ni >.',
    'YouTube description requires review': 'La descripci\u00f3n de YouTube no puede superar 5000 caracteres.',
    'YouTube hashtags requires review': 'Revisa los hashtags: no pueden estar vac\u00edos, contener < ni >, ni superar 500 caracteres en total.',
    'YouTube schedule requires review': 'Para programar en YouTube la fecha debe ser futura; la carga se mantiene privada hasta ese momento.',
    'Video integrity changed': 'El archivo del video cambi\u00f3 o no coincide con el export autorizado.',
}


class TimeConflict(policy.PolicyError):
    """A usable time exists, but the requested one violates channel rules."""


_DAY_NAMES=('lunes','martes','miércoles','jueves','viernes','sábado','domingo')


def _stamp(value, settings):
    local=value.astimezone(gettz(settings.timezone))
    return f"{local.day:02d}/{local.month:02d}/{local.year} {local.hour:02d}:{local.minute:02d}"


def schedule_conflict_message(settings, instant, reason, alternative):
    stamp=_stamp(instant,settings)
    zone=settings.timezone
    if reason=='weekday':
        days=', '.join(_DAY_NAMES[day] for day in sorted(settings.days))
        message=(f'La hora elegida ({stamp}, {zone}) cae en un día no habilitado para el canal. '
                 f'Días permitidos: {days}.')
    elif reason=='window':
        message=(f'La hora elegida ({stamp}, {zone}) está fuera de la ventana de publicación del canal '
                 f'({settings.window_start:02d}:00 a {settings.window_end:02d}:00).')
    elif reason=='daily_limit':
        message=(f'El canal permite {settings.maximum_daily_posts} publicación(es) por día y ya hay una '
                 f'programada o publicada el {stamp[:10]}.')
    elif reason=='interval':
        message=(f'El canal exige al menos {settings.minimum_interval_hours} horas entre publicaciones. '
                 f'La hora elegida ({stamp}, {zone}) está demasiado cerca de otra publicación.')
    elif reason=='existing_slot':
        message=f'Ya existe una publicación del canal en {stamp} ({zone}).'
    else:
        message=f'La hora elegida ({stamp}, {zone}) no es válida para la configuración del canal.'
    if alternative is None:
        suffix=(f' No hay otra hora válida en los próximos {settings.horizon_days} días; '
                'amplía el horizonte o ajusta la ventana del canal.')
    else:
        suffix=f' La próxima hora válida es {_stamp(alternative,settings)} ({zone}).'
    return message+suffix


def metadata_error(exc):
    fields = {str(item.get('loc', [''])[0]) for item in exc.errors() if item.get('loc')}
    messages = ' '.join(str(item.get('msg', '')) for item in exc.errors()).lower()
    if 'title' in fields:
        return 'YouTube title requires review'
    if 'tags' in fields:
        return 'YouTube hashtags requires review'
    if 'description' in fields:
        return 'YouTube description requires review'
    if 'publish_at' in fields or 'scheduled video' in messages:
        return 'YouTube schedule requires review'
    return 'Publication metadata requires review'


def approval_error(exc):
    if isinstance(exc, TimeConflict):
        return str(exc)
    return _APPROVAL_MESSAGES.get(str(exc), 'No se pudo aprobar la carga de YouTube. Revisa la cuenta, los permisos y la configuraci\u00f3n del canal.')


@policy.serialize_operation
def approve(publication_id, *, account_id, artifact_hash, metadata_revision, configuration_revision,
            category_id, privacy, made_for_kids, contains_synthetic_media, publish_at, confirmed, automatic_channel=None):
    if confirmed is not True: raise policy.PolicyError('Explicit approval is required')
    if publish_at is not None:
        # YouTube requires private visibility whenever publishAt is present.
        privacy = 'private'
    publishing.initialize();youtube_auth.initialize();policy.initialize()
    from backend import publishing_scheduler
    publishing_scheduler.initialize()
    with connect() as db:
        row=db.execute('''SELECT p.*,s.revision AS settings_revision,s.settings,c.archived,r.config AS channel_config,
            a.state AS account_state,a.refresh_token,a.scopes,a.app_revision,app.revision AS app_revision_current
            FROM publications p LEFT JOIN publishing_settings s ON s.channel_id=p.channel_id
            LEFT JOIN channels c ON c.id=p.channel_id LEFT JOIN channel_revisions r ON r.channel_id=c.id AND r.revision=c.revision
            LEFT JOIN youtube_accounts a ON a.channel_id=p.account_id LEFT JOIN youtube_app app ON app.singleton=1
            WHERE p.id=?''',(publication_id,)).fetchone()
    if (not row or row['platform']!='youtube' or row['account_id']!=account_id or row['artifact_hash']!=artifact_hash
        or row['metadata_revision']!=metadata_revision or row['configuration_revision']!=configuration_revision
        or row['settings_revision']!=configuration_revision or row['archived'] is None or row['archived']
        or row['account_state']!='connected' or not row['refresh_token'] or row['app_revision']!=row['app_revision_current']):
        raise policy.PolicyError('Publication or destination requires review')
    try:
        scopes=set(json.loads(row['scopes']))
        settings=publishing.PublishingSettings.model_validate_json(row['settings'])
        channel=json.loads(row['channel_config'])
        report=json.loads(row['media_report'] or '{}')
        metadata=json.loads(row['metadata'] or '{}')
        from backend.channel_registry import normalized_config
        required=normalized_config(row['channel_id'],channel).get('publication_audience_required')
        if not {youtube_auth.READ_SCOPE,youtube_auth.UPLOAD_SCOPE}.issubset(scopes): raise policy.PolicyError('YouTube upload permission is required')
        target=settings.platforms['youtube']
        if not settings.enabled or not target.enabled or target.account_id!=account_id: raise policy.PolicyError('Channel destination is not enabled')
        if publish_at is not None:
            if publish_at.utcoffset() is None: raise policy.PolicyError('A time zone is required')
            instant=publish_at.astimezone(timezone.utc)
            current=datetime.now(timezone.utc)
            if instant <= current+timedelta(minutes=5) or instant > current+timedelta(days=settings.horizon_days):
                raise policy.PolicyError('Native publication time requires review')
            with connect() as db:
                try:
                    occupied=publishing_scheduler.occupied_times(db,account_id,exclude_publication=publication_id)
                except (ValueError,TypeError,AttributeError,publishing_scheduler.ScheduleError):
                    raise policy.PolicyError('Existing schedule requires review') from None
            reason=publishing.conflict_reason(settings,instant,occupied)
            if reason is not None:
                next_hour=instant.replace(minute=0,second=0,microsecond=0)+timedelta(hours=1)
                alternative=publishing.choose_time(settings,next_hour,occupied)
                raise TimeConflict(schedule_conflict_message(settings,instant,reason,alternative))
        audience=settings.audience_classification
        if audience=='unset' or made_for_kids!=(audience=='made_for_kids') or (required and audience!=required):
            raise policy.PolicyError('Audience classification requires review')
        checks={item['code']:item['status'] for item in report.get('checks',[])}
        if report.get('artifact_hash')!=artifact_hash or any(checks.get(key)!='pass' for key in ('decode','video_audio','upload_size','shorts_format')):
            raise policy.PolicyError('Media validation requires review')
        tags=metadata.get('hashtags',[])
        if not isinstance(tags,list) or any(not isinstance(tag,str) or not tag.startswith('#') for tag in tags):
            raise policy.PolicyError('Metadata requires review')
        snapshot=YouTubeMetadata.model_validate({'title':metadata['title'],'description':metadata['description'],
            'tags':[tag[1:] for tag in tags], 'category_id':category_id,'privacy':privacy,
            'made_for_kids':made_for_kids,'contains_synthetic_media':contains_synthetic_media,'publish_at':publish_at})
    except policy.PolicyError: raise
    except ValidationError as exc: raise policy.PolicyError(metadata_error(exc)) from None
    except Exception: raise policy.PolicyError('Publication metadata requires review') from None
    path=media_path(project_path(row['channel_id'],row['project_id']),row['artifact_path'])
    if not secrets.compare_digest(digest_file(path),artifact_hash): raise policy.PolicyError('Video integrity changed')
    return attempts.reserve(publication_id,account_id,artifact_hash,metadata_revision,snapshot.model_dump(),path.stat().st_size,
                            confirmed=True,expected_configuration_revision=configuration_revision,automatic_channel=automatic_channel)


@policy.serialize_operation
def start(attempt_id):
    from backend import publishing_scheduler
    publishing_scheduler.require_manual_control(attempt_id)
    return engine.start(attempt_id,policy.youtube_guard)

@policy.serialize_operation
def send_next(attempt_id):
    from backend import publishing_scheduler
    publishing_scheduler.require_manual_control(attempt_id)
    return engine.send_next(attempt_id,policy.youtube_guard)
def reconcile(attempt_id): return engine.reconcile(attempt_id,policy.youtube_guard)
def check_publication(attempt_id): return engine.check_publication(attempt_id,policy.youtube_guard)
