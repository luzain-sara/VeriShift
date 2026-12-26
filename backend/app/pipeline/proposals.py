"""Deterministic test-input proposals. Nothing here runs a program.

Inputs are proposed separately from expectations. An expectation is filled in only from a
human-reviewed contract; otherwise the oracle is the original COBOL's execution, never the
Python candidate."""
from decimal import Decimal
import hashlib

from .line_contracts import LineDecision, LineValue, amount as line_amount, holds, read_inputs
from .line_gaps import candidate_inputs
from .rule_contracts import ConditionalAmount, RangeRejection, RoundedProduct, expected_output, parse_inputs

MAX_PROPOSALS = 30
_STEP = {"balance": Decimal("0.01"), "rate": Decimal("0.01"), "days": Decimal(1)}
_DEFAULT_SEED = {"loan_id": "P001", "balance": Decimal("1000.00"), "rate": Decimal("5.00"), "days": Decimal(0)}


def _wire(record: dict) -> str | None:
    stdin = (f"{record['loan_id']}|{record['balance']:.2f}|{record['rate']:.2f}|{int(record['days'])}\nEND\n")
    return stdin if parse_inputs(stdin) is not None else None


def _satisfying(condition) -> Decimal:
    value, step = Decimal(condition.value), _STEP[condition.field]
    return value + step if condition.op in (">", "!=") else value - step if condition.op == "<" else value


def boundary_records(contract, seed: dict):
    """(record, rationale) pairs around a contract's thresholds."""
    if isinstance(contract, ConditionalAmount):
        base = seed | {c.field: _satisfying(c) for c in contract.when if not c.holds(seed)}
        for c in contract.when:
            step = _STEP[c.field]
            for value in (Decimal(c.value) - step, Decimal(c.value), Decimal(c.value) + step):
                yield base | {c.field: value}, f"boundary of {c.field} {c.op} {c.value}"
    elif isinstance(contract, RangeRejection):
        step = _STEP[contract.field]
        for bound, outward in ((contract.min, -step), (contract.max, step)):
            if bound is not None:
                for value in (Decimal(bound) - outward, Decimal(bound), Decimal(bound) + outward):
                    yield seed | {contract.field: value}, f"range bound {bound} of {contract.field}"
    elif isinstance(contract, RoundedProduct) and set(contract.factors) == {"balance", "rate"}:
        yield seed | {"balance": Decimal("100.10"), "rate": Decimal("5.00")}, "half-cent rounding case"
        yield seed | {"balance": Decimal("0.00")}, "zero balance"


def propose_lines(cobol_source: str, cases: list[dict], contracts: dict[str, object], mutants: list[dict]) -> dict:
    """Inputs for an ACCEPT/DISPLAY program. contracts: reviewed line contracts per rule id."""
    unsupported = []
    try:
        inputs = candidate_inputs(cobol_source, [c.get("stdin", "") for c in cases])[:MAX_PROPOSALS]
    except ValueError as error:
        inputs, unsupported = [], [str(error)]
    found = []
    for stdin, why in inputs:
        identifier = "P-" + hashlib.sha256(stdin.encode("utf-8")).hexdigest()[:16]
        entry = {"test_case": {"id": identifier, "stdin": stdin, "origin": "manual", "rule_ids": [],
                               "description": why[:200]},
                 "rationale": [why], "target_mutant_ids": [], "expected": None,
                 "expected_source": "original_cobol_execution_required", "status": "not_run"}
        for rule_id, contract in sorted(contracts.items()):
            if not isinstance(contract, (LineDecision, LineValue)):
                continue
            values = read_inputs(contract.inputs, stdin)
            if values is None or not holds(contract, values):
                continue
            if not rule_id.startswith("X-"):
                entry["test_case"]["rule_ids"].append(rule_id)
                entry["target_mutant_ids"] = sorted(set(entry["target_mutant_ids"])
                                                    | {m["id"] for m in mutants if rule_id in m["rule_ids"]})
            try:
                wanted = ({"stdout_line": contract.then} if isinstance(contract, LineDecision)
                          else {contract.label: str(line_amount(contract, contract.then, values))})
            except OverflowError:
                continue
            entry["expected"] = (entry["expected"] or {}) | wanted
            entry["expected_source"] = "reviewed_contract"
        found.append(entry)
    unaddressed = [m["id"] for m in mutants if not set(m["rule_ids"]) & set(contracts)]
    return {"proposals": found, "surviving_mutants_without_reviewed_contract": unaddressed,
            "unsupported": unsupported}


