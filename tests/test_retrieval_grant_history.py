"""The grant-history measurement uses the real migration and query plans (#164)."""

from pathlib import Path
from tempfile import TemporaryDirectory

from policy_measure import drop_indexes, migrate
from rights_support import RightsWorld
from support import ContractTest


class GrantHistoryMeasurement(ContractTest):
    def test_migration_benchmark_preserves_order_for_grants_and_withdrawals(self):
        with TemporaryDirectory() as folder:
            path = Path(folder, "synthetic-grants.db")
            world = RightsWorld(store=str(path))
            try:
                identity = world.source()
                first = world.grant(identity)
                world.grant(world.source(b"different"), "second")
                world.withdraw(identity, first)
                drop_indexes(world.store.records)
            finally:
                world.close()
            first = migrate(path)
            repeated = migrate(path)
        self.assertIn("USE TEMP B-TREE FOR ORDER BY", first["scan_plan"])
        self.assertTrue(any("records_by_identity" in row for row in first["indexed_plan"]))
        self.assertEqual(first["grants"], 3)
        self.assertEqual(first["ordered_grant_bytes"], repeated["ordered_grant_bytes"])
        self.assertEqual(first["bytes_after"], repeated["bytes_after"])
