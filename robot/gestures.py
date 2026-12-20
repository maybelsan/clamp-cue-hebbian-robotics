"""Gesture library in joint space (degrees). Order: pan, lift, elbow, wrist_flex, wrist_roll.

Each gesture = list of steps. A step settles at `goal` (natural pause) after passing
through `via` waypoints without stopping. Every gesture ends at HOME.
Tool xyz notes come from the MuJoCo sim (robot/probe.py). Robot faces +X (user side);
no step reaches further forward than ~0.29 m (home is 0.20 m) and none rises at the user.
"""

HOME = [0.0, -64.0, 20.0, 85.0, -92.0]  # tool ~(0.20, 0, 0.18)

FAST = 2.5  # rad/s, profile ceiling (accel 5 rad/s^2, jerk 80 rad/s^3 are also ceilings)


def H(**kw):
    """HOME with named joint overrides."""
    j = list(HOME)
    names = ["pan", "lift", "elbow", "flex", "roll"]
    for k, v in kw.items():
        j[names.index(k)] = float(v)
    return j


def step(goal, via=(), speed=FAST, grip=None):
    # Gestures never move the jaw: it is force-limited (2.4-5.1 s per stroke on the real arm) and every step
    # carrying gripper_opening waits for it (docs/research/rua-latency-internals.md).
    return {"goal": goal, "via": list(via), "speed": speed, "grip": grip}


# Keep-out (14:5x): every gesture stays <= 225 mm toward the user at pan offset -48 (USER_SIDE_MAX_MM 230).
POINT = [0.0, -58.0, 5.0, 45.0, -92.0]  # raised, gripper aimed at the user, tool ~(0.233, 0, 0.334); was 0.27 forward
TAP_ABOVE = [0.0, -46.0, 42.0, 64.0, -92.0]
TAP = [0.0, -38.0, 52.0, 58.0, -92.0]  # tool z ~0.033 m, x 0.20 (in front of base)
UP = [0.0, -55.0, -5.0, 45.0, -92.0]  # arm up high, tool ~(0.221, 0, 0.361); was (0.28, 0, 0.28)
DROOP = [0.0, -75.0, 45.0, 70.0, -92.0]  # tool z ~0.14
LEAN = [0.0, -54.0, 32.0, 72.0, -92.0]

GESTURES = {
    "idle_breathe": [
        step(HOME, via=[H(lift=-61, elbow=17, flex=83), H(lift=-66, elbow=23, flex=86)], speed=0.5),
    ],
    "look_around": [
        step(H(pan=35, lift=-58, flex=78, roll=-80), speed=2.0),
        step(H(pan=-35, lift=-58, flex=78, roll=-104), speed=2.0),
        step(HOME, speed=2.0),
    ],
    "point_at_user": [
        step(POINT, speed=FAST),
        step(POINT, via=[[0, -58, 5, 38, -92], [0, -58, 5, 54, -92], [0, -58, 5, 38, -92]], speed=FAST),
        step(HOME, speed=FAST),
    ],
    "menacing_lean": [
        step(LEAN, speed=0.6),
        step([0, -54, 32, 72, -104], via=[[0, -54, 32, 72, -80]], speed=FAST),
        step(HOME, speed=1.2),
    ],
    "table_slap": [
        step(TAP_ABOVE, speed=FAST),
        step(TAP, speed=FAST),
        step(TAP_ABOVE, speed=FAST),
        step(TAP, speed=FAST),
        step(HOME, speed=FAST),
    ],
    "celebrate": [
        step(UP, speed=FAST),
        step(UP, via=[[0, -55, -5, 45, -62], [0, -55, -5, 45, -122], [0, -55, -5, 45, -62]], speed=FAST),
        step(HOME, speed=FAST),
    ],
    "wave": [
        step(UP, speed=FAST),
        step(UP, via=[[0, -55, -5, 45, -60], [0, -55, -5, 45, -124], [0, -55, -5, 45, -60], [0, -55, -5, 45, -124], [0, -55, -5, 45, -92]], speed=FAST),
        step(HOME, speed=FAST),
    ],
    "sigh_droop": [
        step(DROOP, speed=0.6),
        step(HOME, speed=0.8),
    ],
    "shake_no": [
        step(HOME, via=[H(pan=14), H(pan=-14), H(pan=12), H(pan=-10)], speed=FAST),
    ],
    "nod_yes": [
        step(HOME, via=[H(lift=-60, flex=66), H(lift=-64, flex=84), H(lift=-60, flex=66)], speed=FAST),
    ],
}


def look_pose(ix: int, iy: int) -> list[float]:
    """Face-follow grid cell -> joints. ix,iy in -2..2. Pan +-30 deg, tilt via wrist flex."""
    return H(pan=15.0 * ix, flex=83.0 - 5.0 * iy, lift=-64.0 + 2.0 * iy)
