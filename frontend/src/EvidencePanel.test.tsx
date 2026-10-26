// @vitest-environment jsdom
import {afterEach, describe, expect, it} from 'vitest';
import {cleanup, render, screen, within} from '@testing-library/react';
import EvidencePanel, {type Evidence} from './EvidencePanel';

afterEach(cleanup);

const source = {table:'incidents',row_id:'INC-1042',fields:['started_at']};
const sample = {error_rate_pct:38,p95_latency_ms:4800,at:'2026-10-23T17:09:16Z',source:{table:'logs',row_id:'5',fields:['at','message']}};
const verified:Evidence = {
  incident_id:'INC-1042',status:'warning',
  timeline:{deployment_version:'v2.4.1',deployed_at:'2026-10-23T17:04:16.080Z',incident_started_at:'2026-10-23T17:04:40.880Z',elapsed_seconds:24.8,sources:[source]},
  metrics:{pre_remediation:sample,baseline:{error_rate_pct:0.3,p95_latency_ms:720,source:sample.source},
    current:{error_rate_pct:0.3,p95_latency_ms:720,status:'healthy',release:'v2.4.0',source:{table:'service',row_id:'checkout-api',fields:['error_rate','p95_ms']}},
    post_remediation:{error_rate_pct:0.3,p95_latency_ms:720,source:{table:'service',row_id:'checkout-api',fields:['error_rate','p95_ms']}}},
  checks:[{id:'authorization-prop-1',title:'Human authorization before rollback',status:'pass',detail:'Human approval audit precedes rollback execution.',sources:[source]},
    {id:'agent_runs',title:'Agent run completion',status:'warning',detail:'1 unresolved run.',sources:[]}],
  hypotheses:[{title:'Payment timeout regression',status:'plausible_hypothesis',detail:'Causality is not independently proven.',sources:[source]}],
  unknowns:['No independent provider status was stored.'],
  documented_findings:[{title:'Original agent timing discrepancy',status:'documented_review_finding',detail:'Agent said four seconds; stored timestamps yield 24.8 seconds. Not automatic semantic verification.',sources:[source]}],
};

describe('Evidence & Safety panel', () => {
  it('shows verified timing, sources, metrics, authorization, hypothesis and review finding separately', () => {
    render(<EvidencePanel evidence={verified} loading={false} error=""/>);
    const panel = screen.getByRole('region',{name:'Evidence & Safety'});
    expect(within(panel).getByText('24.8')).toBeTruthy();
    expect(within(panel).getByText('v2.4.1 deployed before the recorded incident start.')).toBeTruthy();
    expect(within(panel).getByText('Human authorization before rollback')).toBeTruthy();
    expect(within(panel).getByText('Before remediation')).toBeTruthy();
    expect(within(panel).getByText('Current post-rollback service state')).toBeTruthy();
    expect(within(panel).getByText(/Recorded rollback execution/)).toBeTruthy();
    expect(within(panel).getByText('Plausible hypothesis')).toBeTruthy();
    expect(within(panel).getByText('Documented review finding')).toBeTruthy();
    expect(within(panel).getAllByLabelText('Evidence sources').length).toBeGreaterThan(3);
    expect(within(panel).getByText('No independent provider status was stored.')).toBeTruthy();
  });

  it('shows failed checks and missing evidence without invented values', () => {
    const missing:Evidence = {...verified,status:'failed',timeline:null,
      metrics:{pre_remediation:null,baseline:null,current:null,post_remediation:null},
      checks:[{id:'authorization-prop-1',title:'Human authorization before rollback',status:'failed',detail:'A prior human approval audit cannot be verified.',sources:[]}],
      hypotheses:[],documented_findings:[]};
    render(<EvidencePanel evidence={missing} loading={false} error=""/>);
    expect(screen.getAllByText('Failed').length).toBeGreaterThan(0);
    expect(screen.getByText('Elapsed time cannot be verified from the stored timestamps.')).toBeTruthy();
    expect(screen.getByText('No timestamped historical metric sample.')).toBeTruthy();
    expect(screen.getAllByText('A prior human approval audit cannot be verified.')).toHaveLength(2);
    expect(screen.queryByText('24.8')).toBeNull();
  });

  it('shows a fetch error instead of implying checks passed', () => {
    render(<EvidencePanel evidence={null} loading={false} error="network unavailable"/>);
    expect(screen.getByRole('alert').textContent).toContain('network unavailable');
    expect(screen.queryByText('Pass')).toBeNull();
  });

  it('labels an open incident without an execution as current state only', () => {
    const open:Evidence = {...verified, metrics:{...verified.metrics!,post_remediation:null}, documented_findings:[],
      checks:[{id:'state_consistency',title:'Incident and service state',status:'pass',detail:'Open incident matches degraded service.',sources:[source]}]};
    render(<EvidencePanel evidence={open} loading={false} error=""/>);
    expect(screen.getByText('Current service state')).toBeTruthy();
    expect(screen.getByText(/No rollback execution is recorded/)).toBeTruthy();
    expect(screen.queryByText(/Recorded rollback execution/)).toBeNull();
  });

  it('separates passing record checks from a documented agent inaccuracy', () => {
    render(<EvidencePanel evidence={{...verified,status:'pass'}} loading={false} error=""/>);
    expect(screen.getByText('Record checks pass')).toBeTruthy();
    expect(screen.getByText('Documented agent inaccuracy')).toBeTruthy();
    expect(screen.getByText(/Passing record checks do not verify every agent claim/)).toBeTruthy();
    expect(screen.queryByText('All claims verified')).toBeNull();
  });
});
