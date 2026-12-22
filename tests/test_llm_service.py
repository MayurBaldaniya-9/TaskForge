import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from openai import APITimeoutError, AuthenticationError, RateLimitError

import llm_provider
import llm_service


class LLMServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = patch.dict(
            os.environ,
            {
                "LLM_ENABLED": "true",
                "LLM_STUB": "0",
                "LLM_MODEL": "test-model",
                "LLM_INPUT_PRICE_PER_MILLION": "2",
                "LLM_OUTPUT_PRICE_PER_MILLION": "3",
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def completion(content, input_tokens=100, output_tokens=20):
        return llm_provider.ModelCompletion(
            content=content,
            model="test-model",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    async def test_stub_mode_skips_provider_and_returns_schema_valid_data(self):
        with patch.dict(os.environ, {"LLM_STUB": "1"}), patch.object(
            llm_provider, "complete", new_callable=AsyncMock
        ) as complete:
            result = await llm_service.triage("A message")

        self.assertEqual(result.category, "other")
        self.assertEqual(result.urgency, "normal")
        self.assertGreaterEqual(result.confidence, 0)
        self.assertLessEqual(result.confidence, 1)
        complete.assert_not_awaited()

    async def test_model_json_inside_markdown_is_validated_and_cost_is_logged(self):
        raw = (
            '```json\n{"category":"billing","urgency":"high",'
            '"confidence":0.9,"reason":"The customer reports a duplicate charge."}\n```'
        )
        with patch.object(
            llm_provider,
            "complete",
            new_callable=AsyncMock,
            return_value=self.completion(raw),
        ), self.assertLogs("llm.calls", level="INFO") as logs:
            result = await llm_service.triage("I was charged twice")

        self.assertEqual(result.category, "billing")
        record = json.loads(logs.output[0].split("INFO:llm.calls:", 1)[1])
        self.assertEqual(record["prompt_version"], "v1")
        self.assertEqual(record["input_tokens"], 100)
        self.assertEqual(record["output_tokens"], 20)
        self.assertEqual(record["estimated_cost_usd"], 0.00026)
        self.assertFalse(record["repair"])

    async def test_invalid_first_answer_gets_exactly_one_repair_call(self):
        first = self.completion(
            '{"category":"finance","urgency":"urgent",'
            '"confidence":1.2,"reason":"Unknown values."}'
        )
        repaired = self.completion(
            '{"category":"billing","urgency":"normal",'
            '"confidence":0.8,"reason":"The customer asks about an invoice."}'
        )
        with patch.object(
            llm_provider,
            "complete",
            new_callable=AsyncMock,
            side_effect=[first, repaired],
        ) as complete:
            result = await llm_service.triage("Where can I get my invoice?")

        self.assertEqual(result.category, "billing")
        self.assertEqual(complete.await_count, 2)
        repair_payload = complete.await_args_list[1].args[1]
        self.assertEqual(repair_payload["text"], "Where can I get my invoice?")
        self.assertEqual(repair_payload["previous_output"], first.content)
        self.assertIn("validation_error", repair_payload)

    async def test_invalid_repair_is_quarantined_and_never_returned(self):
        with tempfile.TemporaryDirectory() as directory:
            quarantine = Path(directory) / "quarantine.jsonl"
            with patch.object(llm_service, "QUARANTINE_PATH", quarantine), patch.object(
                llm_provider,
                "complete",
                new_callable=AsyncMock,
                side_effect=[
                    self.completion("not json"),
                    self.completion('{"category":"other"}'),
                ],
            ) as complete:
                with self.assertRaises(llm_service.InvalidModelOutput):
                    await llm_service.triage("Please help")

            self.assertEqual(complete.await_count, 2)
            record = json.loads(quarantine.read_text(encoding="utf-8").strip())
            self.assertEqual(record["input"], "Please help")
            self.assertEqual(record["prompt_version"], "v1")
            self.assertEqual(record["raw_output"], '{"category":"other"}')

    async def test_rate_limit_retries_and_honors_retry_after(self):
        request = httpx.Request("POST", "https://provider.test")
        response = httpx.Response(
            429,
            request=request,
            headers={"retry-after": "0"},
        )
        rate_limit = RateLimitError(
            "rate limited",
            response=response,
            body={"error": "rate limited"},
        )
        with patch.object(
            llm_provider,
            "complete",
            new_callable=AsyncMock,
            side_effect=[rate_limit, self.completion('{"ok":true}')],
        ) as complete, patch(
            "llm_service.asyncio.sleep",
            new_callable=AsyncMock,
        ) as sleep:
            result = await llm_service._complete_with_retries(
                "system",
                {"text": "input"},
                repair=False,
            )

        self.assertEqual(result.content, '{"ok":true}')
        self.assertEqual(complete.await_count, 2)
        sleep.assert_awaited_once_with(0.0)

    async def test_timeout_error_is_retryable(self):
        timeout = APITimeoutError(
            request=httpx.Request("POST", "https://provider.test")
        )
        with patch.object(
            llm_provider,
            "complete",
            new_callable=AsyncMock,
            side_effect=[timeout, self.completion('{"ok":true}')],
        ) as complete, patch(
            "llm_service.asyncio.sleep",
            new_callable=AsyncMock,
        ):
            result = await llm_service._complete_with_retries(
                "system",
                {"text": "input"},
                repair=False,
            )

        self.assertEqual(result.content, '{"ok":true}')
        self.assertEqual(complete.await_count, 2)

    async def test_unauthorized_provider_error_is_not_retried(self):
        request = httpx.Request("POST", "https://provider.test")
        response = httpx.Response(401, request=request)
        unauthorized = AuthenticationError(
            "unauthorized",
            response=response,
            body={"error": "unauthorized"},
        )
        with patch.object(
            llm_provider,
            "complete",
            new_callable=AsyncMock,
            side_effect=unauthorized,
        ) as complete:
            with self.assertRaises(llm_service.ProviderRequestError):
                await llm_service.triage("A message")

        complete.assert_awaited_once()

    async def test_provider_5xx_is_retryable(self):
        request = httpx.Request("POST", "https://provider.test")
        response = httpx.Response(503, request=request)
        unavailable = llm_service.APIStatusError(
            "unavailable",
            response=response,
            body={"error": "unavailable"},
        )
        with patch.object(
            llm_provider,
            "complete",
            new_callable=AsyncMock,
            side_effect=[unavailable, self.completion('{"ok":true}')],
        ) as complete, patch(
            "llm_service.asyncio.sleep",
            new_callable=AsyncMock,
        ):
            result = await llm_service._complete_with_retries(
                "system",
                {"text": "input"},
                repair=False,
            )

        self.assertEqual(result.content, '{"ok":true}')
        self.assertEqual(complete.await_count, 2)


if __name__ == "__main__":
    unittest.main()
