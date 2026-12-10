"""POST /api/chat/stream -- the real one.

This endpoint used to be a fake: it ran the whole pipeline to completion, then
replayed the finished string word by word with `await asyncio.sleep(0.015)`,
from inside an `async def` that blocked the single uvicorn worker's event loop
for the entire request. Nothing streamed. The frontend never called it, which
is the only reason it never showed.

These tests pin down the things that make the replacement real rather than
decorative, so none of it can quietly regress into theatre again.

TestClient is httpx-based, so `client.stream(...)` gives genuine incremental
reads, and it runs the app in a portal thread, which means the
`loop.call_soon_threadsafe` hand-off between the worker and the event loop is
exercised for real rather than mocked away.
"""
import json
import threading

import pytest

import app.api.chat as chat_module
import app.core.llm as llm_module
from app.engine import orchestrator as orch_module

QUESTION = "Why is opex up against budget?"
NARRATIVE = ["Operating expenses ", "are over budget ", "in Technology."]


# -- helpers ---------------------------------------------------------------


def _parse_frame(frame: str):
    """One SSE frame -> event dict, or None for a keep-alive comment."""
    data_lines = []
    for line in frame.split("\n"):
        if not line or line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if field == "data":
            data_lines.append(value)
    if not data_lines:
        return None
    return json.loads("\n".join(data_lines))


def collect(client, **body):
    """Drive the endpoint and return (status, [events])."""
    payload = {"message": QUESTION, "session_id": "stream-test"}
    payload.update(body)
    events = []
    with client.stream("POST", "/api/chat/stream", json=payload) as response:
        if response.status_code != 200:
            response.read()
            return response.status_code, events
        buffer = ""
        for chunk in response.iter_text():
            buffer += chunk
            while "\n\n" in buffer:
                frame, buffer = buffer.split("\n\n", 1)
                event = _parse_frame(frame)
                if event is not None:
                    events.append(event)
    return 200, events


def types_of(events):
    return [e["type"] for e in events]


def first_index(events, type_):
    for i, e in enumerate(events):
        if e["type"] == type_:
            return i
    return None


def assert_close(a, b, path="data"):
    """Deep comparison that tolerates float noise.

    The figures are SUMs over thousands of rows, and SQLite does not promise a
    stable summation order, so two runs of the same query differ in the last
    bits (243689.59000000358 vs 243689.5900000073). That is immaterial at
    these magnitudes, but exact equality would make this test flap.
    """
    if isinstance(a, float) or isinstance(b, float):
        assert a == pytest.approx(b, rel=1e-9), "%s: %r != %r" % (path, a, b)
    elif isinstance(a, dict):
        assert isinstance(b, dict) and set(a) == set(b), "%s: keys differ" % path
        for k in a:
            assert_close(a[k], b[k], "%s.%s" % (path, k))
    elif isinstance(a, list):
        assert isinstance(b, list) and len(a) == len(b), "%s: length differs" % path
        for i, (x, y) in enumerate(zip(a, b)):
            assert_close(x, y, "%s[%d]" % (path, i))
    else:
        assert a == b, "%s: %r != %r" % (path, a, b)


# -- fixtures --------------------------------------------------------------


@pytest.fixture
def fake_model(monkeypatch):
    """Deterministic planner, explainer and streaming explainer.

    The streamed deltas and the non-streamed text are deliberately identical,
    which is what lets the two endpoints be compared directly.
    """
    from app.engine.calculations import FinancialAnalysisPlan

    plan = FinancialAnalysisPlan(metric="expenses", analysis="variance",
                                 comparison="budget", group_by=["department"])
    monkeypatch.setattr(orch_module.Orchestrator, "generate_query_plan",
                        lambda self, question, history=None: plan)

    full_text = "".join(NARRATIVE)

    # Non-streaming explainer (POST /api/chat/message).
    class _Msg:
        content = full_text

    class _Choice:
        message = _Msg()

    class _Res:
        choices = [_Choice()]

    monkeypatch.setattr(orch_module.client.chat.completions, "create",
                        lambda **kwargs: _Res())

    # Streaming explainer (POST /api/chat/stream) reads llm.client.
    def fake_stream_text(messages, model=None, timeout=None, **kwargs):
        for part in NARRATIVE:
            yield part

    monkeypatch.setattr(llm_module, "stream_text", fake_stream_text)
    return full_text


@pytest.fixture
def client(authed_client, make_org_owner):
    return authed_client(make_org_owner())


# -- the guarantees --------------------------------------------------------


