"""Runs the DPL Python unittest suite and outputs structured JSON results."""

import json
import os
import sys
import time
import unittest
from typing import Any, Dict, List

_PACKAGE_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _PACKAGE_ROOT not in sys.path:
    sys.path.insert(0, _PACKAGE_ROOT)


class JSONTestResult(unittest.TestResult):
    def __init__(self) -> None:
        super().__init__()
        self.records: List[Dict[str, Any]] = []
        self._start_time = 0.0

    def startTest(self, test: unittest.TestCase) -> None:
        super().startTest(test)
        self._start_time = time.perf_counter()

    def _elapsed_ms(self) -> float:
        return round((time.perf_counter() - self._start_time) * 1000, 2)

    @staticmethod
    def _name(test: unittest.TestCase) -> str:
        return test._testMethodName

    def addSuccess(self, test: unittest.TestCase) -> None:
        super().addSuccess(test)
        self.records.append(
            {
                "name": self._name(test),
                "suite": test.__class__.__name__,
                "status": "passed",
                "durationMs": self._elapsed_ms(),
                "detail": None,
            }
        )

    def addFailure(self, test: unittest.TestCase, err: Any) -> None:
        super().addFailure(test, err)
        self.records.append(
            {
                "name": self._name(test),
                "suite": test.__class__.__name__,
                "status": "failed",
                "durationMs": self._elapsed_ms(),
                "detail": self._exc_info_to_string(err, test),
            }
        )

    def addError(self, test: unittest.TestCase, err: Any) -> None:
        super().addError(test, err)
        self.records.append(
            {
                "name": self._name(test),
                "suite": test.__class__.__name__,
                "status": "error",
                "durationMs": self._elapsed_ms(),
                "detail": self._exc_info_to_string(err, test),
            }
        )


def main() -> int:
    started = time.perf_counter()
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=os.path.dirname(os.path.abspath(__file__)), pattern="test_*.py")
    result = JSONTestResult()
    suite.run(result)
    total_ms = round((time.perf_counter() - started) * 1000, 2)

    passed = sum(1 for r in result.records if r["status"] == "passed")
    failed = len(result.records) - passed

    payload = {
        "ok": result.wasSuccessful(),
        "total": len(result.records),
        "passed": passed,
        "failed": failed,
        "durationMs": total_ms,
        "tests": result.records,
    }
    sys.stdout.write(json.dumps(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
