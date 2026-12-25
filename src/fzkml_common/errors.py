"""Stable failure codes shared by every module."""


class ContractError(ValueError):
    """A fail-closed rejection.

    ``code`` is part of the interface. ``detail`` names a location or a rule and
    must never carry rejected content, which may be private or hostile.
    """

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
