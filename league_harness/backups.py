"""Backup models for when an account runs out of credit (ADR-021).

The mission's own adapter is always asked first, on every step. Only when its
account has no credit left does the first backup take the step, and the next
one only if that backup fails too. Design reviewers use the same list.
"""

from typing import Any

from .adapters import build_adapter
from .model_ports import ADAPTER_REGISTRY, AdapterError

DEFAULT_BACKUPS = ({"adapter": "mistral"}, {"adapter": "deepseek"})


def label(entry: dict[str, Any]) -> str:
    model = entry.get("model")
    return entry["adapter"] + (f" ({model})" if model else "")


def check_entry(entry: Any, what: str) -> None:
    if (not isinstance(entry, dict) or set(entry) - {"adapter", "model"}
            or entry.get("adapter") not in ADAPTER_REGISTRY):
        raise ValueError(
            f"Invalid {what} {entry!r}: use an 'adapter' from "
            f"{sorted(ADAPTER_REGISTRY)} and, optionally, a 'model'.")
    if "model" in entry and (not isinstance(entry["model"], str)
                             or not entry["model"].strip()):
        raise ValueError(f"Invalid {what} {entry!r}: 'model' must be a "
                         "non-empty string or omitted.")


def validate(mission: dict[str, Any]) -> None:
    chosen = mission.get("backups", [])
    if not isinstance(chosen, list):
        raise ValueError("'backups' must be a list such as "
                         '[{"adapter": "mistral"}], or [] for none.')
    for entry in chosen:
        check_entry(entry, "backup")
        if entry["adapter"] == "mock":
            raise ValueError("'mock' cannot be a backup: it would replace real "
                             "work with placeholder answers.")


def build(mission: dict[str, Any], lead: str) -> list[dict[str, Any]]:
    """The backups in order. One that is not set up (usually no key) stays in
    the list without an adapter, so the run can say that it is missing."""
    if lead == "mock":
        return []
    built = []
    for entry in mission.get("backups", DEFAULT_BACKUPS):
        if entry["adapter"] == lead:
            continue
        backup = {"label": label(entry), "name": entry["adapter"],
                  "model": entry.get("model"), "adapter": None}
        try:
            backup["adapter"] = build_adapter(dict(entry))
        except AdapterError as e:
            backup["missing"] = str(e)
        built.append(backup)
    return built
