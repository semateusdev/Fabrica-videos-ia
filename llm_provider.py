"""Provider-neutral historical LLM client. Remote execution is opt-in and budgeted."""
import json
import hashlib
import math
import os
import re
import sqlite3
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE = 'https://openrouter.ai/api/v1'
ROOT = Path(__file__).resolve().parent


def sanitize(value):
    """Remove the current credential recursively from anything persisted."""
    secret = os.environ.get('OPENROUTER_API_KEY')
    if isinstance(value, str):
        return value.replace(secret, '[REDACTED]') if secret else value
    if isinstance(value, dict):
        return {sanitize(k): sanitize(v) for k,v in value.items()}
    if isinstance(value, list):
        return [sanitize(v) for v in value]
    return value


@dataclass
class Result:
    content: str
    provider: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    latency_seconds: float = 0
    retries: int = 0
    cost_usd: float | None = None
    cost_kind: str = 'unknown'
    upstream_provider: str | None = None
    pricing_snapshot: dict | None = None
    pricing_checked_at: str | None = None


from llm_errors import ProviderError
from llm_ledger import Ledger


def project_usage(project, ledger_path=None):
    """Summarize persisted usage without storing the project's personal path."""
    path=Path(ledger_path or ROOT/'llm_spending.sqlite3')
    if not path.exists(): return {'calls':[],'events':[],'settled_usd':0.0,'reserved_usd':0.0}
    with closing(sqlite3.connect(path)) as db:
        rows=db.execute('''SELECT c.id,c.day,c.amount,c.state,c.reservation_amount,c.accounting_kind,
                                  c.provider,c.model,c.task,c.request_hash,c.generation_id,c.provider_request_id,
                                  c.reconcile_attempts,c.reconciliation_status,m.input_tokens,m.output_tokens,
                                  m.reasoning_tokens,m.latency_seconds,m.retries,m.cost_kind,m.outcome
                           FROM calls c LEFT JOIN call_metrics m ON m.id=c.id WHERE c.project=? ORDER BY c.rowid''',
                        (str(Path(project).resolve()),)).fetchall()
        ids=[row[0] for row in rows]
        events=[]
        if ids:
            marks=','.join('?' for _ in ids)
            events=[dict(zip(('call_id','event_type','occurred_at','amount_usd','details'),row))
                    for row in db.execute(f'''SELECT call_id,event_type,occurred_at,amount_usd,details_json
                                               FROM call_events WHERE call_id IN ({marks}) ORDER BY event_id''',ids)]
    keys=('local_call_id','day_utc','amount_usd','state','reservation_amount_usd','accounting_kind',
          'provider','model','task','request_sha256','generation_id','provider_request_id',
          'reconciliation_attempts','reconciliation_status','input_tokens','output_tokens',
          'reasoning_tokens','latency_seconds','retries','reported_cost_kind','outcome')
    calls=[dict(zip(keys,row)) for row in rows]
    for event in events:
        try: event['details']=json.loads(event['details'])
        except (TypeError,ValueError): event['details']={}
    return {'calls':calls,'events':events,
            'settled_usd':sum(x['amount_usd'] for x in calls if x['state']=='settled'),
            'settled_actual_usd':sum(x['amount_usd'] for x in calls if x['state']=='settled' and x['accounting_kind']=='actual'),
            'settled_estimated_usd':sum(x['amount_usd'] for x in calls if x['state']=='settled' and x['accounting_kind']=='estimated'),
            'conservatively_accounted_usd':sum(x['amount_usd'] for x in calls if x['state']=='conservatively_accounted'),
            'reserved_usd':sum(x['amount_usd'] for x in calls if x['state'] in ('pending','uncertain','conservatively_accounted'))}


def load_config():
    path = os.environ.get('VIDEO_FACTORY_LLM_CONFIG')
    if not path:
        default_path = ROOT / 'llm_config.colombia.json'
        if not default_path.exists():
            return {'mode': 'local'}
        path = default_path
    with open(path, encoding='utf-8-sig') as handle:
        cfg = json.load(handle)
    if cfg.get('mode') not in ('local', 'hybrid', 'openrouter'):
        raise ProviderError('Invalid LLM mode')
    return cfg


def select_task(config, task, default_model, max_tokens):
    mode = config.get('mode', 'local')
    task_config = config.get('tasks', {}).get(task, {})
    default_provider = 'openrouter' if mode == 'openrouter' or (mode == 'hybrid' and task != 'auxiliary') else 'ollama'
    mode_defaults = config.get('remote', {}) if default_provider == 'openrouter' else config.get('local', {})
    provider = task_config.get('provider', mode_defaults.get('provider', default_provider))
    if provider not in ('ollama', 'openrouter'):
        raise ProviderError('Unknown provider')
    chosen = {**config.get('remote' if provider == 'openrouter' else 'local', {}), **task_config}
    return {**chosen, 'provider': provider, 'model': chosen.get('model', default_model), 'max_tokens': int(chosen.get('max_tokens', max_tokens))}


