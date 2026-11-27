"""Standalone Snaith PCB multiplexor communication."""

from .snaith_mux import PIXELS, SLOTS, FirmwareError, ProtocolError, SnaithMux

__all__ = ["PIXELS", "SLOTS", "FirmwareError", "ProtocolError", "SnaithMux"]
