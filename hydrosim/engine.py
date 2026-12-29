from __future__ import annotations

from decimal import Decimal
from typing import Any


class EngineNotConfiguredError(RuntimeError):
    """Raised when a real simulation engine has not been configured."""


def run_demo_engine(parameters: dict[str, Any]) -> dict[str, Any]:
    """Return a synthetic result for exercising the API workflow only."""
    return {
        "engine": "demo",
        "is_engineering_result": False,
        "message": "Synthetic output only; this is not a hydraulic calculation.",
        "received_parameters": parameters,
    }


def run_hecras_engine(parameters: dict[str, Any]) -> dict[str, Any]:
    del parameters
    raise EngineNotConfiguredError(
        "HEC-RAS execution is not configured. Install and validate the licensed "
        "engine and its automation interface before enabling this worker."
    )


def _milli(value: Any, field: str, maximum: int) -> int:
    """Store volumes in litres and rates in litres per second."""
    if type(value) not in (int, float) or not 0 <= value <= maximum:
        raise ValueError(f"{field} debe ser un número entre 0 y {maximum}.")
    scaled = Decimal(str(value)) * 1000
    if scaled != int(scaled):
        raise ValueError(f"{field} admite hasta tres decimales.")
    return int(scaled)


def reservoir_inputs(parameters: dict) -> tuple[int, int, int, list[int]]:
    """Validate before queueing, including when invoked directly by the worker."""
    if parameters.keys() != {"capacity_m3", "initial_m3", "release_cms", "inflow_cms"}:
        raise ValueError("Se requieren capacity_m3, initial_m3, release_cms e inflow_cms.")
    capacity = _milli(parameters["capacity_m3"], "capacity_m3", 10**12)
    initial = _milli(parameters["initial_m3"], "initial_m3", 10**12)
    if not capacity or initial > capacity:
        raise ValueError("La capacidad debe ser positiva y cubrir el volumen inicial.")
    release = _milli(parameters["release_cms"], "release_cms", 10**6)
    flows = parameters["inflow_cms"]
    if not isinstance(flows, list) or not 1 <= len(flows) <= 168:
        raise ValueError("Se necesitan entre 1 y 168 caudales horarios.")
    return capacity, initial, release, [_milli(v, "inflow_cms", 10**6) for v in flows]


def run_reservoir(parameters: dict) -> dict:
    """Educational hourly water balance, with no losses, routing or calibration."""
    capacity, initial, release, flows = reservoir_inputs(parameters)
    stored = initial
    target = release * 3600
    spilled = released = 0
    steps = []
    for hour, flow in enumerate(flows):
        # The sample represents the mean inflow over the following hour.
        available = stored + flow * 3600
        out = min(available, target)
        spill = max(0, available - out - capacity)
        stored = available - out - spill
        spilled += spill
        released += out
        steps.append({
            "hour": hour, "inflow_cms": flow / 1000, "storage_m3": stored / 1000,
            "released_m3": out / 1000, "spill_m3": spill / 1000,
            "shortfall_m3": (target - out) / 1000,
        })
    inflow = sum(flows) * 3600
    return {
        "engine": "reservoir", "is_engineering_result": False,
        "inflow_m3": inflow / 1000, "final_m3": stored / 1000,
        "released_m3": released / 1000, "spill_m3": spilled / 1000,
        "shortfall_m3": (target * len(flows) - released) / 1000,
        "residual_m3": (initial + inflow - released - spilled - stored) / 1000,
        "steps": steps,
    }


def run_engine(engine: str, parameters: dict[str, Any]) -> dict[str, Any]:
    if engine == "demo":
        return run_demo_engine(parameters)
    if engine == "hec-ras":
        return run_hecras_engine(parameters)
    if engine == "reservoir":
        return run_reservoir(parameters)
    raise ValueError(f"Unsupported simulation engine: {engine}")
