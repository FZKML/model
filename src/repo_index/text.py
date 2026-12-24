"""One meaning of "line" for every span, digest and quotation."""


def split_lines(text: str) -> list[str]:
    r"""Split on "\n" alone, as Git does.

    ``str.splitlines`` also splits on form feeds and other separators, and would then quote the
    wrong lines.
    """
    lines = text.removesuffix("\n").split("\n") if text else []
    return [line.removesuffix("\r") for line in lines]
