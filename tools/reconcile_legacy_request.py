"""One-time, append-only reconciliation of the interrupted 2026-12-04 request."""
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from llm_ledger import Ledger

CALL_ID = '371a2eaaa0344a518ac30758ec1bb0a6'
TRACE = ROOT / 'diagnostic_runs/refactor_validation/live_corrected_v3/velitas/llm_corrections/003.json'
OUT = TRACE.parent / '003_reconciliation.json'
LEDGER_PATH = ROOT / 'llm_spending.sqlite3'


def main():
    if not TRACE.exists():
        raise SystemExit('Sanitized request trace missing; refusing to change ledger')
    trace = json.loads(TRACE.read_text(encoding='utf-8'))
    payload = trace.get('request')
    if not isinstance(payload, dict) or payload.get('model') != 'openai/gpt-6-luna':
        raise SystemExit('Unexpected request trace; refusing to change ledger')
    ledger = Ledger(LEDGER_PATH)  # preserves/migrates old rows and appends migration events
    row = ledger.get_call(CALL_ID)
    if row is None or abs(float(row['amount']) - 0.012722) > 1e-12:
        raise SystemExit('Expected reservation is absent or changed; refusing reconciliation')
    if row['state'] in ('settled', 'confirmed_failed', 'conservatively_accounted'):
        print(json.dumps({'status': row['state'], 'call_id': CALL_ID}, ensure_ascii=False))
        return

    # This original request predates trace/user correlation fields. No usable
    # OpenRouter generation ID or provider request ID exists in its saved trace.
    # The supported /generation endpoint therefore cannot identify it. The
    # management analytics metadata probe was previously answered HTTP 403,
    # so no exact analytics query is available with this key.
    serialized = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    pricing = {'prompt': 0.0000001, 'completion': 0.0000005,
               'max_reservation_prompt': 0.00000025, 'max_reservation_completion': 0.00000075}
    metadata = {'provider': 'openrouter', 'model': 'openai/gpt-6-luna',
        'task': 'historical_consistency_review', 'request_hash': None,
        'trace_id': None, 'provider_request_id': None, 'generation_id': None,
        'trace_path': TRACE.relative_to(ROOT).as_posix(), 'payload_bytes': len(serialized),
        'input_token_bound': 38888, 'max_output_tokens': 4000,
        'reserve_prompt_price': pricing['max_reservation_prompt'],
        'reserve_completion_price': pricing['max_reservation_completion']}
    ledger.attach_request_metadata(CALL_ID, metadata)
    attempt = ledger.record_reconciliation_attempt(CALL_ID,
        method='GET /analytics/meta (supported management analytics endpoint)',
        outcome='HTTP 403; management analytics access unavailable',
        details={'generation_endpoint_applicable': False, 'generation_id_present': False,
                 'provider_request_id_present': False, 'analytics_query_attempted': False,
                 'trace_has_request_correlation_marker': False}, max_attempts=1, terminal=True)
    if attempt['state'] != 'exhausted':
        raise SystemExit('Reconciliation did not reach its bounded terminal state')
    # Reservation is a proven upper bound: <=38,888 input tokens at the highest
    # advertised prompt/cache rate plus <=4,000 output tokens at completion cap.
    computed = 38888 * pricing['max_reservation_prompt'] + 4000 * pricing['max_reservation_completion']
    if abs(computed - row['reservation_amount']) > 1e-12:
        raise SystemExit('Reconstructed upper bound does not match reservation')
    ledger.account_conservatively(CALL_ID,
        reason='No provider IDs in the pre-correlation trace; exact usage unavailable after bounded supported reconciliation.',
        upper_bound=computed, max_attempts=1,
        evidence={'request_trace': TRACE.relative_to(ROOT).as_posix(),
                  'provider_generation_id': None, 'provider_request_id': None,
                  'generation_lookup': 'not applicable without gen-* ID',
                  'analytics_metadata_http_status': 403,
                  'original_reservation_is_upper_bound': True,
                  'input_tokens_upper_bound': 38888, 'output_tokens_limit': 4000,
                  'pricing_caps_usd_per_token': pricing})
    final = ledger.get_call(CALL_ID)
    result = {'call_id': CALL_ID, 'status': final['state'], 'cost_kind': final['accounting_kind'],
        'actual_cost_usd': None, 'conservatively_accounted_usd': final['amount'],
        'request_trace': TRACE.relative_to(ROOT).as_posix(), 'provider_generation_id': None,
        'provider_request_id': None, 'reconciliation': 'exact billing unavailable; reservation upper bound retained',
        'bound_calculation_usd': computed, 'reconciliation_attempts': final['reconcile_attempts'],
        'time_utc': datetime.now(timezone.utc).isoformat()}
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
