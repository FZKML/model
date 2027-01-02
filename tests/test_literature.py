"""Literature: versions, notices, replication, assumptions and rights."""

from typing import Any

import literature_support as lit
from literature_support import (
    ORIGINAL, at, check, follow_up, journal, landscape, link, notice, payload, place, read, rerun, sealed, study,
    version,
)
from rights_support import READER, RightsWorld
from source_support import subject
from support import ACTOR, ContractTest, copy
from trust_support import T1

from fzkml_common import sha256
from literature import (
    Catalogue, check_citations, checklist, compare, coverage, decide, find_results, reading, replication, standing, survey,
)

PRE = "version:preprint"


def reasons(body: dict[str, Any], name: str = "link:noise") -> tuple[str, ...]:
    return compare(Catalogue(body), name, lit.read).reasons


class CatalogueTest(ContractTest):
    def test_preprint_and_journal_are_related_yet_distinct(self) -> None:
        book = Catalogue(payload([version(PRE), journal()], links=[link()]))
        self.assertEqual(book.related(PRE), ["version:journal"])
        self.assertNotEqual(book.versions[PRE]["source_class"], book.versions["version:journal"]["source_class"])
        # Support recorded against one version stays with that version.
        self.assertEqual(compare(book, "link:noise", lit.read).link["version"], PRE)
        # A notice on either one is a reason to look at the other again.
        self.assertEqual(book.downstream("version:journal"), {"versions": [PRE], "links": ["link:noise"]})
        self.assertEqual(book.downstream(PRE)["links"], ["link:noise"])

    def test_same_title_is_not_the_same_work(self) -> None:
        book = Catalogue(payload([version(PRE), version("version:twin", "work:twin")]))
        self.assertEqual(book.related(PRE), [])

    def test_reviewed_status_must_be_shown(self) -> None:
        for change in ({"venue": None}, {"review_statement": None}):
            self.refused("review_not_shown", Catalogue, payload([journal(**change)]))

    def test_references_resolve(self) -> None:
        two = [version(PRE), version(PRE)]
        self.refused("duplicate_id", Catalogue, payload(two))
        self.refused("unknown_work", Catalogue, payload(works=[]))
        self.refused("unknown_version", Catalogue, payload(links=[link(version="version:none")]))
        self.refused("unknown_result", Catalogue, payload(links=[link(result="none")]))
        self.refused("unknown_version", Catalogue, payload(studies=[study()]))
        self.refused("unknown_result", Catalogue, payload(notices=[notice(results=("none",))]))
        self.refused("unknown_version", Catalogue, payload([follow_up()]))
        broken = version(PRE)
        broken["results"][0]["assumptions"] = ["none"]
        self.refused("unknown_assumption", Catalogue, payload([broken]))

    def test_unknown_class_is_refused(self) -> None:
        self.refused("schema_violation", Catalogue, payload([version(PRE, source_class="reviewed_preprint")]))


