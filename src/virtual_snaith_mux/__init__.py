"""In-memory Snaith multiplexor driver with no hardware I/O."""

from snaith_mux import PIXELS, SLOTS, FirmwareError, ProtocolError

from .snaith_mux import SnaithMux

__all__ = ["PIXELS", "SLOTS", "FirmwareError", "ProtocolError", "SnaithMux"]
