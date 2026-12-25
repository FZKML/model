"""Literature: versions, notices, replication, assumptions and rights."""

from typing import Any

import literature_support as lit
from literature_support import check, follow_up, journal, link, notice, payload, place, rerun, study, version
from rights_support import READER, RightsWorld
from source_support import subject
from support import ACTOR, ContractTest, copy
from trust_support import T1

from fzkml_common import sha256
from literature import Catalogue, checklist, compare, decide, reading, replication, standing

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
