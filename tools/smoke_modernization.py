"""Explicitly gated live smoke for the ACTUAL modernization engine; default is offline."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'backend') not in sys.path:
    sys.path.insert(0, str(ROOT / 'backend'))

from app.pipeline.adapters import rule_contracts
from app.pipeline.contracts import Budget, ProtocolSpec, source_sha256
from app.pipeline.intelligence import GoogleGeminiGateway, modernize


def run_smoke(*, live: bool = False, root: Path = ROOT, gateway_factory=GoogleGeminiGateway) -> dict:
    # No .env loader, credential preflight, environment dump, or implicit live SDK construction.
    source = (root / '.integration/legacy/samples/loan_processing.cob').read_text(encoding='utf-8')
    rules = rule_contracts(json.loads((root / '.integration/legacy/samples/business_rules.json').read_text(encoding='utf-8')), source)
    summary = {'status': 'prepared_not_executed', 'source_sha256': source_sha256(source),
               'source_lines': len(source.splitlines()), 'rule_context_count': len(rules),
               'max_api_calls': 1, 'max_tokens': 16000, 'wall_seconds': 60,
               'runtime_execution': 'not_run'}
    if not live:
        return summary
    budget = Budget(max_api_calls=1, max_tokens=16000, max_executions=0,
                    max_mutants=0, max_proposals=0, max_repairs=0, wall_seconds=60)
    gateway = None
    try:
        gateway = gateway_factory(attempts=1, request_seconds=45, cache_size=32)
        result = modernize(source, ProtocolSpec(), rules, gemini=gateway, budget=budget)
        return summary | {'status': 'structured_modernization_validated',
                          'candidate_sha256': source_sha256(result.candidate),
                          'rule_count': len(result.rules),
                          'unsupported_construct_count': len(result.unsupported_constructs),
                          'uncertainty_count': len(result.uncertainties), 'budget_used': budget.used}
    except Exception as error:
        # Never include provider text, candidate text, environment values or exception tracebacks.
        return summary | {'status': 'failed', 'error_type': type(error).__name__, 'budget_used': budget.used}
    finally:
        if gateway is not None:
            try:
                gateway.close()
            except Exception:
                pass


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', help='Explicitly authorize one live modernization request.')
    args = parser.parse_args(argv)
    try:
        result = run_smoke(live=args.live)
    except Exception as error:
        result = {'status': 'preparation_failed', 'error_type': type(error).__name__}
    print(json.dumps(result, sort_keys=True))
    return 1 if result['status'] in {'failed', 'preparation_failed'} else 0


if __name__ == '__main__':
    raise SystemExit(main())
