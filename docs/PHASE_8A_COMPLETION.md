# Phase 8A completion and remaining infrastructure gate

## Authoritative status

Core: **207 passed, zero failures/errors/skips** on Python 3.11.18, preserving all 176 baseline
tests plus 31 new regressions. A pristine local clone also passes all 207 with no pre-existing
.integration directory or authoritative schema files and without manually invoking preparation.
Core run: 5.38 seconds; fresh run: 5.22 seconds (pytest-reported). Compilation, pip check,
git diff --check, frozen-interface checks and public v1 evidence validation pass.

Windows Docker's accepted run was NOT repeated. Its nine cases/durations below come directly
from the existing XML. Ubuntu Docker integration was enabled by the owner during this work;
the Linux-home checkout then ran all nine tests once: **7 passed, 2 failed, zero skipped**.
The zero-skip/all-pass gate correctly returns failure for that run. Production Linux-filesystem
integration is blocked by the sandbox-owned UID/write-permission issue documented below.
No Gemini request, held-out evaluation inspection, branch merge or automatic commit occurred.

## Tasks A-H

| Task | Result | Root cause and resolution |
|---|---|---|
| A - authoritative file exclusions | DONE | Removed backend/app/__init__.py, schemas.py, reports.py from .gitignore; credential and environment exclusions remain |
| B - fresh checkout setup | DONE | Missing temp parents/fixture dependencies caused manual setup; pipeline conftest initializes .integration and invokes the allowlisted preparer before collection |
| C - foundation compatibility | DONE | Byte comparisons rejected comments/checkout line endings; Python executable-AST comparison preserves constraints, defaults, imports, validators, source encoding and overwrite refusal |
| D - compatible batch execution | DONE, conditional opt-in | BatchExecutor promotes only multi-case COBOL requests; default remains isolated; enable only after backend/platform isolation and write access are verified |
| E - provenance and Windows artifacts | DONE | Exact HEAD verified, all nine XML outcomes/durations extracted, inventory provenance recorded without rerunning tests |
| F - Ubuntu Linux-filesystem validation | EXECUTED, FAILED GATE | Seven pass; output writes and batch compiler fail with UID 10001 against host UID 1000 mode 0755 writable directories |
| G - final regression/portability | PASS | Main and pristine checkout each pass 207; schema/interface/credential exclusions/compilation/dependencies/whitespace checked |
| H - owner handoff/checkpoint | READY | Rachana-owned scoped mount-permission correction and adapter/scheduler integration remain; no competing backend implementation added |

A-D are the requested correction labels; E-H organize the requested provenance, WSL, regression
and handoff deliverables. The infrastructure failure is not relabeled as a successful Phase 8 gate.

## Commit provenance correction

Actual git rev-parse HEAD in BOTH detached validation repositories returns:

`41b831cd691041044ad442172ccb74afc21c4d6c`

This is 40 hexadecimal characters. The supplied `41b831cd691041044ad442172ccb74afc21c4d6`
is its valid 39-character prefix. The final c is part of the verified Git object ID, not an added
transcription error. Documentation keeps the full hash and identifies the shorter input as a prefix.

Windows checkout: .integration/sandbox-41b831c (clean detached HEAD).
Ubuntu checkout: /home/luzain_sara/verishift-validation/sandbox-41b831c (clean detached HEAD),
inside the Linux home filesystem, not /mnt/c. Its independent Python environment is 3.12.3.
The core's authoritative regression runtime remains Python 3.11.18.

## Exact Docker XML comparison

| Existing individual test | Accepted Windows run | Ubuntu Linux-home run |
|---|---|---|
| test_cobol_hello | PASS 1.566 s | PASS 1.242 s |
| test_python_hello | PASS 0.905 s | PASS 0.770 s |
| test_python_no_network | PASS 1.100 s | PASS 0.730 s |
| test_python_timeout | PASS 2.681 s | PASS 2.174 s |
| test_stdout_flood_is_bounded_and_flagged | PASS 0.855 s | PASS 0.624 s |
| test_output_file_written_and_bounded | PASS 0.953 s | FAILURE 0.565 s |
| test_batch_cobol_compiles_once_and_runs_cases | PASS 2.839 s | FAILURE 0.719 s |
| test_batch_case_timeout | PASS 2.724 s | PASS 2.174 s |
| test_root_filesystem_is_read_only_and_user_is_not_root | PASS 0.901 s | PASS 0.590 s |

