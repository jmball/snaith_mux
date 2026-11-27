"""Virtual Snaith multiplexor with immediate command acknowledgements."""

from snaith_mux.snaith_mux import (
    _MUX_ABSENT,
    _MUX_PRESENT,
    DEFAULT_PORT,
    DEFAULT_TIMEOUT,
    SLOTS,
    FirmwareError,
    _selection_for_command,
    _validate_connection,
)
from snaith_mux.snaith_mux import (
    SnaithMux as HardwareSnaithMux,
)

# Firmware 0ad22c4 response when selecting a slot with no mux installed.
_ABSENT_SLOT_ERROR = "ERROR: Pixel selection error code -7"


class SnaithMux(HardwareSnaithMux):
    """Simulate the Snaith mux API without opening network connections.

    Responses follow firmware 0ad22c4: cX reports MUX OK or MUX not found, and
    selecting a slot without an installed mux raises FirmwareError with the
    controller's error text, then disconnects as the hardware driver does. No
    electrical behavior, cross-slot relay state, switching delays, or network
    faults are simulated.

    Construction and context entry do not connect. Connection arguments and
    timeout assignments use the hardware driver's validation. Timeout and
    response-size settings are accepted for API compatibility, but operations
    do not wait or assemble wire responses. Disconnect forgets the commanded
    selection; configured installed slots persist across reconnects.

    Parameters
    ----------
    max_response_bytes : int, optional
        Hardware-compatible response limit, default 2048; validated but unused.
    slots : tuple[str, ...], optional
        Distinct installed slot letters A..H, default ("A",). An empty tuple
        represents a controller with no muxes. Does not restrict deselect_all().
    """

    def __init__(
        self, *, max_response_bytes: int = 2048, slots: tuple[str, ...] = ("A",)
    ) -> None:
        super().__init__(max_response_bytes=max_response_bytes)
        if not isinstance(slots, tuple) or any(
            not isinstance(slot, str) or slot not in SLOTS for slot in slots
        ):
            raise ValueError("slots must be a tuple of uppercase letters A..H")
        if len(set(slots)) != len(slots):
            raise ValueError("slots must be distinct")
        self._slots = tuple(sorted(slots))
        self._connected = False

    @property
    def connected(self) -> bool:
        """Whether the in-memory session is open."""
        return self._connected

    def connect(
        self,
        resource_name: str,
        *,
        port: int = DEFAULT_PORT,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        """Open an in-memory session without DNS or socket access.

        Parameters
        ----------
        resource_name : str
            Host identifier validated as in the hardware driver, but not resolved.
        port : int, optional
            Valid TCP port, default 23; otherwise unused.
        timeout : float, optional
            Positive finite timeout in seconds, default 5; stored without waits.
        """
        if self.connected:
            raise RuntimeError("Already connected; disconnect first")
        _validate_connection(resource_name, port, timeout)
        self._timeout = timeout
        self._welcome_message = (
            "You are Client Number 0. I am Firmware Version: virtual"
        )
        self._connected = True

    def disconnect(self) -> None:
        """Close the in-memory session idempotently and forget commanded state."""
        self._connected = False
        self._welcome_message = None
        self._commanded_selection = None

    def query(self, command: str) -> str:
        """Validate and immediately answer a supported controller command.

        Parameters
        ----------
        command : str
            Same commands accepted by the hardware driver, such as ca or sa1.

        Returns
        -------
        str
            Virtual firmware text for v, MUX OK or MUX not found for cX, or an
            empty selection acknowledgement. Presence checks forget selection.
        """
        selection = _selection_for_command(command)
        self._require_connected()
        if command == "v":
            return "Firmware Version: virtual"
        if command.startswith("c"):
            self._commanded_selection = None
            return _MUX_PRESENT if command[1].upper() in self._slots else _MUX_ABSENT
        if selection is not None:
            slot, _ = selection
            if slot is not None and slot not in self._slots:
                self.disconnect()
                raise FirmwareError(_ABSENT_SLOT_ERROR)
            self._commanded_selection = selection
        return ""