def configured_channel_models(config):
    """List explicitly configured models without reading credentials or networks."""
    result = []
    def valid_model(value):
        return isinstance(value, str) and 1 <= len(value) <= 200 and re.fullmatch(r'[A-Za-z0-9._:/-]+', value) is not None
    def add(provider, model, effort=None):
        if provider not in ('ollama', 'openrouter') or not valid_model(model): return
        if provider == 'openrouter' and config.get('mode') not in ('openrouter', 'hybrid'): return
        item = next((x for x in result if x['provider'] == provider and x['model'] == model), None)
        if item is None:
            item = {'provider':provider, 'model':model, 'reasoning_levels':[]}
            result.append(item)
        if provider == 'openrouter' and effort in ('minimal', 'low', 'medium', 'high', 'xhigh') and effort not in item['reasoning_levels']:
            item['reasoning_levels'].append(effort)
    local = config.get('local', {})
    if isinstance(local, dict): add('ollama', local.get('model'))
    remote = config.get('remote', {})
    if isinstance(remote, dict): add('openrouter', remote.get('model'), remote.get('reasoning_effort'))
    tasks = config.get('tasks', {})
    if isinstance(tasks, dict):
        for task, options in tasks.items():
            if not isinstance(task, str) or not isinstance(options, dict) or not valid_model(options.get('model')): continue
            try: selected = select_task(config, task, '', 1)
            except (ProviderError, TypeError, ValueError): continue
            add(selected['provider'], options['model'], selected.get('reasoning_effort'))
    return result


def validate_channel_llm(config, options):
    """Restrict choices to existing configuration; never expand remote access."""
    provider, model = options.get('llm_provider'), options.get('llm_model')
    effort = options.get('llm_reasoning')
    if not provider and not model and not effort:
        return
    match = next((item for item in configured_channel_models(config)
                  if item['provider'] == provider and item['model'] == model), None)
    if match is None:
        raise ProviderError('The selected provider and model are not configured or enabled')
    if effort is not None and effort not in match['reasoning_levels']:
        raise ProviderError('The selected reasoning level is not configured for this model')


def select_channel_task(config, task, default_model, max_tokens, options):
    validate_channel_llm(config, options)
    original = select_task(config, task, default_model, max_tokens)
    provider = options.get('llm_provider')
    if provider:
        task_config = dict(config.get('tasks', {}).get(task, {}))
        task_config.update(provider=provider, model=options['llm_model'])
        # Do not inherit a different model's reasoning default. Keep the
        # original task setting only when it belongs to this selected model.
        effort = options.get('llm_reasoning')
        if provider == 'openrouter' and effort is None:
            allowed = next(item['reasoning_levels'] for item in configured_channel_models(config)
                           if item['provider'] == provider and item['model'] == options['llm_model'])
            candidates = []
            if original['provider'] == provider and original['model'] == options['llm_model']:
                candidates.append(original.get('reasoning_effort'))
            candidates.append(config.get('remote', {}).get('reasoning_effort'))
            effort = next((candidate for candidate in candidates if candidate in allowed), None)
        task_config['reasoning_effort'] = effort if provider == 'openrouter' else None
        tasks = {**config.get('tasks', {}), task: task_config}
        selected = select_task({**config, 'tasks': tasks}, task, default_model, max_tokens)
    else:
        selected = original
    # Provider-specific defaults must not enlarge the original task cap even
    # when the channel has not explicitly specified a token limit.
    selected = {**selected, 'max_tokens': min(original['max_tokens'], selected['max_tokens'])}
    requested = options.get('llm_max_tokens')
    if requested is not None:
        if isinstance(requested, bool) or not isinstance(requested, int) or not 128 <= requested <= 16384:
            raise ProviderError('Invalid channel output token limit')
        # A channel can tighten, but not enlarge, the engine's task limit.
        selected = {**selected, 'max_tokens': min(selected['max_tokens'], requested)}
    return selected