def test_the_stream_and_the_plain_endpoint_agree(client, fake_model):
    """The two endpoints must not become two different products.

    done.text is authoritative -- it is what gets persisted and what a client
    replaces its accumulated deltas with -- so it has to match what the
    non-streaming endpoint would have returned, and the evidence alongside it
    has to match too.
    """
    plain = client.post("/api/chat/message",
                        json={"message": QUESTION, "session_id": "plain-test"}).json()
    status, events = collect(client)
    assert status == 200

    done = [e for e in events if e["type"] == "done"]
    assert len(done) == 1, types_of(events)
    done = done[0]

    assert done["text"] == plain["text"] == fake_model
    assert_close(done["data"], plain["data"])
    assert done["plan"] == plain["plan"]
    assert done["pushdown_sql"] == plain["pushdown_sql"]
    # The audit trail carries a fresh trace id and timestamp per run.
    volatile = ("trace_id", "timestamp")
    assert {k: v for k, v in done["audit_metadata"].items() if k not in volatile} == \
           {k: v for k, v in plain["audit_metadata"].items() if k not in volatile}


def test_the_tokens_concatenate_to_exactly_the_final_text(client, fake_model):
    status, events = collect(client)
    assert status == 200

    streamed = "".join(e["content"] for e in events if e["type"] == "token")
    done = [e for e in events if e["type"] == "done"][0]

    assert streamed == done["text"] == fake_model
    # More than one token, i.e. it really arrived in pieces.
    assert len([e for e in events if e["type"] == "token"]) == len(NARRATIVE)


def test_the_figures_and_audit_arrive_before_the_first_token(client, fake_model):
    """The ordering contract.

    The explainer is the last step and writes only prose, so the plan, the
    figures and the audit trail are final before it runs. A reader gets the
    chart and the audit panel before any prose is written about them, which is
    both the right way round and the real order of the pipeline.
    """
    status, events = collect(client)
    assert status == 200

    first_token = first_index(events, "token")
    assert first_token is not None, types_of(events)
    for kind in ("plan", "audit", "data"):
        position = first_index(events, kind)
        assert position is not None, "no %s event: %s" % (kind, types_of(events))
        assert position < first_token, \
            "%s arrived after the prose started: %s" % (kind, types_of(events))


def test_an_answer_that_is_not_prose_streams_no_tokens_but_still_finishes(client, monkeypatch):
    """A journal-entry draft, a close answer or a document answer returns
    finished text -- there is no stream to tap.

    It must not be fake-streamed to look busy. Zero tokens and a complete
    done, so the client renders it at once and shows no cursor that will never
    move.
    """
    canned = {"text": "Draft journal entry: Dr Accrued expenses, Cr Accruals.",
              "data": {}, "evidence": "Drafted from the question; nothing posted."}
    monkeypatch.setattr("app.engine.je_draft.try_answer",
                        lambda db, user, message: canned)

    status, events = collect(client)
    assert status == 200
    assert [e for e in events if e["type"] == "token"] == []

    done = [e for e in events if e["type"] == "done"]
    assert len(done) == 1
    assert done[0]["text"] == canned["text"]


def test_the_model_being_unavailable_is_an_error_event_not_a_crash(client, monkeypatch):
    from app.engine.calculations import FinancialAnalysisPlan

    plan = FinancialAnalysisPlan(metric="expenses", analysis="variance",
                                 comparison="budget", group_by=["department"])
    monkeypatch.setattr(orch_module.Orchestrator, "generate_query_plan",
                        lambda self, question, history=None: plan)

    def no_model(messages, model=None, timeout=None, **kwargs):
        raise llm_module.LLMUnavailable("the model is off in this deployment")
        yield  # pragma: no cover - makes this a generator

    monkeypatch.setattr(llm_module, "stream_text", no_model)

    status, events = collect(client)
    assert status == 200

    errors = [e for e in events if e["type"] == "error"]
    assert errors, types_of(events)
    assert errors[0]["code"] == "explainer_failed"

    # And the turn still completes, carrying the honest fallback sentence.
    done = [e for e in events if e["type"] == "done"]
    assert len(done) == 1
    assert "narrative isn't available" in done[0]["text"]
    # The figures were computed before the explainer ran, so they still stand.
    assert done[0]["data"] is not None


def test_exceeding_the_rate_limit_is_a_real_429(client, fake_model, monkeypatch):
    """Not a 200 carrying an error frame: the client has to be able to tell a
    refusal from an answer without parsing the body."""
    monkeypatch.setattr(chat_module.settings, "CHAT_RATE_LIMIT_PER_MINUTE", 1)

    first, _ = collect(client)
    assert first == 200
    second, events = collect(client)

    assert second == 429
    assert events == []


