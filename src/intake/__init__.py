"""Acquisition lifecycle against synthetic transports (#10). Real acquisition is disabled."""

from .lifecycle import Acquisitions
from .transport import Response, Transport

__all__ = ["Acquisitions", "Response", "Transport"]