These are XML testcase durations, not the full session duration. Full pytest sessions were 17.43 s
and 10.36 s respectively. Both used the same pinned source and the same built image IDs. Ubuntu
uses Docker Desktop's WSL 2 integration and Linux paths; neither run validates a native Linux host.

## Actual container inventories and cleanup

Filter: docker ps -a --filter name=verishift- --format '{{.ID}} {{.Names}} {{.Status}}'.

| Evidence | Before | After/difference |
|---|---|---|
| Original accepted Windows run | containers-before.txt: [] | result.json saved new-leftover difference: [] |
| Explicit Windows post-validation recheck | original before [] | containers-after-recheck.txt: []; new containers [] |
| Ubuntu run | containers-before.txt: [] | containers-after.txt: []; new containers [] |

The original Windows raw after-list was not retained, so it is not invented retroactively.
Its saved before-list is empty and saved new-container difference is empty; the later raw recheck
is also empty and separately timestamped in inventory-comparison.json. Ubuntu retains both raw
lists. Both runs observed zero leftover sandbox temp directories. No global prune was performed.

## Ubuntu failure root cause and ownership

Passive filesystem observation during the actual test run captured per-case work directories and
the batch build directory as **UID 1000 / GID 1000 / mode 0755**. The trusted container UID test
passes and establishes actual UID **10001**. That UID has no write permission to those host-owned
directories. Source isolation and read-only root remain intact.

- test_output_file_written_and_bounded returns runtime_error rather than successful file creation.
  The captured directory permissions explain the failed write; no missing stderr is reconstructed.
- test_batch_cobol_compiles_once_and_runs_cases reports compile_error with actual stderr:
  /usr/bin/ld: cannot open output file /work/prog: Permission denied.

The original pinned backend was not patched or chmodded to force a pass. Rachana owns the scoped
write-access design for case /work and compile output while preserving UID 10001, read-only source
and per-case isolation. This is a filesystem portability issue, not a reason to duplicate sandbox
security/timeout/cleanup logic or alter scheduling in core. After that change, re-run the nine
Linux-home tests with the same no-skip gate. Docker integration itself is now available in Ubuntu.

## Core correction details

The preparer now pins the inspected infrastructure commit. Existing authoritative files with the
same executable AST are preserved (including their comments/newlines); semantic changes still
raise before any dependency is written. Parsing bytes honors Python encoding cookies: an encoding
change that changes literal meaning is rejected. Tests cover actual schema constraints and the
mutation-score validator body, not merely fabricated classes. Legacy fixture contents remain
strictly pinned. No authoritative model fields or frozen Executor/RunStore signatures changed.

The three canonical bootstrap files are now visible to Git instead of hidden by .gitignore.
They are authoritative dependency materializations, not newly designed public schemas. Review
these visible files explicitly when staging the checkpoint; no automatic staging was performed.
The .env credential file remains ignored and untracked; its contents were not inspected.

Conftest setup handles a missing .integration/temp parent and materializes only the three public
modules plus permitted COBOL/rule/initial-test fixtures. It does not fetch remote code, read held-out
assets or execute generated programs. A normal Git checkout must have the pinned dependency objects
available; a single-branch shallow clone may need an explicit dependency fetch by its owner.

## Batch-mode decision and integration contract

Implemented opt-in (the frozen callable interface remains unchanged):

```python
from app.pipeline.contracts import Budget
from app.pipeline.integration import PipelineService
from app.pipeline.verification import BatchExecutor
service = PipelineService(store=store, gemini=gateway,
                          execute=BatchExecutor(validated_executor), budget_factory=Budget)
```

