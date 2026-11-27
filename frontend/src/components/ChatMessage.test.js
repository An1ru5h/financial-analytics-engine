import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';

// react-markdown and remark-gfm are ESM-only, and CRA's jest does not
// transform node_modules, so importing ChatMessage pulls in a module jest
// cannot parse. Stubbing them to render their text keeps every assertion here
// about ChatMessage's own behaviour, which is the point. (This is why the
// component had no tests before.)
jest.mock('react-markdown', () => ({
  __esModule: true,
  default: ({ children }) => children,
}));
jest.mock('remark-gfm', () => ({ __esModule: true, default: () => {} }));

// eslint-disable-next-line import/first
import ChatMessage from './ChatMessage';

/**
 * What a message is allowed to offer while it is still arriving.
 *
 * The export buttons and the audit panel are the product's trust surface. An
 * "Export Executive Brief" built from a half-written narrative, or an audit
 * panel rendered before its metadata has landed, would be asserting something
 * the message cannot yet back up -- so they stay hidden until the answer is
 * complete. The chart is different: the figures are computed before the
 * explanation is written, so they are final the moment they arrive and are
 * shown straight away.
 */

const answered = {
  role: 'assistant',
  content: 'Operating expenses are **over budget** in Technology.',
  evidence: 'Ran a variance analysis on Transactions via Direct SQL Pushdown.',
  plan: { metric: 'expenses', analysis: 'variance', group_by: ['department'] },
  pushdown_sql: 'SELECT department, SUM(amount) FROM transactions GROUP BY department',
  audit_metadata: {
    execution_mode: 'Direct SQL Pushdown',
    target_warehouse: 'Transactions',
    trace_id: 'TRACE-123',
    raw_rows_egressed: 0,
    summary_rows_returned: 2,
  },
  data: {
    drivers: [
      { department: 'Technology', actual: 1000, budget: 800, variance: 200, variance_percent: 0.25 },
    ],
    total_actual: 1000,
    total_budget: 800,
    total_variance: 200,
  },
};

const AUDIT_BUTTON = /Audit & Lineage Proof/;
const EXPORT_BUTTON = /Export Executive Brief/;

describe('ChatMessage while an answer is still streaming', () => {
  it('offers neither the audit panel nor the brief export', () => {
    render(<ChatMessage message={{ ...answered, isStreaming: true }} />);

    expect(screen.queryByText(AUDIT_BUTTON)).not.toBeInTheDocument();
    expect(screen.queryByText(EXPORT_BUTTON)).not.toBeInTheDocument();
  });

  it('offers both once the answer is complete', () => {
    render(<ChatMessage message={answered} />);

    expect(screen.getByText(AUDIT_BUTTON)).toBeInTheDocument();
    expect(screen.getByText(EXPORT_BUTTON)).toBeInTheDocument();
  });

  it('shows the partial text as it arrives', () => {
    render(<ChatMessage message={{ role: 'assistant', content: 'Operating expenses are', isStreaming: true }} />);
    expect(screen.getByText(/Operating expenses are/)).toBeInTheDocument();
  });

  it('says so when the reader stopped it, rather than pretending it finished', () => {
    render(<ChatMessage message={{ role: 'assistant', content: 'Operating expenses are', stopped: true }} />);
    expect(screen.getByText(/as far as the explanation got/i)).toBeInTheDocument();
  });
});

describe('ChatMessage when the answer failed', () => {
  const failed = {
    role: 'assistant',
    content: '',
    question: 'Why is opex up?',
    error: { message: 'The answer stopped arriving before it was finished.', retryable: true },
  };

  it('renders as an alert, not as an ordinary reply', () => {
    render(<ChatMessage message={failed} />);

    // Before this existed, a network failure became a plain grey assistant
    // bubble -- indistinguishable from Sidwell having answered.
    const alert = screen.getByRole('alert');
    expect(alert).toBeInTheDocument();
    expect(alert).toHaveTextContent("This answer didn't finish");
    expect(alert).toHaveTextContent('The answer stopped arriving');
  });

  it('offers a retry that re-asks the original question', () => {
    const onRetry = jest.fn();
    render(<ChatMessage message={failed} onRetry={onRetry} />);

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(onRetry).toHaveBeenCalledWith('Why is opex up?');
  });

  it('does not offer a retry for something that cannot be retried', () => {
    render(
      <ChatMessage
        message={{ ...failed, error: { message: 'Please sign in again.', retryable: false } }}
        onRetry={jest.fn()}
      />
    );
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
  });

  it('shows no audit panel for a failure, since there is no run to prove', () => {
    render(<ChatMessage message={failed} />);
    expect(screen.queryByText(AUDIT_BUTTON)).not.toBeInTheDocument();
  });
});
