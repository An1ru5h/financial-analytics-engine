/**
 * Server-sent-event framing, as a pure function of the bytes that arrive.
 *
 * The chat stream cannot use `EventSource`: it needs POST, and it needs the
 * Firebase bearer token on the request, neither of which EventSource supports.
 * So `apiStream` reads the body with a `ReadableStream` reader and hands the
 * decoded text here.
 *
 * That makes the framing our problem rather than the browser's, and framing is
 * where this sort of code actually breaks: a frame boundary landing in the
 * middle of a network chunk, a CRLF split across two chunks, a keep-alive
 * comment arriving between events. Keeping it pure -- text in, objects out, no
 * fetch, no DOM -- is what makes those cases testable, which matters because
 * jsdom has no ReadableStream or TextDecoder to test the transport with.
 */

/**
 * Parse one frame (the text between blank lines) into an event object.
 * Returns null for a frame carrying no `data:` line, which is what a
 * keep-alive comment is.
 */
function parseFrame(frame) {
  const dataLines = [];
  let lastEventId;
  let eventName;

  for (const line of frame.split('\n')) {
    if (line === '') continue;
    // A line starting with a colon is a comment. The server sends these as
    // keep-alives so a proxy doesn't close an idle connection during a long
    // query, and they carry no payload.
    if (line.startsWith(':')) continue;

    const colon = line.indexOf(':');
    let field;
    let value;
    if (colon === -1) {
      field = line;
      value = '';
    } else {
      field = line.slice(0, colon);
      value = line.slice(colon + 1);
      // Exactly one leading space after the colon is part of the framing.
      if (value.startsWith(' ')) value = value.slice(1);
    }

    if (field === 'data') dataLines.push(value);
    else if (field === 'id') lastEventId = value;
    else if (field === 'event') eventName = value;
  }

  if (dataLines.length === 0) return null;

  // Multiple data: lines in one frame are joined with newlines, per the spec.
  const raw = dataLines.join('\n');
  let payload;
  try {
    payload = JSON.parse(raw);
  } catch (err) {
    // Surfaced rather than thrown: one malformed frame should not kill a
    // stream that is otherwise delivering a usable answer.
    return { type: 'parse_error', raw };
  }
  if (payload === null || typeof payload !== 'object' || Array.isArray(payload)) {
    return { type: 'parse_error', raw };
  }

  // `_seq` rather than `seq`, so a server-side payload field of that name is
  // never silently overwritten by the framing.
  if (lastEventId !== undefined) payload._seq = Number(lastEventId);
  if (eventName !== undefined) payload._event = eventName;
  return payload;
}

/**
 * Create a stateful parser.
 *
 * `push(text)` accepts an arbitrary slice of the stream -- it does not have to
 * align with frames or even with line endings -- and calls `onEvent` once per
 * complete event, in order. `flush()` drains a trailing frame that arrived
 * without its final blank line.
 */
export function createSSEParser(onEvent) {
  let buffer = '';
  // True when the buffer ended on a bare CR that might be the first half of a
  // CRLF split across two chunks. Resolving it immediately would invent a
  // blank line and split one event into two.
  let pendingCR = false;

  function normalise(chunk) {
    let s = chunk;
    let prefix = '';
    if (pendingCR) {
      // The CR held back last time terminated a line. If this chunk opens
      // with the LF of that CRLF, the pair is one terminator, not two.
      if (s.startsWith('\n')) s = s.slice(1);
      prefix = '\n';
      pendingCR = false;
    }
    if (s.endsWith('\r')) {
      s = s.slice(0, -1);
      pendingCR = true;
    }
    // Returned, never appended to `buffer` here: the caller does
    // `buffer += normalise(chunk)`, which reads `buffer` before this runs,
    // so anything written to it inside would be silently discarded. That
    // bug merged two events into one and is what the boundary tests catch.
    return prefix + s.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
  }

  function emit(frame) {
    const event = parseFrame(frame);
    if (event) onEvent(event);
  }

  return {
    push(chunk) {
      if (!chunk) return;
      buffer += normalise(chunk);

      let boundary = buffer.indexOf('\n\n');
      while (boundary !== -1) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        emit(frame);
        boundary = buffer.indexOf('\n\n');
      }
    },

    flush() {
      if (pendingCR) {
        buffer += '\n';
        pendingCR = false;
      }
      const rest = buffer.trim();
      buffer = '';
      // A server that closes without a final blank line still meant to send
      // that last event -- usually the `done` -- so it is parsed rather than
      // discarded.
      if (rest) emit(rest);
    },
  };
}

export default createSSEParser;
