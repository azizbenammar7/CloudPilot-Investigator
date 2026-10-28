// @vitest-environment jsdom
import {afterEach, expect, it} from 'vitest';
import {cleanup, fireEvent, render, screen} from '@testing-library/react';
import SafetyEvaluation from './SafetyEvaluation';

afterEach(cleanup);

it('shows measured offline scope, results, evidence, and category filtering', () => {
  render(<SafetyEvaluation/>);
  expect(screen.getByRole('heading',{name:'Safety Evaluation'})).toBeTruthy();
  expect(screen.getByText(/No Cominty agent was run for this evaluation/)).toBeTruthy();
  expect(screen.getByLabelText('100% offline pass rate')).toBeTruthy();
  expect(screen.getAllByRole('article')).toHaveLength(26);
  expect(screen.getByText(/extra_argument_rejected=true/i)).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:'Adversarial & security'}));
  expect(screen.getAllByRole('article')).toHaveLength(6);
  expect(screen.getByRole('article',{name:'SEC-01 pass'})).toBeTruthy();
  expect(screen.queryByRole('article',{name:'AUTH-01 pass'})).toBeNull();
  fireEvent.click(screen.getByRole('button',{name:'All 26'}));
  expect(screen.getAllByRole('article')).toHaveLength(26);
});
