"""Turn one snapshot and one plan into a status. No clock, clone or network: the same input gives the same bytes."""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from fzkml_common import ContractError, Record, parse_time, reference, seal, verify

from .snapshot import ACTOR, PLAN, SNAPSHOT

REPORT = "programme_status.report"
_LISTS = {
    "ON_BASE": "on_base", "SUPERSEDED": "superseded", "OPEN": "open", "NOT_ON_BASE": "not_on_base", "CLOSED": "closed",
    "UNKNOWN": "unknown",
}


def _deliver(pull: Mapping[str, Any], branch: str) -> tuple[str, list[str]]:
    """Where the work is. A merged flag alone never counts as being on the base."""
    state, on_base, replacement = pull["state"], pull["on_base"], pull["replacement"]
    if on_base is None:
        return "UNKNOWN", ["commit_not_in_clone"]
    if on_base:
        if replacement:
            return "UNKNOWN", ["on_base_and_replaced"]
        return ("ON_BASE", []) if state == "MERGED" else ("UNKNOWN", ["on_base_but_not_merged"])
    if state == "OPEN":
        failed = ["open_checks_failed"] if pull["head_checks"] == "FAILED" else []
        return "OPEN", [*failed, *(["merge_conflict"] if pull["conflict"] else [])]
    if pull.get("after_base"):
        return "UNKNOWN", ["merged_after_base"]  # The export is newer than the base it is compared with.
    if pull.get("carried_by"):
        return "SUPERSEDED", ["same_changes_on_base"]
    if replacement:
        return ("SUPERSEDED", ["same_changes_on_base"]) if replacement["proven"] else ("UNKNOWN", ["replacement_not_proven"])
    if state == "CLOSED":
        return "CLOSED", []
    if pull["base_branch"] == branch:
        return "UNKNOWN", ["merged_flag_contradicts_history"]
    return "NOT_ON_BASE", ["merged_into_another_branch"]


def _delivery(pulls: Mapping[str, list[int]]) -> str:
    if pulls["unknown"]:
        return "UNKNOWN"
    if pulls["on_base"] or pulls["superseded"]:
        return "PARTIAL" if pulls["open"] or pulls["not_on_base"] else "ON_BASE"
    if pulls["not_on_base"]:
        return "PARTIAL"
    return "OPEN" if pulls["open"] else "NONE"


