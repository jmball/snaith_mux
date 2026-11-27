"""Snaith PCB multiplexor selection and controller communication."""

import logging
import math
import re
import socket
import time
from types import TracebackType

_LOGGER = logging.getLogger(__name__)
COMMAND_TERMINATOR = b"\r\n"
PROMPT = b">>> "
SESSION_END_COMMAND = b"exit"
DEFAULT_PORT = 23
DEFAULT_TIMEOUT = 5.0
SLOTS = tuple("ABCDEFGH")
PIXELS = range(9)
_MUX_PRESENT = "MUX OK"
_MUX_ABSENT = "MUX not found"


def _validate_timeout(value: float) -> None:
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise ValueError("timeout must be positive and finite")


def _validate_connection(resource_name: str, port: int, timeout: float) -> None:
    if (
        not isinstance(resource_name, str)
        or not resource_name
        or any(c.isspace() or ord(c) < 32 for c in resource_name)
    ):
        raise ValueError("resource_name must be a nonempty hostname or IP address")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("port must be an integer in 1..65535")
    _validate_timeout(timeout)


def _selection_for_command(command: str) -> tuple[str | None, int] | None:
    if not isinstance(command, str) or not re.fullmatch(
        r"v|c[a-h]|s(?:[a-h][0-8])?", command
    ):
        raise ValueError("Unsupported command or invalid command framing")
    if command == "s":
        return (None, 0)
    if command.startswith("s"):
        return (command[1].upper(), int(command[2]))
    return None


class ProtocolError(RuntimeError):
    """The controller response is incomplete or violates the protocol."""


class FirmwareError(ProtocolError):
    """The controller reported ERROR or rejected an action."""


