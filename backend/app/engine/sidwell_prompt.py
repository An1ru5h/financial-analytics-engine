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

    spec = spec_for_kind(data_source.kind)
    if spec is not None and spec.category == "accounting":
        values["erp_system"] = spec.name
    return values


def runtime_note(dataset_label: str) -> str:
    """How this deployment differs from the full agent the prompt describes."""
    return f"""## Runtime context for this answer

- You are answering one question about the dataset "{dataset_label}". There are no attached files, templates or earlier turns.
- Every figure in "Data Results" was computed by Sidwell's deterministic calculation engine from that dataset. Treat those figures as calculated (rule 2 is satisfied for them). Don't derive new figures beyond a single difference of two numbers; if you need more, say the figure is unverified.
- Cite "{dataset_label}" and the analysis plan as the source of each figure.
- The app shows the full result table and chart under your answer, so don't repeat them in full. A short table of the material lines is fine.
- Settings marked "not configured" in §2 are missing for this organisation. Mention one only if it changes this answer.
- You can't write to any source, save recipes or produce files in this chat. When the user asks to combine files, export in their format, or save or rerun a recipe, say in one line that this isn't available in this chat yet, instead of describing steps for them to do by hand."""


def build_system_prompt(db: Session, data_source: Optional[models.DataSource], dataset_label: str) -> str:
    return render(deployment_values(db, data_source)) + "\n\n" + runtime_note(dataset_label)