def build(snapshot: Record, plan: Record) -> Record:
    for record, kind in ((snapshot, SNAPSHOT), (plan, PLAN)):
        if verify(record)["envelope"]["kind"] != kind:
            raise ContractError("wrong_input")
    facts, written = snapshot["payload"], plan["payload"]
    if reference("plan", plan) not in snapshot["envelope"]["inputs"]:
        raise ContractError("plan_changed")
    base, captured = facts["base"], parse_time(facts["captured_at"])
    problems: set[tuple[str, str]] = set()
    if base["checks"] != "PASSED":
        problems.add((f"base_checks_{base['checks'].lower()}", base["commit"]))
    # Written before this commit existed, so it cannot describe it. Snapshots before 1.1.0 do not know the time.
    if "committed_at" in base and parse_time(written["as_of"]) < parse_time(base["committed_at"]):
        problems.add(("plan_older_than_base", base["commit"]))
    problems |= {("missing_number", str(number)) for number in facts["coverage"]["missing_numbers"]}
    problems |= {("unresolved_link", str(number)) for number in facts["coverage"]["unresolved_links"]}

    linked: dict[int, dict[str, list[int]]] = defaultdict(lambda: {name: [] for name in _LISTS.values()})
    pulls = []
    for pull in facts["pulls"]:
        number = pull["number"]
        delivery, reasons = _deliver(pull, base["branch"])
        problems |= {(reason, str(number)) for reason in reasons if reason != "same_changes_on_base"}
        if not pull["issues"]:
            problems.add(("no_linked_issue", str(number)))
        # Each branch was green alone. Once the base itself passes, a later change has repaired it.
        if delivery == "ON_BASE" and pull["head_checks"] == "PASSED" and pull["merge_checks"] == "FAILED" and base["checks"] != "PASSED":
            problems.add(("failed_after_merge", str(number)))
        for issue in pull["issues"]:
            linked[issue][_LISTS[delivery]].append(number)
        pulls.append({
            "number": number, "delivery": delivery, "reasons": reasons,
            "by": pull["replacement"]["by"] if pull["replacement"] else pull.get("carried_by"),
            "head_checks": pull["head_checks"], "merge_checks": pull["merge_checks"],
        })

    claims: dict[int, set[str]] = defaultdict(set)
    for claim in facts["acceptances"]:
        fresh = claim["covers"] and captured < parse_time(claim["expires_at"])
        claims[claim["issue"]].add("CLAIMED" if fresh else "OUTDATED")
    states = {item["number"]: item["state"] for item in facts["issues"]}
    plans = {item["issue"]: item for item in written["issues"]}
    problems |= {("claim_for_unknown_issue", str(number)) for number in claims.keys() - states.keys()}
    decisions = {item["decision"]: item for item in written.get("decisions", ())}
    issues = []
    for number in sorted(states.keys() | plans.keys()):
        item, row = plans.get(number), linked[number]
        delivery = _delivery(row)
        acceptance = "CLAIMED" if "CLAIMED" in claims[number] else "OUTDATED" if claims[number] else "NONE"
        for code, wrong in (
            ("not_in_plan", item is None), ("not_in_export", number not in states),
            ("acceptance_outdated", acceptance == "OUTDATED"),
            ("closed_without_acceptance", states.get(number) == "CLOSED" and acceptance != "CLAIMED"),
        ):
            if wrong:
                problems.add((code, str(number)))
        waits = item.get("decisions", []) if item else []
        for code, wrong in (
            ("implementation_not_stated", item is not None and "implementation" not in item),
            ("unknown_decision", not set(waits) <= decisions.keys()),
            ("waits_for_a_decided_question", any(decisions[key]["state"] == "decided" for key in waits if key in decisions)),
            ("claims_more_than_is_on_base", item is not None and item.get("implementation", "none") != "none" and delivery in ("NONE", "OPEN")),
        ):
            if wrong:
                problems.add((code, str(number)))
        if item and not set(item["depends_on"]) <= states.keys():
            problems.add(("unknown_dependency", str(number)))
        issues.append({
            "issue": number, "original": bool(item and item["original"]), "state": states.get(number, "UNKNOWN"),
            "delivery": delivery, "pulls": dict(row), "acceptance": acceptance,
            "checks": base["checks"] if row["on_base"] or row["superseded"] else "NOT_APPLICABLE",
            "blocker": item["blocker"] if item else None, "next_action": item["next_action"] if item else None,
            "owner_role": item["owner_role"] if item else None, "depends_on": item["depends_on"] if item else [],
            "implementation": item.get("implementation") if item else None, "waits_for": item.get("waits_for", []) if item else [],
            "decisions": waits, "real_evidence": item.get("real_evidence") if item else None,
        })
    if facts["controls"] and not facts["controls"]["current"]:
        problems.add(("control_results_outdated", facts["controls"]["commit"]))
    problems |= {("level_outdated", f"{item['product']}:{item['domain']}") for item in facts["levels"] if not item["current"]}
    return seal(
        kind=REPORT, subject_id=f"programme:status:{base['commit']}", purpose="governance", actor=ACTOR, policy_epoch=0,
        created_at=facts["captured_at"], inputs=[reference("snapshot", snapshot), reference("plan", plan)],
        outcome="NO_DECISION", reasons=["recorded_state_only"], invalidated_by=["base_moved", "input_changed"],
        payload={
            "schema_version": "1.1.0", "base": base, "captured_at": facts["captured_at"], "coverage": facts["coverage"],
            "issues": issues, "pulls": pulls, "controls": facts["controls"], "levels": facts["levels"],
            "classes": _classes(issues, pulls, facts["levels"]),
            "decisions": [
                {**decisions[key], "issues": [item["issue"] for item in issues if key in item["decisions"]]} for key in sorted(decisions)
            ],
            "problems": [{"code": code, "subject": subject} for code, subject in sorted(problems, key=_order)],
        },
    )