class SnaithMux:
    """Control Snaith PCB multiplexor pixel selection.

    Select a Snaith pixel within a lettered mux slot, deselect one slot or all
    muxes, and query controller firmware and mux presence. The controller
    addresses slots A..H (SLOTS) and pixels 1..8, with pixel 0 deselecting a
    slot (PIXELS). Selection uses the firmware's sXY command, where X is the
    lowercase substrate letter and Y the pixel number. Logical DUT names and
    experiment routing belong to the consuming application.

    Selection commands require an empty response and the complete controller
    prompt. The commanded_selection property records only the last
    acknowledged selection command. It does not provide relay readback,
    describe other slots, or establish physical switching completion.

    Construction and context entry perform no instrument I/O. Call connect()
    explicitly to open the owned TCP connection. Context exit and disconnect()
    end the session with exit and close the connection without deselecting;
    deselect_all() is a separate, explicit action. Communication failures
    close the connection without sending exit or retrying.
    Instances are synchronous and are not thread safe.

    Parameters
    ----------
    max_response_bytes : int, optional
        Maximum bytes in each controller response, including the prompt.
        Must be at least the prompt length; defaults to 2048.
    """

    def __init__(self, *, max_response_bytes: int = 2048):
        if type(max_response_bytes) is not int or max_response_bytes < len(PROMPT):
            raise ValueError(f"max_response_bytes must be an integer >= {len(PROMPT)}")
        self._timeout = DEFAULT_TIMEOUT
        self._max_response_bytes = max_response_bytes
        self._socket: socket.socket | None = None
        self._welcome_message: str | None = None
        self._commanded_selection: tuple[str | None, int] | None = None

    @property
    def connected(self) -> bool:
        """Whether a local session is open; this is not a peer liveness probe."""
        return self._socket is not None

    @property
    def timeout(self) -> float:
        """Communications timeout in seconds; requires a connection.

        Returns
        -------
        float
            Separate allowance for each send and complete-response read.
        """
        self._require_connected()
        return self._timeout

    @timeout.setter
    def timeout(self, value: float) -> None:
        """Set the timeout for subsequent I/O without communicating.

        Parameters
        ----------
        value : float
            Positive finite timeout in seconds. Booleans are rejected.
            Requires a connection; invalid values preserve the current timeout.
        """
        self._require_connected()
        _validate_timeout(value)
        self._timeout = value

    @property
    def welcome_message(self) -> str | None:
        """Welcome text for the active session, or None while disconnected."""
        return self._welcome_message

    @property
    def commanded_selection(self) -> tuple[str | None, int] | None:
        """Last acknowledged selection command, not relay readback.

        Returns
        -------
        tuple[str or None, int] or None
            Slot and pixel; (None, 0) means all-off was acknowledged. None means
            unknown. No claim is made about other slots or physical completion.
        """
        return self._commanded_selection

    def __enter__(self) -> "SnaithMux":
        """Return this instance without connecting.

        Returns
        -------
        SnaithMux
            This instance.
        """
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close on exit, preserving any exception from the context body.

        Parameters
        ----------
        exc_type : type[BaseException] or None
            Exception type from the context body.
        exc : BaseException or None
            Exception raised by the context body.
        traceback : TracebackType or None
            Traceback from the context body.
        """
        try:
            self.disconnect()
        except Exception:
            if exc_type is None:
                raise
            _LOGGER.warning("Connection cleanup failed", exc_info=True)

    def connect(
        self,
        resource_name: str,
        *,
        port: int = DEFAULT_PORT,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        """Open TCP and require a complete welcome prompt.

        Parameters
        ----------
        resource_name : str
            Hostname or IP address, without a port or VISA syntax.
        port : int, optional
            TCP port, default 23.
        timeout : float, optional
            Positive finite communications timeout in seconds, default 5.
            Sending a command and receiving its complete response each get
            this full allowance separately. Also used for socket connection
            establishment and, separately, the complete welcome response.
        """
        if self.connected:
            raise RuntimeError("Already connected; disconnect first")
        _validate_connection(resource_name, port, timeout)
        self._timeout = timeout
        self._socket = socket.create_connection((resource_name, port), self._timeout)
        try:
            self._welcome_message = self._read_response()
        except BaseException:
            self._close_after_failure()
            raise

    def disconnect(self) -> None:
        """End the session with exit and close TCP, idempotently.

        The firmware replies with CRLF and closes its side. Failure to send exit
        or await that close is logged, and the connection is still closed. No
        deselection is sent; relay behavior on session end is firmware
        dependent, so call deselect_all() first when required. Forget commanded
        state.
        """
        sock = self._forget_session()
        if sock is None:
            return
        try:
            sock.settimeout(self._timeout)
            sock.sendall(SESSION_END_COMMAND + COMMAND_TERMINATOR)
            deadline = time.monotonic() + self._timeout
            received = bytearray()
            while len(received) <= self._max_response_bytes:
                remaining_timeout = deadline - time.monotonic()
                if remaining_timeout <= 0:
                    raise TimeoutError("Timed out waiting for session end")
                sock.settimeout(remaining_timeout)
                chunk = sock.recv(1)
                if not chunk:
                    break
                received.extend(chunk)
            if bytes(received) != COMMAND_TERMINATOR:
                _LOGGER.warning("Unexpected session end response: %r", bytes(received))
        except OSError:
            _LOGGER.warning("Session end failed; closing connection", exc_info=True)
        finally:
            sock.close()

    def _forget_session(self) -> socket.socket | None:
        sock, self._socket = self._socket, None
        self._commanded_selection = None
        self._welcome_message = None
        return sock

    def _close_after_failure(self) -> None:
        sock = self._forget_session()
        if sock is not None:
            try:
                sock.close()
            except OSError:
                _LOGGER.warning("Failed to close after protocol failure", exc_info=True)

    def _require_connected(self) -> None:
        if not self.connected:
            raise RuntimeError("Not connected")

    def _require_socket(self) -> socket.socket:
        if self._socket is None:
            raise RuntimeError("Not connected")
        return self._socket

    def _read_response(self) -> str:
        sock = self._require_socket()
        response_deadline = time.monotonic() + self._timeout
        response_bytes = bytearray()
        while True:
            remaining_timeout = response_deadline - time.monotonic()
            if remaining_timeout <= 0:
                raise TimeoutError("Timed out waiting for complete >>> prompt")
            sock.settimeout(remaining_timeout)
            try:
                chunk = sock.recv(1)
            except TimeoutError as error:
                raise TimeoutError(
                    "Timed out waiting for complete >>> prompt"
                ) from error
            if not chunk:
                raise ProtocolError("EOF before complete >>> prompt")
            response_bytes.extend(chunk)
            if len(response_bytes) > self._max_response_bytes:
                raise ProtocolError("Response exceeds max_response_bytes")
            if response_bytes.endswith(PROMPT):
                try:
                    response = response_bytes[: -len(PROMPT)].decode("ascii").strip()
                except UnicodeDecodeError as error:
                    raise ProtocolError("Non-ASCII controller response") from error
                if re.search(r"\bERROR\b", response, re.IGNORECASE):
                    raise FirmwareError(response)
                return response

    def query(self, command: str) -> str:
        """Send a validated protocol command and require its full response.

        Parameters
        ----------
        command : str
            v; c followed by a lowercase slot letter a..h, for example ca; s;
            or s followed by a lowercase slot letter a..h and a pixel number
            0..8, for example sa1. No terminator.

        Returns
        -------
        str
            ASCII response without prompt or surrounding whitespace. Selection
            requires an empty response. Failures invalidate state and close TCP.
        """
        selection = _selection_for_command(command)
        sock = self._require_socket()
        if command.startswith("c"):
            self._commanded_selection = None
        try:
            sock.settimeout(self._timeout)
            sock.sendall(command.encode("ascii") + COMMAND_TERMINATOR)
            response = self._read_response()
            if selection is not None:
                if response:
                    raise FirmwareError(
                        f"Expected empty selection acknowledgement: {response!r}"
                    )
                self._commanded_selection = selection
            return response
        except BaseException:
            self._close_after_failure()
            raise

    @property
    def firmware_version(self) -> str:
        """Query firmware text using v (requires a connection)."""
        return self.query("v")

    @property
    def detected_muxes(self) -> tuple[str, ...]:
        """Check each slot A..H with cX and return those reporting MUX OK.

        This is a presence check, not relay readback. Its effect on relays is
        not established, so commanded selection is forgotten.

        Returns
        -------
        tuple[str, ...]
            Uppercase letters of installed slots, in order.
        """
        installed = []
        for slot in SLOTS:
            response = self.query(f"c{slot.lower()}")
            if response == _MUX_PRESENT:
                installed.append(slot)
            elif response != _MUX_ABSENT:
                self._close_after_failure()
                raise ProtocolError(f"Invalid mux presence response: {response!r}")
        return tuple(installed)

    def select_pixel(self, slot: str, pixel: int) -> None:
        """Command a Snaith pixel with sXY; zero deselects the addressed slot.

        Parameters
        ----------
        slot : str
            Uppercase slot letter A..H, sent to the firmware in lowercase. The
            controller rejects slots without an installed mux (FirmwareError).
        pixel : int
            Pixel number 1..8, or 0 for off. Booleans are rejected.
        """
        if not isinstance(slot, str) or slot not in SLOTS:
            raise ValueError("slot must be one uppercase letter A..H")
        if type(pixel) is not int or pixel not in PIXELS:
            raise ValueError("pixel must be an integer in 0..8")
        self.query(f"s{slot.lower()}{pixel}")

    def deselect_slot(self, slot: str) -> None:
        """Command pixel 0 for one slot (sX0).

        Parameters
        ----------
        slot : str
            Uppercase slot letter A..H.
        """
        self.select_pixel(slot, 0)

    def deselect_all(self) -> None:
        """Send s and require an empty response plus the full prompt."""
        self.query("s")