class StandingTest(ContractTest):
    def test_withdrawn_paper_invalidates_downstream_support(self) -> None:
        versions = [version(PRE), follow_up()]
        links = [link(), link("link:twice", version="version:follow-up", result="twice", comparisons=[])]
        self.assertEqual(reasons(payload(versions, links=links), "link:twice"), ())
        for kind in ("retraction", "withdrawal"):
            body = payload(versions, links=links, notices=[notice(kind)])
            self.assertEqual(reasons(body), ("source_withdrawn",))
            self.assertEqual(reasons(body, "link:twice"), ("relies_on_withdrawn",))
            self.assertEqual(Catalogue(body).downstream(PRE),
                             {"versions": ["version:follow-up"], "links": ["link:noise", "link:twice"]})

    def test_withdrawn_sibling_raises_a_question(self) -> None:
        body = payload([version(PRE), journal()], links=[link()], notices=[notice(target="version:journal")])
        self.assertEqual(reasons(body), ("related_version_withdrawn",))

    def test_a_mention_does_not_inherit(self) -> None:
        cites = [{"version": PRE, "result": "bound", "use": "mentions"}]
        body = payload([version(PRE), follow_up(cites=cites)], notices=[notice()])
        self.assertEqual(standing(Catalogue(body), "version:follow-up", "twice"), [])

    def test_citation_cycle_ends(self) -> None:
        back = [{"version": "version:follow-up", "result": "twice", "use": "relies_on"}]
        body = payload([version(PRE, cites=back), follow_up()], notices=[notice()])
        self.assertEqual(standing(Catalogue(body), PRE, "bound"), ["source_withdrawn"])
        self.assertEqual(Catalogue(body).downstream(PRE)["versions"], ["version:follow-up"])

    def test_notice_scope(self) -> None:
        extra = {"id": "other", "text": "Something else.", "at": lit.at(), "assumptions": []}
        item = version(PRE)
        item["results"].append(extra)
        body = payload([item], notices=[notice("correction", results=("other",))])
        self.assertEqual(standing(Catalogue(body), PRE, "bound"), [])
        self.assertEqual(standing(Catalogue(body), PRE, "other"), ["source_corrected"])
        body = payload(notices=[notice("expression_of_concern")])
        self.assertEqual(standing(Catalogue(body), PRE, "bound"), ["source_contested"])

    def test_revised_assumption_or_result(self) -> None:
        for change in ("assumption", "result", "dropped"):
            later = copy(journal())
            if change == "assumption":
                later["assumptions"][0]["text"] = "Noise is a discrete Gaussian."
            elif change == "result":
                later["results"][0]["text"] = "The output leaks at most 3e."
            else:
                later["results"] = []
            book = Catalogue(payload([version(PRE), later], links=[link()]))
            self.assertEqual(standing(book, PRE, "bound"), ["source_revised"], change)
            if later["results"]:  # The later version is not blamed for the earlier one.
                self.assertEqual(standing(book, "version:journal", "bound"), [])

    def test_revision_reaches_papers_that_rely_on_it(self) -> None:
        later = copy(journal())
        later["assumptions"][0]["text"] = "Noise is a discrete Gaussian."
        book = Catalogue(payload([version(PRE), later, follow_up()]))
        self.assertEqual(standing(book, "version:follow-up", "twice"), ["relies_on_revised"])

    def test_replication_must_be_independent(self) -> None:
        def state(report: Any, *studies: Any, **more: Any) -> str:
            book = Catalogue(payload([version(PRE), report], studies=list(studies), **more))
            return replication(book, PRE, "bound")["replication"]

        self.assertEqual(state(rerun()), "none")
        self.assertEqual(state(rerun(), study()), "confirmed")
        self.assertEqual(state(rerun(authors=[lit.person("ada  EXAMPLE", "Elsewhere")]), study()), "not_independent")
        self.assertEqual(state(rerun(authors=[lit.person("Cy Test", "lab north")]), study()), "not_independent")
        self.assertEqual(state(rerun(), study(), study("study:2", outcome="failed")), "mixed")
        self.assertEqual(state(rerun(), study(kind="reproduction")), "none")
        self.assertEqual(state(rerun(), study(), notices=[notice(target="version:rerun")]), "not_independent")
        self.assertEqual(state(rerun(), study(), notices=[notice()]), "confirmed")

    def test_failed_replication_counts_against(self) -> None:
        body = payload([version(PRE), rerun()], studies=[study(outcome="failed")], links=[link()])
        self.assertEqual(reasons(body), ("replication_failed",))
        body["studies"][0]["kind"] = "reproduction"
        self.assertEqual(reasons(body), ("reproduction_failed",))

    def test_failed_replication_reaches_what_relies_on_it(self) -> None:
        links = [link("link:twice", version="version:follow-up", result="twice", comparisons=[])]
        for kind in ("replication", "reproduction"):
            for outcome in ("failed", "confirmed"):
                body = payload([version(PRE), follow_up(), rerun()], links=links, studies=[study(kind=kind, outcome=outcome)])
                wanted = (f"relies_on_failed_{kind}",) if outcome == "failed" else ()
                self.assertEqual(reasons(body, "link:twice"), wanted)

    def test_downstream_names_everything_a_notice_changes(self) -> None:
        cited = [{"version": "version:journal", "result": "bound", "use": "relies_on"}]
        versions = [
            version(PRE), journal(), follow_up(), rerun(), version("version:third", "work:third", cites=cited),
            version("version:apart", "work:apart"),
        ]
        links = [link(f"link:{item['id'][8:]}", version=item["id"], result=item["results"][0]["id"], comparisons=[])
                 for item in versions]
        for outcome in ("failed", "confirmed"):
            clean = Catalogue(payload(versions, links=links, studies=[study(outcome=outcome)]))
            for target in clean.versions:
                for kind in ("retraction", "correction", "expression_of_concern"):
                    book = Catalogue(payload(versions, links=links, studies=[study(outcome=outcome)],
                                             notices=[notice(kind, target)]))
                    found = clean.downstream(target)
                    for item in links:
                        if standing(book, item["version"], item["result"]) != standing(
                            clean, item["version"], item["result"]
                        ):
                            self.assertIn(item["id"], found["links"], (target, kind))
                            self.assertIn(item["version"], [*found["versions"], target])
                    self.assertNotIn("version:apart", set(found["versions"]) - {target})


