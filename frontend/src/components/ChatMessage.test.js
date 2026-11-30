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

/**
 * When the data behind an answer is replaced.
 *
 * The rule: say so, never act on it. Re-running the question silently and
 * swapping the figures would leave the reader looking at numbers they did not
 * ask for, beside an audit trail that describes a different run. The answer
 * stands, it is labelled, and re-running is the reader's decision.
 */
describe('an answer whose data has been re-synced', () => {
  const stale = {
    ...answered,
    question: 'Why is opex up?',
    dataStale: { when: new Date(Date.now() - 4 * 60000).toISOString(), summary: 'Widgets DB: 1,284 rows' },
  };

  it('says the data moved on, and that the figures are from the earlier sync', () => {
    render(<ChatMessage message={stale} />);
    expect(screen.getByText(/has been re-synced/)).toBeInTheDocument();
    expect(screen.getByText(/4 min ago/)).toBeInTheDocument();
    expect(screen.getByText(/from the earlier sync/)).toBeInTheDocument();
  });

  it('leaves the answer and its numbers exactly as they were', () => {
    render(<ChatMessage message={stale} />);
    // The prose and the audit surface are untouched: the run that produced
    // them is still the run the audit trail describes.
    expect(screen.getByText(/Operating expenses are/)).toBeInTheDocument();
    expect(screen.getByText(AUDIT_BUTTON)).toBeInTheDocument();
  });

  it('re-runs only when the reader asks', () => {
    const onRerun = jest.fn();
    render(<ChatMessage message={stale} onRerun={onRerun} />);
    expect(onRerun).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Run it again' }));
    expect(onRerun).toHaveBeenCalledWith('Why is opex up?');
  });

  it('does not add a stale notice on top of a failure', () => {
    render(
      <ChatMessage
        message={{
          role: 'assistant',
          content: '',
          error: { message: 'Cannot reach the Sidwell server.', retryable: true },
          dataStale: { when: null, summary: null },
        }}
      />
    );
    expect(screen.queryByText(/has been re-synced/)).not.toBeInTheDocument();
    expect(screen.getByText(/didn't finish/)).toBeInTheDocument();
  });

  it('shows no stale notice for an answer nothing has re-synced', () => {
    render(<ChatMessage message={answered} />);
    expect(screen.queryByText(/has been re-synced/)).not.toBeInTheDocument();
  });
});

describe('the age of the data behind an answer', () => {
  const auditOpen = (message) => {
    render(<ChatMessage message={message} />);
    fireEvent.click(screen.getByText(AUDIT_BUTTON));
  };

  it('reports the sync that wrote the rows it used', () => {
    auditOpen({
      ...answered,
      audit_metadata: {
        ...answered.audit_metadata,
        data_as_of: new Date(Date.now() - 12 * 60000).toISOString(),
        data_freshness: 'last scheduled sync',
      },
    });
    expect(screen.getByText(/12 min ago \(last sync\)/)).toBeInTheDocument();
  });

  it('says a live table was read at query time rather than giving it an age', () => {
    auditOpen({
      ...answered,
      audit_metadata: { ...answered.audit_metadata, data_as_of: null, data_freshness: 'read live at query time' },
    });
    expect(screen.getByText('read live at query time')).toBeInTheDocument();
  });

  it('says nothing was reported rather than showing a plausible date', () => {
    auditOpen(answered);
    expect(screen.getByText('Data As Of').parentElement.textContent).toContain('Not reported');
  });
});

/**
 * What the audit surface is allowed to assert.
 *
 * This panel and the brief exported from it are the product's evidence. A
 * value that is simply unknown must read as unknown: a plausible-looking
 * trace id, a named warehouse or a confident "0 rows egressed" invented from
 * a missing field is worse than a gap, because a reader cannot tell it apart
 * from a measurement.
 */
describe('ChatMessage asserts only what it was told', () => {
  const auditOpen = (message) => {
    render(<ChatMessage message={message} />);
    fireEvent.click(screen.getByText(AUDIT_BUTTON));
  };
  const without = (...keys) => {
    const meta = { ...answered.audit_metadata };
    keys.forEach((k) => delete meta[k]);
    return { ...answered, audit_metadata: meta };
  };
  // jsdom's Blob has no .text(), so read it the way a browser used to.
  const blobText = (blob) => new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result));
    r.onerror = () => reject(r.error);
    r.readAsText(blob);
  });
  // Click Export and hand back the HTML that would have been downloaded.
  const exportedHtml = async (message) => {
    const blobs = [];
    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    URL.createObjectURL = jest.fn((blob) => { blobs.push(blob); return 'blob:brief'; });
    URL.revokeObjectURL = jest.fn();
    try {
      render(<ChatMessage message={message} />);
      fireEvent.click(screen.getByText(EXPORT_BUTTON));
      expect(blobs).toHaveLength(1);
      return await blobText(blobs[0]);
    } finally {
      URL.createObjectURL = origCreate;
      URL.revokeObjectURL = origRevoke;
    }
  };

  it('reports the rows that left the database when the number is known', () => {
    auditOpen({ ...answered, audit_metadata: { ...answered.audit_metadata, raw_rows_egressed: 0 } });
    // Zero is a real, and strong, measurement: pushdown means nothing left.
    expect(screen.getByText('0 Raw Rows Egressed')).toBeInTheDocument();
  });

  it('does not turn a missing egress count into a confident zero', () => {
    auditOpen(without('raw_rows_egressed'));
    expect(screen.queryByText(/Raw Rows Egressed/)).not.toBeInTheDocument();
    expect(screen.getByText(/Rows egressed not reported/)).toBeInTheDocument();
  });

  it('says a trace id and warehouse were not reported rather than naming ones that do not exist', () => {
    auditOpen(without('trace_id', 'target_warehouse'));
    expect(screen.getByText('Trace ID').parentElement.textContent).toContain('Not reported');
    expect(screen.getByText('Warehouse').parentElement.textContent).toContain('Not reported');
    expect(screen.queryByText(/AUDIT-TRACE-ACTIVE/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Analytics Mart/)).not.toBeInTheDocument();
  });

  it('exports a brief that claims no more than the panel it came from', async () => {
    // Reading the blob back, not just checking a download fired: a fabricated
    // trace id lives inside the document, which is the defect being fixed.
    const html = await exportedHtml(without('trace_id', 'target_warehouse'));

    expect(html).toContain('Not reported');
    expect(html).not.toContain('AUDIT-TRACE-ACTIVE');
    expect(html).not.toContain('Analytics Mart');
  });

  it('exports the real trace id and warehouse when it has them', async () => {
    const html = await exportedHtml(answered);

    expect(html).toContain('TRACE-123');
    expect(html).toContain('Transactions');
    expect(html).not.toContain('Not reported');
  });
});
