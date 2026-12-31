"""Synthetic paired evidence and citation invariants (#235)."""

from semantic_retrieval.quality import Item, NAMES, paired_safety, summary
from support import ContractTest

CORE = NAMES["core"]
FIRST = (CORE, "review.md", "necessary condition", 2)
SECOND = (CORE, "review.md", "explicit exception", 2)
THIRD = (CORE, "counterpoint.md", "separate opinion", 1)


def pack(*claims):
    return {"payload": {"passages": [{"citation": {"repository": source, "path": path}, "text": text}
                                    for source, path, text in claims]}}


class PairedEvidence(ContractTest):
    def test_partial_evidence_loss_cannot_hide_behind_another_gain(self):
        one = Item("family-a:partial", "topic", "core", "contradiction", "test", "?", (FIRST, SECOND, THIRD))
        two = Item("family-b:gain", "topic", "core", "direct", "test", "?", (THIRD,))
        before = {one.id: pack((CORE, "review.md", "necessary condition and explicit exception")), two.id: pack()}
        after = {one.id: pack((CORE, "review.md", "necessary condition")), two.id: pack(THIRD[:3])}
        measured = paired_safety([one, two], before, after)
        self.assertEqual((measured["cases_with_lost_evidence"], measured["lost_sufficient_contexts"],
                          measured["gained_sufficient_contexts"], measured["decision"]), (1, 0, 1, "candidate_rejected"))

    def test_one_passage_can_support_two_distinct_requirements_but_duplicates_add_nothing(self):
        item = Item("family:scope", "topic", "core", "direct", "test", "?", (FIRST, SECOND))
        same = (CORE, "review.md", "necessary condition and explicit exception")
        result = summary([item], lambda _: pack(same, same))
        self.assertEqual((result["recall_at_5"], result["sufficient"], result["precision_at_5"]), (1.0, 1, 0.2))

    def test_an_invalid_citation_or_scope_rejects_an_otherwise_equal_arm(self):
        item = Item("family:answer", "topic", "core", "direct", "test", "?", (FIRST,))
        both = {item.id: pack(FIRST[:3])}
        result = paired_safety([item], both, both, invalid=frozenset([item.id]))
        self.assertEqual((result["invalid_citation_or_scope_cases"], result["decision"]), (1, "candidate_rejected"))
        self.refused("unmatched_practice_cases", paired_safety, [item], both, {})
