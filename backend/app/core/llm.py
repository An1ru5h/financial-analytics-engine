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
import threading
import time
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


# --- is the model actually usable? --------------------------------------------
# `is_configured()` says a key is *present*. It cannot say the key works, and
# the difference is not academic: a revoked OpenRouter key is well-formed and
# reads as healthy until someone asks a question and gets
# `401 {"message": "User not found."}` back. Verification makes one real,
# five-token call and reports what the provider said.
#
# /api/health is unauthenticated, so this must not be callable at will: the
# result is cached and the lock plus TTL mean at most one provider call per
# LLM_VERIFY_TTL_SECONDS no matter how often anything asks.

_verify_lock = threading.Lock()
_verify_state: Dict[str, Any] = {"status": "unverified", "detail": None, "checked_at": None, "model": None}


def _classify(exc: Exception) -> tuple:
    """(status, the line we are willing to show) for a failed check.

    The provider's own message goes to the log, never to the response: a health
    endpoint is reachable by more people than the logs are, and upstream errors
    can echo request details.
    """
    status = getattr(exc, "status_code", None)
    name = type(exc).__name__
    if isinstance(exc, LLMUnavailable):
        return "disabled", str(exc)
    if status in (401, 403) or name == "AuthenticationError" or name == "PermissionDeniedError":
        return "unauthorized", ("The provider rejected the API key. It is set, but revoked, "
                                "mistyped, or belongs to a closed account. Replace it and restart.")
    if status == 404 or name == "NotFoundError":
        return "model_unavailable", ("The provider does not offer the configured model. Check "
                                     "LLM_PLANNER_MODEL and LLM_EXPLAINER_MODEL.")
    if status == 402:
        # 402 is the one code that means exactly "pay": retrying cannot clear
        # it, so it must not be reported as a transient condition. Kept above
        # the 429 branch, which is genuinely "come back later".
        return "insufficient_credit", ("The provider has refused the request for payment: the "
                                       "account is out of credit. Add credit to the provider "
                                       "account -- retrying will not clear this.")
    if status == 429 or name == "RateLimitError":
        return "rate_limited", "The provider is rate-limiting. Retrying later should clear it."
    if name in ("APIConnectionError", "APITimeoutError") or status is None:
        return "unreachable", "Could not reach the provider: network, DNS, or the endpoint is down."
    return "error", f"The provider returned an unexpected error (HTTP {status})."


def _run_check() -> Dict[str, Any]:
    model = settings.LLM_EXPLAINER_MODEL
    if settings.LLM_PROVIDER == "disabled":
        return {"status": "disabled", "detail": "LLM_PROVIDER=disabled: no model is configured.",
                "checked_at": time.time(), "model": None}
    if not is_configured():
        return {"status": "not_configured",
                "detail": "No API key or endpoint is set for the configured provider.",
                "checked_at": time.time(), "model": model}
    try:
        client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "ok"}],
            # Reserve what a real answer reserves, not one token. A provider
            # that prices a request against its whole output budget -- as
            # OpenRouter does -- will refuse an explanation for want of
            # credit while happily serving a 1-token probe, so the old check
            # reported "ok" on an account that could not answer a single
            # question. It is a ceiling, not a target: the reply is still a
            # word long, so this costs no more than before.
            max_tokens=settings.LLM_EXPLAINER_MAX_TOKENS,
            timeout=settings.LLM_VERIFY_TIMEOUT_SECONDS,
        )
        return {"status": "ok", "detail": None, "checked_at": time.time(), "model": model}
    except Exception as e:  # noqa: BLE001 -- every failure is reportable, none is fatal
        status, detail = _classify(e)
        logger.error("Health check: AI model %s (model=%s): %s", status, model, e)
        return {"status": status, "detail": detail, "checked_at": time.time(), "model": model}


def verification(allow_check: bool = False) -> Dict[str, Any]:
    """The cached verdict, refreshing it only if asked and only if stale.

    `allow_check=False` never calls the provider, so a liveness poll costs
    nothing. With `allow_check=True` a call happens only when the cached
    verdict is older than the TTL.
    """
    now = time.time()
    with _verify_lock:
        at = _verify_state["checked_at"]
        stale = at is None or (now - at) >= settings.LLM_VERIFY_TTL_SECONDS
        if allow_check and stale:
            _verify_state.update(_run_check())
            at = _verify_state["checked_at"]
            # The check itself took time, so `now` is older than `at` and a
            # stale `now` would report a negative age.
            now = time.time()
        age = None if at is None else max(0.0, round(now - at, 1))
        return {"status": _verify_state["status"], "detail": _verify_state["detail"],
                "model": _verify_state["model"], "age_seconds": age}


def verify_in_background() -> None:
    """One check shortly after startup, so the log and /api/health know the
    answer before a user discovers it by asking a question. In a thread
    because a provider that hangs must not delay the port opening."""
    def run():
        try:
            verification(allow_check=True)
            v = verification()
            if v["status"] == "ok":
                logger.info("AI model reachable (%s).", v["model"])
            elif v["status"] != "disabled":
                logger.warning("AI model not usable: %s -- %s", v["status"], v["detail"])
        except Exception as e:  # noqa: BLE001
            logger.error("Health check: model verification failed to run: %s", e)
    threading.Thread(target=run, name="llm-verify", daemon=True).start()


def describe(verify: bool = False) -> dict:
    """What the health endpoint reports: never the key.

    `configured` means a key or endpoint is set. `verified` is what the
    provider actually said -- "unverified" until a check has run.
    """
    return {"provider": settings.LLM_PROVIDER, "configured": is_configured(), "region": settings.LLM_REGION or None,
            "data_regions": settings.DATA_REGIONS,
            "planner_model": settings.LLM_PLANNER_MODEL, "explainer_model": settings.LLM_EXPLAINER_MODEL,
            "verified": verification(allow_check=verify)}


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
        # Same reason as the planner call: an unbounded request is priced
        # against the model's entire output budget. A caller that needs a
        # different ceiling passes its own max_tokens.
        **{"max_tokens": settings.LLM_EXPLAINER_MAX_TOKENS, **kwargs},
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
