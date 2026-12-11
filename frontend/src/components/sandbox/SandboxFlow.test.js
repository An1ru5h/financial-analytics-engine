import React from 'react';
import fs from 'fs';
import path from 'path';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import SandboxFlow from './SandboxFlow';
import { apiFetch, apiUpload } from '../../config/api';

jest.mock('../../config/api', () => {
  const actual = jest.requireActual('../../config/api');
  return { ...actual, apiFetch: jest.fn(), apiUpload: jest.fn() };
});

// 'real' runs the masking in-thread; 'error' makes the worker fail.
let mockWorkerMode = 'real';
jest.mock('./masking/createMaskWorker', () => {
  const real = jest.requireActual('./masking/testMaskWorker').default;
  return () => {
    if (mockWorkerMode === 'real') return real();
    const errs = new Set();
    return {
      addEventListener: (t, fn) => { if (t === 'error') errs.add(fn); },
      removeEventListener: (t, fn) => errs.delete(fn),
      terminate: () => {},
      postMessage: () => setTimeout(() => errs.forEach((fn) => fn({ message: 'worker crashed' })), 0),
    };
  };
});

const FIX = path.join(__dirname, 'masking', '__fixtures__');
const rules = JSON.parse(fs.readFileSync(path.join(FIX, 'rules.json'), 'utf8'));
const glCsv = fs.readFileSync(path.join(FIX, 'sample_gl.csv'), 'utf8');
const reportedCsv = 'Entity,Month,Revenue,COGS,Gross margin,Operating expenses,Net profit,Closing cash\nLogistics,2026-10,1,1,0,1,-1,5\n';

const baseState = {
  id: 's1', source: 'upload', quarter: '2026-Q4', masked_in: null, elapsed_seconds: 0, files: {}, scrubbed: false,
  scrub_report: null, sensitive_candidates: [], context: {}, questions: [], rules: [], ai_enabled: false,
  results: null, summary: null, audit: [], entities: [],
};

function readFile(blob) {
  return new Promise((resolve) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result);
    r.readAsText(blob);
  });
}

async function startWithFiles() {
  sessionStorage.setItem('sidwell.sandbox.session', 's1');
  apiFetch.mockImplementation(async (url) => {
    if (url.endsWith('/masking-rules')) return rules;
    if (url.endsWith('/ledgers')) return [];
    if (url.endsWith('/sessions/s1')) return baseState;
    throw new Error(`unexpected ${url}`);
  });
  render(<SandboxFlow canUseOwnFiles />);
  await screen.findByText('Your files');
  const choose = () => screen.getAllByLabelText(/Choose a CSV or Excel file/)[0];
  fireEvent.change(choose(), { target: { files: [new File([glCsv], 'ledger.csv', { type: 'text/csv' })] } });
  await screen.findByText('ledger.csv');
  fireEvent.change(choose(), { target: { files: [new File([reportedCsv], 'reported.csv', { type: 'text/csv' })] } });
  await screen.findByText('reported.csv');
  fireEvent.click(screen.getByText('Mask on this computer'));
}

beforeEach(() => {
  sessionStorage.clear();
  apiFetch.mockReset();
  apiUpload.mockReset();
  mockWorkerMode = 'real';
  window.scrollTo = jest.fn();
});

test('a masking failure in the browser blocks the upload: nothing is sent', async () => {
  mockWorkerMode = 'error';
  await startWithFiles();
  const alert = await screen.findByText(/Nothing was uploaded/);
  expect(alert).toBeInTheDocument();
  expect(apiUpload).not.toHaveBeenCalled();
  expect(screen.queryByText('Upload masked files')).not.toBeInTheDocument();
});

test('only masked files are uploaded, with the name list kept in the browser', async () => {
  await startWithFiles();
  const button = await screen.findByText('Upload masked files', {}, { timeout: 5000 });
  apiUpload.mockImplementation(async () => ({
    ...baseState, scrubbed: true,
    files: { gl: { kind: 'gl', parts: [], rows: 400 }, reported: { kind: 'reported', parts: [], rows: 1 } },
  }));
  fireEvent.click(button);
  await waitFor(() => expect(apiUpload).toHaveBeenCalledTimes(2));

  const [glUrl, glForm] = apiUpload.mock.calls[0];
  expect(glUrl).toMatch(/\/files\/gl$/);
  expect(glForm.get('premasked')).toBe('true');
  expect(glForm.get('original_sha256')).toMatch(/^[0-9a-f]{64}$/);
  const counts = JSON.parse(glForm.get('mask_counts'));
  Object.entries(counts).filter(([k]) => k !== 'sensitive_columns').forEach(([, v]) => expect(typeof v).toBe('number'));

  const sent = await readFile(glForm.get('file'));
  const realNames = [...new Set(glCsv.split('\n').slice(1).map((l) => l.split(',')[7]).filter(Boolean))];
  expect(realNames.length).toBeGreaterThan(5);
  const generic = new Set(rules.generic);
  realNames.filter((nm) => !generic.has(nm.toLowerCase())).forEach((nm) => expect(sent).not.toContain(nm));
  expect(sent).toMatch(/Supplier 0\d\d/);
  // The masked upload carries no name list of any kind.
  [...glForm.keys()].forEach((k) => expect(['file', 'premasked', 'original_sha256', 'mask_counts', 'append']).toContain(k));
  expect(apiUpload.mock.calls[1][0]).toMatch(/\/files\/reported$/);
});