class TransferTest(ContractTest):
    def test_every_assumption_matched(self) -> None:
        found = compare(Catalogue(payload(links=[link()])), "link:noise", lit.read)
        self.assertTrue(found.transferable)
        self.assertEqual([row["status"] for row in found.rows], ["matched", "matched"])

    def test_unsupported_transfer(self) -> None:
        self.assertEqual(reasons(lit.unsupported()), ("assumption_unknown", "assumption_violated"))

    def test_title_match_establishes_nothing(self) -> None:
        for how in ("title_match", "citation"):
            self.assertEqual(reasons(payload(links=[link(found_by=how)])), ("no_implementation_evidence",))
        self.assertIn("assumption_unknown", reasons(lit.unsupported(), "link:title"))

    def test_uncompared_assumption_is_unknown(self) -> None:
        self.assertEqual(reasons(payload(links=[link(comparisons=[check("one_query")])])), ("assumption_unknown",))
        self.assertEqual(reasons(payload([version(PRE, assumptions_complete=False)], links=[link()])),
                         ("assumptions_unlisted",))

    def test_agreement_needs_a_real_place(self) -> None:
        bad = (None, place(blob="0" * 40), place(last=99), place(path="src/retry.rs", commit="d" * 40))
        for evidence in bad:
            body = payload(links=[link(comparisons=[check("one_query"), check("real_noise", evidence=evidence)])])
            self.assertEqual(reasons(body), ("assumption_unknown",))

    def test_code_moved_on(self) -> None:
        self.assertEqual(reasons(payload(links=[link(implementation=place(blob="0" * 40))])), ("location_changed",))
        self.assertEqual(reasons(payload(links=[link(implementation=place(last=9))])), ("location_missing",))
        self.assertEqual(reasons(payload(links=[link(implementation=place(first=3, last=2))])), ("location_missing",))

    def test_vendor_claim(self) -> None:
        self.assertEqual(reasons(payload([version(PRE, source_class="vendor_claim")], links=[link()])),
                         ("vendor_claim_only",))

    def test_bad_comparisons(self) -> None:
        for checks in ([check("none")], [check("one_query"), check("one_query")]):
            self.refused("unknown_assumption", reasons, payload(links=[link(comparisons=checks)]))
        self.refused("unknown_link", reasons, payload())

    def test_decision_is_never_a_pass(self) -> None:
        body = payload(links=[link()])
        record = decide(Catalogue(body), "link:noise", lit.read, record=lit.sealed(body), now=T1,
                        actor=ACTOR, policy_epoch=0)
        self.assertTrue(record["payload"]["transferable"])
        self.assertEqual(record["payload"]["rights"], "NOT_VERIFIED")
        self.assertEqual(record["envelope"]["decision"]["outcome"], "NO_DECISION")
        self.assertEqual(record["envelope"]["decision"]["reasons"], ["review_missing"])
        self.refused("catalogue_mismatch", decide, Catalogue(body), "link:noise", lit.read,
                     record=lit.sealed(lit.unsupported()), now=T1, actor=ACTOR, policy_epoch=0)

    def test_checklist_in_the_guide_is_current(self) -> None:
        from pathlib import Path

        body = lit.unsupported()
        record = decide(Catalogue(body), "link:noise", lit.read, record=lit.sealed(body), now=T1,
                        actor=ACTOR, policy_epoch=0)
        guide = Path(__file__).parent.parent / "docs/research/literature/README.md"
        self.assertIn(checklist(record), guide.read_text())

    def test_checklist_text_cannot_break_out(self) -> None:
        body = payload(links=[link(comparisons=[check("one_query", note="ok | <b>x</b> [y](z)\n# done")])])
        record = decide(Catalogue(body), "link:noise", lit.read, record=lit.sealed(body), now=T1,
                        actor=ACTOR, policy_epoch=0)
        line = next(row for row in checklist(record).splitlines() if "ok" in row)
        self.assertIn("ok \\| \\<b\\>x\\</b\\> \\[y\\](z) \\# done |", line)


def measured(quantity: str, relation: str, *values: str) -> dict[str, Any]:
    return {"quantity": quantity, "relation": relation, "values": list(values)}


