import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import llm_service
import main


class TriageApiTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(main.task_repository, "initialize_database")
        patcher.start()
        self.addCleanup(patcher.stop)

        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def test_stub_returns_the_closed_output_shape_without_provider_calls(self):
        with patch.dict(
            "os.environ",
            {"LLM_ENABLED": "true", "LLM_STUB": "1"},
        ), patch.object(llm_service, "triage", wraps=llm_service.triage) as triage:
            response = self.client.post(
                "/triage",
                json={"text": "A made-up support request"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "category": "other",
                "urgency": "normal",
                "confidence": 0.2,
                "reason": "This is a deterministic stub response.",
            },
        )
        triage.assert_called_once_with("A made-up support request")

    def test_invalid_input_returns_400_before_triage(self):
        invalid_payloads = [
            ({}, "text"),
            ({"text": ""}, "text"),
            ({"text": "  "}, "text"),
            ({"text": 12}, "text"),
            ({"text": "x" * 2001}, "text"),
            ({"text": "valid", "extra": True}, "extra"),
        ]
        with patch.object(main.llm_service, "triage", new_callable=AsyncMock) as triage:
            for payload, field in invalid_payloads:
                with self.subTest(payload=payload):
                    response = self.client.post("/triage", json=payload)
                    self.assertEqual(response.status_code, 400)
                    self.assertIn(field, response.json()["error"])
            triage.assert_not_awaited()

    def test_disabled_kill_switch_returns_safe_fallback_without_provider_calls(self):
        with patch.dict(
            "os.environ",
            {"LLM_ENABLED": "false", "LLM_STUB": "0"},
        ), patch.object(llm_service.llm_provider, "complete", new_callable=AsyncMock) as complete:
            response = self.client.post("/triage", json={"text": "Please help"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["category"], "other")
        self.assertLess(response.json()["confidence"], 0.5)
        complete.assert_not_awaited()

    def test_timeout_maps_to_504(self):
        with patch.object(
            main.llm_service,
            "triage",
            new_callable=AsyncMock,
            side_effect=llm_service.LLMTimeoutError,
        ):
            response = self.client.post("/triage", json={"text": "Please help"})

        self.assertEqual(response.status_code, 504)
        self.assertEqual(response.json(), {"error": "LLM request timed out"})

    def test_invalid_model_output_maps_to_422_without_exposing_raw_output(self):
        with patch.object(
            main.llm_service,
            "triage",
            new_callable=AsyncMock,
            side_effect=llm_service.InvalidModelOutput,
        ):
            response = self.client.post("/triage", json={"text": "Please help"})

        self.assertEqual(response.status_code, 422)
        self.assertNotIn("raw model output", response.text)


if __name__ == "__main__":
    unittest.main()
