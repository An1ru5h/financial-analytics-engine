import React from 'react';
import { render, screen } from '@testing-library/react';
import CloseRunProgress, { CLOSE_PHASES, describePhase } from './CloseRunProgress';

/**
 * The UI half of the rule in app/close/engine.py's CloseProgress.
 *
 * The engine promises never to record a phase that did not run. This component
 * has to keep the other end of the bargain: a phase the run has not reached is
 * rendered as not started, never as a tick and never as a spinner. A close that
 * died reading the general ledger must not show four reassuring grey rows that
 * imply work still in flight.
 */

const done = (phase, detail) => ({ phase, status: 'done', detail, started_at: 'x', finished_at: 'y' });

function rowText(name) {
  return screen.getByText(name).closest('li').textContent;
}

describe('CloseRunProgress', () => {
  it('shows all five phases, and the ones not reached as not started', () => {
    render(<CloseRunProgress progress={[done('collect', { steps: [] })]} status="running" />);

    const rows = screen.getByRole('list', { name: 'Close progress' }).querySelectorAll(':scope > li');
    expect(rows).toHaveLength(5);
    expect(rowText('Match')).toContain('not started');
    expect(rowText('Prove')).toContain('not started');
    expect(rowText('Explain')).toContain('not started');
    expect(rowText('Approve')).toContain('not started');
    expect(rowText('Collect')).not.toContain('not started');
  });

  it('renders no spinner for a phase that has not been reached', () => {
    const { container } = render(
      <CloseRunProgress progress={[{ phase: 'collect', status: 'running', detail: {} }]} status="running" />
    );
    // Exactly one thing is spinning: the phase that is actually running.
    expect(container.querySelectorAll('.animate-spin')).toHaveLength(1);
  });

  it('lists each ledger read with the row count it returned', () => {
    render(
      <CloseRunProgress
        status="running"
        progress={[{
          phase: 'collect',
          status: 'running',
          detail: {
            steps: [
              { key: 'pnl', label: 'Profit and loss, 6 months', rows: 18 },
              { key: 'gl', label: 'General ledger postings, 2026-10', rows: 1284 },
              { key: 'reported', label: 'Reported net income', rows: null },
            ],
          },
        }]}
      />
    );

    expect(screen.getByText(/Profit and loss, 6 months/).textContent).toContain('18 rows');
    expect(screen.getByText(/General ledger postings/).textContent).toContain('1,284 rows');
    // A figure, not a set of rows, so no count is invented for it.
    expect(screen.getByText(/Reported net income/).textContent).not.toMatch(/row/);
  });

  it('says a failed phase failed, and still shows no later phases', () => {
    render(
      <CloseRunProgress
        status="failed"
        error="QuickBooks API error (401): token expired"
        progress={[{
          phase: 'collect',
          status: 'failed',
          detail: { error: 'QuickBooks API error (401): token expired', steps: [{ key: 'pnl', label: 'Profit and loss', rows: 18 }] },
        }]}
      />
    );

    expect(rowText('Collect')).toContain('token expired');
    expect(rowText('Explain')).toContain('not started');
    expect(screen.queryByText(/18 rows/)).toBeInTheDocument(); // what did succeed is kept
  });

  it('says it is queued when a run has reported nothing yet', () => {
    render(<CloseRunProgress progress={[]} status="running" />);
    expect(screen.getByText(/Queued/)).toBeInTheDocument();
    CLOSE_PHASES.forEach(({ name }) => expect(rowText(name)).toContain('not started'));
  });

  it('reports a run that stopped reporting rather than pretending it continues', () => {
    render(<CloseRunProgress progress={[done('collect', {})]} status="abandoned" />);
    expect(screen.getByText(/stopped reporting/)).toBeInTheDocument();
  });

  it('shows Approve as waiting for a person, with the real counts', () => {
    render(
      <CloseRunProgress
        status="succeeded"
        progress={[{
          phase: 'approve',
          status: 'awaiting_review',
          detail: { open_exceptions: 3, open_material_exceptions: 1, unapproved_material_variances: 2 },
        }]}
      />
    );
    const text = rowText('Approve');
    expect(text).toContain('3 open exceptions');
    expect(text).toContain('2 material lines to approve');
  });
});

describe('describePhase', () => {
  it('never claims a reconciliation that did not happen', () => {
    expect(describePhase('match', { bank_account: null, nothing_to_match: 'no bank account on this ledger' }))
      .toBe('Nothing to match: no bank account on this ledger.');
  });

  it('counts checks the source cannot fail separately from passes', () => {
    const s = describePhase('prove', { checks: 5, passed: 4, failed: 0, not_proven: 1 });
    expect(s).toContain('4 passed');
    expect(s).toContain("1 this source can't prove");
  });

  it('says nothing when there is nothing real to say', () => {
    expect(describePhase('prove', null)).toBe('');
  });

  it('is the same list of phases the engine reports', () => {
    expect(CLOSE_PHASES.map((p) => p.key)).toEqual(['collect', 'match', 'prove', 'explain', 'approve']);
  });
});
