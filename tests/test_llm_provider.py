import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import requests
from llm_provider import Ledger, OpenRouter, ProviderError, select_task

class Response:
    def __init__(self, status, body): self.status_code, self.body = status, body
    def json(self): return self.body

class Session:
    def __init__(self): self.posts=[]; self.status=200; self.failure=None
    def get(self, url, **kwargs):
        if url.endswith('/key'): return Response(200, {'data':{}})
        return Response(200, {'data':[{'id':'example/model','supported_parameters':['reasoning','structured_outputs'], 'reasoning':{'supported_efforts':['low','medium']}, 'pricing':{'prompt':'0.000001','completion':'0.000002'}}]})
    def post(self, url, **kwargs):
        self.posts.append(kwargs)
        if self.failure: raise self.failure
        return Response(self.status, {'model':'example/model','choices':[{'message':{'content':'{"ok":true}'}}], 'usage':{'prompt_tokens':20,'completion_tokens':10,'cost':0.00004,'completion_tokens_details':{'reasoning_tokens':3}}})

class Providers(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.session=Session(); self.client=OpenRouter(Ledger(Path(self.tmp.name)/'ledger.db'),self.session)
        self.config={'model':'example/model','max_tokens':100,'reasoning_effort':'medium'}
        self.env=patch.dict(os.environ, {'OPENROUTER_API_KEY':'dummy-secret'}); self.env.start(); self.addCleanup(self.env.stop)
    def call(self, data=None): return self.client.generate(instruction='test',data=data or {'value':1},schema={'type':'object'},task='context',project='project',config=self.config,benchmark='bench')
    def test_usage_and_capabilities(self):
        parsed,result,payload,envelope=self.call()
        self.assertTrue(parsed['ok']); self.assertEqual(result.cost_kind,'actual'); self.assertEqual(result.reasoning_tokens,3)
        self.assertNotIn('dummy-secret',json.dumps(payload)); self.assertEqual(payload['reasoning']['effort'],'medium')
        self.assertEqual(result.pricing_snapshot['prompt'],'0.000001')
        import sqlite3
        db=sqlite3.connect(Path(self.tmp.name)/'ledger.db')
        try: row=db.execute('select pricing_json,supported_efforts_json from call_pricing').fetchone()
        finally: db.close()
        self.assertIn('0.000001',row[0]); self.assertIn('medium',row[1])
    def test_budget_blocks_before_post(self):
        self.config['limits']={'project':0.000001}
        with self.assertRaisesRegex(ProviderError,'budget'): self.call()
        self.assertFalse(self.session.posts)
    def test_nonfinite_budget_is_rejected_before_post(self):
        self.config['limits']={'daily':float('nan')}
        with self.assertRaisesRegex(ProviderError,'Invalid daily budget'): self.call()
        self.assertFalse(self.session.posts)
    def test_failed_json_preserves_reported_usage(self):
        self.session.post=lambda *a,**k: Response(200,{'model':'example/model','choices':[], 'usage':{'prompt_tokens':9,'completion_tokens':3,'cost':0.00003}})
        with self.assertRaisesRegex(ProviderError,'Malformed'): self.call()
        import sqlite3
        db=sqlite3.connect(Path(self.tmp.name)/'ledger.db')
        try:
            row=db.execute('select c.state,c.amount,m.input_tokens,m.output_tokens,m.cost_kind from calls c join call_metrics m on c.id=m.id').fetchone()
        finally: db.close()
        self.assertEqual(row,('settled',0.00003,9,3,'actual'))
    def test_rate_limit_retry_is_bounded_and_recorded(self):
        responses=iter([Response(429,{}),Response(200,{'model':'example/model','choices':[{'message':{'content':'{"ok":true}'}}], 'usage':{'prompt_tokens':2,'completion_tokens':1,'cost':0.00001}})])
        self.session.post=lambda *a,**k: next(responses)
        self.config['generation_retries']=1
        with patch('llm_provider.time.sleep'):
            parsed,result,_,_=self.call()
        self.assertTrue(parsed['ok']); self.assertEqual(result.retries,1)
    def test_benchmark_budget_is_cumulative_across_projects(self):
        ledger=self.client.ledger
        limits={'project':1.0,'daily':1.0,'benchmark':0.15,'concurrency':1}
        first=ledger.reserve('a','b',0.10,limits); ledger.settle(first,0.10)
        with self.assertRaisesRegex(ProviderError,'benchmark budget'):
            ledger.reserve('other-project','b',0.06,limits)
    def test_daily_budget_is_cumulative_across_projects(self):
        ledger=self.client.ledger
        limits={'project':1.0,'daily':0.15,'benchmark':1.0,'concurrency':1}
        first=ledger.reserve('a',None,0.1,limits); ledger.settle(first,0.1)
        with self.assertRaisesRegex(ProviderError,'day budget'):
            ledger.reserve('other-project',None,0.06,limits)
    def test_project_budget_is_cumulative_across_benchmarks(self):
        ledger=self.client.ledger
        limits={'project':0.15,'daily':1.0,'benchmark':1.0,'concurrency':1}
        first=ledger.reserve('a','b1',0.1,limits); ledger.settle(first,0.1)
        with self.assertRaisesRegex(ProviderError,'project budget'):
            ledger.reserve('a','b2',0.06,limits)
    def test_project_usage_is_scoped_and_omits_path(self):
        from llm_provider import project_usage
        project=Path(self.tmp.name)/'project'
        call=self.client.ledger.reserve(str(project.resolve()),'b',0.1,
                {'project':1.0,'daily':1.0,'benchmark':1.0,'concurrency':1})
        self.client.ledger.settle(call,0.02,metrics={'provider':'openrouter','model':'example/model','cost_kind':'actual'})
        summary=project_usage(project,Path(self.tmp.name)/'ledger.db')
        self.assertAlmostEqual(summary['settled_usd'],0.02)
        self.assertNotIn(str(project),json.dumps(summary))
    def test_different_returned_model_is_rejected_and_charged(self):
        self.session.post=lambda *a,**k: Response(200,{'model':'other/model','choices':[{'message':{'content':'{"ok":true}'}}], 'usage':{'cost':0.00003}})
        with self.assertRaisesRegex(ProviderError,'different model'): self.call()
        import sqlite3
        db=sqlite3.connect(Path(self.tmp.name)/'ledger.db')
        try: row=db.execute('select state,amount from calls').fetchone()
        finally: db.close()
        self.assertEqual(row,('settled',0.00003))
    def test_ambiguous_request_is_not_auto_retried_and_does_not_block_unrelated_call(self):
        self.session.failure=requests.Timeout()
        with self.assertRaisesRegex(ProviderError,'Ambiguous'): self.call()
        self.assertEqual(len(self.session.posts),1)
        import sqlite3
        db=sqlite3.connect(Path(self.tmp.name)/'ledger.db')
        try: state=db.execute('select state from calls').fetchone()[0]
        finally: db.close()
        self.assertEqual(state,'uncertain')
        self.session.failure=None
        self.call({'value':2})
        self.assertEqual(len(self.session.posts),2)
    def test_auth_rejection_does_not_reserve_forever(self):
        self.session.status=401
        with self.assertRaisesRegex(ProviderError,'401'): self.call()
        with self.assertRaisesRegex(ProviderError,'401'): self.call()
    def test_missing_capability_blocks(self):
        self.client.model=lambda model, **kwargs: {'supported_parameters':[], 'pricing':{'prompt':'0','completion':'0'}}
        with self.assertRaisesRegex(ProviderError,'reasoning'): self.call()
        self.assertFalse(self.session.posts)
    def test_unadvertised_reasoning_effort_blocks(self):
        self.config['reasoning_effort']='high'
        with self.assertRaisesRegex(ProviderError,'effort is not advertised'): self.call()
        self.assertFalse(self.session.posts)
    def test_parameter_support_is_required_for_upstream(self):
        _,_,payload,_=self.call()
        self.assertTrue(payload['provider']['require_parameters'])
    def test_reasoning_shorthand_only_when_advertised(self):
        self.client.model=lambda model, **kwargs: {'supported_parameters':['reasoning_effort','structured_outputs'],
            'reasoning':{'supported_efforts':['medium']},'pricing':{'prompt':'0.000001','completion':'0.000002'}}
        _,_,payload,_=self.call()
        self.assertEqual(payload['reasoning_effort'],'medium')
        self.assertNotIn('reasoning',payload)
    def test_invalid_timeout_fails_before_reserving(self):
        self.config['timeout']=float('nan')
        with self.assertRaisesRegex(ProviderError,'Invalid request timeout'): self.call()
        self.assertFalse(self.session.posts)
    def test_local_and_hybrid_routing(self):
        self.assertEqual(select_task({'mode':'local'},'scene_planning','local',42)['provider'],'ollama')
        config={'mode':'hybrid','remote':{'model':'example/model'}}
        self.assertEqual(select_task(config,'scene_planning','local',42)['provider'],'openrouter')
        self.assertEqual(select_task(config,'auxiliary','local',42)['provider'],'ollama')
    def test_task_provider_override_inherits_correct_provider_defaults(self):
        config={'mode':'hybrid','remote':{'model':'remote-model','reasoning_effort':'medium'},
                'local':{'model':'local-model'},'tasks':{'scene_planning':{'provider':'ollama'}}}
        selected=select_task(config,'scene_planning','fallback',42)
        self.assertEqual(selected['model'],'local-model')
        self.assertNotIn('reasoning_effort',selected)
    def test_credit_error_stops_without_retry(self):
        self.session.status=402
        with self.assertRaisesRegex(ProviderError,'402'): self.call()
        self.assertEqual(len(self.session.posts),1)
    def test_schema_violation_stops_and_keeps_actual_cost(self):
        from unittest.mock import patch as mock_patch
        with mock_patch('llm_schema.validate',return_value=['$.x: missing']):
            with self.assertRaisesRegex(ProviderError,'schema validation'): self.call()
        import sqlite3
        db=sqlite3.connect(Path(self.tmp.name)/'ledger.db')
        try: state,amount=db.execute('select state,amount from calls').fetchone()
        finally: db.close()
        self.assertEqual(state,'settled'); self.assertAlmostEqual(amount,0.00004)
    def test_credential_redaction(self):
        from llm_provider import sanitize
        self.assertEqual(sanitize({'content':'prefix dummy-secret suffix'}),{'content':'prefix [REDACTED] suffix'})
    def test_truncated_response_preserves_charge_and_reports_limit(self):
        self.session.post=lambda *a,**k: Response(200,{'model':'example/model','choices':[{'finish_reason':'length','message':{'content':None}}], 'usage':{'prompt_tokens':5,'completion_tokens':100,'cost':0.00021}})
        with self.assertRaisesRegex(ProviderError,'output token limit'): self.call()
    def test_task_can_override_output_limit(self):
        config={'mode':'local','tasks':{'context':{'max_tokens':2000}}}
        self.assertEqual(select_task(config,'context','local',900)['max_tokens'],2000)
    def test_openrouter_mode_uses_remote_for_auxiliary(self):
        config={'mode':'openrouter','remote':{'model':'example/model'}}
        self.assertEqual(select_task(config,'auxiliary','local',42)['model'],'example/model')
    def test_smoke_auth_does_not_return_key_metadata(self):
        self.assertEqual(self.client.smoke_auth(),{'authenticated':True})
    def test_local_transport_error_is_normalized(self):
        import urllib.error
        from contextlib import nullcontext
        from llm_provider import ollama_generate
        trace=[]
        with patch('urllib.request.urlopen',side_effect=urllib.error.URLError('offline')):
            with self.assertRaisesRegex(ProviderError,'Ollama connectivity failure'):
                ollama_generate('test',{}, {'type':'object'}, {'model':'local','max_tokens':10},
                                trace=lambda value: trace.append(value.copy()),
                                gpu_lock=lambda: nullcontext(),before_ollama=lambda: None)
        self.assertEqual(trace[-1]['status'],'failed')
        self.assertIn('elapsed_seconds',trace[-1])
    def test_local_schema_diagnostic_preserves_existing_return_behavior(self):
        import io
        from contextlib import nullcontext
        from llm_provider import ollama_generate
        trace=[]
        envelope={'model':'local','message':{'content':'{"values":[]}'}}
        schema={'type':'object','properties':{'values':{'type':'array','minItems':1}}}
        with patch('urllib.request.urlopen',return_value=io.BytesIO(json.dumps(envelope).encode())):
            result=ollama_generate('test',{},schema,{'model':'local','max_tokens':10},
                                   trace=lambda value: trace.append(value.copy()),
                                   gpu_lock=lambda: nullcontext(),before_ollama=lambda: None)
        self.assertEqual(result,{'values':[]})
        self.assertTrue(trace[-1]['schema_errors'])

if __name__=='__main__': unittest.main()
