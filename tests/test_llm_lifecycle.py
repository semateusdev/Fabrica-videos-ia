"""Billing lifecycle recovery tests; all provider I/O is mocked."""
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

import requests
from llm_errors import ProviderError
from llm_ledger import Ledger, utc_now
from llm_provider import OpenRouter


class Response:
    def __init__(self, status, body=None, headers=None):
        self.status_code = status
        self.body = body or {}
        self.headers = headers or {}
        self.text = json.dumps(self.body)

    def json(self):
        return self.body


class Session:
    def __init__(self):
        self.posts = []
        self.gets = []
        self.post_failure = None
        self.generation_responses = []
        self.meta_response = Response(403, {'error': {'code': 403}})

    def get(self, url, **kwargs):
        self.gets.append((url, kwargs))
        if url.endswith('/models'):
            return Response(200, {'data': [{'id': 'test/model', 'supported_parameters': ['structured_outputs'],
                'pricing': {'prompt': '0.000001', 'completion': '0.000002'}}]})
        if url.endswith('/generation'):
            return self.generation_responses.pop(0) if self.generation_responses else Response(404, {})
        if url.endswith('/analytics/meta'):
            return self.meta_response
        return Response(200, {'data': {}})

    def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        if self.post_failure:
            raise self.post_failure
        return Response(200, {'id': 'gen-test-123', 'model': 'test/model',
            'choices': [{'message': {'content': '{"ok":true}'}}],
            'usage': {'prompt_tokens': 10, 'completion_tokens': 2, 'cost': 0.00002}})


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'ledger.sqlite3'
        self.ledger = Ledger(self.path)
        self.session = Session()
        self.client = OpenRouter(self.ledger, self.session)
        self.env = patch.dict(os.environ, {'OPENROUTER_API_KEY': 'mock-only'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.config = {'model': 'test/model', 'max_tokens': 10, 'limits': {'project': 1, 'daily': 1,
            'benchmark': 1, 'concurrency': 1}}

    def paid_call(self):
        return self.client.generate(instruction='test', data={}, schema={'type': 'object'}, task='review',
            project='p', benchmark='b', config=self.config)

    def reservation(self, *, project='p', amount=0.1, state='uncertain', gen=None, attempts=0):
        cid = self.ledger.reserve(project, 'b', amount,
            {'project': 1, 'daily': 1, 'benchmark': 1, 'concurrency': 1},
            metadata={'provider': 'openrouter', 'model': 'test/model', 'trace_id': 'trace-test',
                      'max_reconcile_attempts': 3})
        if state == 'uncertain':
            self.ledger.mark_uncertain(cid, reason='simulated interruption')
        if gen:
            self.ledger.record_provider_ids(cid, generation_id=gen)
        for _ in range(attempts):
            self.ledger.record_reconciliation_attempt(cid, method='mock', outcome='not_found', max_attempts=3)
        return cid

    def test_connection_loss_after_submission_is_uncertain_and_not_retried(self):
        self.session.post_failure = requests.ConnectionError()
        with self.assertRaisesRegex(ProviderError, 'Ambiguous'):
            self.paid_call()
        self.assertEqual(len(self.session.posts), 1)
        self.assertEqual(self.ledger.get_reconcilable()[0]['state'], 'uncertain')

    def test_explicit_duplicate_invocation_after_unknown_outcome_is_blocked(self):
        self.session.post_failure = requests.Timeout()
        with self.assertRaises(ProviderError):
            self.paid_call()
        self.session.post_failure = None
        with self.assertRaisesRegex(ProviderError, 'Duplicate paid request'):
            self.paid_call()
        self.assertEqual(len(self.session.posts), 1)

    def test_conservatively_accounted_request_does_not_block_unrelated_request(self):
        cid = self.reservation(amount=0.1)
        self.ledger.record_reconciliation_attempt(cid, method='mock', outcome='unavailable', max_attempts=1, terminal=True)
        self.ledger.account_conservatively(cid, reason='unknown', upper_bound=0.1, max_attempts=1, evidence={})
        # A distinct request with a different semantic hash/project remains eligible.
        other = self.ledger.reserve('other', 'b', 0.2,
            {'project': 1, 'daily': 1, 'benchmark': 1, 'concurrency': 1},
            metadata={'dedupe_hash': 'different-request'})
        self.assertEqual(self.ledger.get_call(other)['state'], 'pending')

    def test_missing_provider_response_and_missing_generation_id_do_not_lookup_local_id(self):
        self.session.post_failure = requests.Timeout()
        with self.assertRaises(ProviderError):
            self.paid_call()
        row = self.ledger.get_reconcilable()[0]
        self.assertIsNone(row['generation_id'])
        self.client.reconcile_call(row['id'], max_attempts=1)
        self.assertFalse(any(url.endswith('/generation') for url, _ in self.session.gets))
        self.assertEqual(self.ledger.get_call(row['id'])['state'], 'conservatively_accounted')

    def test_process_interruption_recovers_pending_after_restart(self):
        cid = self.ledger.reserve('p', 'b', 0.1, {'project': 1, 'daily': 1, 'benchmark': 1, 'concurrency': 1}, lease_seconds=3)
        stale = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
        import sqlite3
        db = sqlite3.connect(self.path)
        try:
            db.execute("update calls set lease_expires_at=? where id=?", (stale, cid))
            db.commit()
        finally:
            db.close()
        restarted = Ledger(self.path)
        self.assertEqual(restarted.get_call(cid)['state'], 'uncertain')
        self.assertEqual(len(restarted.get_reconcilable()), 1)

    def test_delayed_billing_settles_actual_on_later_reconciliation(self):
        cid = self.reservation(gen='gen-existing-123')
        self.session.generation_responses = [Response(404, {}), Response(200, {'data': {
            'id': 'gen-existing-123', 'total_cost': 0.031, 'model': 'test/model', 'tokens_prompt': 12,
            'tokens_completion': 5, 'generation_time': 25}})]
        first = self.client.reconcile_call(cid, max_attempts=3, force=True)
        self.assertEqual(first['status'], 'uncertain')
        # An explicit force means the caller intentionally performs the next bounded metadata check.
        second = self.client.reconcile_call(cid, max_attempts=3, force=True)
        self.assertEqual(second['cost_kind'], 'actual')
        self.assertAlmostEqual(self.ledger.get_call(cid)['amount'], 0.031)

    def test_delayed_billing_after_conservative_accounting_recovers_after_restart(self):
        cid = self.reservation(gen='gen-existing-456')
        self.session.generation_responses = [Response(404, {})]
        first = self.client.reconcile_call(cid, max_attempts=1, force=True)
        self.assertEqual(first['status'], 'conservatively_accounted')
        import sqlite3
        db = sqlite3.connect(self.path)
        try:
            db.execute("update calls set next_reconcile_at=? where id=?", ('2000-01-01T00:00:00Z', cid))
            db.commit()
        finally:
            db.close()
        restarted = Ledger(self.path)
        self.session.generation_responses = [Response(200, {'data': {
            'id': 'gen-existing-456', 'total_cost': 0.027, 'model': 'test/model'}})]
        outcomes = OpenRouter(restarted, self.session).recover_unresolved()
        self.assertEqual(outcomes[0]['status'], 'settled')
        final = restarted.get_call(cid)
        self.assertEqual(final['accounting_kind'], 'actual')
        self.assertAlmostEqual(final['amount'], 0.027)

    def test_duplicate_reconciliation_after_settlement_is_idempotent(self):
        cid = self.reservation(gen='gen-existing-123')
        self.session.generation_responses = [Response(200, {'data': {'id': 'gen-existing-123', 'total_cost': 0.02}})]
        self.client.reconcile_call(cid, force=True)
        get_count = len(self.session.gets)
        duplicate = self.client.reconcile_call(cid, force=True)
        self.assertTrue(duplicate['duplicate'])
        self.assertEqual(len(self.session.gets), get_count)
        with self.assertRaises(ProviderError):
            self.ledger.settle(cid, 0.02, metrics={'cost_kind': 'actual'})

    def test_insufficient_budget_includes_conservative_exposure(self):
        cid = self.reservation(amount=0.9)
        self.ledger.record_reconciliation_attempt(cid, method='mock', outcome='403', max_attempts=1, terminal=True)
        self.ledger.account_conservatively(cid, reason='bounded', upper_bound=0.9, max_attempts=1, evidence={'test': True})
        with self.assertRaisesRegex(ProviderError, 'project budget'):
            self.ledger.reserve('p', 'other', 0.11, {'project': 1, 'daily': 1, 'benchmark': 1, 'concurrency': 1})

    def test_recovery_after_restart_preserves_conservative_state_and_allows_other_project(self):
        cid = self.reservation()
        self.ledger.record_reconciliation_attempt(cid, method='mock', outcome='no exact ID', max_attempts=1, terminal=True)
        self.ledger.account_conservatively(cid, reason='unknown billing', upper_bound=0.1, max_attempts=1, evidence={'test': True})
        restarted = Ledger(self.path)
        self.assertEqual(restarted.get_call(cid)['state'], 'conservatively_accounted')
        new_id = restarted.reserve('unrelated-project', 'b', 0.2,
            {'project': 1, 'daily': 1, 'benchmark': 1, 'concurrency': 1})
        self.assertEqual(restarted.get_call(new_id)['state'], 'pending')


if __name__ == '__main__':
    unittest.main()
