import contextlib
import io
import json
import signal
import unittest
from pathlib import Path
from unittest import mock

from dumpcheck.cli import Terminated, main

CLI: str = "dumpcheck.cli"
DUMP: Path = Path(__file__)


class InterruptedRunTests(unittest.TestCase):
    def setUp(self) -> None:
        self.handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
        self.addCleanup(self.restore_handlers)

    def restore_handlers(self) -> None:
        for sig, handler in self.handlers.items():
            signal.signal(sig, handler)

    def patch(self, name: str, **kwargs: object) -> mock.MagicMock:
        patcher = mock.patch(f"{CLI}.{name}", **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def run_with_error_after_restore(self, error: BaseException) -> tuple[int, dict, mock.MagicMock]:
        self.patch("start_container")
        self.patch("wait_for_postgres")
        self.patch("copy_dump")
        self.patch("restore_dump", return_value=0.2)
        self.patch("list_tables", return_value=[("public", "orders")])
        self.patch("count_rows", side_effect=error)
        remove = self.patch("remove_container")
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main([str(DUMP), "--json"])
        self.assertEqual(stderr.getvalue(), "")
        return code, json.loads(stdout.getvalue()), remove

    def assertInterruptedReport(self, report: dict, failure: str) -> None:
        self.assertEqual(
            report,
            {
                "ok": False,
                "tables": None,
                "rows": None,
                "restore_seconds": 0.2,
                "freshness_hours": None,
                "failures": [failure],
            },
        )

    def test_sigterm_reports_terminated_with_known_values(self) -> None:
        code, report, remove = self.run_with_error_after_restore(Terminated(1))
        self.assertEqual(code, 1)
        self.assertInterruptedReport(report, "terminated")
        remove.assert_called_once()
        self.assertTrue(remove.call_args.args[0].startswith("dumpcheck-"))

    def test_ctrl_c_reports_interrupted_with_known_values(self) -> None:
        code, report, remove = self.run_with_error_after_restore(KeyboardInterrupt())
        self.assertEqual(code, 1)
        self.assertInterruptedReport(report, "interrupted")
        remove.assert_called_once()
        self.assertTrue(remove.call_args.args[0].startswith("dumpcheck-"))
