/**
 * The SSE framing, tested where the bugs actually live.
 *
 * jsdom has no fetch, no ReadableStream and no TextDecoder, so the transport
 * in `apiStream` cannot be exercised here. The framing can, because it is a
 * pure function of the text that arrives -- and framing is the part that
 * breaks: a frame boundary landing mid-chunk, a CRLF split across two chunks,
 * a keep-alive comment between events.
 *
 * One of these cases caught a real bug while this was being written:
 * `normalise` appended to `buffer` from inside `buffer += normalise(chunk)`,
 * and because the compound assignment reads `buffer` before the right-hand
 * side runs, that write was silently discarded and two events were merged
 * into one.
 */
import { createSSEParser } from './sse';

function collect(chunks, { flush = true } = {}) {
  const events = [];
  const parser = createSSEParser((e) => events.push(e));
  chunks.forEach((c) => parser.push(c));
  if (flush) parser.flush();
  return events;
}

const tokenFrame = (content) => `data: ${JSON.stringify({ type: 'token', content })}\n\n`;

describe('createSSEParser', () => {
  it('parses one complete event', () => {
    expect(collect([tokenFrame('hello')])).toEqual([{ type: 'token', content: 'hello' }]);
  });

  it('parses several events in a single chunk', () => {
    const events = collect([tokenFrame('a') + tokenFrame('b') + tokenFrame('c')]);
    expect(events.map((e) => e.content)).toEqual(['a', 'b', 'c']);
  });

  it('reassembles an event split across chunk boundaries', () => {
    // The boundary falls inside the JSON payload.
    const events = collect(['data: {"type":"tok', 'en","content":"split"}\n', '\n']);
    expect(events).toEqual([{ type: 'token', content: 'split' }]);
  });

  it('reassembles an event whose frame boundary is split across chunks', () => {
    const events = collect([tokenFrame('one').slice(0, -1), '\n' + tokenFrame('two')]);
    expect(events.map((e) => e.content)).toEqual(['one', 'two']);
  });

  it('handles a CRLF split across two chunks without inventing a blank line', () => {
    // This is the case that merged two events into one. The CR ends the first
    // chunk; its LF opens the second. Treating them as two terminators would
    // close the frame early and glue the next event's data line onto it.
    const events = collect([
      'data: {"type":"token","content":"first"}\r',
      '\n\r\ndata: {"type":"token","content":"second"}\r\n\r\n',
    ]);
    expect(events.map((e) => e.content)).toEqual(['first', 'second']);
  });

  it('accepts CRLF, LF and bare CR line endings', () => {
    expect(collect(['data: {"type":"a"}\r\n\r\n'])).toEqual([{ type: 'a' }]);
    expect(collect(['data: {"type":"b"}\n\n'])).toEqual([{ type: 'b' }]);
    expect(collect(['data: {"type":"c"}\r\r'])).toEqual([{ type: 'c' }]);
  });

  it('ignores keep-alive comments', () => {
    const events = collect([': ping\n\n' + tokenFrame('after') + ': ping\n\n']);
    expect(events).toEqual([{ type: 'token', content: 'after' }]);
  });

  it('ignores a comment arriving on its own chunk mid-stream', () => {
    const events = collect([tokenFrame('a'), ': ping\n\n', tokenFrame('b')]);
    expect(events.map((e) => e.content)).toEqual(['a', 'b']);
  });

  it('attaches the event id as _seq without shadowing payload fields', () => {
    const events = collect(['id: 7\ndata: {"type":"stage","key":"planning"}\n\n']);
    expect(events).toEqual([{ type: 'stage', key: 'planning', _seq: 7 }]);
  });

  it('does not let framing overwrite a payload field named seq', () => {
    const events = collect(['id: 2\ndata: {"type":"x","seq":"mine"}\n\n']);
    expect(events[0].seq).toBe('mine');
    expect(events[0]._seq).toBe(2);
  });

  it('joins multiple data lines in one frame with newlines', () => {
    const events = collect(['data: {"type":"t",\ndata: "content":"two lines"}\n\n']);
    expect(events).toEqual([{ type: 't', content: 'two lines' }]);
  });

  it('strips exactly one leading space after the colon', () => {
    // Two spaces means the value genuinely starts with one.
    const events = collect(['data:  {"type":"token","content":"x"}\n\n']);
    expect(events).toEqual([{ type: 'token', content: 'x' }]);
  });

  it('reports a malformed frame instead of throwing', () => {
    const events = collect(['data: {not json}\n\n' + tokenFrame('still here')]);
    expect(events[0].type).toBe('parse_error');
    expect(events[0].raw).toBe('{not json}');
    // One bad frame must not kill a stream that is otherwise usable.
    expect(events[1]).toEqual({ type: 'token', content: 'still here' });
  });

  it('treats a non-object JSON payload as malformed', () => {
    expect(collect(['data: 42\n\n'])[0].type).toBe('parse_error');
    expect(collect(['data: null\n\n'])[0].type).toBe('parse_error');
    expect(collect(['data: [1,2]\n\n'])[0].type).toBe('parse_error');
  });

  it('delivers a final event that arrived without its trailing blank line', () => {
    // A server that closes the connection without the last blank line still
    // meant to send that event -- usually the `done`.
    const events = collect(['data: {"type":"done","text":"finished"}']);
    expect(events).toEqual([{ type: 'done', text: 'finished' }]);
  });

  it('holds back an incomplete trailing frame until flush', () => {
    const seen = [];
    const parser = createSSEParser((e) => seen.push(e));
    parser.push('data: {"type":"done"}');
    expect(seen).toEqual([]);
    parser.flush();
    expect(seen).toEqual([{ type: 'done' }]);
  });

  it('ignores empty pushes', () => {
    expect(collect(['', tokenFrame('a'), ''])).toEqual([{ type: 'token', content: 'a' }]);
  });

  it('survives a one-character-at-a-time stream', () => {
    const whole = 'id: 1\n' + tokenFrame('drip') + ': ping\n\n' + 'data: {"type":"done","text":"drip"}\n\n';
    const events = collect(whole.split(''));
    expect(events).toEqual([
      { type: 'token', content: 'drip', _seq: 1 },
      { type: 'done', text: 'drip' },
    ]);
  });

  it('preserves order across a realistic answer', () => {
    const events = collect([
      'id: 1\ndata: {"type":"stage","key":"planning","status":"done"}\n\n',
      'id: 2\ndata: {"type":"data","data":{"total":10}}\n\n: ping\n\n',
      'id: 3\n' + tokenFrame('Opex '),
      'id: 4\n' + tokenFrame('is up.'),
      'id: 5\ndata: {"type":"done","text":"Opex is up."}\n\n',
    ]);
    expect(events.map((e) => e.type)).toEqual(['stage', 'data', 'token', 'token', 'done']);
    expect(events.filter((e) => e.type === 'token').map((e) => e.content).join('')).toBe('Opex is up.');
  });
});
