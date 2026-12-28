"""python -m semantic_overlay [MODULES ...]   Compare the static index with and without metadata."""

import argparse
import json

from .practice import measure


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m semantic_overlay", description=__doc__)
    parser.add_argument("modules", nargs="*", type=int, default=[1, 40])
    for count in parser.parse_args().modules:
        for target, features, hidden in (("hosted", (), 0), ("bare", ("fast",), 0), ("hosted", (), 4)):
            print(json.dumps(measure(count, target, features, hidden)))


if __name__ == "__main__":
    main()