def test_streaming_can_be_turned_off(client, fake_model, monkeypatch):
    """So a deployment can fall back to the plain endpoint without a deploy."""
    monkeypatch.setattr(chat_module.settings, "CHAT_STREAMING_ENABLED", False)
    status, _ = collect(client)
    assert status == 503


def test_the_pipeline_does_not_run_on_the_event_loop(client, fake_model, monkeypatch):
    """The whole point of the queue bridge.

    The pipeline does blocking SQLAlchemy and blocking `requests` work, and the
    deployment runs a single uvicorn worker, so running it on the event loop
    stalls every other request -- which is what the old implementation did.
    The handler body runs on the loop thread; the pipeline must not.
    """
    threads = {}

    real_check = chat_module.check_rate_limit

    def record_handler_thread(*args, **kwargs):
        threads["handler"] = threading.get_ident()
        return real_check(*args, **kwargs)

    real_answer = chat_module._answer

    def record_pipeline_thread(*args, **kwargs):
        threads["pipeline"] = threading.get_ident()
        return real_answer(*args, **kwargs)

    monkeypatch.setattr(chat_module, "check_rate_limit", record_handler_thread)
    monkeypatch.setattr(chat_module, "_answer", record_pipeline_thread)

    status, events = collect(client)
    assert status == 200
    assert "handler" in threads and "pipeline" in threads
    assert threads["pipeline"] != threads["handler"], \
        "the pipeline ran on the event loop thread"


def test_a_streamed_turn_is_persisted(client, fake_model):
    status, events = collect(client)
    assert status == 200
    done = [e for e in events if e["type"] == "done"][0]

    history = client.get("/api/chat/history?session_id=stream-test").json()
    assert [row["role"] for row in history][-2:] == ["user", "assistant"]
    assert history[-1]["content"] == done["text"]
    # A complete answer is never flagged as interrupted.
    assert not (history[-1].get("payload") or {}).get("interrupted")


def test_an_interrupted_turn_is_recorded_as_interrupted(db_session, make_org_owner):
    """Recorded rather than dropped, and flagged, so that history never
    replays a truncated answer as though it were complete.

    Driven through _persist directly: breaking out of a live stream mid-token
    would be a timing-dependent test of httpx, not of this behaviour.
    """
    from app.db import models

    user = make_org_owner()
    req = chat_module.ChatRequest(message=QUESTION, session_id="cut-short")
    chat_module._persist(db_session, user, req, {"text": "Operating expenses "},
                         interrupted=True)

    row = (
        db_session.query(models.ChatMessageRow)
        .filter(models.ChatMessageRow.session_id == "cut-short",
                models.ChatMessageRow.role == "assistant")
        .first()
    )
    assert row is not None
    assert row.content == "Operating expenses "
    assert row.payload_json["interrupted"] is True


def test_two_organisations_can_use_the_same_session_id(db_session, make_org_owner):
    """Conversation.id is a global primary key holding a client-supplied
    session_id, and it defaults to "default".

    So the second organisation to use any given session id collides on insert.
    That used to roll the whole transaction back and take the transcript with
    it -- and because _persist catches and logs rather than raising, the user
    lost their history with no sign anything had gone wrong. Any client that
    omits session_id hits this, including the public API.
    """
    import uuid

    from app.db import models

    shared = "shared-" + uuid.uuid4().hex[:8]
    first, second = make_org_owner(), make_org_owner()
    req = chat_module.ChatRequest(message=QUESTION, session_id=shared)

    chat_module._persist(db_session, first, req, {"text": "First answer."})
    chat_module._persist(db_session, second, req, {"text": "Second answer."})

    for user, expected in ((first, "First answer."), (second, "Second answer.")):
        rows = (
            db_session.query(models.ChatMessageRow)
            .filter(models.ChatMessageRow.org_id == user.org_id,
                    models.ChatMessageRow.session_id == shared,
                    models.ChatMessageRow.role == "assistant")
            .all()
        )
        assert [r.content for r in rows] == [expected],             "org %s lost its transcript to a session-id collision" % user.org_id


# -- stage reporting ------------------------------------------------------
#
# The rule from app/engine/events.py: a stage event is emitted only from the
# line that actually finished the work, and its detail may carry only values
# that work already computed. These are the tests that enforce it. Without
# them a progress strip is free to drift into theatre, which is the same lie
# as the word-by-word replay this endpoint used to perform -- just with a
# better costume.


