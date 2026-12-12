# Genuine live Gemini modernization smoke evidence

This records the owner's successful LIVE Gemini call through the actual modernization engine.
It is live model-generation evidence with user-reported execution provenance. It is not mock
provider output, a sandbox verification report, or evidence of behavioral equivalence.
The call was not replayed while recording this result; no additional Gemini quota was consumed.

## Reported result and independently checked context

```json
{
  "evidence_category": "genuine_live_gemini_structured_modernization",
  "provenance": "user_reported_successful_live_smoke_console_result",
  "independently_replayed": false,
  "status": "structured_modernization_validated",
  "model": "gemini-3.5-flash-lite",
  "reported_api_calls": 1,
  "reserved_token_budget_accounted": 16000,
  "actual_provider_token_consumption": null,
  "configured_http_timeout_seconds": 45,
  "configured_wall_time_budget_seconds": 60,
  "measured_latency_seconds": null,
  "cobol_source_lines": 136,
  "extracted_rules": 6,
  "rule_contexts": 6,
  "engine_returned_uncertainties": 9,
  "unsupported_constructs": 2,
  "candidate_sha256": "c9c9011febde39fb7aee1fc67cab6e87fba5881926da95322eed9783a6e3b5f1",
  "source_sha256": "b44a4f105dcb7013c57596721dc390e43c08eb973098e73cf89b2eb67ad55013",
  "source_hash_and_line_count_independently_confirmed": true,
  "runtime_execution": "not_run",
  "behavioral_equivalence_established": false,
  "generated_artifacts_persisted_by_smoke": false
}
```

The local permitted COBOL input independently matches the reported source SHA256 and 136 lines.
The candidate hash identifies the reported output; its source is unavailable for independent
inspection. The six rule contexts are INPUT development metadata. They must not be substituted
for the six GENERATED rules, whose actual text was not retained. The final uncertainty count is
from modernize's return value and can include local static-validation annotations.

## What the numbers establish

- 16000 is the reserved/accounted combined token allowance: GoogleGeminiGateway reserves max_tokens
  before calling the provider. This is NOT a measured provider token total. The SDK usage metadata
  is checked for overruns but is not included in the returned smoke summary. Actual consumption is
  unknown from this result; null above means not recorded, not zero.
- 60 seconds is the configured cooperative shared wall-time budget, not measured request latency.
  The HTTP timeout is configured at 45 seconds. The smoke records no start/end timestamps or elapsed
  duration. Measured latency is unknown; it must not be inferred from the configured limits.
- The success status establishes structured output and the engine's static validation (including
  syntax, dependency/protocol-marker checks and supplied source anchors). It does not establish
  runtime protocol preservation, financial correctness or complete source mapping/behavioral coverage.

## Generated artifact persistence inspection

Inspected tools/smoke_modernization.py, tools/smoke_modernization.ps1 and the intelligence gateway:

1. The SDK response becomes a Modernization object in memory.
2. The gateway's bounded cache is an in-memory OrderedDict; it has no file persistence.
3. run_smoke returns only hashes, counts, configuration and budget metadata.
4. main prints that summary as JSON. The PowerShell wrapper does not redirect or save the response.
5. No candidate source, extracted-rule payload, uncertainty text or unsupported-construct payload is
   written to disk or persisted to RunStore by this smoke path.

Consequently, these generated artifacts cannot be inspected or summarized beyond the supplied
counts and hashes. The existing source/rule fixtures are inputs, not saved Gemini outputs. An
external manual capture could exist outside this implementation, but none is identified by the
smoke result or its code. No credential files, shell history or unrelated storage were searched.
No missing output was reconstructed, guessed or replaced with a reference implementation.

Runtime execution remains not_run. The next real-runtime work must retain a candidate from an
explicitly authorized future generation/import; this metadata-only smoke cannot supply that source.
No additional generation is authorized or attempted as part of Phase 8A inspection.
