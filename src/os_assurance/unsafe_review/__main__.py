"""Count the unsafe sites at one commit. Reads Git objects only; nothing is built or run.

  PYTHONPATH=src python3 -m os_assurance.unsafe_review GIT REPOSITORY COMMIT TRIPLE CFG_FILE

CFG_FILE holds the lines of ``rustc --print cfg --target TRIPLE``.
"""

import sys
from collections import Counter
from pathlib import Path

from . import inventory, rust_files


def main(arguments: list[str]) -> int:
    if len(arguments) != 5:
        print(__doc__)
        return 2
    git, repository, commit, triple, cfg = arguments
    tree, files = rust_files(git, commit)
    lines = [line.strip() for line in Path(cfg).read_text(encoding="utf-8").splitlines() if line.strip()]
    record = inventory(repository=repository, commit=commit, tree=tree, files=files, triple=triple,
                       cfg=lines, created_at="1970-01-01T00:00:00Z")
    body = record["payload"]
    print(f"{len(body['files'])} files, {len(body['sites'])} sites, unreadable: {body['unreadable']}")
    for kind, count in sorted(Counter(site["kind"] for site in body["sites"]).items()):
        print(f"  {kind}: {count}")
    print("compiled for the target:", dict(sorted(Counter(site["active"] for site in body["sites"]).items())))
    needs = ("unsafe_block", "unsafe_fn", "unsafe_impl")
    for site in body["sites"]:
        if site["kind"] in needs and not site["documented"]:
            print(f"  no safety comment: {site['path']}:{site['line']}")
    print("inventory", record["envelope"]["digest"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
