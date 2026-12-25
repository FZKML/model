"""Count the unsafe sites at one commit. Reads Git objects only; nothing is built or run.

  PYTHONPATH=src python3 -m os_assurance.unsafe_review GIT REPOSITORY COMMIT TRIPLE CFG_FILE
  PYTHONPATH=src python3 -m os_assurance.unsafe_review GIT REPOSITORY COMMIT TRIPLE CFG_FILE \\
      LATER_COMMIT PROFILE [PACKAGE=FEATURE,FEATURE ...]

CFG_FILE holds the lines of ``rustc --print cfg --target TRIPLE``. The second form asks which sites a
review of everything at COMMIT would no longer cover at LATER_COMMIT, and why. It assumes the same
target, profile and features at both.
"""

import sys
from collections import Counter
from pathlib import Path

from fzkml_common import Record

from . import Tree, causes, context, inventory

NOW = "1970-01-01T00:00:00Z"


def _index(git: str, repository: str, commit: str, triple: str, cfg: list[str]) -> tuple[Tree, Record]:
    tree = Tree(git, commit)
    return tree, inventory(repository=repository, commit=commit, tree=tree.id, files=tree.files(),
                           triple=triple, cfg=cfg, created_at=NOW)


def main(arguments: list[str]) -> int:
    if len(arguments) != 5 and len(arguments) < 7:
        print(__doc__)
        return 2
    git, repository, commit, triple, cfg = arguments[:5]
    lines = [line.strip() for line in Path(cfg).read_text(encoding="utf-8").splitlines() if line.strip()]
    tree, record = _index(git, repository, commit, triple, lines)
    body = record["payload"]
    print(f"{len(body['files'])} files, {len(body['sites'])} sites, unreadable: {body['unreadable']}")
    if len(arguments) > 5:
        later, profile = arguments[5:7]
        features = {name: [item for item in enabled.split(",") if item]
                    for name, _, enabled in (item.partition("=") for item in arguments[7:])}
        pairs = []
        for files, index in ((tree, record), _index(git, repository, later, triple, lines)):
            built = context(index, files.files(), profile=profile, features=features, links=files.other,
                            created_at=NOW)
            print("context", index["payload"]["commit"], built["envelope"]["digest"],
                  "unresolved:", built["payload"]["unresolved"])
            pairs.append((index, built))
        found = causes(pairs[0], pairs[1], [site["id"] for site in body["sites"] if site["active"] != "NO"])
        print(f"{sum(not why for why in found.values())} of {len(found)} sites unaffected")
        for cause, count in sorted(Counter(cause for why in found.values() for cause in why).items()):
            print(f"  {cause}: {count}")
        for package, count in sorted(Counter(name.split("#")[0].split("/src/")[0]
                                             for name, why in found.items() if why).items()):
            print(f"  lapsed in {package}: {count}")
        return 0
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