def _classes(issues: list[dict[str, Any]], pulls: list[dict[str, Any]], levels: Iterable[Mapping[str, Any]]) -> dict[str, list[Any]]:
    """Nine things that are easily taken for one another. Only the last one is a qualification."""
    def those(wanted: Callable[[Mapping[str, Any]], bool]) -> list[int]:
        return [item["issue"] for item in issues if wanted(item)]

    landed = ("ON_BASE", "PARTIAL")
    return {
        "open_work": those(lambda item: item["delivery"] in ("NONE", "OPEN") or bool(item["pulls"]["open"]) or "engineering" in item["waits_for"]),
        "merged": those(lambda item: bool(item["pulls"]["on_base"] or item["pulls"]["superseded"])),
        "partial": those(lambda item: item["delivery"] == "PARTIAL" or item["delivery"] == "ON_BASE" and item["implementation"] == "partial"),
        "superseded": [pull["number"] for pull in pulls if pull["delivery"] == "SUPERSEDED"],
        "synthetic_tests_passed": those(lambda item: item["delivery"] in landed and item["checks"] == "PASSED"),
        "acceptance_evidence_missing": those(lambda item: item["real_evidence"] is not None and item["acceptance"] != "CLAIMED"),
        "acceptance_claimed": those(lambda item: item["acceptance"] == "CLAIMED"),
        "owner_decision": those(lambda item: "decision" in item["waits_for"] or bool(item["decisions"])),
        "qualified": [f"{item['product']}:{item['domain']}:l{item['effective_level']}" for item in levels
                      if item["current"] and item["effective_level"] is not None],
    }


def _order(problem: tuple[str, str]) -> tuple[str, int, str]:
    code, subject = problem
    return code, int(subject) if subject.isdecimal() and len(subject) < 7 else 0, subject


_WORDS = {
    "NONE": "Nothing", "OPEN": "Open", "PARTIAL": "**Partly**", "ON_BASE": "Yes", "UNKNOWN": "**Unknown**",
    "PASSED": "Passed", "FAILED": "**Failed**", "PENDING": "Running", "NOT_APPLICABLE": "–",
}
_MEANING = {
    "acceptance_outdated": "The work changed after it was accepted, or the acceptance expired",
    "base_checks_failed": "**The checks fail on this commit**",
    "base_checks_pending": "The checks on this commit had not finished",
    "base_checks_unknown": "No result of the checks on this commit",
    "claim_for_unknown_issue": "Accepted, but there is no such issue",
    "claims_more_than_is_on_base": "The plan says code exists, but none is on `main`",
    "closed_without_acceptance": "Closed, but nobody independent accepted it",
    "commit_not_in_clone": "A commit of this pull request is missing here",
    "control_results_outdated": "The collector changed after its controls were measured at",
    "failed_after_merge": "Green alone, but the checks failed once it was merged",
    "implementation_not_stated": "The plan does not say how far the code goes",
    "level_outdated": "The recorded level is about another commit",
    "merge_conflict": "Open, with a conflict",
    "merged_after_base": "Merged after this commit or beside it. Take the snapshot at the newest `main`",
    "merged_flag_contradicts_history": "GitHub says merged into `main`, the history says no",
    "merged_into_another_branch": "**Says merged, but is not on `main`**",
    "missing_number": "A number the export does not contain",
    "no_linked_issue": "Pull request without an issue",
    "not_in_export": "Planned, but not in the export",
    "not_in_plan": "Issue without a plan entry",
    "on_base_and_replaced": "On `main`, and also listed as replaced",
    "on_base_but_not_merged": "On `main`, though GitHub does not say merged",
    "open_checks_failed": "Open, and its checks fail",
    "plan_older_than_base": "**The plan was written before this commit**",
    "replacement_not_proven": "Listed as replaced, but the changes are not the same",
    "unknown_decision": "Waits for a decision that is not in the list",
    "unknown_dependency": "Depends on an issue that is not in the export",
    "unresolved_link": "Pull request that names something that is not an issue",
    "waits_for_a_decided_question": "Waits for a decision that was already made",
}
_ACCEPTED = {"NONE": "No", "OUTDATED": "**Outdated claim**", "CLAIMED": "Claimed, not checked here"}


