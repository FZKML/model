"""The real wire formats, answered from a script. For tests, before any server is allowed.

An ``OfflineProvider`` builds the exact request bytes that a real backend would get, and reads reply bytes
as if they came from it. It takes only a ``ScriptedTransport``, which cannot reach anything.
"""

from collections.abc import Callable, Iterable

from fzkml_common import ContractError

from .adapters import HttpProvider, HttpRequest, HttpResponse, TokenCounter
from .provider import Identity

Answer = HttpResponse | Exception | Callable[[HttpRequest], HttpResponse]


class ScriptedTransport:
    """Gives the next answer of its script for each request, and keeps what was sent."""

    def __init__(self, script: Iterable[Answer] = ()) -> None:
        self.script = list(script)
        self.sent: list[HttpRequest] = []

    def send(self, request: HttpRequest, step: Callable[[], None]) -> HttpResponse:
        self.sent.append(request)
        step()
        if not self.script:
            raise ContractError("network_disabled")
        answer = self.script.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, HttpResponse) else answer(request)


class OfflineProvider(HttpProvider):
    boundary = "mock"

    def __init__(self, identity: Identity, transport: ScriptedTransport, counter: TokenCounter | None = None) -> None:
        # A subclass could open a connection, so exactly this class.
        if type(transport) is not ScriptedTransport:
            raise ContractError("execution_disabled")
        super().__init__(identity, transport, counter)

    def _transport(self) -> ScriptedTransport:
        # Checked at every use, because an attribute can be replaced after the gateway accepted this provider.
        if type(self.transport) is not ScriptedTransport or self.transport is not self._route_transport:
            raise ContractError("network_disabled")
        return self.transport
