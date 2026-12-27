"""What a containment decision must say before a real worker may be used on a host.

Nothing calls this yet: the runner refuses every backend that is not a mock, whatever this
returns. It fixes the form of the decision, so that host selection (#22) has a target.
"""

from collections.abc import Mapping
from typing import Any

from broker import Broker
from fzkml_common import ContractError, Record, verify
from trust_boundary import Principal, verify_review

from .config import profiles

HOST = "worker.host"
ACCEPT = "accept_containment"
_STRENGTH = ("mock", "container", "microvm", "physical")


def check_containment(
    broker: Broker, host: Record, review: Any, *, observed: Mapping[str, str], profile: str, image: str,
    apart_from: tuple[Principal, ...], now: str,
) -> Principal:
    """Return the independent reviewer whose acceptance covers this host, image and profile today.

    ``observed`` is each component's digest as read from the host now, by something other than a
    worker. ``apart_from`` names whoever built the host, the backend or the image.
    """
    verify(host)
    if host["envelope"]["kind"] != HOST:
        raise ContractError("wrong_record_kind")
    stated = host["payload"]
    names = [item["name"] for item in stated["components"]]
    components = {item["name"]: item["digest"] for item in stated["components"]}
    if len(components) != len(names):
        raise ContractError("duplicate_name")
    wanted = profiles().get(profile)
    if wanted is None or profile not in stated["profiles"]:
        raise ContractError("unknown_profile")
    if stated["boundary"] == "mock" or (
        _STRENGTH.index(stated["boundary"]) < _STRENGTH.index(wanted["required_boundary"])
    ):
        raise ContractError("boundary_too_weak")
    if components.get("guest_image") != image:
        raise ContractError("image_mismatch")
    # An update of any part is a new host, however small it is.
    if dict(observed) != components:
        raise ContractError("host_changed")
    if any(broker.store.is_revoked(item) for item in (
        host["envelope"]["digest"], host["envelope"]["subject"]["id"], stated["measurements"], *components.values(),
    )):
        raise ContractError("revoked")
    if not apart_from:
        raise ContractError("reviewer_not_independent", "builders not named")
    return verify_review(
        broker.authority, review, action=ACCEPT,
        resource={"id": host["envelope"]["subject"]["id"], "digest": host["envelope"]["digest"]},
        apart_from=apart_from, now=now,
    )