Only core multi-case COBOL requests are promoted to batch. Python and single-case requests retain
their declared mode. The delegate receives an actual mode=batch request, and its response must
say batch and include valid CompileResult metadata. No isolated response is relabeled. Compile
errors/timeouts/infra failures cannot produce matches. The same Budget instance is passed through;
execution accounting remains one implementation/case, with no double charge and no discount for
batching. Compilation uses the delegate's existing timeout/wall-budget contract; core adds no
process timer or cleanup mechanism.

Keep normal Executor binding as the default. Opt-in is suitable only for the inspected per-case
isolated batch backend AND a validated filesystem configuration. The Windows configuration passed;
the Ubuntu Linux-home configuration is currently NOT eligible due to the compile-directory failure.
Production adapter owners must clamp compile work to remaining wall budget. Full ExecuteResponse
compile metadata requires artifact retention if an audit needs it; existing v1 comparison reports
store per-case results and do not add a new compile-record field.

## Rachana handoff

- Public schemas and frozen injected interfaces remain intact. Use the existing documented initial
  modernization/reverification callbacks; RunStore/production adapter/startup wiring remain yours.
- Core tests initialize allowed development dependencies automatically; .gitignore no longer hides
  authoritative backend files. The foundation pin is the full inspected 40-character commit.
- Optional BatchExecutor binding is now available for compile-once multi-case COBOL requests on
  validated hosts. Return actual batch mode and CompileResult; preserve budget and provenance.
- Ubuntu integration is enabled and its pinned checkout is ready. Correct scoped writable directory
  access for UID 10001 in the sandbox, then repeat the Linux-home no-skip gate. Preserve isolation
  and source mounts; core did not implement a competing workaround or scheduling fix.
- Windows nine-test validation remains accepted. Full backend and combined adapter/hook tests are
  still distinct from the 207 core regressions. Reuse your ran() helper for fake-Docker integration.
- Writable bind-mount disk growth, distributed job claims/version consistency, full artifact history,
  retained genuine Gemini candidate and end-to-end modernization validation remain integration work.

## Artifacts and Git checkpoint

Ignored artifacts: .integration/phase8a-final-core.xml, phase8a-fresh-core-result.json,
phase8a-completion.json, and phase8a-artifacts/{real-docker.xml,inventory-comparison.json,wsl/*}.
WSL originals remain under /home/luzain_sara/verishift-validation/artifacts-41b831c.
The full final core suite was run on both main and a pristine clone; no Windows Docker test was
repeated. No Git branch was switched or merged, no commit was created, and no Gemini quota used.

Recommended reviewed checkpoint: fix(core): make foundation portable and add guarded batch opt-in.
Production integration is NOT ready for the Linux-home filesystem until the sandbox permission
failure is corrected and validated. The successful Windows result does not erase that failure.


### Final working-tree file inventory

```text
 M .gitignore
 M backend/app/pipeline/verification.py
 M docs/CORE_IMPLEMENTATION.md
 M docs/PHASE_1B_FOUNDATION.md
 M docs/PHASE_6_7_FOUNDATION.md
 M docs/PIPELINE_INTEGRATION.md
 M tools/prepare_foundation.py
?? backend/app/__init__.py
?? backend/app/reports.py
?? backend/app/schemas.py
?? backend/tests/pipeline/conftest.py
?? backend/tests/pipeline/test_batch_policy.py
?? backend/tests/pipeline/test_portability.py
?? docs/LIVE_GEMINI_SMOKE_EVIDENCE.md
?? docs/PHASE_8A_COMPATIBILITY.md
?? docs/PHASE_8A_COMPLETION.md
?? docs/PHASE_8A_DOCKER_VALIDATION.md
```

The three newly visible authoritative backend files are bootstrap materializations with executable
ASTs matching the pinned backend. They were not redesigned or hidden again. Stage a reviewed
checkpoint deliberately; do not include credentials or ignored validation environments/artifacts.
