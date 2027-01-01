"""An invented citation graph. No title, person, DOI or venue here is real."""

from typing import Any

from support import ACTOR
from trust_support import T0

from fzkml_common import Record, seal, sha256
from source_identity import git_object_id

REPO, COMMIT = "example.invalid/synthetic/core", "c" * 40
CODE = {
    "src/noise.rs": b"pub fn sample(seed: u64) -> i64 {\n    // integers only\n    draw(seed) >> 3\n}\n",
    "src/retry.rs": b"pub fn retry(n: u32) -> u32 {\n    n + 1\n}\n",
}


def read(repository: str, commit: str, path: str) -> bytes | None:
    return CODE.get(path) if (repository, commit) == (REPO, COMMIT) else None


def place(path: str = "src/noise.rs", first: int = 1, last: int = 3, **more: Any) -> dict[str, Any]:
    return {
        "repository": REPO, "commit": COMMIT, "path": path, "blob": git_object_id("blob", CODE[path]),
        "span": [first, last], "symbol": None, **more,
    }


def at(section: str = "2") -> dict[str, Any]:
    return {"section": section, "page": None, "label": None}


def person(name: str, group: str) -> dict[str, Any]:
    return {"name": name, "person": None, "affiliation": group}


ORIGINAL = [person("Ada Example", "Lab North")]
OUTSIDE = [person("Bo Sample", "Lab South")]


def version(name: str, work: str = "work:noise", **more: Any) -> dict[str, Any]:
    return {
        "id": name, "work": work, "sequence": 1, "source_class": "preprint",
        "title": "Bounded Noise for Counting", "authors": ORIGINAL, "venue": None,
        "review_statement": None, "date": "2029-03", "doi": None, "url": "https://papers.invalid/1",
        "artifact_digest": None, "identity": None, "access": "public", "method": "Proof on paper.",
        "assumptions": [
            {"id": "real_noise", "text": "Noise is a real-valued Gaussian.", "at": at()},
            {"id": "one_query", "text": "Each input is used once.", "at": at()},
        ],
        "assumptions_complete": True, "limitations": ["No finite-precision analysis."],
        "results": [{"id": "bound", "text": "The output leaks at most e.", "at": at("3"),
                     "assumptions": ["one_query", "real_noise"]}],
        "cites": [], **more,
    }


def journal(**more: Any) -> dict[str, Any]:
    return version("version:journal", **{
        "sequence": 2, "source_class": "peer_reviewed", "venue": "Synthetic Journal",
        "review_statement": at("Front matter"), "date": "2029-11", "doi": "10.99999/synthetic.1", **more,
    })


def follow_up(**more: Any) -> dict[str, Any]:
    cites = [{"version": "version:preprint", "result": "bound", "use": "relies_on"}]
    return version("version:follow-up", "work:follow-up", **{
        "title": "Counting Twice", "authors": OUTSIDE, "cites": cites,
        "assumptions": [], "results": [{"id": "twice", "text": "Two uses leak at most 2e.",
                                        "at": at("4"), "assumptions": []}], **more,
    })


def check(assumption: str, status: str = "matched", **more: Any) -> dict[str, Any]:
    return {"assumption": assumption, "status": status, "evidence": place(), "note": "Read the code.", **more}


def link(name: str = "link:noise", **more: Any) -> dict[str, Any]:
    return {
        "id": name, "version": "version:preprint", "result": "bound", "implementation": place(),
        "found_by": "code_reading", "comparisons": [check("real_noise"), check("one_query")], **more,
    }


def study(name: str = "study:1", kind: str = "replication", outcome: str = "confirmed",
          where: str = "version:rerun") -> dict[str, Any]:
    return {"id": name, "kind": kind, "version": "version:preprint", "result": "bound",
            "reported_in": where, "outcome": outcome}


def rerun(**more: Any) -> dict[str, Any]:
    return version("version:rerun", "work:rerun", **{
        "source_class": "independent_replication", "title": "Counting Again", "authors": OUTSIDE, **more,
    })


