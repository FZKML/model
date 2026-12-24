"""Refuse files that could execute on load. Looks at names and headers only."""

import re

from fzkml_common import ContractError, loads

_UNSAFE_NAME = re.compile(
    r"(?i)\.(bin|ckpt|dill|h5|hdf5|joblib|keras|mar|npy|npz|pb|pickle|pkl|pt|pt2|pth|ptl|py|pyc|so|dll|dylib)(\.|\Z)"
)
_MAX_HEADER = 1 << 20
_DTYPE_BITS = {
    "BOOL": 8, "U8": 8, "I8": 8, "F8_E4M3": 8, "F8_E5M2": 8, "U16": 16, "I16": 16, "F16": 16,
    "BF16": 16, "U32": 32, "I32": 32, "F32": 32, "U64": 64, "I64": 64, "F64": 64,
}
_WEIGHT_FORMATS = ("safetensors", "gguf")


def check_name(name: str) -> None:
    if _UNSAFE_NAME.search(name):
        raise ContractError("prohibited_format")


def check_header(format: str, head: bytes, size: int) -> None:
    """Check that the start of a weight file is what it claims to be.

    ``head`` must hold the whole safetensors header. Tensor data is never read.
    """
    if format not in _WEIGHT_FORMATS:
        raise ContractError("prohibited_format")
    if format == "gguf":
        if head[:4] != b"GGUF" or int.from_bytes(head[4:8], "little") not in (2, 3):
            raise ContractError("prohibited_format")
        return
    length = int.from_bytes(head[:8], "little")
    if len(head) < 8 or not 2 <= length <= min(_MAX_HEADER, size - 8) or head[8:9] != b"{":
        raise ContractError("prohibited_format")
    if len(head) < 8 + length:
        raise ContractError("header_incomplete")
    header = loads(head[8 : 8 + length])
    spans = []
    for name, tensor in header.items():
        if name == "__metadata__":
            continue
        try:
            (start, end), shape, bits = tensor["data_offsets"], tensor["shape"], _DTYPE_BITS[tensor["dtype"]]
            expected = bits // 8
            for dimension in shape:
                if type(dimension) is not int or dimension < 0:
                    raise TypeError
                expected *= dimension
            if type(start) is not int or type(end) is not int or end - start != expected:
                raise TypeError
        except (KeyError, TypeError, ValueError):
            raise ContractError("malformed_header") from None
        spans.append((start, end))
    # No gaps, overlaps or trailing bytes in which something else could hide.
    position = 0
    for start, end in sorted(spans):
        if start != position:
            raise ContractError("malformed_header")
        position = end
    if not spans or position != size - 8 - length:
        raise ContractError("malformed_header")
