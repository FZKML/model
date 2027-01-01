"""A synthetic qualification world. No level of any real system is described here."""

import copy
from functools import cache
from typing import Any

from fzkml_common import canonical, reference, seal, sha256
from readiness import CLAIM, CRITERIA, EVENT, OBSERVATION, RESOLUTION, ROLLBACK, Readiness, claim_subject, criteria_digest, verdict_scope
from reviewer import decision_subject
from reviewer_support import EXPIRES, IDS
from routing import compare, plan
from routing_support import PROMPTS, arm, grades, payload, trials
from scorecard import planning_protocol, protocol, score
from support import digest, reseal
from test_scorecard import perfect
from trust_boundary import Principal
from trust_support import LATER, T0, T1
from verdict_support import YEAR, VerdictWorld

UNBLOCKED = copy.deepcopy(CRITERIA)
for _level in UNBLOCKED["levels"]:
    _level["blocked_by"] = []
COMMITS = {"model": "1" * 40, "product": "2" * 40}
PLATFORM = {"hardware": digest("7"), "model": digest("8")}
DOMAIN = "kernel"

REPORTER = Principal("governance:monitor", "governance", frozenset({"qualification_reporter"}), "org-m", LATER)
IDS["reporter"] = REPORTER.id


@cache
def _faultless() -> dict[str, Any]:
    return score(perfect(), planning_protocol())


def card(product: str = "core", levels: dict[str, str] | None = None, metrics: dict[str, dict[str, str]] | None = None) -> Any:
    """An invented scorecard on which every mark is MET, except for what a test changes."""
    found, met = copy.deepcopy(_faultless()), {"supervised": "MET", "independent": "MET"}
    for item in found["metrics"]:
        item.update({**met, **(metrics or {}).get(item["metric"], {})})
    found["levels"] = {**met, **(levels or {})}
    rules = protocol(planning_protocol(), created_at=T0, policy_epoch=0)
    return seal(
        kind="scorecard.card", subject_id=f"run:invented:{product}", purpose="evaluation",
        payload={"schema_version": "1.0.0", "run": "run:invented", "product": product, "protocol": rules["envelope"]["digest"],
                 "receipt": digest("3"), **found, "independent_acceptance": "NOT_OBTAINED"},
        actor={"id": "evaluator:scorecard", "role": "eval_scorer"}, policy_epoch=0, created_at=T0,
        inputs=[reference("protocol", rules)], outcome="NO_DECISION", reasons=["acceptance_not_obtained"], invalidated_by=["run_voided"],
    )


def matrix(status: str = "PASSED", control: int = 5, case: str | None = None, **changes: Any) -> Any:
    """An invented control matrix. Every control passed, except for what a test changes."""
    controls = [
        {"id": f"c{number:02}", "name": f"control_{number}", "status": "PASSED", "cases": [
            {"id": f"case_{index}", "valid": index == 0, "input": digest("4"), "expected": digest("5"), "observed": digest("5"), "status": "PASSED"}
            for index in range(2)
        ]} for number in range(1, 13)
    ]
    controls[control - 1]["status"] = status
    controls[control - 1]["cases"][1]["status"] = case or status
    return seal(
        kind="verdict.control_matrix", subject_id="controls:invented", purpose="evidence",
        payload={"schema_version": "1.0.0", "subject": {"repository": CRITERIA["repositories"]["model"], "commit": COMMITS["model"], "adapter": "adapter:invented"},
                 "suite": digest("6"), "controls": controls, "limitations": ["Invented."], "independent_acceptance": "NOT_OBTAINED", **changes},
        actor={"id": "ci:controls", "role": "control_runner"}, policy_epoch=0, created_at=T0, inputs=[],
        outcome="NO_DECISION", reasons=["acceptance_not_obtained"], invalidated_by=["source_commit_changed"],
    )


def observation(scope: str, commit: str, files: list[bytes], changes: dict[str, Any] | None = None) -> Any:
    """Says that these files were seen on the real system. Here that is part of the invented world."""
    return seal(
        kind=OBSERVATION, subject_id=f"observation:{scope}", purpose="evidence",
        payload={"schema_version": "1.0.0", "scope": scope, "commit": commit, "basis": "operational", "platform": PLATFORM,
                 "sources": sorted(map(sha256, files)), **(changes or {})},
        actor={"id": "evaluator:observer", "role": "evidence_producer"}, policy_epoch=0, created_at=T0, inputs=[],
        outcome="NO_DECISION", reasons=["acceptance_not_obtained"], invalidated_by=["hardware_changed", "model_changed"],
    )


RAW = b"Raw material of the invented world.\n"
CARDED = tuple(item["id"] for level in CRITERIA["levels"] for item in level["requirements"] if "card" in item)
PAIRED = {item["id"]: item["paired_rounds"] for level in CRITERIA["levels"] for item in level["requirements"] if "paired_rounds" in item}