def assumes(*conditions: dict[str, Any], **more: Any) -> dict[str, Any]:
    """Fields of a version whose only result needs every condition."""
    names = [f"c{n}" for n in range(len(conditions))]
    return {
        "assumptions": [{"id": name, "text": f"Condition {name}.", "at": at(), "condition": item}
                        for name, item in zip(names, conditions, strict=True)],
        "results": [{"id": "bound", "text": "The output leaks at most e.", "at": at("3"), "assumptions": names}],
        **more,
    }


def new(items: list[Any], **more: Any) -> dict[str, Any]:
    return payload(items, schema_version="1.1.0", **more)


class ScopeTest(ContractTest):
    def status(self, condition: dict[str, Any], stated: str = "matched", **observed: str) -> str:
        body = new([version(PRE, **assumes(condition))],
                   links=[link(comparisons=[check("c0", stated, **observed)])])
        return str(compare(Catalogue(body), "link:noise", lit.read).rows[0]["status"])

    def test_observed_value_decides(self) -> None:
        kinds = measured("noise_kind", "one_of", "discrete", "integer")
        self.assertEqual(self.status(kinds, observed="integer"), "matched")
        self.assertEqual(self.status(kinds, observed="real"), "violated")
        least, most = measured("clients", "at_least", "3"), measured("epsilon", "at_most", "1/10")
        for value, status in (("3", "matched"), ("2", "violated"), ("many", "violated"), ("1e9", "violated")):
            self.assertEqual(self.status(least, observed=value), status, value)
        for value, status in (("0.1", "matched"), ("0.10000000000000000001", "violated"), ("1/0", "violated")):
            self.assertEqual(self.status(most, observed=value), status, value)

    def test_a_value_never_upgrades_a_doubt(self) -> None:
        least = measured("clients", "at_least", "3")
        self.assertEqual(self.status(least), "unknown")
        for stated in ("unknown", "violated"):
            self.assertEqual(self.status(least, stated, observed="5"), stated)
        self.assertEqual(self.status(least, "unknown", observed="1"), "violated")

    def test_bad_conditions(self) -> None:
        for bad in (measured("n", "at_least", "many"), measured("n", "at_most", "1", "2")):
            self.refused("invalid_condition", Catalogue, new([version(PRE, **assumes(bad))]))

    def test_old_payloads_cannot_use_new_fields(self) -> None:
        body = payload([version(PRE, **assumes(measured("n", "at_least", "3")))])
        self.refused("unknown_field", Catalogue, body)
        self.refused("schema_violation", Catalogue, {**payload(), "schema_version": "1.2.0"})


class DisputeTest(ContractTest):
    CITE = [{"version": PRE, "result": "bound", "use": "disputes"}]

    def book(self, ours: Any = (), theirs: Any = (), **more: Any) -> Catalogue:
        other = version("version:against", "work:against", **{
            **assumes(*theirs), "authors": lit.OUTSIDE, "cites": self.CITE})
        return Catalogue(new([version(PRE, **assumes(*ours)), other, follow_up()], **more))

    def test_a_dispute_counts_unless_shown_separate(self) -> None:
        few, many = measured("clients", "at_most", "10"), measured("clients", "at_least", "11")
        for ours, theirs, scope, reasons in (
            ((), (), "unknown", ["result_disputed"]),
            ((few,), (), "unknown", ["result_disputed"]),
            ((few,), (few,), "shared", ["result_disputed"]),
            ((few,), (measured("clients", "one_of", "10", "20"),), "shared", ["result_disputed"]),
            ((few,), (many,), "separate", []),
            ((few,), (measured("clients", "one_of", "20"),), "separate", []),
        ):
            book = self.book(ours, theirs)
            self.assertEqual(book.disputes(PRE, "bound"),
                             [{"by": "version:against", "standing": True, "scope": scope}])
            self.assertEqual(standing(book, PRE, "bound"), reasons)
        self.assertEqual(standing(self.book(), "version:follow-up", "twice"), ["relies_on_disputed"])

    def test_withdrawn_dispute_no_longer_counts(self) -> None:
        book = self.book(notices=[notice(target="version:against")])
        self.assertEqual(standing(book, PRE, "bound"), [])
        self.assertFalse(book.disputes(PRE, "bound")[0]["standing"])  # Still on record.
        self.assertIn(PRE, self.book().downstream("version:against")["versions"])

    def test_superseded(self) -> None:
        moved = {**notice("superseded"), "superseded_by": "version:against"}
        book = self.book(notices=[moved])
        self.assertIn("source_superseded", standing(book, PRE, "bound"))
        self.assertIn("relies_on_superseded", standing(book, "version:follow-up", "twice"))
        for bad in (notice("superseded"), {**notice(), "superseded_by": "version:against"},
                    {**moved, "superseded_by": PRE}):
            self.refused("replacement_mismatch", self.book, notices=[bad])
        self.refused("unknown_version", self.book, notices=[{**moved, "superseded_by": "version:none"}])


