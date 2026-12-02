"""The event sink must be invisible to anyone who isn't listening.

app/engine/events.py exists so the streaming endpoint can report real pipeline
progress. Everything else -- POST /api/chat/message, the public API at /v1, the
MCP server -- passes no sink and must get byte-for-byte what it got before.
That property is what makes it safe to thread a sink through the whole engine,
so it is asserted here rather than assumed.
"""
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.models import Base, Budget, Transaction
from app.engine import orchestrator as orch_module
from app.engine.events import DONE, NULL, STARTED, CollectingSink, NullSink
from app.engine.orchestrator import Orchestrator

QUESTION = "Why is opex up against budget?"

# audit_metadata carries a fresh uuid and a wall-clock timestamp on every run,
# so two identical answers are never literally equal. Everything else must be.
_VOLATILE = ("trace_id", "timestamp")


def _stable(result: dict) -> dict:
    out = dict(result)
    audit = out.get("audit_metadata")
    if audit:
        out["audit_metadata"] = {k: v for k, v in audit.items() if k not in _VOLATILE}
    return out


@pytest.fixture
def seeded():
    """Its own in-memory DB: the shared test sqlite file is not rolled back
    between tests, so seeding transactions there would leak into other tests."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    session.add(Transaction(date=date(2026, 7, 1), account="Expenses", department="Technology",
                            category="Software", region="US", vendor="AWS", amount=1000.0,
                            currency="USD"))
    session.add(Budget(period_start=date(2026, 7, 1), period_end=date(2026, 7, 31),
                       account="Expenses", department="Technology", category="Software",
                       region="US", budget_amount=800.0, currency="USD"))
    session.commit()
    yield session
    session.close()
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def fake_model(monkeypatch):
    """A deterministic planner and explainer, so two runs are comparable."""
    from app.engine.calculations import FinancialAnalysisPlan

    plan = FinancialAnalysisPlan(metric="expenses", analysis="variance",
                                 comparison="budget", group_by=["department"])
    monkeypatch.setattr(orch_module.Orchestrator, "generate_query_plan",
                        lambda self, question, history=None: plan)

    class _Msg:
        content = "Technology overspent by $200."

    class _Choice:
        message = _Msg()

    class _Res:
        choices = [_Choice()]

    monkeypatch.setattr(orch_module.client.chat.completions, "create", lambda **kw: _Res())


# -- the invariant ---------------------------------------------------------


def test_attaching_a_sink_does_not_change_the_answer(seeded, fake_model):
    """A sink that wants no tokens must be completely transparent.

    This is the property the non-streaming callers rely on: POST
    /api/chat/message, the public API at /v1 and the MCP server all pass no
    sink, and a sink that only watches must not alter what they would have
    received.
    """
    without = Orchestrator(seeded).execute_and_explain(QUESTION)
    watching = CollectingSink(wants_tokens=False)
    with_sink = Orchestrator(seeded, events=watching).execute_and_explain(QUESTION)

    assert _stable(with_sink) == _stable(without)
    assert watching.of_type("token") == []
    # The figures specifically, since those are what a user acts on.
    assert with_sink["data"]["total_variance"] == without["data"]["total_variance"] == 200.0


def test_the_default_sink_is_the_null_sink(seeded, fake_model):
    assert Orchestrator(seeded).events is NULL
    assert NULL.wants_tokens is False


def test_a_sink_that_does_not_want_tokens_is_never_sent_any(seeded, fake_model):
    sink = CollectingSink(wants_tokens=False)
    Orchestrator(seeded, events=sink).execute_and_explain(QUESTION)
    assert sink.of_type("token") == []


# -- the sink contract ----------------------------------------------------


def test_the_null_sink_swallows_everything():
    s = NullSink()
    assert s.stage("planning", STARTED) is None
    assert s.token("x") is None
    assert s.payload("data", data={}) is None


def test_the_collecting_sink_records_order_and_text():
    s = CollectingSink()
    s.stage("planning", STARTED)
    s.stage("planning", DONE, detail={"attempts": 1}, ms=12)
    s.payload("data", data={"total": 1})
    s.token("Tech ")
    s.token("overspent.")

    assert s.text == "Tech overspent."
    assert s.stage_keys(DONE) == ["planning"]
    assert s.of_type("data") == [{"type": "data", "data": {"total": 1}}]
    # Ordering is assertable, which is how the data-before-tokens guarantee
    # gets pinned down once streaming lands.
    assert s.index_of("data") < s.index_of("token")


def test_planner_accepts_a_sink_without_changing_its_result(monkeypatch):
    """generate_plan's signature grew an `events` argument; passing one must
    not alter the plan it returns."""
    import app.engine.planner as planner_module
    from app.engine.plan import AnalysisPlan

    def fake_heuristic(executor, question):
        return AnalysisPlan(metric="revenue", analysis="total")

    # Profiling and prompt-building need a real executor; neither is what this
    # test is about, so they are stubbed out to reach the planner's own logic.
    monkeypatch.setattr(planner_module, "_profile_dataset", lambda executor: {})
    monkeypatch.setattr(planner_module, "_system_prompt", lambda executor, profile: "")
    monkeypatch.setattr(planner_module, "_heuristic_plan", fake_heuristic)

    def no_model(**kwargs):
        raise RuntimeError("no model configured")

    monkeypatch.setattr(planner_module.client.beta.chat.completions, "parse", no_model)

    a, fell_back_a = planner_module.generate_plan(object(), "total revenue")
    b, fell_back_b = planner_module.generate_plan(object(), "total revenue",
                                                 events=CollectingSink())

    assert fell_back_a is fell_back_b is True
    assert a.model_dump() == b.model_dump()


@pytest.fixture
def fake_stream(monkeypatch):
    """A fake streaming model, shaped like the real SDK's chunks.

    llm.stream_text reads the client in app/core/llm.py, not the module-level
    `client` alias in orchestrator.py that the non-streaming _explain uses, so
    this patches app.core.llm.client specifically.
    """
    import app.core.llm as llm_module

    words = ["Technology ", "overspent ", "by $200."]

    class _Delta:
        def __init__(self, content):
            self.content = content

    class _Choice:
        def __init__(self, content):
            self.delta = _Delta(content)

    class _Chunk:
        def __init__(self, content):
            self.choices = [_Choice(content)]

    class _MetadataOnlyChunk:
        """Providers send these; they must not become empty tokens."""
        choices = []

    class _Completions:
        def create(self, **kwargs):
            assert kwargs.get("stream") is True, "stream_text must ask for a stream"
            return iter([_Chunk(w) for w in words] + [_MetadataOnlyChunk()])

    class _Chat:
        completions = _Completions()

    class _Client:
        chat = _Chat()

        def with_options(self, **kwargs):
            return self

    monkeypatch.setattr(llm_module, "client", _Client())
    return "".join(words)


def test_a_streaming_sink_assembles_exactly_the_answer_returned(seeded, fake_model, fake_stream):
    """What the reader watches being typed and what gets persisted must be the
    same text, so there is one answer rather than a client copy and a server
    copy that can disagree."""
    sink = CollectingSink()
    out = Orchestrator(seeded, events=sink).execute_and_explain(QUESTION)

    assert sink.text == fake_stream
    assert out["text"] == fake_stream
    assert out["data"]["total_variance"] == 200.0


def test_the_figures_and_audit_arrive_before_the_first_token(seeded, fake_model, fake_stream):
    """The ordering guarantee, pinned down.

    The explainer is the last step and writes only prose, so the plan, the
    figures and the audit trail are already final before it runs. A reader
    therefore gets the chart and the audit panel before any prose is written
    about them -- which is the right way round, and is the real order the
    pipeline produces things in rather than a presentation trick.
    """
    sink = CollectingSink()
    Orchestrator(seeded, events=sink).execute_and_explain(QUESTION)

    first_token = sink.index_of("token")
    assert first_token is not None, "nothing streamed"
    for kind in ("plan", "audit", "data"):
        position = sink.index_of(kind)
        assert position is not None, "no %s event was emitted" % kind
        assert position < first_token, "%s arrived after the prose started" % kind


def test_the_audit_event_reports_the_real_run_not_a_placeholder(seeded, fake_model, fake_stream):
    """The audit event must be the same trail the answer itself reports, and
    its row count must match the rows actually returned."""
    sink = CollectingSink()
    out = Orchestrator(seeded, events=sink).execute_and_explain(QUESTION)

    audit = sink.of_type("audit")[0]
    assert audit["audit_metadata"] == out["audit_metadata"]
    assert audit["pushdown_sql"] == out["pushdown_sql"]
    assert audit["audit_metadata"]["summary_rows_returned"] == len(out["data"]["drivers"])

    assert sink.of_type("data")[0]["data"] == out["data"]
    assert sink.of_type("plan")[0]["plan"] == out["plan"]


def test_a_stream_that_dies_mid_narrative_keeps_what_the_model_said(seeded, fake_model, monkeypatch):
    """Partial prose is real model output. Throwing it away is worse than
    keeping it and saying it stopped early -- and the figures are unaffected
    either way, because they were computed before the explainer ran."""
    import app.core.llm as llm_module

    def dying_stream(messages, model=None, timeout=None, **kwargs):
        yield "Technology overspent "
        raise RuntimeError("connection reset")

    monkeypatch.setattr(llm_module, "stream_text", dying_stream)

    sink = CollectingSink()
    out = Orchestrator(seeded, events=sink).execute_and_explain(QUESTION)

    assert "Technology overspent " in out["text"]
    assert "stopped early" in out["text"]
    assert sink.of_type("error"), "the reader was not told the narrative failed"
    assert sink.of_type("error")[0]["code"] == "explainer_failed"
    # The numbers still stand.
    assert out["data"]["total_variance"] == 200.0
