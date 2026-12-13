# Phase 8C: standalone live core validation preparation

Historical checkpoint. Final engineering QA and the later replay are recorded in
[FINAL_CORE_QA.md](FINAL_CORE_QA.md).

Historical preparation record. Final corrections, **268-test** regression and the completed
zero-Gemini real strengthening replay are in
[PHASE_8C_CORRECTION_VALIDATION.md](PHASE_8C_CORRECTION_VALIDATION.md).

Owner: Luzain, `luzain/core-verification`. Core starting checkpoint:
`0afffcbbdb97e08ded98b67eb2dae558c31264f5` (220 passing tests).
Infrastructure: `41b831cd691041044ad442172ccb74afc21c4d6c` in the existing detached
`.integration/sandbox-41b831c` checkout. Dataset:
`df13c3568b8d4aa5e105557a54b7d99154f57f69`.

No live Gemini request was made in this phase. The live command below remains gated on
the user's explicit authorization. Mock execution is not runtime or Gemini evidence.

## Harness and reused implementations

`tools/validate_core.py` uses the existing public RunCreate/Run/RunResultsUpdate,
ExecuteRequest/ExecuteResponse and report schemas without modifying them. It loads the
Phase 8B payload and checks its exact bytes, source hash, suite hash, selected-file hashes,
dataset commit, ten-case count and null candidate. It reads no reference Python or
independent evaluation assets; independence remains procedural in a public repository.

The validation-only LocalRunStore extends MemoryRunStore to retain validated snapshots.
The existing PipelineService.initial_modernization performs modernization, differential
verification, semantic mutation testing, survivor-guided proposals, COBOL-backed proposal
acceptance, strengthened verification and same-mutant rescoring. Existing review generation
revalidates final evidence and never claims complete behavioral equivalence.

Scoped observers wrap the existing orchestration module's verify/mutate/strengthen/
retest_mutations calls solely to retain intermediate return values. They are restored on
exit and do not replace stage decisions. The harness is a single-process validation tool,
not suitable for concurrent use inside a production backend.

Existing GoogleGeminiGateway provides structured schema validation and caching. A proxy
around the SDK models boundary retains only numeric usage metadata and measured latency;
it never records the SDK client, request configuration, credentials or exception text.
The SDK and gateway each allow one attempt, so no hidden retry or model switching occurs.

The pinned sandbox is imported under a private namespace with its relative schemas import
aliased to existing app.schemas. DockerExecutor rejects batches, reserves one execution
before each case, and calls sandbox.run_case sequentially with bounded timeouts. All
markers, non-root/network restrictions, output handling and cleanup remain Rachana's code.
The real subprocess runner is required, and the runtime checkout must be clean at the pin.
The two image IDs must match the accepted Phase 8A builds, not just mutable tag names.

The core coordinator deliberately does not repair candidates. The harness explicitly calls
the existing suggest_repair only for complete, successful, nontruncated COBOL/candidate
discrepancies, including discrepancies found on rejected generated proposals. It supplies
the triggering TestCase and actual results, saves the suggestion, invalidates old evidence
and Python mappings, and invokes PipelineService.reverify_candidate. Diagnostic inputs are
retained for that verification. Infrastructure errors/timeouts do not trigger repair.
Unresolved diagnostic discrepancies produce candidate_discrepancy and a nonzero exit code,
even if the accepted suite alone still matches. No unchanged or failed repair can loop
beyond the shared repair allowance.

## Setup and commands

From the repository root in Windows PowerShell, with Python 3.11.18 available in the
existing ignored validation environment:

```powershell
.\.integration\venv311\Scripts\python.exe -m pip install -r tools/requirements-validation.txt
.\.integration\venv311\Scripts\python.exe tools/prepare_foundation.py
.\.integration\venv311\Scripts\python.exe tools/prepare_dataset.py

# Default: input/provenance preparation only; no Docker or Gemini initialization.
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\validate_core.ps1

# Deterministic AST-only doubles; no candidate execution and no provider request.
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\validate_core.ps1 -Mock

# Two trusted isolated readiness probes; no provider request.
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\validate_core.ps1 -DockerCheck
```

