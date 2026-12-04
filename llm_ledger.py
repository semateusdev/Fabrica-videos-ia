"""Durable, append-only accounting lifecycle for local and remote LLM calls."""
import json
import hashlib
import math
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone, timedelta
from pathlib import Path

from llm_errors import ProviderError


CALL_STATES = {'pending', 'settled', 'confirmed_failed', 'uncertain', 'conservatively_accounted'}
EXPOSED_STATES = {'pending', 'uncertain', 'conservatively_accounted'}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


class Ledger:
    """SQLite budget ledger with explicit request states and append-only events.

    `calls.amount` is the amount currently charged against budgets. For pending
    and uncertain requests it is the reservation; for conservatively accounted
    calls it is the defensible upper bound; for settled calls it is the reported
    or token-based cost. `reservation_amount` always preserves the original cap.
    """
    def __init__(self, path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=20, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA busy_timeout=20000')
        return db

    @staticmethod
    def _append_event(db, call_id, event_type, idempotency_key, *, amount=None, details=None, occurred_at=None):
        db.execute('''INSERT OR IGNORE INTO call_events
            (call_id,event_type,occurred_at,idempotency_key,amount_usd,details_json)
            VALUES (?,?,?,?,?,?)''',
            (call_id,event_type,occurred_at or utc_now(),idempotency_key,amount,
             json.dumps(details or {}, ensure_ascii=False, sort_keys=True)))
        return db.execute('SELECT changes()').fetchone()[0] == 1

    def _initialize(self):
        now = utc_now()
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('''CREATE TABLE IF NOT EXISTS calls (
                id TEXT PRIMARY KEY, project TEXT, day TEXT, benchmark TEXT, amount REAL, state TEXT)''')
            db.execute('''CREATE TABLE IF NOT EXISTS call_metrics (
                id TEXT PRIMARY KEY, provider TEXT, model TEXT, upstream_provider TEXT,
                input_tokens INTEGER, output_tokens INTEGER, reasoning_tokens INTEGER,
                latency_seconds REAL, retries INTEGER, cost_kind TEXT, outcome TEXT)''')
            db.execute('''CREATE TABLE IF NOT EXISTS call_pricing (
                id TEXT PRIMARY KEY, checked_at TEXT, pricing_json TEXT,
                supported_parameters_json TEXT, supported_efforts_json TEXT)''')
            db.execute('''CREATE TABLE IF NOT EXISTS call_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT, call_id TEXT NOT NULL,
                event_type TEXT NOT NULL, occurred_at TEXT NOT NULL,
                idempotency_key TEXT NOT NULL, amount_usd REAL, details_json TEXT NOT NULL,
                UNIQUE(call_id,idempotency_key))''')
            additions = {
                'reservation_amount':'REAL', 'accounting_kind':'TEXT', 'created_at':'TEXT',
                'updated_at':'TEXT', 'lease_expires_at':'TEXT', 'provider':'TEXT', 'model':'TEXT',
                'task':'TEXT', 'request_hash':'TEXT', 'generation_id':'TEXT',
                'provider_request_id':'TEXT', 'trace_id':'TEXT', 'reconcile_attempts':'INTEGER NOT NULL DEFAULT 0',
                'max_reconcile_attempts':'INTEGER NOT NULL DEFAULT 3', 'next_reconcile_at':'TEXT',
                'reconciliation_status':'TEXT','payload_bytes':'INTEGER','input_token_bound':'INTEGER',
                'max_output_tokens':'INTEGER','reserve_prompt_price':'REAL','reserve_completion_price':'REAL',
                'trace_path':'TEXT','dedupe_hash':'TEXT'
            }
            columns = {row['name'] for row in db.execute('PRAGMA table_info(calls)')}
            for name, declaration in additions.items():
                if name not in columns:
                    db.execute(f'ALTER TABLE calls ADD COLUMN {name} {declaration}')
            # Import the legacy state before normalization, preserving its old value.
            for row in db.execute('SELECT id,state,amount,accounting_kind FROM calls').fetchall():
                call_id, old_state, old_amount = row['id'], row['state'], row['amount']
                if old_state in ('reserved','rejected') or row['accounting_kind'] is None:
                    self._append_event(db,call_id,'legacy_import','migration-v1',amount=old_amount,
                                       details={'legacy_state':old_state,'legacy_amount':old_amount},occurred_at=now)
                if old_state=='reserved':
                    db.execute('''UPDATE calls SET state='uncertain',reservation_amount=COALESCE(reservation_amount,amount),
                                  accounting_kind='reservation',created_at=COALESCE(created_at,?),
                                  updated_at=?,lease_expires_at=NULL,reconciliation_status='legacy_unknown'
                                  WHERE id=?''',(now,now,call_id))
                    self._append_event(db,call_id,'legacy_reservation_marked_uncertain','migration-legacy-uncertain',
                                       amount=old_amount,details={'reason':'A pre-lifecycle process may have ended after submission.'},occurred_at=now)
                elif old_state == 'rejected':
                    db.execute('''UPDATE calls SET state='confirmed_failed',amount=0,
                                  reservation_amount=COALESCE(reservation_amount,?),accounting_kind='confirmed_zero',
                                  updated_at=COALESCE(updated_at,?) WHERE id=?''',(old_amount,now,call_id))
                    self._append_event(db,call_id,'legacy_rejection_imported','migration-legacy-rejected',amount=0,
                                       details={'reason':'Legacy adapter recorded an explicit rejected response.'},occurred_at=now)
                else:
                    metric = db.execute('SELECT cost_kind FROM call_metrics WHERE id=?',(call_id,)).fetchone()
                    kind = metric['cost_kind'] if metric and metric['cost_kind'] else 'unclassified'
                    db.execute('''UPDATE calls SET accounting_kind=COALESCE(accounting_kind,?),
                                  updated_at=COALESCE(updated_at,?) WHERE id=?''',(kind,now,call_id))
            db.execute('''CREATE TRIGGER IF NOT EXISTS call_events_no_update
                          BEFORE UPDATE ON call_events BEGIN SELECT RAISE(ABORT,'call_events is append-only'); END''')
            db.execute('''CREATE TRIGGER IF NOT EXISTS call_events_no_delete
                          BEFORE DELETE ON call_events BEGIN SELECT RAISE(ABORT,'call_events is append-only'); END''')
            db.execute('CREATE INDEX IF NOT EXISTS calls_state_lease_idx ON calls(state,lease_expires_at)')
            db.execute('CREATE INDEX IF NOT EXISTS calls_project_day_idx ON calls(project,day,benchmark)')
            db.execute('CREATE INDEX IF NOT EXISTS call_events_call_idx ON call_events(call_id,event_id)')
            db.commit()
        self.recover_expired_pending()

    def _expire_pending(self, db, now):
        rows = db.execute("SELECT id,amount,lease_expires_at FROM calls WHERE state='pending'").fetchall()
        for row in rows:
            if row['lease_expires_at'] and row['lease_expires_at'] > now:
                continue
            db.execute("UPDATE calls SET state='uncertain',accounting_kind='reservation',updated_at=?,lease_expires_at=NULL,reconciliation_status='pending_lease_expired' WHERE id=? AND state='pending'",
                       (now,row['id']))
            self._append_event(db,row['id'],'pending_lease_expired','pending-lease-expired',amount=row['amount'],
                               details={'reason':'Application restarted or request lease elapsed; billing outcome is unknown.'},occurred_at=now)

    def recover_expired_pending(self, now=None):
        """On startup, stale pending requests become uncertain, never retried."""
        now = now or utc_now()
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            self._expire_pending(db,now)
            db.commit()

    def reserve(self, project, benchmark, amount, limits, *, call_id=None, metadata=None, lease_seconds=300):
        if isinstance(amount,bool) or not isinstance(amount,(int,float)) or not (0 <= amount < float('inf')):
            raise ProviderError('Invalid estimated cost')
        if not isinstance(project,str) or not project:
            raise ProviderError('A project budget scope is required')
        for name in ('project','daily','benchmark'):
            value=limits.get(name)
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<0:
                raise ProviderError('Invalid '+name+' budget')
        concurrency=limits.get('concurrency',1)
        if isinstance(concurrency,bool) or not isinstance(concurrency,int) or not 1<=concurrency<=32:
            raise ProviderError('Invalid remote concurrency limit')
        if isinstance(lease_seconds,bool) or not isinstance(lease_seconds,(int,float)) or not math.isfinite(lease_seconds) or lease_seconds<1:
            raise ProviderError('Invalid pending request lease')
        now_dt=datetime.now(timezone.utc); now=utc_now()
        lease=(now_dt+timedelta(seconds=lease_seconds)).isoformat(timespec='milliseconds').replace('+00:00','Z')
        day=now_dt.strftime('%Y-%m-%d'); call_id=call_id or uuid.uuid4().hex; metadata=metadata or {}
        db=self._connect()
        try:
            db.execute('BEGIN IMMEDIATE')
            self._expire_pending(db,now)
            dedupe_hash=metadata.get('dedupe_hash')
            if dedupe_hash:
                duplicate=db.execute("SELECT state FROM calls WHERE project=? AND dedupe_hash=? AND state IN ('pending','uncertain','conservatively_accounted') LIMIT 1",
                                     (project,dedupe_hash)).fetchone()
                if duplicate:
                    raise ProviderError('Duplicate paid request blocked by an existing '+duplicate['state']+' request')
            checks=[('project',project,limits['project']),('day',day,limits['daily'])]
            if benchmark: checks.append(('benchmark',benchmark,limits['benchmark']))
            for column,value,limit in checks:
                total=db.execute(f'SELECT COALESCE(SUM(amount),0) FROM calls WHERE {column}=?',(value,)).fetchone()[0]
                if total+amount>limit+1e-12: raise ProviderError(f'{column} budget exceeded')
            active=db.execute("SELECT COUNT(*) FROM calls WHERE state='pending'").fetchone()[0]
            if active>=concurrency: raise ProviderError('Remote concurrency limit reached for an active request')
            db.execute('''INSERT INTO calls
                (id,project,day,benchmark,amount,state,reservation_amount,accounting_kind,created_at,updated_at,
                 lease_expires_at,provider,model,task,request_hash,generation_id,provider_request_id,trace_id,
                 reconcile_attempts,max_reconcile_attempts,next_reconcile_at,reconciliation_status,
                 payload_bytes,input_token_bound,max_output_tokens,reserve_prompt_price,reserve_completion_price,trace_path,dedupe_hash)
                VALUES (?,?,?,?,?,'pending',?,'reservation',?,?,?,?,?,?,?,?,?,?,0,?,?,?,?,?,?,?,?,?,?)''',
                (call_id,project,day,benchmark,amount,amount,now,now,lease,metadata.get('provider'),metadata.get('model'),
                 metadata.get('task'),metadata.get('request_hash'),None,None,metadata.get('trace_id',call_id),
                 int(metadata.get('max_reconcile_attempts',3)),None,'not_needed',metadata.get('payload_bytes'),
                 metadata.get('input_token_bound'),metadata.get('max_output_tokens'),metadata.get('reserve_prompt_price'),
                 metadata.get('reserve_completion_price'),metadata.get('trace_path'),dedupe_hash))
            self._append_event(db,call_id,'request_pending','request-pending',amount=amount,
                               details={'project_scope':metadata.get('project_scope'),'benchmark':benchmark,
                                        'provider':metadata.get('provider'),'model':metadata.get('model'),
                                        'task':metadata.get('task'),'request_hash':metadata.get('request_hash'),
                                        'payload_bytes':metadata.get('payload_bytes'),
                                        'input_token_bound':metadata.get('input_token_bound'),
                                        'max_output_tokens':metadata.get('max_output_tokens'),
                                        'reserve_prompt_price':metadata.get('reserve_prompt_price'),
                                        'reserve_completion_price':metadata.get('reserve_completion_price'),
                                        'dedupe_hash':dedupe_hash,
                                        'trace_id':metadata.get('trace_id',call_id),'lease_expires_at':lease},occurred_at=now)
            db.commit()
            return call_id
        except Exception:
            db.rollback(); raise
        finally:
            db.close()

    def record_pricing(self, call_id, checked_at, pricing, parameters, efforts):
        with closing(self._connect()) as db, db:
            db.execute('INSERT OR IGNORE INTO call_pricing VALUES (?,?,?,?,?)',
                       (call_id,checked_at,json.dumps(pricing,sort_keys=True),json.dumps(parameters),json.dumps(efforts)))

    def record_provider_ids(self, call_id, *, generation_id=None, request_id=None, trace_id=None):
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT generation_id,provider_request_id,trace_id,state FROM calls WHERE id=?',(call_id,)).fetchone()
            if row is None: raise ProviderError('Unknown local call id')
            gen=generation_id or row['generation_id']; req=request_id or row['provider_request_id']; trace=trace_id or row['trace_id']
            details={'generation_id':gen,'provider_request_id':req,'trace_id':trace}
            idem='provider-ids:'+hashlib.sha256(json.dumps(details,sort_keys=True).encode('utf-8')).hexdigest()
            db.execute('UPDATE calls SET generation_id=?,provider_request_id=?,trace_id=?,updated_at=? WHERE id=?',
                       (gen,req,trace,utc_now(),call_id))
            self._append_event(db,call_id,'provider_identifiers_recorded',idem,details=details)
            db.commit()

    def get_call(self, call_id):
        with closing(self._connect()) as db:
            row=db.execute('SELECT * FROM calls WHERE id=?',(call_id,)).fetchone()
            return dict(row) if row else None

    def get_reconcilable(self, limit=10):
        now=utc_now()
        with closing(self._connect()) as db:
            rows=db.execute('''SELECT * FROM calls WHERE
                               (state='uncertain' AND reconciliation_status!='exhausted'
                                AND (next_reconcile_at IS NULL OR next_reconcile_at<=?)) OR
                               (state='conservatively_accounted' AND next_reconcile_at IS NOT NULL
                                AND next_reconcile_at<=?)
                               ORDER BY created_at LIMIT ?''',(now,now,limit)).fetchall()
            return [dict(row) for row in rows]

    def attach_request_metadata(self, call_id, metadata):
        allowed={'provider','model','task','request_hash','trace_id','provider_request_id','generation_id',
                 'created_at','trace_path','payload_bytes','input_token_bound','max_output_tokens',
                 'reserve_prompt_price','reserve_completion_price','dedupe_hash'}
        values={k:v for k,v in metadata.items() if k in allowed}
        if not values: return
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            columns=','.join(f'{k}=?' for k in values)
            db.execute(f'UPDATE calls SET {columns},updated_at=? WHERE id=?',(*values.values(),utc_now(),call_id))
            self._append_event(db,call_id,'request_metadata_attached','request-metadata:'+hashlib.sha256(json.dumps(values,sort_keys=True).encode('utf-8')).hexdigest(),
                               amount=None,details=values)
            db.commit()

    def record_reconciliation_attempt(self, call_id, *, method, outcome, details=None, max_attempts=None,
                                      terminal=False, retry_after_seconds=60):
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT * FROM calls WHERE id=?',(call_id,)).fetchone()
            if row is None: raise ProviderError('Unknown local call id')
            if row['state'] in ('settled','confirmed_failed'):
                db.commit(); return {'state':row['state'],'attempts':row['reconcile_attempts'],'duplicate':True}
            n=row['reconcile_attempts']+1
            limit=max_attempts if max_attempts is not None else row['max_reconcile_attempts']
            exhausted=terminal or n>=limit
            next_at=None
            if not exhausted:
                next_at=(datetime.now(timezone.utc)+timedelta(seconds=retry_after_seconds)).isoformat(timespec='milliseconds').replace('+00:00','Z')
            state='exhausted' if exhausted else 'retry_due'
            db.execute('''UPDATE calls SET reconcile_attempts=?,max_reconcile_attempts=?,next_reconcile_at=?,
                          reconciliation_status=?,updated_at=? WHERE id=?''',
                       (n,limit,next_at,state,utc_now(),call_id))
            self._append_event(db,call_id,'reconciliation_attempt',f'reconciliation-attempt-{n}',
                               amount=row['amount'],details={'method':method,'outcome':outcome,'details':details or {},
                                                             'attempt':n,'max_attempts':limit,'terminal':terminal})
            db.commit()
            return {'state':state,'attempts':n,'max_attempts':limit,'next_reconcile_at':next_at,'duplicate':False}

    def mark_uncertain(self, call_id, *, reason, details=None):
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT state,amount FROM calls WHERE id=?',(call_id,)).fetchone()
            if row is None: raise ProviderError('Unknown local call id')
            if row['state'] in ('settled','confirmed_failed','conservatively_accounted','uncertain'):
                db.commit(); return False
            db.execute("UPDATE calls SET state='uncertain',accounting_kind='reservation',updated_at=?,lease_expires_at=NULL,reconciliation_status='needed' WHERE id=?",
                       (utc_now(),call_id))
            self._append_event(db,call_id,'request_uncertain','request-uncertain',amount=row['amount'],
                               details={'reason':reason,'evidence':details or {}})
            db.commit(); return True

    def confirm_failed(self, call_id, *, reason, evidence, metrics=None):
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT state,reservation_amount,amount FROM calls WHERE id=?',(call_id,)).fetchone()
            if row is None: raise ProviderError('Unknown local call id')
            if row['state'] in ('settled','confirmed_failed'):
                raise ProviderError('Call already has a final financial outcome')
            if row['state']=='conservatively_accounted':
                raise ProviderError('Conservatively accounted call needs actual reconciliation, not failure release')
            db.execute("UPDATE calls SET state='confirmed_failed',amount=0,accounting_kind='confirmed_zero',updated_at=?,lease_expires_at=NULL,reconciliation_status='confirmed_failed' WHERE id=?",
                       (utc_now(),call_id))
            self._append_event(db,call_id,'request_confirmed_failed','terminal-outcome',amount=0,
                               details={'reason':reason,'evidence':evidence,'released_reservation_usd':row['amount']})
            if metrics:
                db.execute('INSERT OR IGNORE INTO call_metrics VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                           (call_id,metrics.get('provider'),metrics.get('model'),metrics.get('upstream_provider'),
                            metrics.get('input_tokens'),metrics.get('output_tokens'),metrics.get('reasoning_tokens'),
                            metrics.get('latency_seconds'),metrics.get('retries'),metrics.get('cost_kind','confirmed_zero'),
                            metrics.get('outcome','confirmed_failed')))
            db.commit()

    def settle(self, call_id, amount, state='settled', metrics=None, *, evidence=None):
        if state in ('rejected','confirmed_failed'):
            return self.confirm_failed(call_id,reason='Provider explicitly confirmed rejection',evidence=evidence or {'legacy_state':state},metrics=metrics)
        if state!='settled' or isinstance(amount,bool) or not isinstance(amount,(int,float)) or not math.isfinite(amount) or amount<0:
            raise ProviderError('Invalid settlement')
        accounting=(metrics or {}).get('cost_kind') or 'unclassified'
        if accounting=='actual': accounting='actual'
        elif accounting in ('estimate','reservation_estimate'): accounting='estimated'
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT state,reservation_amount,amount FROM calls WHERE id=?',(call_id,)).fetchone()
            if row is None: raise ProviderError('Unknown local call id')
            if row['state'] in ('settled','confirmed_failed'):
                raise ProviderError('Call already has a final financial outcome')
            previous=row['state']
            event_type='late_actual_reconciliation' if previous=='conservatively_accounted' and accounting=='actual' else 'request_settled'
            key='actual-reconciliation' if event_type=='late_actual_reconciliation' else 'terminal-outcome'
            db.execute("UPDATE calls SET state='settled',amount=?,accounting_kind=?,updated_at=?,lease_expires_at=NULL,reconciliation_status='settled' WHERE id=?",
                       (float(amount),accounting,utc_now(),call_id))
            self._append_event(db,call_id,event_type,key,amount=float(amount),
                               details={'previous_state':previous,'cost_kind':accounting,'evidence':evidence or {}})
            if metrics is not None:
                db.execute('INSERT OR IGNORE INTO call_metrics VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                           (call_id,metrics.get('provider'),metrics.get('model'),metrics.get('upstream_provider'),
                            metrics.get('input_tokens'),metrics.get('output_tokens'),metrics.get('reasoning_tokens'),
                            metrics.get('latency_seconds'),metrics.get('retries'),metrics.get('cost_kind'),metrics.get('outcome')))
            db.commit()

    def account_conservatively(self, call_id, *, reason, upper_bound, evidence, max_attempts=1,
                               recheck_after_seconds=None):
        if isinstance(upper_bound,bool) or not isinstance(upper_bound,(int,float)) or not math.isfinite(upper_bound) or upper_bound<0:
            raise ProviderError('Invalid conservative accounting bound')
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT state,amount,reservation_amount,reconcile_attempts FROM calls WHERE id=?',(call_id,)).fetchone()
            if row is None: raise ProviderError('Unknown local call id')
            if row['state']=='conservatively_accounted':
                db.commit(); return False
            if row['state'] in ('settled','confirmed_failed'):
                raise ProviderError('Call already has a final financial outcome')
            reservation=row['reservation_amount'] if row['reservation_amount'] is not None else row['amount']
            if upper_bound+1e-12 < reservation:
                raise ProviderError('Conservative bound is below the active reservation')
            if row['reconcile_attempts'] < max_attempts:
                raise ProviderError('Reconciliation attempts are not complete')
            now=utc_now(); next_at=None
            if recheck_after_seconds is not None and row['reconcile_attempts']>=max_attempts:
                next_at=(datetime.now(timezone.utc)+timedelta(seconds=recheck_after_seconds)).isoformat(timespec='milliseconds').replace('+00:00','Z')
            db.execute("UPDATE calls SET state='conservatively_accounted',amount=?,accounting_kind='conservative',updated_at=?,lease_expires_at=NULL,next_reconcile_at=?,reconciliation_status=? WHERE id=?",
                       (float(upper_bound),now,next_at,'delayed_recheck_scheduled' if next_at else 'exhausted',call_id))
            self._append_event(db,call_id,'conservatively_accounted','conservative-accounting',amount=float(upper_bound),
                               details={'reason':reason,'original_reservation_usd':reservation,
                                        'conservative_upper_bound_usd':float(upper_bound),'evidence':evidence})
            db.commit(); return True