class OpenRouter:
    def __init__(self, ledger, session=requests):
        self.ledger, self.session = ledger, session

    def _key(self):
        key = os.environ.get('OPENROUTER_API_KEY')
        if not key:
            raise ProviderError('OPENROUTER_API_KEY is missing')
        return key

    def _get(self, endpoint, authenticated=False, timeout=20, retries=1):
        headers = {'Authorization': 'Bearer ' + self._key()} if authenticated else {}
        retries = int(retries)
        if retries < 0 or retries > 2: raise ProviderError('GET retries must be between 0 and 2')
        for attempt in range(retries + 1):
            try:
                response = self.session.get(BASE + endpoint, headers=headers, timeout=timeout)
                if response.status_code in (429,500,502,503,504) and attempt < retries:
                    time.sleep(0.25 * (attempt+1)); continue
                if response.status_code != 200:
                    raise ProviderError(f'OpenRouter HTTP {response.status_code} on {endpoint}')
                return response.json()
            except requests.RequestException as exc:
                if attempt < retries:
                    time.sleep(0.25 * (attempt+1)); continue
                raise ProviderError(f'OpenRouter connectivity failure: {type(exc).__name__}') from None
            except ValueError:
                raise ProviderError('OpenRouter returned malformed JSON') from None

    def smoke_auth(self):
        data = self._get('/key', authenticated=True)
        if not isinstance(data.get('data'), dict):
            raise ProviderError('Invalid authentication response')
        return {'authenticated': True}

    def model(self, model, retries=1):
        data = self._get('/models', retries=retries)
        if not isinstance(data, dict) or not isinstance(data.get('data'), list):
            raise ProviderError('Malformed model catalog')
        for item in data.get('data', []):
            if isinstance(item, dict) and item.get('id') == model:
                return item
        raise ProviderError('Requested model is unavailable in OpenRouter catalog: ' + model)

    def _reconciliation_result(self, response):
        try: body=response.json()
        except (ValueError,AttributeError): body={}
        error=body.get('error') if isinstance(body,dict) else None
        return body, (error.get('code') if isinstance(error,dict) else None)

    def reconcile_call(self, call_id, *, max_attempts=3, force=False):
        """Reconcile metadata only; this method never resubmits a completion."""
        row=self.ledger.get_call(call_id)
        if row is None: raise ProviderError('Unknown local call id')
        if row['state'] in ('settled','confirmed_failed'):
            return {'call_id':call_id,'status':row['state'],'duplicate':True}
        if row['state']=='pending':
            self.ledger.recover_expired_pending()
            row=self.ledger.get_call(call_id)
            if row and row['state']=='pending':
                return {'call_id':call_id,'status':'pending','reason':'request lease remains active'}
        if row is None: raise ProviderError('Unknown local call id')
        next_at=row.get('next_reconcile_at')
        if not force and next_at:
            try:
                due=datetime.fromisoformat(next_at.replace('Z','+00:00')) <= datetime.now(timezone.utc)
            except (TypeError,ValueError):
                due=False
            if not due:
                return {'call_id':call_id,'status':row['state'],'reason':'reconciliation backoff is active'}
        key=self._key(); headers={'Authorization':'Bearer '+key,'Accept':'application/json'}
        method='GET /generation'; outcome=None; details={}; terminal=False
        if row.get('generation_id'):
            generation_id=row['generation_id']
            if not re.fullmatch(r'gen-[0-9A-Za-z-]{1,128}',generation_id):
                outcome='invalid_generation_id'; details={'generation_id_present':True}; terminal=True
            else:
                try:
                    response=self.session.get(BASE+'/generation',headers=headers,params={'id':generation_id},timeout=15,allow_redirects=False)
                    body,code=self._reconciliation_result(response)
                    if response.status_code==200 and isinstance(body.get('data'),dict):
                        data=body['data']; cost=data.get('total_cost',data.get('usage'))
                        request_id=data.get('request_id')
                        self.ledger.record_provider_ids(call_id,generation_id=data.get('id',generation_id),request_id=request_id)
                        if isinstance(cost,(int,float)) and not isinstance(cost,bool) and math.isfinite(cost) and cost>=0:
                            metrics={'provider':'openrouter','model':data.get('model') or row.get('model'),
                                     'upstream_provider':data.get('provider_name'),
                                     'input_tokens':data.get('tokens_prompt') or data.get('native_tokens_prompt'),
                                     'output_tokens':data.get('tokens_completion') or data.get('native_tokens_completion'),
                                     'reasoning_tokens':data.get('native_tokens_reasoning'),
                                     'latency_seconds':(data.get('generation_time') or 0)/1000,
                                     'retries':0,'cost_kind':'actual','outcome':'generation_metadata_reconciled'}
                            self.ledger.settle(call_id,cost,metrics=metrics,evidence={'endpoint':'/generation','generation_id':generation_id,'request_id':request_id})
                            return {'call_id':call_id,'status':'settled','cost_usd':cost,'cost_kind':'actual','source':'generation_endpoint'}
                        outcome='generation_metadata_without_cost'; details={'http_status':200,'generation_record_found':True}
                    else:
                        outcome=f'http_{response.status_code}'; details={'http_status':response.status_code,'api_error_code':code}
                        terminal=response.status_code in (401,403)
                except requests.RequestException as exc:
                    outcome='transport_'+type(exc).__name__; details={'endpoint':'/generation'}
        else:
            # The generation lookup requires an OpenRouter gen-* identifier.
            # If no ID was captured, probe the documented management analytics
            # schema before deciding whether an exact trace-correlated lookup exists.
            method='GET /analytics/meta; POST /analytics/query when correlation is supported'
            try:
                response=self.session.get(BASE+'/analytics/meta',headers=headers,timeout=15,allow_redirects=False)
                meta,code=self._reconciliation_result(response)
                if response.status_code!=200 or not isinstance(meta.get('data'),dict):
                    outcome=f'analytics_meta_http_{response.status_code}'; details={'http_status':response.status_code,'api_error_code':code}
                    terminal=response.status_code in (401,403)
                else:
                    dims={x.get('name') for x in meta['data'].get('dimensions',[]) if isinstance(x,dict)}
                    metric_names={x.get('name') for x in meta['data'].get('metrics',[]) if isinstance(x,dict)}
                    marker=row.get('trace_id')
                    dimension='trace_id' if 'trace_id' in dims else ('external_user' if 'external_user' in dims else None)
                    if not marker or not dimension or 'total_usage' not in metric_names:
                        outcome='analytics_has_no_exact_request_correlation'; details={'trace_id_available':bool(marker),'correlation_dimension_available':bool(dimension),'cost_metric_available':'total_usage' in metric_names}
                        terminal=True
                    else:
                        created=row.get('created_at') or utc_now()
                        start=(datetime.fromisoformat(created.replace('Z','+00:00'))-timedelta(minutes=3)).isoformat(timespec='seconds').replace('+00:00','Z')
                        end=(datetime.fromisoformat(created.replace('Z','+00:00'))+timedelta(minutes=5)).isoformat(timespec='seconds').replace('+00:00','Z')
                        query={'metrics':['total_usage','request_count'],'dimensions':[dimension,'generation_id'],
                               'filters':[{'field':dimension,'operator':'eq','value':marker}],
                               'time_range':{'start':start,'end':end},'limit':10}
                        result=self.session.post(BASE+'/analytics/query',headers={**headers,'Content-Type':'application/json'},json=query,timeout=20,allow_redirects=False)
                        body,query_code=self._reconciliation_result(result)
                        payload=body.get('data',{}) if isinstance(body,dict) else {}
                        rows=payload.get('data',[]) if isinstance(payload,dict) else []
                        exact=[x for x in rows if isinstance(x,dict) and x.get(dimension)==marker and x.get('request_count')==1]
                        if result.status_code==200 and len(exact)==1:
                            rowdata=exact[0]; cost=rowdata.get('total_usage'); gen=rowdata.get('generation_id')
                            if isinstance(cost,(int,float)) and not isinstance(cost,bool) and math.isfinite(cost) and cost>=0:
                                self.ledger.record_provider_ids(call_id,generation_id=gen,trace_id=marker)
                                self.ledger.settle(call_id,cost,metrics={'provider':'openrouter','model':row.get('model'),
                                    'latency_seconds':0,'retries':0,'cost_kind':'actual','outcome':'analytics_exact_trace_reconciled'},
                                    evidence={'endpoint':'/analytics/query','correlation_dimension':dimension,'trace_id':marker,'generation_id':gen})
                                return {'call_id':call_id,'status':'settled','cost_usd':cost,'cost_kind':'actual','source':'analytics_exact_trace'}
                            outcome='analytics_match_missing_cost'; details={'http_status':200,'unique_exact_row':True}
                        else:
                            outcome=f'analytics_query_http_{result.status_code}' if result.status_code!=200 else 'analytics_query_ambiguous'
                            details={'http_status':result.status_code,'api_error_code':query_code,'matching_rows':len(exact)}
                            terminal=result.status_code in (401,403)
            except requests.RequestException as exc:
                outcome='analytics_transport_'+type(exc).__name__; details={'endpoint':'/analytics/meta'}
        attempt=self.ledger.record_reconciliation_attempt(call_id,method=method,outcome=outcome or 'no_exact_usage',
            details=details,max_attempts=max_attempts,terminal=terminal,retry_after_seconds=60)
        if attempt['state']=='exhausted':
            row=self.ledger.get_call(call_id)
            bound=row.get('reservation_amount')
            if bound is not None:
                self.ledger.account_conservatively(call_id,reason='Exact OpenRouter usage could not be recovered within bounded, supported reconciliation.',
                    upper_bound=bound,max_attempts=attempt['attempts'],evidence={'method':method,'outcome':outcome,'details':details,
                        'request_id_available':bool(row.get('provider_request_id')),'generation_id_available':bool(row.get('generation_id')),
                        'reservation_upper_bound_usd':bound},recheck_after_seconds=3600 if not terminal else None)
                return {'call_id':call_id,'status':'conservatively_accounted','cost_usd':bound,'cost_kind':'conservative',
                        'reconciliation':outcome}
        return {'call_id':call_id,'status':'uncertain','reconciliation':outcome,'attempt':attempt}

    def recover_unresolved(self, max_calls=3):
        """Startup recovery: only query metadata for old uncertain calls; never replay inference."""
        self.ledger.recover_expired_pending()
        outcomes=[]
        for row in self.ledger.get_reconcilable(limit=max_calls):
            outcomes.append(self.reconcile_call(row['id']))
        return outcomes

    def generate(self, *, instruction, data, schema, task, project, config, benchmark=None, observer=None, lifecycle=None):
        key = self._key()
        model = config['model']
        details = self.model(model, retries=config.get('retries',1))
        pricing_checked_at = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        supported = details.get('supported_parameters', [])
        if not isinstance(supported, list):
            raise ProviderError('Malformed model capability metadata')
        reasoning_info = details.get('reasoning')
        if not isinstance(reasoning_info, dict):
            reasoning_info = {}
        reasoning = config.get('reasoning_effort')
        if reasoning and not any(x in supported for x in ('reasoning', 'reasoning_effort')):
            raise ProviderError('Model does not advertise reasoning support')
        if reasoning:
            supported_efforts = reasoning_info.get('supported_efforts')
            if not isinstance(supported_efforts, list) or reasoning not in supported_efforts:
                raise ProviderError('Requested reasoning effort is not advertised for this model')
        if 'structured_outputs' not in supported:
            raise ProviderError('Model does not advertise structured output support')
        pricing = details.get('pricing', {})
        try:
            prompt_price, completion_price = float(pricing['prompt']), float(pricing['completion'])
            tiers = [pricing] + pricing.get('overrides', [])
            reserve_prompt = max(float(t.get(k, 0) or 0) for t in tiers for k in ('prompt', 'input_cache_write', 'input_cache_read'))
            reserve_completion = max(float(t.get('completion', 0) or 0) for t in tiers)
            if min(prompt_price, completion_price, reserve_prompt, reserve_completion) < 0 or max(prompt_price, completion_price, reserve_prompt, reserve_completion) == float('inf'):
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise ProviderError('Missing or invalid model pricing; paid execution blocked') from None
        messages = [{'role':'system','content':instruction}, {'role':'user','content':json.dumps(data, ensure_ascii=False)}]
        max_tokens = int(config['max_tokens'])
        if max_tokens < 1 or max_tokens > 16384:
            raise ProviderError('Invalid output token limit')
        try:
            timeout = float(config.get('timeout', 120))
            if not math.isfinite(timeout) or not 1 <= timeout <= 3600:
                raise ValueError()
        except (TypeError, ValueError):
            raise ProviderError('Invalid request timeout') from None
        payload = {'model':model, 'messages':messages, 'max_tokens':max_tokens,
                   'response_format':{'type':'json_schema','json_schema':{'name':'result','strict':False,'schema':schema}},
                   'provider':{'allow_fallbacks':False,'require_parameters':True}, 'usage':{'include':True}}
        if reasoning:
            if 'reasoning' in supported:
                payload['reasoning'] = {'effort':reasoning}
            else:
                payload['reasoning_effort'] = reasoning
        payload['user']='0'*32
        payload['trace']={'trace_id':'0'*32,'trace_name':'comfy-auto-llm'}
        max_retries = config.get('generation_retries', 0)
        if isinstance(max_retries, bool) or not isinstance(max_retries, int) or not 0 <= max_retries <= 2:
            raise ProviderError('Generation retries must be between 0 and 2')
        # UTF-8 byte count plus schema overhead is deliberately over-reserved.
        # The estimate is retained as a worst-case exposure, not presented as a charge.
        input_bound = len(json.dumps(payload, ensure_ascii=False).encode('utf-8')) * 2 + 1024
        estimate = input_bound * reserve_prompt + max_tokens * reserve_completion
        limits = {'project':0.25,'daily':1.0,'benchmark':2.0,'concurrency':1, **config.get('limits', {})}
        started = time.monotonic()
        retries = 0
        def start_attempt():
            call_id=uuid.uuid4().hex
            payload['user']=call_id
            payload['trace']={'trace_id':call_id,'trace_name':'comfy-auto-llm'}
            request_hash=hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True).encode('utf-8')).hexdigest()
            semantic_payload={k:v for k,v in payload.items() if k not in ('user','trace')}
            dedupe_hash=hashlib.sha256(json.dumps(semantic_payload,ensure_ascii=False,sort_keys=True).encode('utf-8')).hexdigest()
            payload_bytes=len(json.dumps(payload,ensure_ascii=False).encode('utf-8'))
            saved_id=self.ledger.reserve(project,benchmark,estimate,limits,call_id=call_id,
                lease_seconds=timeout+60,metadata={'provider':'openrouter','model':model,'task':task,
                    'request_hash':request_hash,'dedupe_hash':dedupe_hash,'trace_id':call_id,
                    'payload_bytes':payload_bytes,'input_token_bound':input_bound,'max_output_tokens':max_tokens,
                    'reserve_prompt_price':reserve_prompt,'reserve_completion_price':reserve_completion})
            self.ledger.record_pricing(saved_id,pricing_checked_at,pricing,supported,reasoning_info.get('supported_efforts'))
            if lifecycle is not None:
                lifecycle({'event':'request_pending','local_call_id':saved_id,'trace_id':saved_id,
                           'request_hash':request_hash,'reserved_amount_usd':estimate,
                           'request_payload':sanitize(payload),'lease_expires_seconds':timeout+60})
            return saved_id
        call_id=start_attempt()
        while True:
            try:
                response = self.session.post(BASE + '/chat/completions', headers={'Authorization':'Bearer '+key},
                                             json=payload, timeout=timeout)
            except requests.RequestException as exc:
                # The request may have been billed. Never retry an ambiguous outcome.
                self.ledger.mark_uncertain(call_id,reason='Connection failure after request submission; provider billing is unknown.',
                                           details={'exception_type':type(exc).__name__})
                if lifecycle is not None:
                    lifecycle({'event':'request_uncertain','local_call_id':call_id,'reason':'connection_failure',
                               'exception_type':type(exc).__name__})
                raise ProviderError('Ambiguous OpenRouter request: ' + type(exc).__name__) from None
            if response.status_code == 200:
                break
            if observer is not None:
                observer(sanitize(payload), sanitize({'http_status': response.status_code,
                                                     'body': getattr(response, 'text', None)}))
            headers=getattr(response,'headers',{}) or {}
            request_id=headers.get('x-openrouter-request-id') or headers.get('x-request-id')
            if response.status_code in (400,401,402,403,404,422,429):
                self.ledger.confirm_failed(call_id,reason='OpenRouter returned an explicit rejected HTTP response.',
                    evidence={'http_status':response.status_code,'response_body':sanitize(getattr(response,'text',None)),
                              'provider_request_id':request_id},
                    metrics={'provider':'openrouter','model':model,'latency_seconds':time.monotonic()-started,
                             'retries':retries,'cost_kind':'confirmed_zero','outcome':f'http_{response.status_code}'})
                if request_id: self.ledger.record_provider_ids(call_id,request_id=request_id)
                if lifecycle is not None:
                    lifecycle({'event':'request_confirmed_failed','local_call_id':call_id,
                               'http_status':response.status_code,'provider_request_id':request_id})
            if response.status_code == 429 and retries < max_retries:
                retries += 1
                time.sleep(min(0.5 * retries, 1.0))
                call_id=start_attempt()
                continue
            if response.status_code not in (400,401,402,403,404,422,429):
                self.ledger.mark_uncertain(call_id,reason='Provider returned a response that does not prove non-billing.',
                                           details={'http_status':response.status_code,'provider_request_id':request_id})
                if lifecycle is not None:
                    lifecycle({'event':'request_uncertain','local_call_id':call_id,
                               'reason':'ambiguous_http_response','http_status':response.status_code})
            category = {400:'invalid or unsupported parameters', 401:'authentication failed',
                        402:'insufficient credits', 403:'access denied', 404:'model or endpoint unavailable',
                        422:'invalid request', 429:'rate limit reached'}.get(response.status_code, 'upstream error')
            raise ProviderError(f'OpenRouter HTTP {response.status_code}: {category}; request stopped')
        try:
            try:
                envelope = response.json()
            except ValueError:
                if observer is not None:
                    observer(sanitize(payload), sanitize({'http_status': 200,
                                                         'malformed_body': getattr(response, 'text', None)}))
                self.ledger.mark_uncertain(call_id,reason='HTTP 200 response could not be decoded; billing is unknown.',
                                           details={'http_status':200,'body_malformed':True})
                if lifecycle is not None:
                    lifecycle({'event':'request_uncertain','local_call_id':call_id,'reason':'malformed_provider_response'})
                raise
            if not isinstance(envelope,dict):
                self.ledger.mark_uncertain(call_id,reason='HTTP 200 response envelope has the wrong type.',
                                           details={'http_status':200,'body_type':type(envelope).__name__})
                raise ValueError('Malformed provider envelope')
            headers=getattr(response,'headers',{}) or {}
            header_generation=headers.get('x-openrouter-generation-id')
            header_request=headers.get('x-openrouter-request-id') or headers.get('x-request-id')
            body_id=envelope.get('id')
            generation_id=header_generation or (body_id if isinstance(body_id,str) and body_id.startswith('gen-') else None)
            request_id=header_request or (body_id if isinstance(body_id,str) and not body_id.startswith('gen-') else None)
            self.ledger.record_provider_ids(call_id,generation_id=generation_id,request_id=request_id,trace_id=call_id)
            if lifecycle is not None:
                lifecycle({'event':'provider_response_metadata','local_call_id':call_id,
                           'generation_id':generation_id,'provider_request_id':request_id})
            if observer is not None: observer(sanitize(payload), sanitize(envelope))
            usage = envelope.get('usage') or {}
            if not isinstance(usage,dict): usage={}
            actual = usage.get('cost')
            input_tokens = usage.get('prompt_tokens')
            output_tokens = usage.get('completion_tokens')
            reason = (usage.get('completion_tokens_details') or {}).get('reasoning_tokens')
            try:
                if actual is not None:
                    cost, kind = float(actual), 'actual'
                elif isinstance(input_tokens,int) and isinstance(output_tokens,int):
                    cost, kind = input_tokens*reserve_prompt + output_tokens*reserve_completion, 'estimate'
                else:
                    cost, kind = estimate, 'reservation_estimate'
            except (TypeError,ValueError,OverflowError):
                self.ledger.mark_uncertain(call_id,reason='Provider usage contained invalid cost or token values.',
                                           details={'usage_present':bool(usage)})
                raise ProviderError('Provider usage metadata was malformed; request not retried') from None
            if not 0 <= cost < float('inf'):
                self.ledger.mark_uncertain(call_id,reason='Provider usage contained an invalid cost; billing is unknown.',
                                           details={'usage_present':bool(usage)})
                raise ValueError()
            metrics = {'provider':'openrouter', 'model':envelope.get('model',model),
                'upstream_provider':envelope.get('provider'), 'input_tokens':input_tokens,
                'output_tokens':output_tokens, 'reasoning_tokens':reason,
                'latency_seconds':time.monotonic()-started, 'retries':retries,
                'cost_kind':kind, 'outcome':'response_received'}
            if kind=='reservation_estimate':
                self.ledger.mark_uncertain(call_id,reason='Response had no usage or cost metadata.',
                                           details={'generation_id':generation_id,'provider_request_id':request_id})
            else:
                self.ledger.settle(call_id, cost, metrics=metrics,
                                   evidence={'source':'chat_completion_response','cost_kind':kind,
                                             'generation_id':generation_id,'provider_request_id':request_id})
            if envelope.get('model', model) != model:
                raise ProviderError('OpenRouter returned a different model; response rejected')
            if envelope['choices'][0].get('finish_reason') == 'length':
                raise ProviderError('OpenRouter output token limit reached; response incomplete')
            content = envelope['choices'][0]['message']['content']
            result = Result(content, 'openrouter', envelope.get('model', model), input_tokens, output_tokens,
                            reason, time.monotonic()-started, retries, cost, kind, envelope.get('provider'),
                            pricing, pricing_checked_at)
            parsed = json.loads(content)
            from llm_schema import validate
            problems = validate(parsed, schema)
            if problems:
                raise ProviderError("Structured response failed schema validation: " + "; ".join(problems[:5]))
            return parsed, result, payload, envelope
        except (KeyError, IndexError, TypeError, ValueError):
            raise ProviderError('Malformed OpenRouter response or structured output; request not retried') from None


