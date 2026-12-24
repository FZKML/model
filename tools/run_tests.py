#!/usr/bin/env python3
"""Run the unit tests with network use refused. Arguments name test modules."""

import sys
import unittest

import offline

offline.install()


def main() -> int:
    loader = unittest.TestLoader()
    if len(sys.argv) > 1:
        suite = loader.loadTestsFromNames(sys.argv[1:])
    else:
        suite = loader.discover(str(offline.ROOT / "tests"), top_level_dir=str(offline.ROOT / "tests"))
    result = unittest.TextTestRunner(stream=sys.stdout, verbosity=1).run(suite)
    print(f"tests: {result.testsRun} run, {len(result.skipped)} skipped")
    # An empty run proves nothing, so it fails.
    return not (result.wasSuccessful() and result.testsRun)


if __name__ == "__main__":
    sys.exit(main())
