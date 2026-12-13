# Independent evaluation handoff for Vaishnavi

Final QA is local implementation validation, not independent defect-detection accuracy.
Freeze the reviewed core Git commit, candidate, source, mappings and budgets before evaluation.
Record the actual resulting commit SHA after the user creates the checkpoint; the uncommitted
working-tree fingerprint is recorded separately in FINAL_CORE_QA.md.

## Independence and permitted context

Dataset pin: df13c3568b8d4aa5e105557a54b7d99154f57f69. Core preparation inspected only
samples/loan_processing.cob, samples/business_rules.json and evaluation/initial_tests.json.
Reference Python, reference/held-out tests, defect sets and evaluation scripts/results were
not inspected by the core implementation agents. The public repository makes independence
procedural; those assets are not claimed inaccessible.

As evaluation owner, keep independent assets out of modernization prompts, rule inference,
target generation, candidate repair and algorithm tuning. If evaluation exposes a defect,
record the frozen result first. A later correction is a new version/experiment, not a rewrite
of the original independent result. Reference implementations may support the owner's separate
dataset checks but must not become candidate-generation context or replace the COBOL oracle.

## Frozen candidate and comparison boundary

Retained candidate SHA256:
32d10b548efb5a99230bcee0c80197679599080366e4b8903d636bc9b12c3b00.
Original COBOL SHA256:
b44a4f105dcb7013c57596721dc390e43c08eb973098e73cf89b2eb67ad55013.

Use existing app.schemas.TestCase objects, with independent cases labeled origin='heldout'.
Do not use initial_cases to relabel held-out cases as initial. Preserve complete stdin/file
inputs, unique nonempty IDs, order, explicit END and source/suite hashes. Do not invent
expected outputs: execute original COBOL and the exact frozen candidate in isolated Docker.

The existing verification boundary is:

```python
from app.pipeline.verification import verify
from app.pipeline.contracts import Budget
from app.reports import ComparisonPolicy

report = verify(
    cobol_source, frozen_candidate, independent_test_cases,
    execute=validated_executor,
    policy=ComparisonPolicy(),  # exact channels, no implicit whitespace normalization
    budget=Budget(max_api_calls=0, max_tokens=0, max_mutants=0,
                  max_proposals=0, max_repairs=0),
)
```

This is integration guidance, not a new evaluator implementation. Declare execution/time
budgets suitable for the planned suite before running; do not reuse a spent Budget. Respect
the public request's 500-case limit and record chunk/suite bindings if owner-side batching is
needed. No Gemini request is required to evaluate this retained candidate. Never execute
candidate or defect programs directly on the host.

## Domain labels and reporting

Current conservative generation supports ASCII letters/digits/underscore/hyphen IDs of
length1..10; nonnegative balance <=499999749.99; rate0..100; integer days0..9999; balance/rate
at most two decimals, parsed from text using Decimal. Records are pipe-delimited with END.
This is narrower than Member2's confirmed business domain. Larger valid business balances
must be labeled unsupported by current adapters, not incorrectly labeled invalid business input.

Keep normal-domain cases, invalid-record rejection characterizations, and unsupported COBOL
representation/EOF/truncation/overflow cases separate. Preserve status, exit code, stdout,
stderr, requested output files, duration and truncation. Infrastructure/compile/runtime errors,
timeouts and incomplete/truncated evidence are not successful equivalence or semantic kills.

Report exact case counts: matched, mismatched, execution errors and unsupported cases.
For independent defect sets, retain the owner's actual denominator and detection procedure;
do not substitute mutation score for independent defect-detection accuracy.

For the strengthening experiment, compare before/after only with the same candidate,
original COBOL and identical mutant source IDs/hashes. Report killed/survived/invalid/timeout,
unscored limitations and budgets. The historical 16.67% run used a different mutation set
and cannot establish improvement against the corrected six-mutant set.

Distinguish five evidence categories: deterministic mocks; original live Gemini modernization;
real retained-candidate strengthening replay; final QA replay; future independent evaluation.
Keep human approval unset in core evidence. Passing tests never establish complete equivalence.

## Readiness limits

The core demonstrates real execution-backed strengthening, but the proposal budget leaves
actionable survivors and arithmetic-operator coverage is limited. AST mapping is conservative
structural analysis, not formal COBOL semantics. Host3.11.18 and Docker Python3.12.16 are
different runtime claims. Windows Docker is validated; native Linux-host and combined
production integration remain separate. Preserve all raw evaluation evidence and an artifact
hash manifest; no independent results exist merely because these instructions are prepared.