def ollama_generate(instruction, data, schema, config, trace=None, gpu_lock=None, before_ollama=None):
    """Preserve the existing GPU lock, Comfy coordination and Ollama JSON API."""
    import urllib.error
    import urllib.request
    if gpu_lock is None or before_ollama is None:
        from gpu_coordinator import gpu_lock, before_ollama
    from scene_planner import OLLAMA_URL
    if config.get('reasoning_effort'):
        raise ProviderError('Ollama reasoning effort is not supported by this adapter')
    payload={'model':config['model'],'stream':False,'format':schema,'keep_alive':0,'think':False,
             'options':{'temperature':0.2,'num_ctx':16384,'num_predict':config['max_tokens']},
             'messages':[{'role':'system','content':instruction},{'role':'user','content':json.dumps(data,ensure_ascii=False)}]}
    req=urllib.request.Request(OLLAMA_URL,data=json.dumps(payload).encode('utf-8'),headers={'Content-Type':'application/json'},method='POST')
    record={'url':OLLAMA_URL,'request':payload,'status':'started'}
    if trace is not None: trace(record)
    started=time.monotonic()
    try:
        with gpu_lock():
            before_ollama()
            with urllib.request.urlopen(req,timeout=float(config.get('timeout',600))) as response: result=json.load(response)
        record['response']=result
        record['status']='completed'
        try: parsed=json.loads(result['message']['content'])
        except (KeyError,TypeError,ValueError) as exc: raise ValueError('Malformed local model response') from exc
        from llm_schema import validate
        record['schema_errors']=validate(parsed,schema)
        record['metrics']=vars(Result(result['message']['content'],'ollama',result.get('model',config['model']),result.get('prompt_eval_count'),result.get('eval_count'),None,time.monotonic()-started,0,0.0,'local_no_api_charge'))
        return parsed
    except (urllib.error.URLError, TimeoutError) as exc:
        record['status']='failed'
        record['error']={'type':'ProviderError','message':'Ollama connectivity failure: '+type(exc).__name__}
        record['elapsed_seconds']=time.monotonic()-started
        raise ProviderError(record['error']['message']) from None
    except Exception as exc:
        record['status']='failed'
        record['error']={'type':type(exc).__name__,'message':str(exc)}
        record['elapsed_seconds']=time.monotonic()-started
        raise
    finally:
        if trace is not None: trace(record)


