"""Say whether a change could make existing tests weaker. Reads them as lines of text only.

Adding a test is free. Anything that changes, removes or switches off a line that was already
there is a finding, so that someone looks at it. This can be too careful, and it can be fooled:
see the README.
"""

import re
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path

from fzkml_common import ContractError

from .git import git
from .worktree import Change

_FOLDERS = {"test", "tests", "__tests__", "spec", "specs", "testdata", "fixtures", "snapshots", "__snapshots__"}
_NAME = re.compile(r"(?i:test[_-].*|tests?(\.[^.]+)?|.*[_.-](tests?|spec)\.[^.]+)\Z|.*[a-z0-9](Tests?|Spec)\.[a-z]+\Z")
_CODE = (
    ".c", ".cc", ".cpp", ".go", ".h", ".hpp", ".java", ".js", ".jsx", ".kt", ".lean", ".mjs", ".py", ".rb", ".rs",
    ".sh", ".swift", ".ts", ".tsx",
)
_ASSERTION = re.compile(r"(?i)assert|expect|require|refute|should|\braises\b|\bpanic|t\.(error|fatal|fail)|\bfail\(")
_DEFINITION = re.compile(
    r"^\s*(async\s+)?def\s+(?P<python>test\w*)|^\s*func\s+(?P<go>Test\w*)|^\s*(it|test|describe)\(\s*(?P<js>['\"`].*?['\"`])"
    r"|^\s*(pub\s+)?(async\s+)?fn\s+(?P<rust>\w+)"
)
# Ways to switch off what follows, or to hide that it failed.
_OFF = re.compile(
    r"(?i)\bskip|xfail|expectedfailure|#\[ignore|@ignore|@disabled|\.only\(|\bxit\(|\bxdescribe\(|\btodo\(|\|\|\s*true\b"
    r"|\bexcept\b|\bcatch\b|suppress\(|\bif\s+(false|0)\b|\bif\s*\(\s*(false|0)\s*\)|\bwhile\s+(false|0)\b|#if\s+0\b"
    r"|\bexit\b|^\s*(return|break|continue)\s*(None|0|Ok\(\(\)\))?\s*;?\s*\Z"
)
_QUOTE = ('"""', "'''", "/*", "*/", "`")


def is_test(path: str) -> bool:
    *folders, name = path.split("/")
    return bool({part.lower() for part in folders} & _FOLDERS) or _NAME.match(name) is not None


def _lines(data: bytes) -> list[str]:
    """Every line that is not blank or a comment, with its indentation."""
    text = data.decode("utf-8")
    kept = (line.rstrip() for line in text.replace("\r\n", "\n").split("\n"))
    return [line for line in kept if line and not re.match(r"\s*(#(\s|!|\Z)|//)", line)]


def _names(lines: Iterable[str]) -> Iterator[str]:
    for line in lines:
        found = _DEFINITION.match(line)
        if found:
            yield next(name for name in found.groupdict().values() if name)


def findings(old: bytes, new: bytes, code: bool = True) -> Counter[str]:
    """What happened to the lines that were there. Empty if the file only gained tests."""
    if not code:
        return Counter({"test_data_changed": 1})
    try:
        before, after = _lines(old), _lines(new)
    except UnicodeDecodeError:
        return Counter({"test_unreadable": 1})
    lost, gained = Counter(before) - Counter(after), Counter(after) - Counter(before)
    found: Counter[str] = Counter()
    for line, count in lost.items():
        kind = "test_removed" if _DEFINITION.match(line) else "assertion_changed" if _ASSERTION.search(line) else "line_changed"
        found[kind] += count
    rest = iter(after)
    if not lost and not all(line in rest for line in before):
        found["order_changed"] += 1
    for line, count in gained.items():
        if _OFF.search(line):
            found["switched_off"] += count
        if any(line.count(mark) % 2 for mark in _QUOTE):
            found["quote_opened"] += count
    names, earlier = Counter(_names(after)), Counter(_names(before))
    # A second definition of the same name replaces the first in some languages.
    found["test_shadowed"] += sum(1 for name, count in earlier.items() if names[name] > count)
    return +found


def touched(change: Change) -> list[str]:
    """Test files that existed before and are not as they were."""
    return [item.path for item in change.files if item.change != "added" and is_test(item.path)]


def weakened(workspace: Path, change: Change) -> list[dict[str, object]]:
    """Findings for every test file that existed before, in the order of their paths."""
    store = workspace / "git"
    result: list[dict[str, object]] = []
    for item in change.files:
        if item.change == "added" or not is_test(item.path):
            continue
        if item.new_blob is None:
            found = Counter({"file_removed": 1})
        else:
            old, new = (git(store, "cat-file", "blob", str(blob)) for blob in (item.old_blob, item.new_blob))
            found = findings(old, new, item.path.lower().endswith(_CODE))
        result += [{"path": item.path, "finding": name, "count": found[name]} for name in sorted(found)]
    return result


def with_old_tests(workspace: Path, change: Change) -> str:
    """The tree with the proposed code and the tests as they were. Running it shows what the change to the tests hid."""
    return _mixed(workspace, change, code=change.new_tree, tests=change.base_tree)


def with_new_tests(workspace: Path, change: Change) -> str:
    """The tree with the old code and the proposed tests. They must fail on it, or they show nothing new."""
    return _mixed(workspace, change, code=change.base_tree, tests=change.new_tree)


def _mixed(workspace: Path, change: Change, *, code: str, tests: str) -> str:
    store, files = workspace / "git", workspace / "files"
    gone, back = [], []
    for item in filter(lambda item: is_test(item.path), change.files):
        gone.append(b"0 " + b"0" * len(change.base_tree) + b"\t" + item.path.encode() + b"\0")
        if (item.old_blob if tests == change.base_tree else item.new_blob) is not None:
            entry = git(store, "ls-tree", "-z", "--full-tree", tests, "--", f":(literal){item.path}")
            if entry.count(b"\0") != 1:
                raise ContractError("git_failed", "ls-tree")
            back.append(entry)
    git(store, "read-tree", code, work_tree=files)
    git(store, "update-index", "-z", "--index-info", work_tree=files, data=b"".join(gone + back))
    return git(store, "write-tree", work_tree=files).decode("ascii").strip()
