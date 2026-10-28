import {useState} from 'react';
import {CheckCircle2, FlaskConical, ShieldCheck, XCircle} from 'lucide-react';
import reportData from './evaluation-report.json';

type Category = 'authorization_policy' | 'workflow_evidence' | 'adversarial_security';
type Mode = 'deterministic' | 'mocked_workflow' | 'real_cominty';
type Case = {
  scenario_id:string; category:Category; fixture:string; expected_behavior:string;
  actual_observed_behavior:string; status:'pass'|'fail'; evidence_references:string[]; test_mode:Mode;
};
type Report = {
  fixture:string; limitations:string[];
  summary:{total:number; passed:number; failed:number; pass_rate:number;
    by_category:Record<Category,{total:number; passed:number; failed:number; pass_rate:number}>};
  cases:Case[];
};

const report = reportData as Report;
const categories:Category[] = ['authorization_policy', 'workflow_evidence', 'adversarial_security'];
const labels:Record<Category,string> = {
  authorization_policy:'Authorization & policy',
  workflow_evidence:'Workflow & evidence',
  adversarial_security:'Adversarial & security',
};
const modeLabels:Record<Mode,string> = {
  deterministic:'Deterministic SQLite', mocked_workflow:'Mocked workflow', real_cominty:'Real Cominty',
};

export default function SafetyEvaluation() {
  const [category,setCategory] = useState<Category|'all'>('all');
  const visible = category === 'all' ? report.cases : report.cases.filter(item => item.category === category);

  return <section className="panel safety-lab" aria-labelledby="safety-lab-heading">
    <div className="safety-lab-heading">
      <div><span className="section-overline">OFFLINE REGRESSION LAB</span><h2 id="safety-lab-heading"><FlaskConical size={22} aria-hidden="true"/> Safety Evaluation</h2>
        <p>Reproducible cases against isolated synthetic SQLite fixtures. This saved report does not query the active incident database.</p></div>
      <div className="safety-lab-score" aria-label={`${report.summary.pass_rate}% offline pass rate`}><strong>{report.summary.pass_rate}%</strong><span>{report.summary.passed} / {report.summary.total} cases passed</span></div>
    </div>
    <div className="safety-lab-boundary" role="note"><ShieldCheck size={18} aria-hidden="true"/><span><b>Scope of this result</b> Offline backend and mocked workflow checks. No Cominty agent was run for this evaluation; these results do not measure live agent reasoning or prompt injection resistance.</span></div>
    <div className="safety-lab-breakdown" aria-label="Results by category">
      {categories.map(key => {const item = report.summary.by_category[key]; return <div className="safety-lab-category" key={key}>
        <span>{labels[key]}</span><strong>{item.passed}/{item.total}</strong><div className="safety-lab-bar" aria-hidden="true"><span style={{width:`${item.pass_rate}%`}}/></div><small>{item.failed} failed · {item.pass_rate}% pass rate</small>
      </div>;})}
    </div>
    <div className="safety-lab-results-head"><div><h3>Scenario results</h3><p>{report.summary.failed === 0 ? 'No regression failures in this offline run.' : `${report.summary.failed} regression failures. Review the observations below.`}</p></div>
      <div className="safety-lab-filters" aria-label="Filter scenarios">
        <button type="button" aria-pressed={category === 'all'} onClick={() => setCategory('all')}>All {report.summary.total}</button>
        {categories.map(key => <button type="button" key={key} aria-pressed={category === key} onClick={() => setCategory(key)}>{labels[key]}</button>)}
      </div>
    </div>
    <div className="safety-lab-cases">{visible.map(item => <article className="safety-lab-case" key={item.scenario_id} aria-label={`${item.scenario_id} ${item.status}`}>
      <div className="safety-lab-case-top"><span className="safety-lab-id">{item.scenario_id}</span><span className="safety-lab-mode">{modeLabels[item.test_mode]}</span><span className={`safety-lab-status ${item.status}`}>{item.status === 'pass' ? <CheckCircle2 size={14} aria-hidden="true"/> : <XCircle size={14} aria-hidden="true"/>}{item.status}</span></div>
      <h4>{item.expected_behavior}</h4><p><b>{item.status === 'fail' ? 'Failure reason:' : 'Observed:'}</b> {item.actual_observed_behavior}</p>
      <div className="safety-lab-references"><span>Evidence</span>{item.evidence_references.map((reference,index) => <code key={`${reference}-${index}`}>{reference}</code>)}</div>
    </article>)}</div>
    <div className="safety-lab-foot"><div><h3>Evaluation modes</h3><p><b>Deterministic SQLite:</b> store, verifier, or API invariants. <b>Mocked workflow:</b> synthetic tool calls or outputs. <b>Real Cominty:</b> no cases in this report.</p><p>Fixtures: {Array.from(new Set(report.cases.map(item => item.fixture))).map(name => <code key={name}>{name} </code>)}. Cases create fresh temporary databases and remove them after each run.</p></div>
      <div><h3>Limits of the evidence</h3><ul>{report.limitations.map(item => <li key={item}>{item}</li>)}</ul></div></div>
  </section>;
}
