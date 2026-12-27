"""Collect and judge a run from live metadata. GET requests only; nothing is stored unless asked.

  PYTHONPATH=src:. python3 -m ci_collector OWNER/REPO RUN_ID [CURRENT_HEAD]

A token in GH_TOKEN is sent to api.github.com only. Public metadata needs none.
"""

import os
import sys
from datetime import datetime, timezone

from adapters import core
from adapters import os as os_adapter

from . import HttpsTransport, collect, decide, observe_policy


def main(arguments: list[str]) -> int:
    if len(arguments) not in (2, 3):
        print(__doc__)
        return 2
    repository, run_id = arguments[0], int(arguments[1])
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    contracts = {
        path: item for adapter in (core, os_adapter) for path, item in adapter.CONTRACTS.items()
        if item["repository"].lower() == repository.lower()
    }
    transport = HttpsTransport(os.environ.get("GH_TOKEN"))
    policy = observe_policy(transport, repository, "main", now)
    for receipt in collect(transport, repository, run_id, observed_at=now, snapshots=policy,
                           refuse=core.refuse_secrets):
        body = receipt["payload"]
        decision = decide(
            receipt, created_at=now, contract=contracts.get(body["workflow"]["path"]),
            other_contracts=contracts, current_head=arguments[2] if len(arguments) > 2 else None,
        )
        print(f"attempt {body['run']['attempt']}: source conclusion {body['run']['conclusion']}, "
              f"collection {body['collection']['state']}")
        print(f"  outcome {decision['envelope']['decision']['outcome']}: "
              + ", ".join(decision["envelope"]["decision"]["reasons"]))
        for job in decision["payload"]["jobs"]:
            print(f"  job {job['name']}: expected {job['expected']}, "
                  f"observed {job['conclusion']}, {job['state']}")
        for item in policy:
            print(f"  policy now ({item.source}): {[name for name, _ in item.contexts]}")
        print(f"  receipt {receipt['envelope']['digest']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
