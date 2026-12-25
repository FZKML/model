"""What would moving an OS pin to another Core commit void? Reads Git objects only.

  PYTHONPATH=src python3 -m traceability CORE_GIT OS_GIT OS_COMMIT FOLDER CORE_COMMIT
"""

import sys
from pathlib import Path

from . import consumed, impact
from .pin import pinned

NOW = "1970-01-01T00:00:00Z"  # fixed, so the digests can be replayed


def main(arguments: list[str]) -> int:
    if len(arguments) != 5:
        print(__doc__)
        return 2
    core, os_git, os_commit, folder, candidate = arguments
    before, after, differ = pinned(Path(core), Path(os_git), os_commit, folder, candidate, created_at=NOW)
    name = f"os:{folder.rsplit('/', 1)[-1]}"
    assets = consumed(before, name)
    print(f"{name} consumes {len(assets)} Core files at {assets[0]['revision']} ({assets[0]['status']})")
    print(f"bytes differ at {candidate}: {len(differ)}", *differ, sep="\n  ")
    found = impact(before, after, created_at=NOW)
    print("no longer current:", *(item for item in found["payload"]["invalidated"] if item.startswith("os:")))
    print("graph", before["envelope"]["digest"], "\nimpact", found["envelope"]["digest"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
