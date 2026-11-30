import { frequencyOptions, subHourlyBlockedByHost } from './ConnectionDetailsPanel';

/**
 * Which sync frequencies the menu may offer.
 *
 * Two independent conditions, and conflating them would mislead someone:
 * the source has to be cheap enough to re-read often, and the host has to
 * stay awake long enough to do it. The scheduler runs inside the API process,
 * so on a server that sleeps when idle a 5-minute pull is not late -- it does
 * not happen until someone next opens the app.
 *
 * The rule these tests hold to: never offer a cadence that would be refused,
 * or worse, accepted and then silently skipped.
 */

const keys = (...args) => frequencyOptions(...args).map(([value]) => value);

describe('frequencyOptions', () => {
  it('offers sub-hourly for a direct SQL source on an always-on host', () => {
    expect(keys('postgres', true)).toEqual(['5min', '15min', 'hourly', 'daily', 'weekly']);
  });

  it('hides sub-hourly on a host that sleeps, even for a cheap SQL source', () => {
    // The source could afford it. The host cannot keep it.
    expect(keys('postgres', false)).not.toContain('5min');
    expect(keys('postgres', false)).not.toContain('15min');
    expect(keys('postgres', false)).toContain('hourly');
  });

  it('hides sub-hourly for a metered source even on an always-on host', () => {
    // A full re-read of QuickBooks every 5 minutes meets Intuit's rate limit,
    // and five failures auto-pause the schedule.
    for (const kind of ['quickbooks', 'xero', 'netsuite']) {
      expect(keys(kind, true)).not.toContain('5min');
      expect(keys(kind, true)).toContain('hourly');
    }
  });

  it('defaults to hiding sub-hourly when the caller says nothing', () => {
    // A caller that forgets to pass the capability must not accidentally
    // promise a 5-minute sync.
    expect(keys('postgres')).not.toContain('5min');
  });

  it('treats an unknown or missing source kind as metered', () => {
    expect(keys(undefined, true)).not.toContain('5min');
    expect(keys('some_new_api', true)).not.toContain('5min');
  });

  it('ignores the case of the source kind', () => {
    expect(keys('PostgreSQL', true)).toContain('15min');
  });

  it('always offers hourly, daily and weekly', () => {
    for (const args of [['postgres', true], ['quickbooks', false], [undefined, false]]) {
      expect(keys(...args)).toEqual(expect.arrayContaining(['hourly', 'daily', 'weekly']));
    }
  });

  it('gives every option a label to show', () => {
    for (const [value, label] of frequencyOptions('postgres', true)) {
      expect(typeof value).toBe('string');
      expect(label).toMatch(/\S/);
    }
  });
});

describe('subHourlyBlockedByHost', () => {
  it('is true only when the source was eligible and the host is the blocker', () => {
    // This is the one case worth explaining in the UI: the reader would
    // otherwise wonder why a direct SQL source cannot sync faster than hourly.
    expect(subHourlyBlockedByHost('postgres', false)).toBe(true);
  });

  it('says nothing when the host can keep the promise', () => {
    expect(subHourlyBlockedByHost('postgres', true)).toBe(false);
  });

  it('says nothing to a source that was never eligible', () => {
    // Telling a QuickBooks owner the server sleeps would blame the wrong
    // thing: that source would be refused on an always-on host too.
    expect(subHourlyBlockedByHost('quickbooks', false)).toBe(false);
    expect(subHourlyBlockedByHost('quickbooks', true)).toBe(false);
  });
});
