"""Compare the stored contracts and output formats with product checkouts. Reads Git objects only.

  PYTHONPATH=src:. python3 -m adapters.core PATH_TO_FZKML PATH_TO_FZKML_OS
"""

import sys

from adapters import core
from adapters import os as os_adapter
from adapters.core import outputs as core_outputs
from adapters.os import outputs as os_outputs


def main(arguments: list[str]) -> int:
    if len(arguments) != 2:
        print(__doc__)
        return 2
    status = 0
    pairs = (("Core", core.CONTRACTS, core_outputs, arguments[0]), ("OS", os_adapter.CONTRACTS, os_outputs, arguments[1]))
    for name, contracts, outputs, checkout in pairs:
        changed = core.stale(contracts.values(), checkout)
        print(f"{name}: {len(contracts)} contracts, {len(changed)} stale workflow files")
        for path in changed:
            print(f"  stale: {path}")
            status = 1
        for path in core_outputs.uncovered(contracts.values(), checkout):
            print(f"  no contract: {path}")
        moved = core_outputs.changed(outputs.SOURCES, checkout)
        print(f"{name}: {len(outputs.FORMATS)} output formats, {len(moved)} changed source files")
        for path in moved:
            print(f"  changed: {path}")
            status = 1
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