@cache
def improvement_artifacts(rounds: int) -> tuple[bytes, ...]:
    """Invent two matched, disjoint cohorts. Real operational trials would come through the evaluator."""
    out = []
    for number in range(rounds):
        mock = plan(payload(arm("base"), arm("cand"), hardware=PLATFORM["hardware"]), created_at=T0, policy_epoch=0)
        done = trials(mock)
        matches = compare(mock, done, grades(done, {"base": 0, "cand": 8}), created_at=T0)
        mock["payload"]["tasks"] = [f"round-{number}-{item}" for item in PROMPTS]
        for item in mock["payload"]["arms"]:
            item["mock"] = False
        pinned = reseal(mock)
        matches["payload"].update(mock=False, plan=pinned["envelope"]["digest"])
        matches["envelope"]["inputs"] = [reference("plan", pinned)]
        out.extend((canonical(pinned), canonical(reseal(matches))))
    return tuple(out)


class ReadinessWorld(VerdictWorld):
    def __init__(self, criteria: Any = UNBLOCKED) -> None:
        super().__init__()
        self.authority.enroll(REPORTER, "reporter", b"reporter".ljust(32, b"-"), LATER)
        self.register.appoint(self.appointment("reviewer", tuple(sorted({DOMAIN, "privacy", "governance"}))), T0)
        self.files: dict[str, bytes] = {}
        self.readiness = Readiness(self.register, self.verifier, criteria, self.files.get)
        self.count = 0
        self.accepted = self.reviewed([digest("e")])

    def name(self, what: str) -> str:
        self.count += 1
        return f"synthetic:{what}:{self.count}"

    def reviewed(self, evidence: list[str], domain: str = DOMAIN, outcome: str = "PASS", authors: tuple[str, ...] = ("agent",),
                 until: str = EXPIRES, by: str = "reviewer") -> str:
        """An independent review of these digests."""
        review = self.name("review")
        body = {
            "repository": "github.com/fzkml/model", "base_commit": "a" * 40, "head_commit": "b" * 40,
            "diff_digest": digest("d"), "paths": ["docs/qualification/README.md"], "domains": sorted({domain, "governance"}),
            "authors": [IDS[name] for name in authors], "evidence": sorted(evidence),
        }
        request = self.register.request(self.tell("coordinator", "reviewer.request", "review_coordinator", review, body), T0)
        self.register.decide(self.tell(by, "reviewer.decision", "reviewer", decision_subject(review, IDS[by]), {
            "review": {"id": review, "digest": request["envelope"]["digest"]}, "head_commit": "b" * 40,
            "diff_digest": digest("d"), "basis": "independent_approval", "domains": body["domains"], "conflicts": [],
            "evidence": body["evidence"], "expires_at": until,
        }, outcome=outcome), T0)
        return review

    def file(self, data: bytes) -> dict[str, str]:
        """Keep these bytes as an artifact, and name them the way a verdict does."""
        self.files[sha256(data)] = data
        return {"role": "artifact", "id": f"synthetic:file:{sha256(data)[-8:]}", "revision": "1", "digest": sha256(data)}

    def verdict(self, scope: str, repository: str, commit: str, source: str = "a", outcome: str = "PASS", until: str = EXPIRES,
                files: list[bytes] | None = None, seen: dict[str, Any] | None = None) -> str:
        """A verdict as #24 seals it. ``source`` stands for the evidence it relied on.

        ``files`` are its artifacts besides the observation. ``seen`` changes that observation.
        """
        if files is None:
            rounds = next((count for name, count in PAIRED.items() if scope.endswith(f"_{name}")), 0)
            if rounds:
                files = list(improvement_artifacts(rounds))
            elif scope.endswith(CARDED):
                files = [canonical(card(scope.split("_")[0]))]
            elif scope.endswith("ci_controls"):
                files = [canonical(matrix())]
            else:
                files = [RAW]
        files = [*files, canonical(observation(scope, commit, files or [RAW], seen))]
        subject = f"verdict:{scope}:{commit}"
        record = seal(
            kind="verdict.decision", subject_id=subject,
            payload={
                "schema_version": "1.0.0", "scope": scope, "subject": {"repository": repository, "commit": commit},
                "policy": digest("0"), "inventory": "COMPLETE",
                "requirements": [{"id": "met", "status": "SATISFIED", "reasons": [], "evidence": []}],
                "acceptance": {"review": self.accepted, "outcome": "PASS", "reasons": []},
                "parties": [IDS["verifier"]], "valid_until": until, "authority": "NONE",
            },
            purpose="evidence", actor={"id": IDS["verifier"], "role": "verifier"}, policy_epoch=self.store.epoch,
            created_at=T0, inputs=[{"role": "evidence", "id": "synthetic:source", "revision": "1", "digest": digest(source)},
                    *map(self.file, files), reference("review_request", self.store.records.head("reviewer.request", self.accepted))],
            outcome=outcome, reasons=["all_requirements_met"], invalidated_by=["expired"],
            previous=self.store.records.head("verdict.decision", subject),
        )
        self.store.records.append(record)
        return str(record["envelope"]["digest"])

    def verdicts(self, level: int, product: str = "core", domain: str = DOMAIN, **changes: Any) -> dict[str, str]:
        names = CRITERIA["repositories"]
        return {
            item["id"]: self.verdict(
                verdict_scope(product, domain, item["id"]), names[product if item["about"] == "product" else "model"],
                COMMITS[item["about"]], **changes)
            for item in CRITERIA["levels"][level]["requirements"]
        }

    def decided(self, level: int, commit: str, by: str = "producer") -> dict[str, str]:
        """Verdicts for one level, made by the verifier itself from evidence that ``by`` signed."""
        found = {}
        for item in CRITERIA["levels"][level]["requirements"]:
            scope = verdict_scope("core", DOMAIN, item["id"])
            rule = {"id": "met", "environment": "hosted", "max_age_seconds": YEAR}
            policy = self.tell("owner", "verdict.policy", "policy_owner", f"synthetic:policy:{item['id']}", {
                "scope": scope, "repository": "github.com/fzkml/model", "requirements": [rule],
                "review_domains": ["governance"], "not_before": T0, "expires_at": LATER,
            })
            self.store.records.append(policy["record"])
            subject = {"repository": "github.com/fzkml/model", "commit": commit}
            seen = canonical(observation(scope, commit, [RAW]))
            files = [self.file(RAW), self.file(seen)]
            evidence = [self.evidence("met", by, scope=scope, subject=subject, artifacts=[
                {"name": item["id"], "digest": item["digest"], "bytes": len(self.files[item["digest"]])} for item in files])]
            record = self.judge(
                evidence, artifacts=dict(self.files), policy=policy, subject=subject, current_commit=commit,
                inventory=self.inventory(evidence, scope=scope, subject=subject),
                review=self.reviewed([evidence[0]["record"]["envelope"]["digest"]]),
            )
            found[item["id"]] = str(record["envelope"]["digest"])
        return found

    def ask(self, level: int, product: str = "core", domain: str = DOMAIN, by: str = "owner", given: dict[str, str] | None = None, **changes: Any) -> Any:
        """A signed claim. Everything it needs is made on the way."""
        given = self.verdicts(level, product, domain) if given is None else given
        payload = {
            "schema_version": "1.1.0", "product": product, "domain": domain, "level": level, "commits": COMMITS, "platform": PLATFORM,
            "criteria": criteria_digest(self.readiness.criteria, level),
            "evidence": [{"requirement": name, "verdict": value} for name, value in sorted(given.items())],
            "review": changes.pop("review", None) or self.reviewed(list(given.values()), domain),
            "baseline": digest("b"), "change_set": digest("c"), "residual_risks": ["Synthetic."],
            "regression_trigger": "Any mandatory gate fails.", "acknowledges": [], "expires_at": EXPIRES,
        }
        subject = changes.pop("subject", claim_subject(product, domain, level))
        return self.tell(by, CLAIM, "policy_owner", subject, {**payload, **changes})

    def climb(self, top: int, product: str = "core", domain: str = DOMAIN, **changes: Any) -> "ReadinessWorld":
        for level in range(top + 1):
            self.readiness.claim(self.ask(level, product, domain, **changes), T1)
        return self

    def happens(self, event: str = "critical_regression", by: str = "reporter", **changes: Any) -> str:
        payload = {
            "event": event, "product": "core", "domain": DOMAIN, "level": 1, "withdrawn": None, "arms": [],
            "evidence": sha256(event.encode()),
        }
        statement = self.tell(by, EVENT, "qualification_reporter", self.name("event"), {**payload, **changes})
        return str(self.readiness.report(statement, T1)["envelope"]["digest"])

    def settle(self, event: str, by: str = "owner", **review: Any) -> Any:
        payload = {"event": event, "review": self.reviewed([event], **review), "rationale": digest("f")}
        return self.readiness.resolve(self.tell(by, RESOLUTION, "policy_owner", self.name("resolution"), payload), T1)

    def back_to(self, level: int | None, **changes: Any) -> str:
        payload = {
            "product": "core", "domain": DOMAIN, "to_level": level, "rehearsal": False,
            "reason": "owner_decision", "evidence": digest("f"),
        }
        statement = self.tell("owner", ROLLBACK, "policy_owner", self.name("rollback"), {**payload, **changes})
        return str(self.readiness.roll_back(statement, T1)["envelope"]["digest"])

    def look(self, product: str = "core", domain: str = DOMAIN, commits: Any = None, now: str = T1, platform: Any = PLATFORM) -> dict[str, Any]:
        payload: dict[str, Any] = self.readiness.status(product, domain, commits or COMMITS, now, platform)["payload"]
        return payload

    def states(self, *scope: Any, **options: Any) -> str:
        """One letter per level: Blocked, Unqualified, Qualified, Lapsed, Frozen."""
        return "".join(item["state"][0] for item in self.look(*scope, **options)["levels"])


@cache
def _saved(level: int) -> ReadinessWorld:
    return ReadinessWorld().climb(level)


def climbed(level: int) -> ReadinessWorld:
    """A world with this level qualified. Climbing is slow, so it happens once and is copied.

    ``Connection.deserialize`` would be shorter, but the interpreter crashes on a later write.
    """
    world, saved = ReadinessWorld(), _saved(level)
    saved.store.db.backup(world.store.db)
    world.count = saved.count
    world.files.update(saved.files)
    return world
