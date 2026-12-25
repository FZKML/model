"""Compare the stored contracts with product checkouts. Reads Git objects only.

  PYTHONPATH=src:. python3 -m adapters.core PATH_TO_FZKML PATH_TO_FZKML_OS
"""

import sys

from adapters import core
from adapters import os as os_adapter


def main(arguments: list[str]) -> int:
    if len(arguments) != 2:
        print(__doc__)
        return 2
    status = 0
    pairs = (("Core", core.CONTRACTS, arguments[0]), ("OS", os_adapter.CONTRACTS, arguments[1]))
    for name, contracts, checkout in pairs:
        changed = core.stale(contracts.values(), checkout)
        print(f"{name}: {len(contracts)} contracts, {len(changed)} stale workflow files")
        for path in changed:
            print(f"  stale: {path}")
            status = 1
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