def propose(cases: list[dict], contracts: dict[str, object], mutants: list[dict], mismatched: list[str],
            derived: list[tuple[str, object]] = ()) -> dict:
    """cases: the run's suite; contracts: reviewed contract per rule id; mutants: the recorded
    survivors; mismatched: case ids where the candidate differed from COBOL; derived: unreviewed
    (rule id, contract) pairs read from the source, used to choose inputs and never expectations."""
    existing = {c.get("stdin", "") for c in cases}  # a PATCH stores only the keys it sent
    parsed = {c["id"]: parse_inputs(c.get("stdin", "")) for c in cases}
    seed = next((r for records in parsed.values() if records for r in records
                 if r["balance"] > 0 and 0 <= r["rate"] <= 100), _DEFAULT_SEED)
    found: dict[str, dict] = {}

    def add(record, rationale, rule_id=None, contract=None):
        stdin = _wire(record)
        if stdin is None or stdin in existing or (stdin not in found and len(found) >= MAX_PROPOSALS):
            return
        entry = found.get(stdin)
        if entry is None:
            identifier = "P-" + hashlib.sha256(stdin.encode("utf-8")).hexdigest()[:16]
            entry = found[stdin] = {
                "test_case": {"id": identifier, "stdin": stdin, "origin": "manual", "rule_ids": [],
                              "description": rationale[:200]},
                "rationale": [], "target_mutant_ids": [], "expected": None,
                "expected_source": "original_cobol_execution_required", "status": "not_run"}
        if rationale not in entry["rationale"]:
            entry["rationale"].append(rationale)
        if rule_id is None:
            return
        # Extracted ids are not run business rules, which is what a test case's rule_ids refer to.
        if not rule_id.startswith("X-") and rule_id not in entry["test_case"]["rule_ids"]:
            entry["test_case"]["rule_ids"].append(rule_id)
        entry["target_mutant_ids"] = sorted(set(entry["target_mutant_ids"])
                                            | {m["id"] for m in mutants if rule_id in m["rule_ids"]})
        try:
            wanted = expected_output(contract, parse_inputs(stdin)[0])
        except OverflowError:
            return
        if wanted:
            entry["expected"] = (entry["expected"] or {}) | {k: str(v) for k, v in wanted.items()}
            entry["expected_source"] = "reviewed_contract"

    for case_id in mismatched:
        for record in (parsed.get(case_id) or [])[:1]:
            for name, step in _STEP.items():
                for delta in (-step, step):
                    add(record | {name: record[name] + delta}, f"neighbour of mismatching case {case_id}")
    # Contracts that a surviving mutant points at come first.
    targeted = {rule_id for m in mutants for rule_id in m["rule_ids"]}
    for rule_id in sorted(contracts, key=lambda r: (r not in targeted, r)):
        for record, rationale in boundary_records(contracts[rule_id], seed):
            add(record, f"{rule_id}: {rationale}", rule_id, contracts[rule_id])
    for rule_id, contract in derived:
        if rule_id not in contracts:
            for record, rationale in boundary_records(contract, seed):
                add(record, f"{rule_id} (derived from source, unreviewed): {rationale}")
    unaddressed = [m["id"] for m in mutants if not set(m["rule_ids"]) & set(contracts)]
    return {"proposals": list(found.values()), "surviving_mutants_without_reviewed_contract": unaddressed}
