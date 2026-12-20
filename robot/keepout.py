"""Keep-out zones for every Cartesian target (nudges, pick_and_place, model-written run_job).

1. Taught spots named KEEP*, LAPTOP* or PERSON* are keep-out cylinders: radius KEEP_OUT_MM (120), all heights.
2. User side: the person sits along azimuth -GESTURE_PAN_OFFSET_DEG (Cartesian azimuth = -(pan joint)). A target
   whose distance along that direction from the base origin exceeds USER_SIDE_MAX_MM (230) is refused.
   Taught spots (e.g. HANDOFF) are placed deliberately by a supervising human, so callers may exempt them from
   rule 2 (never from rule 1).
Joint-space motions (gestures, /look, home) are precompiled and checked separately (see README / report).
"""

import math
import os

KEEP_OUT_MM = float(os.environ.get("KEEP_OUT_MM", "120"))
USER_SIDE_MAX_MM = float(os.environ.get("USER_SIDE_MAX_MM", "230"))
PREFIXES = ("KEEP", "LAPTOP", "PERSON")


def zones(spots: dict) -> list[tuple[str, float, float]]:
    out = []
    for name, s in (spots or {}).items():
        if str(name).upper().startswith(PREFIXES) and isinstance(s, dict) and s.get("xyz_mm"):
            out.append((str(name).upper(), float(s["xyz_mm"][0]), float(s["xyz_mm"][1])))
    return out


def along_user_mm(x: float, y: float, pan_offset_deg: float) -> float:
    a = math.radians(-pan_offset_deg)
    return x * math.cos(a) + y * math.sin(a)


def violation(x: float, y: float, spots: dict, pan_offset_deg: float, *, exempt_user_side: bool = False,
              from_xy: tuple[float, float] | None = None) -> str | None:
    """None if (x, y) mm is allowed, else a sentence the robot can say.

    from_xy (relative moves): a target inside a zone is still allowed if it moves AWAY from it, so an arm that
    already sits inside a zone (zone taught after the fact) can always back out.
    """
    for name, cx, cy in zones(spots):
        d = math.hypot(x - cx, y - cy)
        if d < KEEP_OUT_MM and not (from_xy is not None and d > math.hypot(from_xy[0] - cx, from_xy[1] - cy) + 0.5):
            who = "the laptop" if name.startswith("LAPTOP") else "you" if name.startswith("PERSON") else f"the {name} zone"
            return f"that's too close to {who}, I won't go there"
    if not exempt_user_side:
        u = along_user_mm(x, y, pan_offset_deg)
        if u > USER_SIDE_MAX_MM and not (from_xy is not None and u < along_user_mm(*from_xy, pan_offset_deg) - 0.5):
            return "that's too close to you, I won't go there"
    return None


def positions_in(obj) -> list[list[float]]:
    """Every position_mm in a (model-written) run_job argument tree."""
    out = []
    if isinstance(obj, dict):
        p = obj.get("position_mm")
        if isinstance(p, list) and len(p) >= 2 and all(isinstance(v, (int, float)) for v in p[:2]):
            out.append(p)
        for v in obj.values():
            out.extend(positions_in(v))
    elif isinstance(obj, list):
        for v in obj:
            out.extend(positions_in(v))
    return out
