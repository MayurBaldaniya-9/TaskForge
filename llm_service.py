import asyncio
import json
import logging
import os
import random
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    RateLimitError,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

import llm_provider


load_dotenv()

PROMPT_VERSION = "v2"
PROMPT_PATH = Path(__file__).parent / "prompts" / "triage-v2.md"
QUARANTINE_PATH = Path(__file__).parent / "logs" / "quarantine.jsonl"
MODEL_CALL_TIMEOUT_SECONDS = 10.0
REQUEST_TIMEOUT_SECONDS = 58.0
MAX_PROVIDER_ATTEMPTS = 4
logger = logging.getLogger("llm.calls")
logger.setLevel(logging.INFO)
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    logger.propagate = False


class TriageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(strict=True, min_length=1, max_length=2000)

    @field_validator("text")
    @classmethod
    def text_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class TriageResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Literal["billing", "bug", "feature", "other"]
    urgency: Literal["low", "normal", "high"]
    confidence: float = Field(ge=0.0, le=1.0, strict=True)
    reason: str = Field(strict=True, min_length=1, max_length=240)

    @field_validator("reason")
    @classmethod
    def reason_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class InvalidModelOutput(Exception):
    pass


class LLMTimeoutError(Exception):
    pass


class ProviderConfigurationError(Exception):
    pass


class ProviderRequestError(Exception):
    pass


def _disabled() -> bool:
    return os.getenv("LLM_ENABLED", "true").strip().lower() in {
        "false",
        "0",
        "no",
    }


def _stub_enabled() -> bool:
    return os.getenv("LLM_STUB", "0").strip() == "1"


def _fallback() -> TriageResult:
    return TriageResult(
        category="other",
        urgency="normal",
        confidence=0.1,
        reason="AI triage is temporarily unavailable.",
    )


def _load_prompt() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


def _extract_json(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"\A```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```\Z", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("No JSON object found")
    parsed = json.loads(text[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Expected a JSON object")
    return parsed


def _validation_message(error: Exception) -> str:
    if isinstance(error, ValidationError):
        issues = error.errors(include_input=False)
        return "; ".join(
            f"{'.'.join(str(part) for part in issue['loc'])}: {issue['msg']}"
            for issue in issues
        )
    return str(error)


def _price_per_million(variable: str) -> float:
    raw = os.getenv(variable, "0")
    try:
        price = float(raw)
    except ValueError as exc:
        raise ProviderConfigurationError(
            f"{variable} must be a non-negative number"
        ) from exc
    if price < 0:
        raise ProviderConfigurationError(
            f"{variable} must be a non-negative number"
        )
    return price


def _log_call(
    *,
    model: str,
    started_at: float,
    repair: bool,
    input_tokens: int | None,
    output_tokens: int | None,
    error: str | None = None,
) -> None:
    input_price = _price_per_million("LLM_INPUT_PRICE_PER_MILLION")
    output_price = _price_per_million("LLM_OUTPUT_PRICE_PER_MILLION")
    cost = None
    if input_tokens is not None and output_tokens is not None:
        cost = round(
            (
                input_tokens * input_price
                + output_tokens * output_price
            )
            / 1_000_000,
            8,
        )
    record = {
        "event": "llm_call",
        "prompt_version": PROMPT_VERSION,
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "duration_ms": round((time.monotonic() - started_at) * 1000),
        "repair": repair,
        "estimated_cost_usd": cost,
    }
    if error:
        record["error"] = error
    logger.info("%s", json.dumps(record, separators=(",", ":")))


def _retry_after_seconds(error: APIStatusError) -> float | None:
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", {})
    value = headers.get("retry-after")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())


def _retryable(error: Exception) -> bool:
    if isinstance(error, (APITimeoutError, APIConnectionError, RateLimitError)):
        return True
    return isinstance(error, APIStatusError) and error.status_code >= 500


async def _complete_with_retries(
    system_prompt: str,
    user_payload: dict[str, Any],
    *,
    repair: bool,
) -> llm_provider.ModelCompletion:
    model = llm_provider.configured_model()
    for attempt in range(MAX_PROVIDER_ATTEMPTS):
        started_at = time.monotonic()
        try:
            result = await llm_provider.complete(
                system_prompt,
                user_payload,
                timeout=MODEL_CALL_TIMEOUT_SECONDS,
            )
        except (APITimeoutError, APIConnectionError, APIStatusError) as exc:
            _log_call(
                model=model,
                started_at=started_at,
                repair=repair,
                input_tokens=None,
                output_tokens=None,
                error=f"HTTP {exc.status_code}"
                if isinstance(exc, APIStatusError)
                else type(exc).__name__,
            )
            if not _retryable(exc) or attempt == MAX_PROVIDER_ATTEMPTS - 1:
                raise
            retry_after = (
                _retry_after_seconds(exc)
                if isinstance(exc, APIStatusError)
                else None
            )
            delay = (
                retry_after
                if retry_after is not None
                else (2**attempt) + random.uniform(0.0, 0.25)
            )
            await asyncio.sleep(delay)
        else:
            _log_call(
                model=result.model,
                started_at=started_at,
                repair=repair,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
            )
            return result
    raise AssertionError("Provider retry loop exited unexpectedly")


def _quarantine(text: str, raw_output: str, error: str) -> None:
    QUARANTINE_PATH.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "prompt_version": PROMPT_VERSION,
        "input": text,
        "raw_output": raw_output,
        "error": error,
    }
    with QUARANTINE_PATH.open("a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False) + "\n")


async def triage(text: str) -> TriageResult:
    if _disabled():
        return _fallback()

    if _stub_enabled():
        return TriageResult(
            category="other",
            urgency="normal",
            confidence=0.2,
            reason="This is a deterministic stub response.",
        )

    try:
        _price_per_million("LLM_INPUT_PRICE_PER_MILLION")
        _price_per_million("LLM_OUTPUT_PRICE_PER_MILLION")
        async with asyncio.timeout(REQUEST_TIMEOUT_SECONDS):
            system_prompt = _load_prompt()
            first = await _complete_with_retries(
                system_prompt,
                {"text": text},
                repair=False,
            )
            try:
                return TriageResult.model_validate(_extract_json(first.content))
            except (ValueError, json.JSONDecodeError, ValidationError) as first_error:
                repair_payload = {
                    "text": text,
                    "previous_output": first.content,
                    "validation_error": _validation_message(first_error),
                    "instruction": (
                        "Your previous answer was rejected for this reason. "
                        "Return only corrected JSON matching the schema."
                    ),
                }

            repaired = await _complete_with_retries(
                system_prompt,
                repair_payload,
                repair=True,
            )
            try:
                return TriageResult.model_validate(
                    _extract_json(repaired.content)
                )
            except (ValueError, json.JSONDecodeError, ValidationError) as final_error:
                _quarantine(
                    text,
                    repaired.content,
                    _validation_message(final_error),
                )
                raise InvalidModelOutput from final_error
    except TimeoutError as exc:
        raise LLMTimeoutError from exc
    except llm_provider.ProviderConfigurationError as exc:
        raise ProviderConfigurationError(str(exc)) from exc
    except APIStatusError as exc:
        raise ProviderRequestError(
            f"LLM provider rejected the request (HTTP {exc.status_code})"
        ) from exc
    except (APITimeoutError, APIConnectionError) as exc:
        raise ProviderRequestError(
            "LLM provider could not complete the request"
        ) from exc
