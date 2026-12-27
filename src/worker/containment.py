"""Whether a host is still the one that was measured, for one image and profile.

This approves nothing, and nothing calls it yet: the runner refuses every backend that is not a
mock. An independent acceptance of the host is still missing, see specs/worker/README.md.
"""

from collections.abc import Mapping
from typing import Any

from broker import Broker
from fzkml_common import ContractError, Record, verify

from .config import profiles

HOST = "worker.host"
_STRENGTH = ("mock", "container", "microvm", "physical")


def check_host(
    broker: Broker, host: Record, *, observed: Mapping[str, str], profile: str, image: str,
) -> dict[str, Any]:
    """Return the resource an independent review must name, or refuse this host for this use.

    ``observed`` is each component's digest as read from the host now, by something other than a worker.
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
    return {"id": host["envelope"]["subject"]["id"], "digest": host["envelope"]["digest"]}