class CitationTest(ContractTest):
    def problems(self, *items: Any, **more: Any) -> list[str]:
        rows = check_citations(Catalogue(new(list(items), **more)))
        return [problem for row in rows for problem in row["problems"]]

    def test_sound_citation(self) -> None:
        cited = version(PRE)
        self.assertEqual(self.problems(cited, follow_up(assumptions=cited["assumptions"], date="2030")), [])

    def test_dropped_assumption(self) -> None:
        self.assertEqual(self.problems(version(PRE), follow_up()), ["assumption_not_carried"])
        same = assumes(measured("clients", "at_least", "3"))
        reworded = copy(same["assumptions"])
        reworded[0]["text"] = "Three clients or more."
        self.assertEqual(self.problems(version(PRE, **same), follow_up(assumptions=reworded)), [])
        reworded[0]["condition"]["values"] = ["2"]
        self.assertEqual(self.problems(version(PRE, **same), follow_up(assumptions=reworded)), ["assumption_not_carried"])

    def test_dates(self) -> None:
        cited = version(PRE)
        def citing(date: str) -> Any:
            return follow_up(assumptions=cited["assumptions"], date=date)
        self.assertEqual(self.problems(cited, citing("2028")), ["cites_a_later_version"])
        self.assertEqual(self.problems(cited, citing("2029")), [])  # The month is unknown.
        pulled = [notice()]
        self.assertEqual(self.problems(cited, citing("2030"), notices=pulled), ["relied_on_after_retraction"])
        self.assertEqual(self.problems(cited, citing("2029-11"), notices=pulled), [])
        self.assertEqual(self.problems(cited, journal(), citing("2030")), ["newer_version_existed"])

    def test_no_location_and_self(self) -> None:
        cited = version(PRE)
        cited["results"][0]["at"] = {"section": None, "page": None, "label": None}
        self.assertEqual(self.problems(cited, follow_up(assumptions=cited["assumptions"])), ["location_not_given"])
        loop = version(PRE, cites=[{"version": PRE, "result": "bound", "use": "relies_on"}])
        self.assertEqual(self.problems(loop), ["relies_on_itself"])


