import json
import os
from dataclasses import dataclass
from typing import Any

from dotenv import load_dotenv
from openai import AsyncOpenAI


load_dotenv()


class ProviderConfigurationError(Exception):
    pass


@dataclass(frozen=True)
class ModelCompletion:
    content: str
    model: str
    input_tokens: int | None
    output_tokens: int | None


def configured_model() -> str:
    model = os.getenv("LLM_MODEL", "").strip()
    if not model:
        raise ProviderConfigurationError("LLM_MODEL is not configured")
    return model


async def complete(
    system_prompt: str,
    user_payload: dict[str, Any],
    timeout: float,
) -> ModelCompletion:
    base_url = os.getenv("LLM_BASE_URL", "").strip()
    api_key = os.getenv("LLM_API_KEY", "").strip()
    model = configured_model()
    if not base_url:
        raise ProviderConfigurationError("LLM_BASE_URL is not configured")
    if not api_key:
        raise ProviderConfigurationError("LLM_API_KEY is not configured")

    async with AsyncOpenAI(
        base_url=base_url,
        api_key=api_key,
        timeout=timeout,
        max_retries=0,
    ) as client:
        response = await client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": json.dumps(user_payload, ensure_ascii=False),
                },
            ],
            temperature=0.1,
        )

    choice = response.choices[0]
    content = choice.message.content
    usage = response.usage
    return ModelCompletion(
        content=content or "",
        model=response.model or model,
        input_tokens=usage.prompt_tokens if usage else None,
        output_tokens=usage.completion_tokens if usage else None,
    )
