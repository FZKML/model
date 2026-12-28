"""A test that another one replaces must not go missing in silence (#2)."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import run_tests

HIDDEN = "class A:\n    def test_a(self): ...\n\n\nclass A:\n    def test_b(self): ...\n"
FINE = """\
from typing import overload


class A:
    @property
    def x(self): ...
    @x.setter
    def x(self, value): ...
    @overload
    def y(self, a: int): ...
    @overload
    def y(self, a: str): ...
    def y(self, a): ...
    def test_a(self): ...


class B:
    def test_a(self): ...
"""


class Hidden(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def found(self, text: str) -> list[str]:
        (self.folder / "test_x.py").write_text(text)
        return run_tests._hidden(self.folder)

    def test_a_replaced_class_function_or_method(self) -> None:
        self.assertEqual(self.found(HIDDEN), ["test_x.py:5: A hides the one in line 1"])
        self.assertEqual(self.found("def f(): ...\nasync def f(): ...\n"), ["test_x.py:2: f hides the one in line 1"])
        method = "class A:\n    def test_a(self): ...\n    @skip\n    def test_a(self): ...\n"
        self.assertEqual(self.found(method), ["test_x.py:4: test_a hides the one in line 2"])

    def test_names_that_repeat_on_purpose(self) -> None:
        self.assertEqual(self.found(FINE), [])

    def test_the_whole_run_fails_and_names_the_place(self) -> None:
        (self.folder / "tests").mkdir()
        (self.folder / "tests/test_x.py").write_text(HIDDEN)
        shown = io.StringIO()
        with mock.patch.object(run_tests.offline, "ROOT", self.folder), contextlib.redirect_stdout(shown):
            self.assertFalse(run_tests._everywhere())
        self.assertIn("test_x.py:5: A hides", shown.getvalue())

    def test_none_here(self) -> None:
        self.assertEqual(run_tests._hidden(Path(__file__).parent), [])


if __name__ == "__main__":
    unittest.main()
