"""Builds Sidwell's system prompt for the user-facing explanation step.

The prompt itself lives in app/prompts/sidwell_system_prompt.md, which product
edits directly. That file opens with editor notes and ends with a change log;
neither is meant for the model, so only sections 1–12 are sent.

`{{placeholders}}` are filled from what the app actually knows about the
organisation and data source. Anything the app doesn't know yet is sent as
"not configured" so the model treats it as missing instead of guessing.
"""
import re
from functools import lru_cache
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from app.connectors.catalog import spec_for_kind
from app.db import models

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "sidwell_system_prompt.md"

_START_MARKER = "## 1. Who you are"
_END_MARKER = "## 13."
_PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")
NOT_CONFIGURED = "not configured"

# Defaults the prompt itself declares in §2.
DEFAULTS = {
    "locale": "en-AU",
    "max_flags": "5",
}


@lru_cache(maxsize=1)
def _template() -> str:
    text = PROMPT_PATH.read_text(encoding="utf-8")
    start = text.find(_START_MARKER)
    end = text.find(_END_MARKER)
    if start == -1 or end == -1 or end <= start:
        raise RuntimeError(
            f"{PROMPT_PATH.name} must contain '{_START_MARKER}' followed by '{_END_MARKER}'"
        )
    return text[start:end].rstrip()


def render(values: dict) -> str:
    """Fill every placeholder; unknown ones become 'not configured'."""
    def _sub(m: re.Match) -> str:
        v = values.get(m.group(1))
        if v is None or v == "":
            v = DEFAULTS.get(m.group(1), NOT_CONFIGURED)
        return str(v)

    return _PLACEHOLDER.sub(_sub, _template())


_SAMPLE_COMPANY_CONTEXT = """
AcmeSaaS — $60M ARR B2B SaaS company, fiscal year Jan–Dec.
Current period: H1 2026 (Jan–Jun 2026). Prior year: H1 2025 available for comparison.

Key context the numbers reflect:
- A new enterprise customer was onboarded in February 2026, approximately three weeks ahead of the original plan.
  This is the primary driver of several Q1 variances:
  • Engineering / Cloud (AWS): spend ran ~42% above budget in February as infrastructure was provisioned early.
    Elevated Cloud costs persisted into March (~18% over) as the capacity was retained during the go-live period.
  • Sales / Travel and Payroll: Q1 came in 6–14% over budget on these lines — deal-related travel and
    commission accruals tied to the enterprise close.
  • Revenue: Q1 Subscriptions beat plan by 3–8% with Services beating by 22% in February, both driven by
    the same enterprise deal.
- Marketing: the Q1 brand campaign was delayed to Q2.  Agency consulting fees (WPP Agency / Ogilvy) and
  travel ran at roughly 50–65% of budget in Q1; Q2 shows the catch-up (fees ~1.5–1.65× budget).
- Headcount: Engineering (US) added 2 heads in February to support the enterprise onboarding.
  All other departments held plan headcount through H1.
""".strip()


def deployment_values(db: Session, data_source: Optional[models.DataSource]) -> dict:
    """What the app knows today about this org and source.

    `write_enabled` and `recipes_enabled` are always "false" here. The chat
    explanation step has no tool to write to a source or save a recipe, so
    telling the model otherwise would let it claim a write or save that never
    happened. Switch them on only when the chat path gains those tools.
    """
    values = {
        "write_enabled": "false",
        "recipes_enabled": "false",
    }
    if data_source is None:
        return values

    org = db.get(models.Organization, data_source.org_id)
    if org is not None:
        values["company_name"] = org.name

    # A ledger uploaded with a stated currency says what it is; without one the
    # model guessed (AUD, from the Australian-English default) for a US company.
    currency = (data_source.config_json or {}).get("currency") if isinstance(data_source.config_json, dict) else None
    if currency:
        values["reporting_currency"] = str(currency).upper()

    spec = spec_for_kind(data_source.kind)
    if spec is not None and spec.category == "accounting":
        values["erp_system"] = spec.name

    if data_source.kind == "sample":
        # Inject business context so the AI can explain the scripted variances
        values.setdefault("company_name", "AcmeSaaS (Demo)")
        values["industry"] = "B2B SaaS"
        values["fiscal_year_end"] = "December 31"
        values["reporting_currency"] = "USD"
        values["metric_definitions"] = _SAMPLE_COMPANY_CONTEXT

    return values


def runtime_note(dataset_label: str) -> str:
    """How this deployment differs from the full agent the prompt describes."""
    return f"""## Runtime context for this answer

- You are answering one question about the dataset "{dataset_label}". There are no attached files, templates or earlier turns.
- Every figure in "Data Results" was computed by Sidwell's deterministic calculation engine from that dataset. Treat those figures as calculated (rule 2 is satisfied for them). Don't derive new figures beyond a single difference of two numbers; if you need more, say the figure is unverified.
- Cite "{dataset_label}" and the analysis plan as the source of each figure.
- The app shows the full result table and chart under your answer, so don't repeat them in full. A short table of the material lines is fine.
- Settings marked "not configured" in §2 are missing for this organisation. Mention one only if it changes this answer.
- Amounts in "Data Results" are in whole currency units. Show them as given (with thousands separators). Write $'000 or $m only if you have actually divided every figure by that amount.
- If the reporting currency in §2 is "not configured", don't name a currency code (no AUD, USD, etc.): write amounts with a plain $ unless the data itself has a currency column that says otherwise.
- Don't mention "the analysis plan", the query, or the plan's internal field names (group_by, period, filters, limit, measure), and don't suggest editing the query. When stating scope, say it in business terms ("all dates in the data", "every department"). If the figures can't answer the question, say in plain words what's missing and suggest rephrasing the question instead.
- You can't write to any source, save recipes or produce files in this chat. When the user asks to combine files, export in their format, or save or rerun a recipe, say in one line that this isn't available in this chat yet, instead of describing steps for them to do by hand."""


def build_system_prompt(db: Session, data_source: Optional[models.DataSource], dataset_label: str) -> str:
    return render(deployment_values(db, data_source)) + "\n\n" + runtime_note(dataset_label)