def stages(events, status=None):
    return [e["key"] for e in events
            if e["type"] == "stage" and (status is None or e["status"] == status)]


def stage_detail(events, key):
    for e in events:
        if e["type"] == "stage" and e["key"] == key and e["status"] == "done":
            return e.get("detail") or {}
    return None


def test_the_stages_reported_are_exactly_the_stages_that_ran(client, fake_model):
    """A fresh organisation's default dataset is the built-in sample, so this
    is the path a first demo actually takes."""
    status, events = collect(client)
    assert status == 200

    assert stages(events, "done") == ["routing", "resolving", "planning", "querying", "explaining"]
    # Every stage that started also finished.
    assert stages(events, "started") == stages(events, "done")
    # profiling belongs to the generic path's planner and fallback only runs
    # when a plan is rejected. Neither happened, so neither is reported.
    assert "profiling" not in stages(events)
    assert "fallback" not in stages(events)


def test_the_querying_stage_reports_the_rows_that_were_actually_returned(client, fake_model):
    status, events = collect(client)
    assert status == 200

    done = [e for e in events if e["type"] == "done"][0]
    detail = stage_detail(events, "querying")

    assert detail["ran"] is True
    assert detail["summary_rows_returned"] == len(done["data"]["drivers"])
    assert detail["summary_rows_returned"] == done["audit_metadata"]["summary_rows_returned"]
    assert detail["raw_rows_egressed"] == done["audit_metadata"]["raw_rows_egressed"]
    assert detail["execution_mode"] == done["audit_metadata"]["execution_mode"]


def test_the_explaining_stage_reports_the_length_it_actually_wrote(client, fake_model):
    status, events = collect(client)
    assert status == 200

    done = [e for e in events if e["type"] == "done"][0]
    assert stage_detail(events, "explaining")["chars"] == len(done["text"])


def test_a_stage_is_not_reported_for_work_that_never_happened(client, monkeypatch):
    """A journal-entry draft is claimed by the first answerer, so nothing is
    resolved, planned, queried or explained.

    None of those stages may appear. A reader has to be able to treat an
    absent stage as absent, rather than as one that is still pending.
    """
    monkeypatch.setattr(
        "app.engine.je_draft.try_answer",
        lambda db, user, message: {"text": "Dr Accrued expenses, Cr Accruals.", "data": {}},
    )

    status, events = collect(client)
    assert status == 200

    assert stages(events) == ["routing", "routing"]
    detail = stage_detail(events, "routing")
    assert detail["answered_by"] == "journal_entry"
    # Only the cheap app-action check ran before it was claimed.
    assert detail["tried"] == ["app_action", "journal_entry"]


def test_the_routing_stage_records_what_was_tried_before_it_was_claimed(client, fake_model):
    status, events = collect(client)
    assert status == 200

    detail = stage_detail(events, "routing")
    assert detail["answered_by"] == "dataset_engine"
    assert detail["tried"] == ["app_action", "journal_entry", "close", "consolidation", "dataset_engine"]


def test_the_resolving_stage_names_the_real_source(client, fake_model):
    status, events = collect(client)
    assert status == 200

    detail = stage_detail(events, "resolving")
    assert detail["dataset"] == "Sample Data"
    assert detail["source_kind"] == "sample"


def test_stages_arrive_before_the_prose_they_describe(client, fake_model):
    status, events = collect(client)
    assert status == 200

    first_token = first_index(events, "token")
    last_pre_prose_stage = max(
        i for i, e in enumerate(events)
        if e["type"] == "stage" and e["key"] in ("routing", "resolving", "planning", "querying")
    )
    assert last_pre_prose_stage < first_token


def test_a_dataset_the_org_no_longer_has_is_recoverable(client, fake_model):
    """A stale dataset id must not dead-end the conversation.

    A client can hold a dataset id the workspace no longer has -- deleted, or
    carried over from another organisation. This used to come back as a bare
    "Dataset 1 not found for this organization", with no code to act on and
    retry marked false, so the conversation was stuck for good: every send
    repeated the same dead id. The error now names the condition so the client
    can drop its selection, and says it is worth retrying once it has.
    """
    status, events = collect(client, dataset_id=987654)
    assert status == 200

    errors = [e for e in events if e["type"] == "error"]
    assert errors, types_of(events)
    assert errors[0]["code"] == "dataset_not_found"
    assert errors[0]["retryable"] is True
    assert "no longer available" in errors[0]["message"]
    # The raw internal phrasing is not what the reader sees.
    assert "not found for this organization" not in errors[0]["message"]
