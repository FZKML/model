"""Labels that follow data. Combining data can only make a label stricter."""

from dataclasses import dataclass

from fzkml_common import ContractError

CLASSES = ("public", "internal", "confidential", "restricted")


@dataclass(frozen=True)
class Label:
    data_class: str = "restricted"
    trusted: bool = False

    def __post_init__(self) -> None:
        if self.data_class not in CLASSES:
            raise ContractError("unknown_data_class")


def join(*labels: Label) -> Label:
    """Label for anything derived from all inputs. No inputs gives the strictest label."""
    if not labels:
        return Label()
    return Label(
        max((label.data_class for label in labels), key=CLASSES.index),
        all(label.trusted for label in labels),
    )
