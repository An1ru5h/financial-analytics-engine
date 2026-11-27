"""How the engine says what it is doing, without knowing who is listening.

The analysis pipeline is a chain of slow, genuinely distinct steps: work out
which answerer owns the question, profile the source, plan a query, run it,
then write the narrative. A caller that streams wants to report each step as
it happens. A caller that just wants the answer -- `POST /api/chat/message`,
the public API, the MCP server -- wants none of it.

So the engine takes an `EventSink` and talks to it. `NULL` is the default and
does nothing, which is what keeps the non-streaming path byte-for-byte what it
was. `app/api/chat.py` supplies a sink that forwards to an SSE response.

The rule, and it is not negotiable
----------------------------------
**A stage event is emitted only from the line that actually finished the work,
and `detail` may carry only values that work already computed.**

A stage that did not run is never emitted -- so a reader must render an absent
stage as absent, not as pending forever. Nothing here exists to make the
product feel busy: this endpoint used to fake streaming by splitting a
finished answer on spaces and sleeping 15ms between words, and a progress bar
invented the same way would be the same lie in a new costume. Sidwell's whole
claim is that a number can be traced to the query that produced it. Progress
is part of that claim, not decoration on top of it.

In practice that means `detail` is built from values the step returned --
`len(sample)` for a profile, `audit_metadata["summary_rows_returned"]` for a
query -- never from an estimate, and never from a guess about what is likely
to happen next.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Protocol

# Stage lifecycle. A stage reports STARTED when the work begins and DONE when
# it has returned; there is deliberately no "pending", because the engine
# cannot honestly know that a later stage will be reached.
STARTED = "started"
DONE = "done"


class EventSink(Protocol):
    """What the engine can tell its caller while an answer is being produced."""

    #: Whether anyone is listening for prose deltas. When false the engine
    #: calls the ordinary non-streaming explainer, so no work is wasted
    #: producing tokens nobody will read.
    wants_tokens: bool

    def stage(
        self,
        key: str,
        status: str,
        label: Optional[str] = None,
        detail: Optional[Dict[str, Any]] = None,
        ms: Optional[int] = None,
    ) -> None:
        """Report that a real pipeline step started or finished."""

    def token(self, text: str) -> None:
        """One delta of the narrative, as the model produces it."""

    def payload(self, type: str, **fields: Any) -> None:
        """Send a whole object: the plan, the data, the audit metadata.

        These are emitted as soon as they exist, which is before the narrative
        begins -- the explainer is the last step and only writes prose, so the
        figures and their provenance are already final by then.
        """


class NullSink:
    """Nobody is listening. The default, and the whole of the old behaviour."""

    wants_tokens = False

    def stage(self, key, status, label=None, detail=None, ms=None) -> None:
        return None

    def token(self, text: str) -> None:
        return None

    def payload(self, type: str, **fields: Any) -> None:
        return None


NULL = NullSink()


class CollectingSink:
    """Records everything, for tests and local debugging.

    Kept beside the protocol on purpose: a test that asserts on the event
    stream is the only thing enforcing the rule in this module's docstring,
    so the tool for writing those tests should be as close to it as possible.
    """

    def __init__(self, wants_tokens: bool = True):
        self.wants_tokens = wants_tokens
        self.events: List[Dict[str, Any]] = []

    def stage(self, key, status, label=None, detail=None, ms=None) -> None:
        self.events.append(
            {"type": "stage", "key": key, "status": status, "label": label,
             "detail": detail, "ms": ms}
        )

    def token(self, text: str) -> None:
        self.events.append({"type": "token", "content": text})

    def payload(self, type: str, **fields: Any) -> None:
        self.events.append(dict(type=type, **fields))

    # -- read helpers ----------------------------------------------------

    @property
    def text(self) -> str:
        """The narrative as a reader would have seen it assembled."""
        return "".join(e["content"] for e in self.events if e["type"] == "token")

    def of_type(self, type: str) -> List[Dict[str, Any]]:
        return [e for e in self.events if e["type"] == type]

    def stage_keys(self, status: Optional[str] = None) -> List[str]:
        return [
            e["key"] for e in self.events
            if e["type"] == "stage" and (status is None or e["status"] == status)
        ]

    def index_of(self, type: str) -> Optional[int]:
        """Position of the first event of this type, for ordering assertions."""
        for i, e in enumerate(self.events):
            if e["type"] == type:
                return i
        return None
