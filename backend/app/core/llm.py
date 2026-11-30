"""The one place Sidwell connects to an AI model.

LLM_PROVIDER picks where prompts go:

  openrouter         Sidwell's hosted default (https://openrouter.ai/api/v1).
  openai_compatible  Any server speaking the OpenAI chat API that the customer
                     runs or approves: vLLM, Ollama, LiteLLM, an internal
                     gateway. LLM_BASE_URL points at it.
  azure_openai       Azure OpenAI in the customer's tenant. LLM_BASE_URL is the
                     resource endpoint; model names are deployment names.
  bedrock            Amazon Bedrock in LLM_REGION, through its OpenAI-compatible
                     endpoint with a Bedrock API key (LLM_API_KEY). Model names
                     are Bedrock model ids.
  disabled           No model at all. Every caller already falls back: close
                     explanations are written by code, chat answers say the
                     AI is off.

All of them return an OpenAI SDK client, so callers use the same calls
(`chat.completions.create`, `beta.chat.completions.parse`) whatever the
provider. The endpoint goes through the egress check, so a private deployment
can't be pointed at a host it hasn't allowed.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterator, List, Optional

from openai import AzureOpenAI, OpenAI

from app.core import egress
from app.core.config import settings

logger = logging.getLogger("sidwell.llm")

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


class LLMUnavailable(RuntimeError):
    """The AI model is turned off or not reachable in this deployment."""


class _Off:
    """Stands in for a client when the model is off: any call raises
    LLMUnavailable, which every caller already treats as "no AI"."""

    def __init__(self, reason: str):
        self._reason = reason

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return _Off(self._reason)

    def __call__(self, *args, **kwargs):
        raise LLMUnavailable(self._reason)


def _api_key() -> str:
    return settings.LLM_API_KEY or settings.OPENROUTER_API_KEY


def build_client():
    provider = settings.LLM_PROVIDER
    timeout, retries = settings.LLM_TIMEOUT_SECONDS, 1
    try:
        if provider == "disabled":
            return _Off("The AI model is turned off in this deployment (LLM_PROVIDER=disabled).")
        if provider == "azure_openai":
            endpoint = egress.check(settings.LLM_BASE_URL, "AI model")
            return AzureOpenAI(azure_endpoint=endpoint, api_key=_api_key() or "not-set",
                               api_version=settings.AZURE_OPENAI_API_VERSION, timeout=timeout, max_retries=retries)
        if provider == "bedrock":
            from app.core.config import bedrock_base_url
            base = egress.check(bedrock_base_url(settings), "AI model")
            return OpenAI(base_url=base, api_key=_api_key() or "not-set", timeout=timeout, max_retries=retries)
        if provider == "openai_compatible":
            base = egress.check(settings.LLM_BASE_URL, "AI model")
            # Local servers (Ollama, vLLM) often take no key; the SDK still needs a value.
            return OpenAI(base_url=base, api_key=_api_key() or "not-needed", timeout=timeout, max_retries=retries)
        base = egress.check(settings.LLM_BASE_URL or OPENROUTER_BASE_URL, "AI model")
        return OpenAI(base_url=base, api_key=_api_key() or "mock-key-for-now", timeout=timeout, max_retries=retries)
    except egress.EgressBlocked as e:
        logger.error("AI model turned off: %s", e)
        return _Off(str(e))


def is_configured() -> bool:
    """Whether a model is set up at all (says nothing about it being reachable)."""
    if settings.LLM_PROVIDER == "disabled":
        return False
    if settings.LLM_PROVIDER == "openrouter":
        return bool(_api_key())
    if settings.LLM_PROVIDER == "bedrock":
        return bool(settings.LLM_REGION and _api_key())
    return bool(settings.LLM_BASE_URL)


def describe() -> dict:
    """What the health endpoint reports: never the key."""
    return {"provider": settings.LLM_PROVIDER, "configured": is_configured(), "region": settings.LLM_REGION or None,
            "data_regions": settings.DATA_REGIONS,
            "planner_model": settings.LLM_PLANNER_MODEL, "explainer_model": settings.LLM_EXPLAINER_MODEL}


client = build_client()
PLANNER_MODEL = settings.LLM_PLANNER_MODEL
EXPLAINER_MODEL = settings.LLM_EXPLAINER_MODEL


def stream_text(
    messages: List[Dict[str, Any]],
    model: Optional[str] = None,
    timeout: Optional[float] = None,
    **kwargs: Any,
) -> Iterator[str]:
    """Yield the model's content deltas as the model produces them.

    The same call as `chat.completions.create`, with `stream=True`. The SDK
    client is synchronous and that is deliberate: it streams perfectly well,
    and the pipeline around it does blocking SQLAlchemy and `requests` I/O, so
    making this async would move that blocking work onto the event loop. The
    caller runs the whole thing in a worker thread instead -- see
    app/api/chat.py.

    Raises LLMUnavailable when no model is configured, because the `_Off`
    stand-in raises it the moment anything is called on it, exactly as it does
    for every other call site here.

    Yields nothing at all if the model returns an empty completion, so callers
    must treat "no deltas" as a failure rather than as an empty answer.
    """
    stream = client.with_options(
        timeout=timeout or settings.LLM_STREAM_TIMEOUT_SECONDS
    ).chat.completions.create(
        model=model or EXPLAINER_MODEL,
        messages=messages,
        stream=True,
        **kwargs,
    )
    for chunk in stream:
        # A provider may send chunks carrying only role or usage metadata, and
        # a final chunk with no choices at all.
        choices = getattr(chunk, "choices", None)
        if not choices:
            continue
        delta = getattr(choices[0], "delta", None)
        content = getattr(delta, "content", None) if delta is not None else None
        if content:
            yield content
