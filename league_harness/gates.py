"""Quality gates: checkpoint rules that work must pass to proceed.

Gate types:
- "always"          : passes unconditionally (informational stage)
- "require_verdict" : passes when the stage output verdict matches (e.g. "GO")
- "require_flag"    : passes when a boolean field in the stage output is true (e.g. tests_passed)
- "human"           : halts and requires the mission owner's explicit confirmation

A gate config may also name a "bounce_to" stage: when the gate fails, the
pipeline routes the work back there with the failure reason as feedback,
up to the mission's max_iterations.
"""

from typing import Any, Callable


class GateError(Exception):
    """Raised on invalid gate configuration."""


def evaluate_gate(gate: dict[str, Any] | None, stage_output: dict[str, Any]) -> tuple[bool, str]:
    """Evaluate a gate against a stage output. Returns (passed, reason)."""
    if gate is None or gate.get("type") == "always":
        return True, "gate: always"

    gtype = gate.get("type")
    if gtype == "require_verdict":
        expected = gate.get("verdict", "GO")
        actual = str(stage_output.get("verdict", "")).strip().upper()
        if actual == expected.upper():
            return True, f"verdict {actual}"
        return False, f"expected verdict {expected.upper()}, got {actual or 'none'!r}"

    if gtype == "require_flag":
        flag = gate.get("flag", "passed")
        if stage_output.get(flag) is True:
            return True, f"flag {flag}=true"
        return False, f"flag {flag} is {stage_output.get(flag)!r}, expected true"

    if gtype == "human":
        # The pipeline handles human gates by pausing for sign-off;
        # here we validate that the config is well-formed.
        if not gate.get("prompt"):
            raise GateError("human gate needs a non-empty prompt")
        return True, "human gate (pipeline pauses for sign-off)"

    raise GateError(f"Unknown gate type: {gtype!r}")


def validate_gates(stages: list[dict[str, Any]]) -> None:
    """Fail fast on invalid gate configs in a stage list."""
    order = [s["name"] for s in stages]
    for stage in stages:
        gate = stage.get("gate")
        if gate is None:
            continue
        evaluate_gate(gate, stage_output={})  # type/prompt validation
        if gate.get("bounce_to"):
            if gate["bounce_to"] not in order:
                raise GateError(
                    f"bounce_to {gate['bounce_to']!r} is not a stage in this mission"
                )
            if order.index(gate["bounce_to"]) > order.index(stage["name"]):
                raise GateError(
                    f"bounce_to {gate['bounce_to']!r} comes after "
                    f"{stage['name']!r}: work can only go back, never skip ahead"
                )
