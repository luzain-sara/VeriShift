# VeriShift Engine handover

For Luzain and Vaishnavi. Phase 8A and 8C are complete. This handover covers the integrated Studio, the separate banking benchmark, and live IBM Z validation.

## Branches and results

| Branch or commit | Status |
|---|---|
| `feature/engine` at `81c7388` | Adds the read-only dataset member and USS file endpoints used by Connect. |
| `integration-engine-plus-v2` at `50f2523` | Pushed. Includes staged modernization, re-verification, deployment, and the environment-gated Gemini job. [Commit](https://github.com/luzain-sara/VeriShift/commit/50f2523224509558e60f10d2d255f667927a77cb) |
| `studio-final` at `422b1f8` | Studio approval display fix and browser workflow coverage. |
| `studio-hardened-validation` at `80c7d61` (validation commit) | Integrates both commits. Studio's real-browser Docker check passed in the job that receives no Gemini key. [Studio CI](https://github.com/luzain-sara/VeriShift/actions/runs/52156600112) |
| `feature/connect-explorer` at `2001068` | Connect reads the newer approval contract and can request re-verification. |
| `main` at `d863b4c` | Release baseline. |

The hardened commit's `validate` and `gemini` jobs both reported success. The validation job reported 1,663 backend and evaluation test cases, with zero failures and three skips (two Windows-specific and one requiring a pre-existing development database). The Gemini job explicitly reported that translation did not run because the environment key was absent. [Hardened CI run](https://github.com/luzain-sara/VeriShift/actions/runs/52155028440)

The hardened run's Docker banking results use hand-written candidates. ACCTPOST matched 18/18 cases, killed 15/15 mutants, and extracted 19 rules. INTPOST matched 12/12 cases, killed 7/10 mutants, and extracted 8 rules. Both seeded defects each produced one mismatch and received HTTP 409 for approval and deployment. The mainframe deployment used the stand-in. [Banking CI job](https://github.com/luzain-sara/VeriShift/actions/runs/52155028440/job/161274612028)

The integrated CI run passed. The browser reported 13 checks passed with zero console or request errors. Its UI verification matched 17/17 cases for ACCTPOST and 10/10 for INTPOST, and the seeded ACCTPOST defect produced one mismatch. The separate banking step reproduced the 18/18 and 12/12 results above. The Studio job skipped Gemini and confirmed the UI explains why conversion is unavailable without a key. [Studio CI job](https://github.com/luzain-sara/VeriShift/actions/runs/52156600112/job/161279605253) · [Evidence artifact](https://github.com/luzain-sara/VeriShift/actions/runs/52156600112/artifacts/17995705498)

## Studio and Connect contract

- Use `GET /api/runs/{id}/evidence` for the current candidate SHA, `trust.evidence_revision`, and `acceptance.verified_acceptance`. Send `expected_candidate_sha256` and `expected_evidence_revision` on approval. Refresh and review again after a 409, an edit, or re-verification. Treat reject and needs-changes as human decisions independent of verification.
- Read `GET /api/runs/{id}/export` for candidate-specific execution, mutation, generated tests, provenance and reviews. Only complete server-generated Docker evidence with matching outputs is eligible for verified approval and deployment.
- Use Studio via the loopback Vite proxy. Connect uses the extension host for API requests and VS Code secret storage for a configured backend token. Use `capabilities` to expose the optional Zowe actions. Planning uploads nothing. Deployment requires the current reviewed candidate and a separate explicit confirmation. Check `current`, integrity and the remote job's return code and parity. [API integration guide](INTEGRATION_GUIDE.md)

In the existing Studio worktree, once its owner is ready and its working tree is clean, run `git fetch origin`, then `git merge --ff-only origin/studio-hardened-validation` while on `studio-final`. A failed fast-forward means the branch advanced and needs reconciliation. Leave `main` for the release approval.

## Trusted host validation

Run on an authorized Ubuntu host with Python 3.11, Node.js 24, working Docker, and permission to install validation dependencies. The browser test uses loopback ports 8791 and 5179. From a fresh clone of the integration branch:

```bash
git clone --branch studio-hardened-validation https://github.com/luzain-sara/VeriShift.git verishift-validation
cd verishift-validation
sudo apt-get update && sudo apt-get install -y acl
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes --only-binary=:all: -r .github/gemini-requirements.txt
docker info --format '{{.ServerVersion}}'
sh sandbox/build.sh
mkdir -p .integration/final-validation
```

From that shell, supply the validated Gemini model and use a local key from authorized storage. The prompt does not echo the key or add it to shell history.

```bash
read -r -p 'Validated Gemini model: ' GEMINI_MODEL
read -r -s -p 'Gemini API key: ' GEMINI_API_KEY; printf '\n'
GEMINI_MODEL="$GEMINI_MODEL" GEMINI_API_KEY="$GEMINI_API_KEY" \
  python tools/banking_validation.py --gemini \
    --report .integration/final-validation/banking-gemini-report.json \
    --out .integration/final-validation/banking-generated
banking_status=$?
unset GEMINI_API_KEY GEMINI_MODEL
printf 'Banking exit code: %s\n' "$banking_status"
```

Keep `programs` (references) and `generated` (Gemini and any repair) separate. Preserve each `.py` file and its `.evidence.json`, keyed by candidate SHA and evidence revision. The export includes each COBOL and Python result, comparison differences, mutants, targeted cases, and business rules. Use the cases and rule trace to report rule coverage with its denominator and untested rules. A rule count measures extraction only. Exit 1 preserves the evidence for analysis. Exit 2 means prerequisites are missing.

For browser-driven Docker validation, after clearing the key:

```bash
(cd frontend && npm ci && npm run build && npm test)
python -m pip install playwright==1.66.1
playwright install --with-deps chromium
python tools/studio_e2e.py --shots .integration/final-validation/studio-shots
```

The browser test covers import, verification, reload, approval, export, re-verification, a stale approval conflict, and switching runs. Save the test summary, screenshots, and exported evidence. The approvals belong to the test script.

## Authorized IBM Z

Ask the host owner for a test z/OSMF endpoint, trusted CA, a profile with read access to sample COBOL and copybook datasets, a writable test USS root, a Python path, and permission to submit and read spool for approved JES jobs. The IBM Z partner Validation Programs offer short-term no-charge environments for product porting and testing. An eligible project representative must apply, confirm that the assigned environment allows these actions, and authorize a VPN ID or certificate. [IBM Z Validation Programs](https://zlpn.ibm.com/docs/validation/program-description/)

Use the existing [Zowe setup](ZOWE.md) and [round-trip calls](MAINFRAME_ROUNDTRIP.md#for-member-1-validation). Record the dataset/member and code page, import with copybook resolution, list USS and verify a UTF-8 probe, then deploy a human-approved candidate. Re-read the deployed bytes and compare the candidate digest. Run an approved case and save the JES job ID, return code, spool, and parity against the Docker COBOL result. Actual IBM Z results are pending host and permission provisioning.

Luzain owns the environment-protection check. Keep `GEMINI_API_KEY` out of repository secrets. Use the trusted host procedure unless the `gemini` environment has required reviewers and a deployment branch restriction.