class KindTest(ContractTest):
    """Proved, measured, repeated and asserted are four different things."""

    def one(self, field: str, body: Any, **more: Any) -> Any:
        for item in body["versions"]:
            if item["id"] == f"version:{field}":
                item.update({key: value for key, value in more.items() if key != "nature"})
                if "nature" in more:
                    item["results"][0]["nature"] = more["nature"]
        return body

    def test_each_field_is_listed_with_what_was_done(self) -> None:
        found = survey(Catalogue(landscape()))
        self.assertEqual({row["field"]: (row["shown"], row["standing"]) for row in found["results"]}, {
            "federated_learning": ("measured", []),
            "zero_knowledge_proofs": ("proved_on_paper", []),
            "secure_aggregation": ("proved_on_paper", ["relies_on_unshown"]),
            "privacy_accounting": ("proved_on_paper", ["relies_on_unshown"]),
            "cryptographic_assumptions": ("conjectured", ["result_only_conjectured"]),
            "formal_verification": ("proved_by_machine", ["proof_artifact_missing"]),
            "reproducible_experiments": ("measured", ["measurement_not_repeated"]),
            "other": ("asserted", ["result_only_asserted"]),
        })
        self.assertEqual({row["field"] for row in found["results"] if row["repeated"]["replication"] == "confirmed"},
                         {"federated_learning"})
        self.assertEqual([(row["fields"], row["field"], row["standing"]) for row in found["bridges"]], [
            (["privacy_accounting"], "secure_aggregation", ["relies_on_unshown"]),
            (["secure_aggregation"], "cryptographic_assumptions", ["result_only_conjectured"]),
        ])

    def test_pinned_lookup_keeps_reported_evidence_and_withdrawal_separate(self) -> None:
        body = lit.pinned_study()
        version = body["versions"][0]
        field = version["results"][0]["field"]
        body["notices"] = [notice("withdrawal", version["id"])]
        record = sealed(body)
        allowed = frozenset({version["id"]})
        [found] = find_results(record, field, versions=allowed)
        self.assertEqual((found["catalogue"], found["artifact"], found["at"]),
                         (record["envelope"]["digest"], version["artifact_digest"], version["results"][0]["at"]))
        self.assertEqual(found["reported_nature"], version["results"][0]["nature"])
        self.assertIn("source_withdrawn", found["standing"])
        self.assertNotIn(version["results"][0]["text"], str(found))
        self.assertEqual(find_results(record, field, versions=frozenset()), [])
        self.assertEqual(find_results(record, "other", versions=allowed), [])
        changed = copy(record)
        changed["payload"]["versions"][0]["artifact_digest"] = None
        self.refused("digest_mismatch", find_results, changed, field, versions=allowed)

    def test_lookup_reports_missing_pin_and_location(self) -> None:
        body = landscape()
        key = "version:formal_verification"
        version = next(item for item in body["versions"] if item["id"] == key)
        version["results"][0]["at"] = {"section": None, "page": None, "label": None}
        [found] = find_results(sealed(body), "formal_verification", versions=frozenset({key}))
        self.assertEqual(found["standing"], ["edition_not_pinned", "location_not_given", "proof_artifact_missing"])

    def test_scoped_coverage_exposes_counts_and_missing_fields_only(self) -> None:
        body = lit.pinned_study()
        original, _ = body["versions"]
        record = sealed(body)
        definitions = ["reproducible_experiments", "rust_systems"]
        result = coverage(record, definitions, versions=frozenset({original["id"]}))
        rows = {row["field"]: row for row in result["fields"]}
        self.assertEqual(rows["reproducible_experiments"]["results"], 1)
        self.assertEqual(rows["reproducible_experiments"]["replication_reported"], 1)
        self.assertEqual(rows["rust_systems"]["status"], "not_observed")
        for item in body["versions"]:
            self.assertNotIn(item["id"], str(result))
            self.assertNotIn(item["results"][0]["text"], str(result))
        self.assertEqual(coverage(record, list(reversed(definitions)), versions=frozenset({original["id"]})), result)
        self.refused("invalid_coverage_fields", coverage, record, definitions * 2, versions=frozenset())
        legacy = coverage(sealed(payload()), ["rust_systems"], versions=frozenset({PRE}))
        self.assertEqual(legacy["unclassified_results"], 1)

    def test_typed_scientific_anchors_are_bound_to_the_exact_edition(self) -> None:
        for field, kind in (("mathematics", "equation"), ("distributed_computing", "algorithm"),
                            ("rust_systems", "algorithm")):
            with self.subTest(field=field):
                body = lit.pinned_study()
                body["schema_version"] = "1.4.0"
                item = body["versions"][0]["results"][0]
                item.update(field=field, at={"section": "2", "page": 3, "label": "4", "anchor_kind": kind})
                record = sealed(body)
                [result] = find_results(record, field, versions=frozenset({PRE}))
                self.assertEqual(result["at"], item["at"])
                self.assertEqual(result["repeated"]["replication"], "confirmed")
                transfer = decide(Catalogue(body), "link:noise", lit.read, record=record, now=T1, actor=ACTOR,
                                  policy_epoch=0)
                self.assertEqual((transfer["payload"]["schema_version"], transfer["payload"]["field"]), ("1.3.0", field))
                item["at"]["label"] = None
                self.refused("schema_violation", sealed, body)

    def test_new_research_fields_are_distinct_and_survive_transfer(self) -> None:
        for field in ("multiparty_computation", "commitments", "machine_learning"):
            with self.subTest(field=field):
                body = lit.pinned_study()
                body["versions"][0]["results"][0]["field"] = field
                record = sealed(body)
                [found] = find_results(record, field, versions=frozenset({PRE}))
                self.assertEqual(found["version"], PRE)
                transfer = decide(Catalogue(body), "link:noise", lit.read, record=record, now=T1, actor=ACTOR,
                                  policy_epoch=0)
                self.assertEqual(transfer["payload"]["field"], field)
                self.assertEqual(transfer["envelope"]["decision"]["outcome"], "NO_DECISION")

    def test_generated_explanation_proves_nothing(self) -> None:
        """Not even when somebody recorded its result as a checked theorem."""
        body = self.one("zero_knowledge_proofs", landscape(), source_class="generated_explanation",
                        nature="machine_checked_theorem", artifact_digest="sha256:" + "a" * 64)
        body["versions"].append(follow_up(
            assumptions=[], results=[], cites=[
                {"version": "version:zero_knowledge_proofs", "result": "main", "use": "relies_on"}]))
        body["works"].append({"id": "work:follow-up", "note": None})
        body["links"] = [link(version="version:zero_knowledge_proofs", result="main", comparisons=[])]
        catalogue = Catalogue(body)
        [row] = [row for row in survey(catalogue)["results"] if row["field"] == "zero_knowledge_proofs"]
        self.assertEqual((row["shown"], row["standing"]), ("explained_by_a_generator", ["generated_explanation_only"]))
        found = compare(catalogue, "link:noise", read)
        self.assertEqual((found.transferable, found.reasons), (False, ("generated_explanation_only",)))
        problems = [row for row in check_citations(catalogue) if row["citing"] == "version:follow-up"]
        self.assertEqual(problems[0]["problems"], ["relies_on_generated_explanation"])

    def test_machine_checked_with_its_artifact(self) -> None:
        body = self.one("formal_verification", landscape(), artifact_digest="sha256:" + "a" * 64)
        self.assertEqual(standing(Catalogue(body), "version:formal_verification", "main"), [])

    def test_a_rerun_by_the_same_people_does_not_count(self) -> None:
        body = self.one("rerun", landscape(), authors=ORIGINAL)
        self.assertEqual(standing(Catalogue(body), "version:federated_learning", "main"), ["measurement_not_repeated"])

    def test_decision_says_which_kind(self) -> None:
        body = landscape() | {"links": [link(version="version:reproducible_experiments", result="main", comparisons=[])]}
        record = decide(Catalogue(body), "link:noise", read, record=sealed(body), now=T1, actor=ACTOR, policy_epoch=0)
        self.assertEqual((record["payload"]["schema_version"], record["payload"]["nature"]), ("1.1.0", "measurement"))
        self.assertEqual(record["envelope"]["decision"]["reasons"], ["measurement_not_repeated"])
        self.assertIn("measurement, reproducible_experiments", checklist(record))

    def test_later_version_that_only_asserts_it(self) -> None:
        body = landscape()
        later = copy(body["versions"][1]) | {"id": "version:later", "sequence": 2}
        later["results"][0]["nature"] = "assertion"
        body["versions"].append(later)
        self.assertEqual(standing(Catalogue(body), "version:zero_knowledge_proofs", "main"), ["source_revised"])

    def test_older_catalogues(self) -> None:
        self.refused("nature_not_recorded", survey, Catalogue(payload()))
        body = landscape()
        self.refused("unknown_field", Catalogue, body | {"schema_version": "1.1.0"})
        self.refused("schema_violation", Catalogue, body | {"schema_version": "1.3.0"})


