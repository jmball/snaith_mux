"""Keep the virtual driver's public API in step with the hardware driver."""

import inspect

import snaith_mux
import virtual_snaith_mux

# Intentional virtual-only constructor options: name -> reason.
VIRTUAL_ONLY_INIT_PARAMETERS = {"slots": "configures simulated installed muxes"}
PUBLIC_DUNDERS = {"__enter__", "__exit__"}


def _public_api(cls: type) -> dict[str, object]:
    api = {}
    for name, member in inspect.getmembers(cls):
        if name.startswith("_") and name not in PUBLIC_DUNDERS:
            continue
        if isinstance(member, property):
            api[name] = ("property", member.fset is not None)
        elif callable(member):
            api[name] = ("method", inspect.signature(member))
        else:
            api[name] = ("attribute", type(member))
    return api


def test_public_members_and_signatures_match():
    hardware = _public_api(snaith_mux.SnaithMux)
    virtual = _public_api(virtual_snaith_mux.SnaithMux)
    assert virtual == hardware

    hardware_init = inspect.signature(snaith_mux.SnaithMux.__init__)
    virtual_init = inspect.signature(virtual_snaith_mux.SnaithMux.__init__)
    shared = {
        name: parameter
        for name, parameter in virtual_init.parameters.items()
        if name not in VIRTUAL_ONLY_INIT_PARAMETERS
    }
    assert shared == dict(hardware_init.parameters)
    for name in VIRTUAL_ONLY_INIT_PARAMETERS:
        parameter = virtual_init.parameters[name]
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
        assert parameter.default is not inspect.Parameter.empty


def test_module_exports_match():
    assert virtual_snaith_mux.__all__ == snaith_mux.__all__
    for name in snaith_mux.__all__:
        if name != "SnaithMux":
            assert getattr(virtual_snaith_mux, name) is getattr(snaith_mux, name)
    assert issubclass(virtual_snaith_mux.SnaithMux, snaith_mux.SnaithMux)
