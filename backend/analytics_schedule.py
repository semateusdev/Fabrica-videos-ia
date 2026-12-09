"""Conservative scheduling recommendations from previously stored YouTube observations."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from statistics import median

from dateutil.tz import gettz

from backend.persistence import connect

MIN_SAMPLE = 3


def _parse(value):
    try:
        result = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return result if result.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def _history(account_id):
    """Return the latest observed metrics for each genuinely published video."""
    with connect() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publication_metric_observations'").fetchone():
            return []
        rows = db.execute('''SELECT p.id,p.published_at,o.metric,o.value,o.measured_at
            FROM publications p JOIN publication_metric_observations o ON o.publication_id=p.id
            WHERE p.platform='youtube' AND p.account_id=? AND p.state='published'
              AND p.published_at IS NOT NULL AND o.platform='youtube'
              AND o.metric IN ('viewCount','likeCount','commentCount')
            ORDER BY o.measured_at DESC''', (account_id,)).fetchall()
    latest = {}
    for row in rows:
        published_at = _parse(row['published_at'])
        measured_at = _parse(row['measured_at'])
        if published_at is None or measured_at is None:
            continue
        entry = latest.setdefault(row['id'], {'published_at': published_at, 'views': None,
            'likes': 0, 'comments': 0, 'measured_at': measured_at})
        if row['metric'] == 'viewCount' and entry['views'] is None:
            entry['views'] = row['value']
            entry['measured_at'] = measured_at
        elif row['metric'] == 'likeCount':
            entry['likes'] = max(entry['likes'], row['value'])
        elif row['metric'] == 'commentCount':
            entry['comments'] = max(entry['comments'], row['value'])
    return [entry for entry in latest.values() if entry['views'] is not None]


def recommend(settings, account_id, current, occupied=()):
    """Pick a future configured slot using real views and tie-breaking reactions.

    At least three distinct published videos with stored views are required. The
    recommendation describes association, not proof that the time caused views.
    """
    if not account_id or current.utcoffset() is None:
        return None
    history = _history(account_id)
    if len(history) < MIN_SAMPLE:
        return None
    zone = gettz(settings.timezone)
    grouped = defaultdict(list)
    for entry in history:
        local = entry['published_at'].astimezone(zone)
        if local.weekday() in settings.days and settings.window_start <= local.hour < settings.window_end:
            grouped[(local.weekday(), local.hour)].append(entry)
    if not grouped:
        return None
    ranked = []
    for slot, entries in grouped.items():
        ranked.append((median(x['views'] for x in entries),
                       median(x['likes'] for x in entries),
                       median(x['comments'] for x in entries), len(entries), slot))
    ranked.sort(reverse=True)
    weekday, hour = ranked[0][-1]
    candidate = current.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    if candidate < current.astimezone(timezone.utc): candidate += timedelta(hours=1)
    end = current.astimezone(timezone.utc) + timedelta(days=settings.horizon_days)
    occupied = [value.astimezone(timezone.utc) for value in occupied]
    while candidate <= end:
        local = candidate.astimezone(zone)
        same_day = sum(value.astimezone(zone).date() == local.date() for value in occupied)
        if (local.weekday() == weekday and local.hour == hour
                and same_day < settings.maximum_daily_posts
                and all(abs(candidate-value) >= timedelta(hours=settings.minimum_interval_hours) for value in occupied)
                and candidate not in occupied):
            observations = [entry['measured_at'] for entry in history]
            return {
                'slot': candidate,
                'basis': 'analytics_informed',
                'sample_size': len(history),
                'measured_from': min(observations).astimezone(timezone.utc).isoformat(),
                'measured_to': max(observations).astimezone(timezone.utc).isoformat(),
                'weekday': weekday,
                'hour': hour,
            }
        candidate += timedelta(hours=1)
    return None


def rationale(plan):
    if not plan or plan.get('basis') != 'analytics_informed':
        return 'Cold-start heuristic: fewer than three stored view observations were available; configured windows were used.'
    return (f"Analytics-informed slot from {plan['sample_size']} stored YouTube view observations "
            f"measured {plan['measured_from']} through {plan['measured_to']}; likes and comments only broke view ties. "
            'This association is not a causal or guaranteed performance prediction.')
