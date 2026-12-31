"""Current custody checks on synthetic artifacts."""

import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from fzkml_common import verify
from intake_support import CONTENT, FETCHER, IntakeWorld
from source_support import subject
from support import ContractTest, digest
from trust_support import T1

EXPIRY = "2030-01-01T00:02:00Z"


class Custody(ContractTest):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.world = IntakeWorld(directory)
        self.addCleanup(self.world.close)
        self.identity, self.acquisition = self.world.start(expires_at=EXPIRY)
        self.storage = self.world.rights("storage")[0]
        self.path = self.world.intake._path(self.acquisition)

    def verify_current(self, **changes):
        return self.world.intake.verify_custody(**{
            "acquisition": self.acquisition, "decision": self.storage, "identity": subject(self.identity),
            "artifact_digest": self.identity["payload"]["artifact"]["digest"], "now": T1, **changes,
        })

    def test_exact_verified_custody_is_stable_and_only_returns_evidence(self):
        world = self.world
        world.advance(self.acquisition, "verify")
        evidence = self.verify_current()
        verify(evidence)
        self.assertEqual(evidence, self.verify_current())
        self.assertFalse(evidence["payload"]["authorizes_use"])
        self.assertEqual(evidence["payload"]["size"], len(CONTENT))
        self.assertEqual(evidence["payload"]["requester"], FETCHER)
        self.assertEqual({row["role"] for row in evidence["envelope"]["inputs"]}, {"plan", "transition", "storage"})
        self.assertEqual(world.intake.state(self.acquisition), "VERIFIED")

    def test_quarantine_expiry_and_exact_pins(self):
        self.world.advance(self.acquisition, "fetch")
        self.refused("not_verified", self.verify_current)
        self.world.step("verify", self.acquisition)
        self.refused("artifact_mismatch", self.verify_current, artifact_digest=digest("f"))
        self.refused("artifact_mismatch", self.verify_current, identity="source:acquired_artifact:" + "f" * 64)
        self.refused("plan_expired", self.verify_current, decision=self.world.rights("storage", now=EXPIRY)[0], now=EXPIRY)

    def test_rights_and_rollback_are_checked_each_time(self):
        self.world.advance(self.acquisition, "verify")
        self.verify_current()
        self.refused("operation_mismatch", self.verify_current, decision=self.world.rights("retrieval")[0])
        self.world.intake.order(self.world.order(self.acquisition, "rollback"), T1)
        self.refused("not_verified", self.verify_current)

    def test_withdrawn_storage_right_precedes_file_checks(self):
        self.world.advance(self.acquisition, "verify")
        grant = self.world.store.records.history("rights.grant")[0]
        self.world.withdraw(self.identity, grant)
        self.path.unlink()
        self.refused("rights_withdrawn", self.verify_current)

    def test_substituted_and_aliased_bytes_cannot_pass_custody(self):
        self.world.advance(self.acquisition, "verify")
        self.path.unlink()
        self.path.write_bytes(b"x" * len(CONTENT))
        self.refused("artifact_mismatch", self.verify_current)
        elsewhere = self.path.parent.parent / "unrelated-fixture"
        elsewhere.write_bytes(CONTENT)
        for link in (os.symlink, os.link):
            with self.subTest(link=link.__name__):
                self.path.unlink()
                link(elsewhere, self.path)
                self.refused("bytes_missing", self.verify_current)
                self.assertEqual(elsewhere.read_bytes(), CONTENT)

    def test_custody_refuses_a_path_replaced_during_one_verification(self):
        self.world.advance(self.acquisition, "verify")
        substitute = self.path.with_name("synthetic-replacement")
        substitute.write_bytes(CONTENT)
        original_stat = os.stat

        def observe(path, *args, **kwargs):
            if path == self.path and kwargs.get("follow_symlinks") is False:
                substitute.replace(self.path)
            return original_stat(path, *args, **kwargs)

        with patch("intake.lifecycle.os.stat", side_effect=observe):
            self.refused("artifact_mismatch", self.verify_current)
        self.assertEqual(self.world.intake.state(self.acquisition), "VERIFIED")
        self.assertFalse(self.verify_current()["payload"]["authorizes_use"])