def notice(type: str = "retraction", target: str = "version:preprint", results: tuple[str, ...] = ()) -> Any:
    return {"id": f"notice:{type}", "version": target, "type": type, "results": list(results),
            "date": "2029-12-01", "text": "Synthetic notice."}


def payload(versions: list[Any] | None = None, **more: Any) -> dict[str, Any]:
    items = versions if versions is not None else [version("version:preprint")]
    return {
        "schema_version": "1.0.0",
        "works": [{"id": key, "note": None} for key in sorted({item["work"] for item in items})],
        "versions": items, "notices": [], "studies": [], "links": [], **more,
    }


def sealed(body: dict[str, Any]) -> Record:
    return seal(
        kind="literature.catalogue", subject_id="synthetic:literature", payload=body, purpose="evidence",
        actor=ACTOR, policy_epoch=0, created_at=T0,
    )


def unsupported() -> dict[str, Any]:
    """The paper assumes real-valued noise. The code draws integers."""
    checks = [
        check("real_noise", "violated", evidence=place(first=2), note="The code draws integers, not reals."),
        check("one_query", "unknown", evidence=None, note="Callers were not examined."),
    ]
    return payload(
        [version("version:preprint"), journal(), follow_up(), rerun()],
        links=[link(comparisons=checks), link("link:title", found_by="title_match", comparisons=[])],
        studies=[study()],
    )


def pinned_study() -> dict[str, Any]:
    """Two invented measurement reports with exact edition and result bindings."""
    original = version("version:preprint", artifact_digest=sha256(b"original edition"))
    report = rerun(artifact_digest=sha256(b"independent report"), date="2029-10")
    for item in (original, report):
        item["results"][0].update(nature="measurement", field="reproducible_experiments")
    binding = study() | {
        "original_artifact": original["artifact_digest"],
        "report_artifact": report["artifact_digest"],
        "reported_result": "bound",
    }
    return payload([original, report], schema_version="1.3.0", links=[link()], studies=[binding])


FIELDS = {
    # field: (nature, source class, what the invented source says)
    "federated_learning": ("measurement", "preprint", "Accuracy falls by 1 point with 100 clients."),
    "zero_knowledge_proofs": ("theorem", "peer_reviewed", "The relation is sound in the invented model."),
    "secure_aggregation": ("theorem", "preprint", "The sum hides single inputs."),
    "privacy_accounting": ("theorem", "preprint", "The output leaks at most e."),
    "cryptographic_assumptions": ("conjecture", "preprint", "The invented problem is hard."),
    "formal_verification": ("machine_checked_theorem", "internal_experiment", "Rounding matches its definition."),
    "reproducible_experiments": ("measurement", "internal_experiment", "One round takes 3 seconds."),
    "other": ("assertion", "vendor_claim", "The library is fast."),
}


def landscape() -> dict[str, Any]:
    """One invented source for each field. Aggregation leans on a conjecture, and accounting on it."""
    def source(field: str, cites: list[Any]) -> dict[str, Any]:
        nature, kind, text = FIELDS[field]
        more: dict[str, Any] = {"venue": "Synthetic Journal", "review_statement": at("Front matter")}
        return version(
            f"version:{field}", f"work:{field}", source_class=kind, assumptions=[], cites=cites,
            results=[{"id": "main", "text": text, "at": at("3"), "assumptions": [], "nature": nature, "field": field}],
            **(more if kind == "peer_reviewed" else {}),
        )

    leans = {"secure_aggregation": "cryptographic_assumptions", "privacy_accounting": "secure_aggregation"}
    items = [
        source(field, [{"version": f"version:{leans[field]}", "result": "main", "use": "relies_on"}]
               if field in leans else [])
        for field in FIELDS
    ]
    again = rerun(assumptions=[], results=[])
    checked = study(where="version:rerun") | {"version": "version:federated_learning", "result": "main"}
    return payload([*items, again], schema_version="1.2.0", studies=[checked])
