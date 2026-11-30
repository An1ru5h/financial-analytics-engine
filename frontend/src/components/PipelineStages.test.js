import React from 'react';
import { render, screen } from '@testing-library/react';
import PipelineStages from './PipelineStages';

/**
 * The UI half of the rule in app/engine/events.py.
 *
 * The backend promises never to report a stage that did not run. This
 * component has to keep the other end of that bargain: render what it was
 * told, and never pad the list out with steps it merely expects. A greyed-out
 * "Running the query" row on a question that never touches the query planner
 * would be inventing progress, which is the same failure as the word-by-word
 * replay the streaming endpoint used to perform.
 */

const done = (key, detail, ms) => ({ type: 'stage', key, status: 'done', detail, ms });
const started = (key) => ({ type: 'stage', key, status: 'started' });

describe('PipelineStages', () => {
  it('renders nothing when no stage has been reported', () => {
    const { container } = render(<PipelineStages stages={[]} />);
    expect(container).toBeEmptyDOMElement();
    const { container: undef } = render(<PipelineStages stages={undefined} />);
    expect(undef).toBeEmptyDOMElement();
  });

  it('shows only the stages that were reported', () => {
    render(
      <PipelineStages
        stages={[
          started('routing'),
          done('routing', { tried: ['journal_entry'], answered_by: 'journal_entry' }),
        ]}
      />
    );

    expect(screen.getByText('Reading the question')).toBeInTheDocument();
    // A journal-entry question never reaches these, so they must not appear
    // at all -- not even as pending rows.
    expect(screen.queryByText('Running the query')).not.toBeInTheDocument();
    expect(screen.queryByText('Planning the query')).not.toBeInTheDocument();
    expect(screen.queryByText('Writing the explanation')).not.toBeInTheDocument();
  });

  it('collapses the started and done events for one stage into a single row', () => {
    render(<PipelineStages stages={[started('querying'), done('querying', { ran: true })]} />);
    expect(screen.getAllByText('Running the query')).toHaveLength(1);
  });

  it('reports the real row counts it was given', () => {
    render(
      <PipelineStages
        stages={[
          done('profiling', { rows_sampled: 500, profiled: true }),
          done('querying', { ran: true, summary_rows_returned: 12, execution_mode: 'Direct SQL Pushdown' }, 41),
        ]}
      />
    );

    expect(screen.getByText(/sampled 500 rows/)).toBeInTheDocument();
    expect(screen.getByText(/12 rows/)).toBeInTheDocument();
    expect(screen.getByText(/Direct SQL Pushdown/)).toBeInTheDocument();
    expect(screen.getByText(/41 ms/)).toBeInTheDocument();
  });

  it('says plainly when the plan came from a keyword guess rather than the model', () => {
    render(<PipelineStages stages={[done('planning', { analysis: 'variance', used_fallback: true })]} />);
    expect(screen.getByText(/keyword fallback, not the model/)).toBeInTheDocument();
  });

  it('does not claim a keyword fallback when the model understood the question', () => {
    render(<PipelineStages stages={[done('planning', { analysis: 'variance', used_fallback: false })]} />);
    expect(screen.queryByText(/keyword fallback/)).not.toBeInTheDocument();
    expect(screen.getByText(/variance/)).toBeInTheDocument();
  });

  it('says when the query was rejected rather than implying it ran', () => {
    render(<PipelineStages stages={[done('querying', { ran: false, rejected_because: 'no such field' })]} />);
    expect(screen.getByText(/nothing was run/)).toBeInTheDocument();
  });

  it('says when the source could not be profiled', () => {
    render(<PipelineStages stages={[done('profiling', { profiled: false, rows_sampled: 0 })]} />);
    expect(screen.getByText(/source could not be read/)).toBeInTheDocument();
    expect(screen.queryByText(/sampled 0 rows/)).not.toBeInTheDocument();
  });

  it('keeps the order the stages were reported in', () => {
    render(
      <PipelineStages
        stages={[
          done('routing', { answered_by: 'dataset_engine' }),
          done('resolving', { dataset: 'Transactions', source: 'QuickBooks' }),
          done('planning', { analysis: 'variance' }),
          done('querying', { ran: true, summary_rows_returned: 2 }),
          started('explaining'),
        ]}
      />
    );

    const rows = screen.getByRole('list', { name: 'Analysis progress' }).querySelectorAll('li');
    expect([...rows].map((li) => li.textContent.split('—')[0].trim())).toEqual([
      'Reading the question',
      'Finding the data',
      'Planning the query',
      'Running the query',
      'Writing the explanation',
    ]);
  });

  it('shows no summary for a stage that is still running', () => {
    render(<PipelineStages stages={[started('querying')]} />);
    const row = screen.getByText('Running the query').closest('li');
    expect(row.textContent).toBe('Running the query');
  });

  it('omits a millisecond figure too small to be meaningful', () => {
    render(<PipelineStages stages={[done('querying', { ran: true }, 2)]} />);
    expect(screen.queryByText(/2 ms/)).not.toBeInTheDocument();
  });
});