class RightsTest(ContractTest):
    def test_public_access_gives_no_rights(self) -> None:
        world = RightsWorld()
        self.addCleanup(world.close)
        source = world.source(b"paper text")
        book = Catalogue(payload([version(PRE, identity=subject(source), access="public",
                                          artifact_digest=sha256(b"paper text"))]))

        def use(decision: Any, operation: str = "retrieval", used: Catalogue = book) -> None:
            with reading(used, PRE, world.engine, decision, principal=READER, operation=operation, now=T1):
                pass

        self.refused("rights_unknown", use, None)
        self.refused("decision_denied", use, world.engine.decide(world.ask(source), T1))
        grant = world.grant(source)
        allowed = world.engine.decide(world.ask(source), T1)
        use(allowed)
        self.refused("operation_mismatch", use, allowed, "rag")
        self.refused("rights_unknown", use, allowed, "retrieval", Catalogue(payload()))
        world.withdraw(source, grant)
        self.refused("rights_withdrawn", use, allowed)


class PinnedStudyEvidence(ContractTest):
    def test_exact_study_and_failed_outcome_stay_visible(self) -> None:
        body = lit.pinned_study()
        self.assertEqual(replication(Catalogue(body), PRE, "bound")["replication"], "confirmed")
        body["studies"][0]["outcome"] = "failed"
        self.assertEqual(replication(Catalogue(body), PRE, "bound")["replication"], "failed")
        self.assertEqual(standing(Catalogue(body), PRE, "bound"),
                         ["measurement_not_repeated", "replication_failed"])

    def test_ineligible_reports_are_retained_without_replication_credit(self) -> None:
        edits = {
            "changed_report": lambda b: b["versions"][1].update(artifact_digest=sha256(b"new report")),
            "changed_original": lambda b: b["versions"][0].update(artifact_digest=sha256(b"new original")),
            "same_artifact": lambda b: (
                b["versions"][1].update(artifact_digest=b["versions"][0]["artifact_digest"]),
                b["studies"][0].update(report_artifact=b["versions"][0]["artifact_digest"]),
            ),
            "generated": lambda b: b["versions"][1].update(source_class="generated_explanation"),
            "technical_specification": lambda b: b["versions"][1].update(source_class="technical_specification"),
            "vendor": lambda b: b["versions"][1].update(source_class="vendor_claim"),
            "assertion": lambda b: b["versions"][1]["results"][0].update(nature="assertion"),
            "earlier": lambda b: b["versions"][1].update(date="2028"),
            "result_corrected": lambda b: b["notices"].append(
                notice("correction", "version:rerun", results=("bound",))),
            "result_withdrawn": lambda b: b["notices"].append(
                notice("withdrawal", "version:rerun", results=("bound",))),
            "different_conditions": lambda b: b["versions"][1]["assumptions"][0].update(
                condition={"quantity": "sample_count", "relation": "at_least", "values": ["20"]}),
        }
        for label, change in edits.items():
            body = lit.pinned_study()
            change(body)
            with self.subTest(label=label):
                catalogue = Catalogue(body)
                self.assertIn("study:1", catalogue.studies)
                self.assertEqual(replication(catalogue, PRE, "bound")["replication"], "unavailable")
                self.assertIn("measurement_not_repeated", standing(catalogue, PRE, "bound"))

    def test_report_notice_on_another_result_does_not_remove_evidence(self) -> None:
        body = lit.pinned_study()
        other = body["versions"][1]["results"][0] | {"id": "other"}
        body["versions"][1]["results"].append(other)
        body["notices"] = [notice("correction", "version:rerun", results=("other",))]
        self.assertEqual(replication(Catalogue(body), PRE, "bound")["replication"], "confirmed")

    def test_report_result_must_exist(self) -> None:
        body = lit.pinned_study()
        body["studies"][0]["reported_result"] = "wrong"
        self.refused("unknown_result", Catalogue, body)

    def test_technical_specification_is_distinct_and_pinned(self) -> None:
        body = lit.pinned_study()
        body["studies"] = []
        body["versions"][0]["source_class"] = "technical_specification"
        body["versions"][0]["results"][0]["nature"] = "definition"
        catalogue = Catalogue(body)
        self.assertEqual(next(row for row in survey(catalogue)["results"] if row["version"] == PRE)["shown"],
                         "defined")
        decision = decide(catalogue, "link:noise", lit.read, record=sealed(body), now=T1, actor=ACTOR,
                          policy_epoch=0)
        self.assertEqual((decision["payload"]["source_class"], decision["envelope"]["decision"]["outcome"]),
                         ("technical_specification", "NO_DECISION"))
        body["versions"][0]["artifact_digest"] = None
        self.refused("edition_not_pinned", Catalogue, body)

    def test_generated_dispute_and_replication_have_no_evidential_standing(self) -> None:
        body = lit.pinned_study()
        report = body["versions"][1]
        report["source_class"] = "generated_explanation"
        report["cites"] = [{"version": PRE, "result": "bound", "use": "disputes"}]
        book = Catalogue(body)
        self.assertNotIn("result_disputed", standing(book, PRE, "bound"))
        self.assertEqual(book.disputes(PRE, "bound"), [])
        self.assertEqual(book.versions[report["id"]]["cites"], report["cites"])
        self.assertEqual(replication(book, PRE, "bound")["replication"], "unavailable")

    def test_structured_condition_change_is_an_edition_change(self) -> None:
        body = lit.pinned_study()
        original = body["versions"][0]
        original["assumptions"][0]["condition"] = {
            "quantity": "sample_count", "relation": "at_least", "values": ["10"],
        }
        later = copy(original)
        later.update(id="version:second-edition", sequence=2, date="2029-11")
        later["assumptions"][0]["condition"]["values"] = ["20"]
        body["versions"].append(later)
        self.assertIn("source_revised", standing(Catalogue(body), PRE, "bound"))

    def test_transfer_refuses_a_tampered_catalogue_envelope(self) -> None:
        body = lit.pinned_study()
        record = sealed(body)
        record["envelope"]["digest"] = sha256(b"changed")
        self.refused("digest_mismatch", decide, Catalogue(body), "link:noise", lit.read, record=record, now=T1,
                     actor=ACTOR, policy_epoch=0)