def generate_json(instruction, data, schema, *, task, default_model, max_tokens, project, trace=None, gpu_lock=None, before_ollama=None, project_budget=None, channel_llm=None):
    """Route a historical JSON task without exposing provider mechanics to callers."""
    config=load_config()
    if project_budget is not None:
        if isinstance(project_budget, bool) or not isinstance(project_budget, (float, int)) or not math.isfinite(project_budget) or project_budget < 0:
            raise ProviderError('Invalid channel project budget')
        limits = dict(config.get('limits', {}))
        current = limits.get('project', 0.25)
        if isinstance(current, bool) or not isinstance(current, (float, int)) or not math.isfinite(current) or current < 0:
            raise ProviderError('Invalid global project budget')
        limits['project'] = min(current, project_budget)
        config = {**config, 'limits': limits}
    selected=select_channel_task(config,task,default_model,max_tokens,channel_llm) if channel_llm else select_task(config,task,default_model,max_tokens)
    if selected['provider']=='ollama':
        return ollama_generate(instruction,data,schema,selected,trace,gpu_lock,before_ollama)
    if not project:
        raise ProviderError('Remote LLM calls require a project budget scope')
    client=OpenRouter(Ledger(ROOT/'llm_spending.sqlite3'))
    record={'url':BASE+'/chat/completions','request':{'messages':[{'role':'system','content':instruction},{'role':'user','content':json.dumps(data,ensure_ascii=False)}],'schema':schema,'model':selected['model']},'status':'started','stage':task}
    if trace is not None: trace(record)
    started=time.monotonic()
    def lifecycle(event):
        event=sanitize(event)
        record.setdefault('lifecycle_events',[]).append(event)
        if event.get('local_call_id'): record['local_call_id']=event['local_call_id']
        if event.get('trace_id'): record['trace_id']=event['trace_id']
        if event.get('request_hash'): record['request_sha256']=event['request_hash']
        if event.get('request_payload'): record['request']=event['request_payload']
        if event.get('generation_id'): record['generation_id']=event['generation_id']
        if event.get('provider_request_id'): record['provider_request_id']=event['provider_request_id']
        if event.get('reserved_amount_usd') is not None: record['reserved_amount_usd']=event['reserved_amount_usd']
        if trace is not None: trace(record)
    try:
        def observe(payload,envelope):
            record['request']=payload; record['response_raw']=envelope
            record.setdefault('response_history',[]).append(envelope)
            if trace is not None: trace(record)
        # Reconcile stale/uncertain requests before reserving a new call. This
        # is metadata-only and never resubmits an earlier inference request.
        client.recover_unresolved(max_calls=3)
        parsed,metrics,payload,envelope=client.generate(instruction=instruction,data=data,schema=schema,task=task,project=project,benchmark=config.get('benchmark'),config={**selected,'limits':config.get('limits',{})},observer=observe,lifecycle=lifecycle)
        record.update({'request':payload,'response':{'message':{'content':json.dumps(parsed,ensure_ascii=False)}},'metrics':vars(metrics),'status':'completed'})
        return parsed
    except Exception as exc:
        record.update({'status':'failed','error':{'type':type(exc).__name__,'message':str(exc)},
                       'elapsed_seconds':time.monotonic()-started})
        raise
    finally:
        if trace is not None: trace(record)
