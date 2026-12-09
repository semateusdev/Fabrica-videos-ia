"""Read-only summaries of the ledger and observed scene transitions."""
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from backend.persistence import connect


def summary(ledger_path, projects_root):
    projects = defaultdict(float)
    days = defaultdict(float)
    ledger = Path(ledger_path)
    if ledger.exists():
        with closing(sqlite3.connect(ledger.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            rows = db.execute("SELECT project, day, amount FROM calls WHERE state='settled'").fetchall()
        for project, day, amount in rows:
            amount = float(amount or 0)
            try:
                parts = Path(project).resolve().relative_to(Path(projects_root).resolve()).parts
                if len(parts) != 2 or not all(re.fullmatch(r'[A-Za-z0-9_-]+', p) for p in parts):
                    raise ValueError('Not a project')
                key = (parts[0], parts[1])
            except (TypeError, ValueError, OSError):
                key = (None, None)
            projects[key] += amount
            if day and re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
                days[day] += amount

    # Only a transition observed within the same job establishes a completion
    # date. Initial snapshots may contain clips completed in an earlier run.
    seen = {}
    counted = set()
    scene_days = defaultdict(int)
    with connect() as db:
        rows = db.execute("""SELECT e.job_id,e.data,e.created_at,j.channel,j.project
            FROM events e JOIN jobs j ON j.id=e.job_id
            WHERE e.type='scene_progress' AND j.kind IN ('new_video','video','recovery')
            ORDER BY e.id""").fetchall()
    for row in rows:
        try:
            data = json.loads(row['data'])
            scenes = data.get('scenes', [])
            stamp = datetime.fromisoformat(row['created_at'].replace('Z', '+00:00'))
            if stamp.tzinfo is None or not isinstance(scenes, list):
                continue
            day = stamp.astimezone(timezone.utc).date().isoformat()
        except (ValueError, TypeError, AttributeError):
            continue
        for scene in scenes:
            if not isinstance(scene, dict) or not isinstance(scene.get('id'), int) or isinstance(scene.get('id'), bool):
                continue
            key = (row['channel'], row['project'], scene['id'])
            observation = (row['job_id'], scene['id'])
            previous = seen.get(observation)
            if previous is not None and previous != 'completed' and scene.get('status') == 'completed' and key not in counted:
                scene_days[day] += 1
                counted.add(key)
            seen[observation] = scene.get('status')
    return {
        'projects': [{'channel': k[0], 'project': k[1], 'amount_usd': v} for k, v in sorted(projects.items(), key=lambda item: -item[1])],
        'days': [{'day': k, 'amount_usd': v} for k, v in sorted(days.items())],
        'scene_days': [{'day': k, 'count': v} for k, v in sorted(scene_days.items())],
    }