_CLASSES = (
    ("open_work", "Engineering work still open", "issues"),
    ("merged", "Code merged and on `main`", "issues"),
    ("partial", "Only part of the code exists", "issues"),
    ("superseded", "Pull requests replaced by a later one", "pull"),
    ("synthetic_tests_passed", "Tests pass, **on invented data**", "issues"),
    ("acceptance_evidence_missing", "Evidence from reality is still missing", "issues"),
    ("acceptance_claimed", "Independent acceptance claimed, not checked here", "issues"),
    ("owner_decision", "Waits for a decision by the owner", "issues"),
    ("qualified", "Qualified for this commit", ""),
)


def render(report: Record, plan: Record, repository: str) -> str:
    """The same status for people. ``repository`` is only used for links."""
    facts, titles = report["payload"], {item["issue"]: item for item in plan["payload"]["issues"]}
    base, link = facts["base"], f"https://github.com/{repository}"

    def issue(number: int) -> str:
        return f"[#{number}]({link}/issues/{number})"

    def many(numbers: Iterable[int], kind: str = "pull") -> str:
        """Links, with three or more numbers in a row written as "first to last"."""
        runs: list[list[int]] = []
        for number in numbers:
            if runs and number == runs[-1][-1] + 1:
                runs[-1].append(number)
            else:
                runs.append([number])

        def one(number: int) -> str:
            return f"[#{number}]({link}/{kind}/{number})"

        return ", ".join(f"{one(run[0])} to {one(run[-1])}" if len(run) > 2 else ", ".join(map(one, run)) for run in runs) or "–"

    def table(rows: Iterable[Mapping[str, Any]]) -> list[str]:
        lines = ["| Issue | What exists | On `main` | Pull requests | Independently accepted | Blocked by | Next step, by whom |",
                 "|---|---|---|---|---|---|---|"]
        for row in rows:
            item, pulls = titles.get(row["issue"]), row["pulls"]
            named = [f"{many(pulls[key])}{suffix}" for key, suffix in (
                ("on_base", ""), ("superseded", " (replaced)"), ("open", " (open)"), ("not_on_base", " (**not on `main`**)"),
                ("closed", " (closed)"), ("unknown", " (**unknown**)"),
            ) if pulls[key]]
            step = f"{row['next_action']} ({row['owner_role'].replace('_', ' ')})" if item else "Not planned yet"
            needs = f"Needs {many(row['depends_on'], 'issues')}" if row["depends_on"] else ""
            reality = f"Not yet observed: {row['real_evidence']}" if row.get("real_evidence") else ""
            blocked = ". ".join(filter(None, (row["blocker"], reality, needs))) or "–"
            lines.append(
                f"| {issue(row['issue'])} {item['title'] if item else ''} | {item['exists'] if item else '–'} | {_WORDS[row['delivery']]} "
                f"| {', '.join(named) or '–'} | {_ACCEPTED[row['acceptance']]} | {blocked} | {step} |"
            )
        return lines

    rows = facts["issues"]
    delivered = sum(row["delivery"] == "ON_BASE" for row in rows)
    accepted = sum(row["acceptance"] == "CLAIMED" for row in rows)
    best = max((item["effective_level"] for item in facts["levels"] if item["current"] and item["effective_level"] is not None), default=None)
    out = [
        "# Programme status (#147)", "",
        "Generated by `python3 -m programme_status`. Do not edit it: change `status/plan.json` or take a new snapshot.", "",
        f"`main` at [`{base['commit'][:7]}`]({link}/commit/{base['commit']}), {facts['captured_at']}. "
        "**A newer commit needs a new snapshot.**", "",
        "| Question | Answer |", "|---|---|",
        f"| Issues | {len(rows)}, of which {sum(row['state'] == 'OPEN' for row in rows)} are open |",
        f"| Work for the issue is on `main`, none known to be missing | {delivered} of {len(rows)} |",
        f"| Checks on this commit | {_WORDS[base['checks']]} |",
        f"| Independently accepted | {accepted} |" if not accepted else f"| Claimed as independently accepted, not checked here | {accepted} |",
        f"| Qualified level | {'None' if best is None else f'L{best} claimed, not checked here'} |",
        f"| Export complete | {'Yes' if facts['coverage']['complete'] else '**No**'} |", "",
        "Being on `main` is not acceptance, and passing checks use invented data only.", "",
    ]
    if classes := facts.get("classes"):
        out += ["## Where the work stands", "", "An issue can be in several rows. **Only the last row is a qualification.**", "",
                "| | Count | Which |", "|---|---|---|"]
        for key, name, kind in _CLASSES:
            members = classes[key]
            named = ", ".join(members) or "–" if kind == "" else many(members, kind)
            if kind == "issues" and len(members) > len(rows) / 2:
                named = "All but " + many((row["issue"] for row in rows if row["issue"] not in members), kind) if len(members) < len(rows) else "All"
            out.append(f"| {name} | {len(members)} | {named} |")
        out += ["", "## Decisions only the owner can make", ""]
        if facts["decisions"]:
            out += ["Options and consequences are in [decisions.md](decisions.md).", "", "| | Decision | State | Issues that wait for it |", "|---|---|---|---|"]
            out += [f"| {item['decision']} | {item['title']} | {'Open' if item['state'] == 'open' else 'Decided'} | {many(item['issues'], 'issues')} |"
                    for item in facts["decisions"]]
        else:
            out += ["None are listed."]
        out.append("")
    out += ["## Needs attention", ""]
    grouped: dict[str, list[str]] = defaultdict(list)
    for problem in facts["problems"]:
        grouped[problem["code"]].append(problem["subject"])
    out += [f"- {_MEANING.get(code, 'See the report')} (`{code}`): {', '.join(subjects)}" for code, subjects in grouped.items()] or ["Nothing."]
    out += ["", "## The original issues", "", *table(row for row in rows if row["original"])]
    if later := [row for row in rows if not row["original"]]:
        out += ["", "## Follow-ups", "", *table(later)]
    odd = [pull for pull in facts["pulls"] if pull["delivery"] != "ON_BASE"]
    out += ["", "## Pull requests that are not simply on `main`", ""]
    if odd:
        out += ["| Pull request | State | Why | Replaced by |", "|---|---|---|---|"]
        out += [f"| {many([pull['number']])} | `{pull['delivery']}` | {', '.join(f'`{code}`' for code in pull['reasons']) or '–'} "
                f"| {many([pull['by']]) if pull['by'] else '–'} |" for pull in odd]
    else:
        out += ["None."]
    out += ["", "## CI security controls (#27)", ""]
    if controls := facts["controls"]:
        out += [
            "| Result | Controls |", "|---|---|",
            f"| Passed in the collector itself | {', '.join(controls['exercised']) or 'None'} |",
            f"| Failed | {', '.join(controls['failed']) or 'None'} |",
            f"| Passed only in switched-off code. **This does not count** | {', '.join(controls['prepared_only']) or 'None'} |",
            f"| Not assessed at all | {', '.join(controls['not_assessed']) or 'None'} |", "",
            f"Measured at `{controls['commit'][:7]}`. The collector's code "
            + ("is the same on this commit." if controls["current"] else "**has changed since. Measure again.**"),
        ]
    else:
        out += ["No results were given."]
    out += ["", "## Qualification", ""]
    if facts["levels"]:
        out += ["| Product | Domain | Level | As of | For this commit |", "|---|---|---|---|---|"]
        out += [f"| {item['product']} | {item['domain']} | {'None' if item['effective_level'] is None else 'L' + str(item['effective_level'])} "
                f"| {item['as_of']} | {'Yes' if item['current'] else '**No**'} |" for item in facts["levels"]]
    else:
        out += ["No status record exists for Core or OS, so neither has a level. L0 is blocked."]
    return "\n".join(out) + "\n"