ExecutionPolicy Bypass applies only to that child PowerShell process. It does not change
machine policy. The wrapper resolves Docker from PATH or the user's Docker Desktop install;
`-DockerBin 'C:\path\to\docker.exe'` can specify a different executable explicitly.
Docker readiness fails closed, with no pytest skip fallback.

**After explicit live-run authorization only**, execute this exact command from the
PowerShell session that already has the credential in its environment:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\validate_core.ps1 -Live -Model 'gemini-3.5-flash-lite'
```

The wrapper sets GEMINI_MODEL and these validation settings:

- VERISHIFT_DOCKER_BIN: resolved Docker executable.
- VERISHIFT_COBOL_IMAGE: `verishift-cobol:phase8a-41b831c`.
- VERISHIFT_PYTHON_IMAGE: `verishift-python:phase8a-41b831c`.
- DOCKER_CONTEXT: `desktop-linux`.

GEMINI_API_KEY is consumed only by the existing gateway during an authorized live run.
The harness and wrapper do not read .env, inspect the key, print it, or save it.
The user's shell environment must supply it; credentials in another terminal are not
assumed to exist in the agent process. GEMINI_MODEL is configurable, with no automatic switch.
No backend server, database, callback registration or production scheduling is required.

## Experiment budgets

| Limit | Configured value |
|---|---:|
| API calls, including repairs/contextual proposals | 3 |
| Combined token reservations | 40000 |
| Per-case executions | 360 |
| Newly generated mutants | 6 |
| Proposals | 12 |
| Repairs | 1 |
| Pipeline wall budget | 900 seconds |
| Per-case timeout, including isolated COBOL compilation | 5 seconds |
| Provider request timeout | 45 seconds |
| Gateway attempts / cache entries | 1 / 32 |

One Budget is shared across the initial run and explicit repair reverification for this
single experiment. The service factory deliberately returns that same experiment budget;
production jobs should follow the fresh-budget guidance in PIPELINE_INTEGRATION.md.
Modernization and repair each reserve 16000 tokens; contextual proposals reserve 8000.
Cache hits do not reserve a new call. A maximum of three actual provider calls and 40000
combined reserved tokens remains below the reported 15 RPM/250K TPM development quota,
assuming no other caller shares the quota. Remaining daily allowance is not checked.

Reserved tokens are not actual provider consumption. Actual numeric counts are saved only
when returned by the provider. Missing counts remain unknown; summaries do not invent zero.
Configured wall budgets are not measured latency. The summary records total elapsed time
and pipeline elapsed time separately; provider calls have individual measured latencies.
Preparation/readiness occurs before the pipeline budget starts. Sandbox queue/cleanup and
mandatory resource cleanup may extend measured runtime beyond an execution deadline;
the harness does not interrupt cleanup or claim a hard process-wide kill deadline.

Existing sandbox bounds remain 256m memory, 1 CPU, 64 PIDs, 1 MB per output stream,
16 output files/4 MB aggregate; UID 10001, no network, read-only root and isolated /work.
Changed bounds fail readiness rather than silently weakening the validated configuration.

## Retained artifacts

Each invocation creates a new ignored `.integration/phase8c/<UTC timestamp>-<mode>/`.
Existing directories are never overwritten. Optional `-Output` must remain under
`.integration/phase8c`. Main artifacts include:

- original.cob, candidate.py, run-initial.json, and every validated run snapshot.
- dataset-provenance.json, core-provenance.json, source-and-suite-hashes.json.
- suite-initial.json, suite-strengthened.json, business-rules.json.
- verification-baseline.json, mutation-before-strengthening.json.
- Numbered verify/mutate/strengthen/retest_mutations JSON with full return values:
  mutant sources, surviving IDs, generated test evidence and raw COBOL/candidate witnesses.
- Numbered schema-validated Modernization/TestProposals/RepairSuggestion results.
- verification-final.json, mutation-final.json, evidence-final.json, review.json.
- repair-history.json and unresolved-discrepancies.json.
- executed-sources/ and numbered per-case execution results for real Docker calls,
  including inputs, source hashes/paths, raw output, status and execution provenance.
- docker-provenance.json, docker-readiness.json, before/after inventories and new-leftover
  comparisons; live execution has its own additional inventory pair.
- budget-configured.json, budget-consumed.json, numbered provider-usage records,
  events.json and summary.json with measured durations and actual provider attempt count.

Candidate versions remain in numbered modernization/repair results and run snapshots;
candidate.py is the latest saved version. Reports are bound to candidate/suite hashes.
Stages that were not reached have no invented intermediate artifact; final reports may be
null on an early failure. Provider errors persist only sanitized class names. Generated
programs and mutants are never imported, compiled to host bytecode or executed on the host.

## Observed validation and limitations

Windows Docker readiness passed two trusted isolated probes in **12.657 seconds**, using
Docker 29.10.1, desktop-linux and both accepted image IDs. COBOL hello succeeded. Python
reported UID **10001**, runtime **3.12.16**, and successfully wrote/read the requested output
file. Container and sandbox temp-directory inventories were `[]` before and `[]` after.
Evidence: `.integration/phase8c/20261212T181259259111Z-docker-check/`.
The accepted nine Windows tests were not repeated. This is Docker Desktop/WSL2-backed
Windows execution, not native Linux host validation; the two earlier Ubuntu filesystem
permission failures remain teammate-owned.

Final deterministic wrapper run:
`.integration/phase8c/20261212T181647671796Z-mock/`. All results are mock: 10 initial cases,
12 final cases matching the synthetic oracle; six initial surviving mutants became two
killed/four surviving after strengthening. Counters: one simulated API call, 16000 reserved
tokens, 236 executions, six mutants, 12 proposals and zero repairs. Actual provider attempts
were zero. Measured total was 0.407 seconds, pipeline 0.266 seconds. These timings and
synthetic results are not a real pipeline performance or equivalence benchmark.

The Python 3.11.18 regression suite passes **235 tests**, preserving the 220-test baseline
and adding 15 harness checks for artifact capture, explicit repair, hidden diagnostic
discrepancies, shared limits, infrastructure handling, credential-safe telemetry, isolated
execution accounting, input provenance and the offline default. Test inputs are prepared
in temporary directories; ignored Phase 8B artifacts are not test prerequisites.
The final complete suite took **9.67 seconds**, with zero skips, failures or errors
(`.integration/phase8c-core.xml`). Compilation, pip dependency checks, PowerShell parsing,
Git diff checks and new-file whitespace checks passed. `.env` remains ignored and untracked;
its contents were not read.

Live Gemini plus generated-candidate Docker validation remains unexecuted pending
authorization. A generated candidate can fail static validation, compilation, runtime,
comparison, or budgets; those outcomes must remain failures/limitations. Mutant/proposal
enumeration is bounded and survivors can remain. Repair shares the existing mutant allowance;
after gap discovery consumes it, post-repair mutation analysis can be empty or partial.
RepairSuggestion supplies no new Python mappings, so repaired candidates lose those
associations until separately remapped. No broader input domain was enabled. Core host
Python 3.11.18 and container Python 3.12.16 are distinct runtime claims. Production adapters,
scheduling, sandbox corrections and production integration remain Rachana's responsibility.

Changed files: tools/validate_core.py, tools/validate_core.ps1,
tools/requirements-validation.txt, backend/tests/pipeline/test_standalone_validation.py,
and this document. Public schemas/core modules and teammate branches were not modified;
the already materialized authoritative schema files remain pre-existing untracked files.
No merge, commit or push was performed.
