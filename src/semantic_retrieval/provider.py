"""What an embedding model and a reranker must offer, and which of them may be used at all."""

import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any, Protocol

from fzkml_common import ContractError, canonical, sha256

ROLES = ("embedding", "reranking")
POOLING = ("none", "mean", "cls", "last_token")
LARGEST = 127
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")


@dataclass(frozen=True)
class Model:
    """Everything that changes what the model gives. Vectors of two models are never compared."""

    name: str
    role: str
    build: str
    """Build digest of the ``model.manifest`` (#11): weights, config, quantization and runtime."""
    tokenizer: str
    dimensions: int
    """Length of a vector. 0 for a reranker."""
    pooling: str = "none"
    query_prefix: str = ""
    passage_prefix: str = ""
    normalization: str = "none"
    """``l2``: every vector has a length of about 127."""
    quantization: str = "int8"
    placement: str = "local"
    synthetic: bool = True

    @property
    def digest(self) -> str:
        return sha256(canonical(self.described()))

    def described(self) -> dict[str, Any]:
        return asdict(self)


class Unavailable(Exception):
    """The model cannot be reached or loaded. Search goes on with words only, and says so."""


@dataclass(frozen=True)
class Answer:
    """What a provider returns, with the model that really ran."""

    model: str
    """``Model.digest``."""
    rows: Sequence[Any]


class Embedder(Protocol):
    @property
    def model(self) -> Model: ...

    def embed(self, texts: Sequence[str]) -> Answer:
        """One vector of whole numbers for each text. Prefixes are already in front."""


class Reranker(Protocol):
    @property
    def model(self) -> Model: ...

    def score(self, question: str, passages: Sequence[str]) -> Answer:
        """One whole number for each passage. Higher is better."""


def admit(model: Model, role: str) -> Model:
    """Refuse a model that may not run here. No approval for real models exists yet (#167)."""
    if model.role != role:
        raise ContractError("wrong_model_role")
    if model.placement != "local":
        raise ContractError("hosted_model_refused")
    if model.synthetic is not True:
        raise ContractError("model_not_authorized")
    if (
        not _NAME.match(model.name)
        or not _DIGEST.match(model.build)
        or not _DIGEST.match(model.tokenizer)
        or model.pooling not in POOLING
        or model.normalization not in ("none", "l2")
        or model.quantization != "int8"
        or type(model.dimensions) is not int
        or not (0 < model.dimensions <= 8192 if role == "embedding" else model.dimensions == 0)
        or max(len(model.query_prefix), len(model.passage_prefix)) > 1000
    ):
        raise ContractError("incomplete_model_identity")
    return model
