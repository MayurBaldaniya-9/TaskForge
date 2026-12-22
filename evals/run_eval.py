import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from pathlib import Path

from llm_service import PROMPT_VERSION

API_URL = os.getenv("TRIAGE_API_URL", "http://localhost:8000/triage")
CASES_PATH = Path(__file__).parent / "cases.json"


def main() -> int:
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    passed = 0
    failures = []

    for index, case in enumerate(cases, start=1):
        request = Request(
            API_URL,
            data=json.dumps({"text": case["text"]}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=65) as response:
                result = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError) as exc:
            failures.append({"case": index, "error": str(exc)})
            continue

        if all(result.get(field) == value for field, value in case["expected"].items()):
            passed += 1
        else:
            failures.append(
                {
                    "case": index,
                    "expected": case["expected"],
                    "actual": {
                        field: result.get(field)
                        for field in case["expected"]
                    },
                }
            )

    print(
        f"Prompt {PROMPT_VERSION}: "
        f"{passed}/{len(cases)} ({passed / len(cases):.0%})"
    )
    print("Failures: " + json.dumps(failures, ensure_ascii=False))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
