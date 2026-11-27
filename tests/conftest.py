"""Select the virtual driver by default, or real hardware with --mux-host."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass

import pytest

import snaith_mux
import virtual_snaith_mux


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("snaith mux hardware")
    group.addoption(
        "--mux-host",
        default=None,
        help="Run contract tests against the real controller at this host. "
        "Relays are switched; all muxes are deselected after each test.",
    )
    group.addoption("--mux-port", type=int, default=23, help="Controller TCP port")
    group.addoption("--mux-timeout", type=float, default=5.0, help="Timeout in seconds")


@dataclass(frozen=True)
class MuxTarget:
    """How to create and connect the driver under test."""

    hardware: bool
    host: str
    port: int
    timeout: float
    create: Callable[[], snaith_mux.SnaithMux]

    def connect(self, mux: snaith_mux.SnaithMux) -> None:
        mux.connect(self.host, port=self.port, timeout=self.timeout)


@pytest.fixture
def mux_target(request: pytest.FixtureRequest) -> MuxTarget:
    host = request.config.getoption("--mux-host")
    port = request.config.getoption("--mux-port")
    timeout = request.config.getoption("--mux-timeout")
    if host is None:
        return MuxTarget(False, "virtual", port, timeout, virtual_snaith_mux.SnaithMux)
    return MuxTarget(True, host, port, timeout, snaith_mux.SnaithMux)


@pytest.fixture
def mux(mux_target: MuxTarget) -> Iterator[snaith_mux.SnaithMux]:
    """Connected driver; deselects all muxes and disconnects afterwards."""
    driver = mux_target.create()
    mux_target.connect(driver)
    try:
        yield driver
    finally:
        try:
            if driver.connected:
                driver.deselect_all()
        finally:
            driver.disconnect()
