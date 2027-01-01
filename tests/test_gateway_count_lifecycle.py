"""Rehearse a counter that keeps sending progress after cancellation."""

import threading
import time
import unittest
from collections.abc import Callable

from fzkml_common import ContractError
from gateway.supervise import supervise


class CancelledCounter(unittest.TestCase):
    def test_refused_progress_cannot_extend_the_stop_grace(self) -> None:
        stop = threading.Event()
        refused = threading.Event()
        events = []

        def count(step: Callable[[], None]) -> int:
            fixture_end = time.monotonic() + 0.5
            while not stop.is_set() and time.monotonic() < fixture_end:
                try:
                    step()
                except ContractError as error:
                    events.append(error.code)
                    refused.set()
            return 0

        def cancel() -> None:
            raise ContractError("lease_ended")

        before = time.monotonic()
        abandoned = None
        try:
            result = supervise(count, cancel, before + 2, poll=0.01, grace=0.02)
            abandoned = result.abandoned
            self.assertTrue(refused.is_set())
            self.assertEqual(result.ended, "lease_ended")
            self.assertIsNone(result.value)
            self.assertIsNotNone(result.abandoned)
            self.assertLess(time.monotonic() - before, 1)
            self.assertEqual(set(events), {"lease_ended"})
        finally:
            stop.set()
            if abandoned is not None:
                abandoned.join(2)
