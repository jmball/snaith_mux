"""Behavioral contract shared by the virtual and hardware drivers.

Runs against the virtual driver by default. Pass --mux-host to run against a
real controller; this switches relays and deselects all muxes after each test.
"""

import pytest

from snaith_mux import PIXELS, SLOTS, FirmwareError, SnaithMux


def _installed_slot(mux: SnaithMux) -> str:
    installed = mux.detected_muxes
    if not installed:
        pytest.skip("No mux installed")
    return installed[0]


def test_connection_reports_firmware(mux, mux_target):
    assert mux.connected
    assert mux.timeout == mux_target.timeout
    assert isinstance(mux.welcome_message, str) and mux.welcome_message
    version = mux.firmware_version
    assert version.startswith("Firmware Version: ")
    assert mux.welcome_message.endswith(version)


def test_detected_muxes_and_presence_queries(mux):
    installed = mux.detected_muxes
    assert isinstance(installed, tuple)
    assert set(installed) <= set(SLOTS) and list(installed) == sorted(installed)
    for slot in SLOTS:
        expected = "MUX OK" if slot in installed else "MUX not found"
        assert mux.query(f"c{slot.lower()}") == expected
    assert mux.connected


def test_presence_check_forgets_selection(mux):
    slot = _installed_slot(mux)
    mux.select_pixel(slot, 1)
    assert mux.commanded_selection == (slot, 1)
    assert slot in mux.detected_muxes
    assert mux.commanded_selection is None


def test_select_every_pixel_then_deselect(mux):
    slot = _installed_slot(mux)
    for pixel in PIXELS:
        mux.select_pixel(slot, pixel)
        assert mux.commanded_selection == (slot, pixel)
    mux.select_pixel(slot, 3)
    mux.deselect_slot(slot)
    assert mux.commanded_selection == (slot, 0)
    mux.deselect_all()
    assert mux.commanded_selection == (None, 0)
    assert mux.connected


def test_low_level_selection_matches_select_pixel(mux):
    slot = _installed_slot(mux)
    assert mux.query(f"s{slot.lower()}2") == ""
    assert mux.commanded_selection == (slot, 2)
    assert mux.query("s") == ""
    assert mux.commanded_selection == (None, 0)


@pytest.mark.parametrize(
    "action",
    [
        lambda m, s: m.select_pixel(s, 9),
        lambda m, s: m.select_pixel(s, -1),
        lambda m, s: m.select_pixel(s, True),
        lambda m, s: m.select_pixel(s.lower(), 1),
        lambda m, s: m.select_pixel("I", 1),
        lambda m, s: m.query("reset"),
        lambda m, s: m.query("exit"),
        lambda m, s: m.query(f"s{s}1"),
        lambda m, s: m.query("c"),
        lambda m, s: m.query("v\r\ns"),
    ],
)
def test_invalid_arguments_preserve_session(mux, action):
    slot = _installed_slot(mux)
    mux.select_pixel(slot, 1)
    with pytest.raises(ValueError):
        action(mux, slot)
    assert mux.connected and mux.commanded_selection == (slot, 1)
    assert mux.firmware_version.startswith("Firmware Version: ")


def test_absent_slot_selection_is_rejected(mux, mux_target):
    installed = mux.detected_muxes
    absent = [slot for slot in SLOTS if slot not in installed]
    if not absent:
        pytest.skip("Every slot has a mux installed")
    with pytest.raises(FirmwareError, match="^ERROR: Pixel selection error code"):
        mux.select_pixel(absent[0], 1)
    assert not mux.connected and mux.commanded_selection is None
    mux_target.connect(mux)
    assert mux.detected_muxes == installed


def test_timeout_round_trip(mux, mux_target):
    mux.timeout = 2.5
    assert mux.timeout == 2.5
    with pytest.raises(ValueError):
        mux.timeout = 0
    assert mux.timeout == 2.5
    mux.firmware_version
    mux.timeout = mux_target.timeout


def test_disconnect_and_reconnect(mux, mux_target):
    for _ in range(2):
        mux.disconnect()
        mux.disconnect()
        assert not mux.connected
        assert mux.welcome_message is None and mux.commanded_selection is None
        for operation in (
            lambda: mux.firmware_version,
            lambda: mux.deselect_all(),
            lambda: mux.timeout,
        ):
            with pytest.raises(RuntimeError, match="Not connected"):
                operation()
        mux_target.connect(mux)
        assert mux.connected
        with pytest.raises(RuntimeError, match="Already connected"):
            mux_target.connect(mux)
