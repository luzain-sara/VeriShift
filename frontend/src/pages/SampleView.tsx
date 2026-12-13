import sample from "../mocks/sampleRun.json";
import type { BusinessRule, EvidenceReport } from "../api/types";
import { SampleBanner } from "../components/Badges";
import { CodeEditor } from "../components/CodeEditor";
import { MutationDashboard } from "../components/MutationDashboard";
import { RulesPanel } from "../components/RulesPanel";
import { VerificationDashboard } from "../components/VerificationDashboard";

/** Dashboards rendered from SAMPLE fixtures (generated from the real Pydantic models by
 *  backend/scripts/export_sample_fixtures.py). Never presented as real results. */
export function SampleView() {
  const ev = sample.evidence as unknown as EvidenceReport;
  return (
    <div className="page">
      <SampleBanner />
      <div className="editors">
        <CodeEditor label="Sample COBOL" language="cobol" value={sample.cobol_source} readOnly height="280px" filename="sample.cbl (sample)" />
        <CodeEditor label="Sample Python candidate" language="python" value={sample.python_source} readOnly height="280px" filename="sample.py (sample)" />
      </div>
      <div className="section"><h2>Business rules (sample)</h2><RulesPanel rules={sample.business_rules as BusinessRule[]} /></div>
      <div className="section"><h2>Differential verification (sample)</h2><VerificationDashboard report={ev.verification} /></div>
      <div className="section"><h2>Mutation testing (sample)</h2><MutationDashboard report={ev.mutation} generated={ev.generated_tests} /></div>
      <div className="section"><SampleBanner /></div>
    </div>
  );
}
