"""MuJoCo task simulation with ideal grasps and a clamped box fixture."""

import math

import mujoco
import numpy as np

SCENE = """
<mujoco>
  <compiler angle="degree"/>
  <option timestep=".002"/>
  <worldbody>
    <geom type="plane" size="1 1 .01"/>
    <body name="box" pos="0 0 .01">
      <freejoint name="base"/>
      <geom type="box" size=".065 .05 .01" mass=".04"/>
      <body name="lid" pos="-.065 0 .035">
        <joint name="hinge" axis="0 -1 0" range="0 108" damping=".03"/>
        <geom type="box" pos=".065 0 0" size=".065 .05 .002" mass=".009"/>
      </body>
    </body>
    <body name="toast" pos=".012 0 .026">
      <freejoint name="slice"/>
      <geom type="box" size=".031 .021 .005" mass=".018"/>
    </body>
    <body name="lid_driver" mocap="true" pos="-.065 0 .045"/>
    <body name="grip" mocap="true" pos=".012 0 .026"/>
    <geom name="tray" type="box" pos=".20 0 .011" size=".06 .055 .011"/>
    <geom name="cup_floor" type="box" pos=".105 .12 .006" size=".025 .026 .006"/>
    <geom type="box" pos=".077 .12 .02" size=".003 .028 .02"/>
    <geom type="box" pos=".133 .12 .02" size=".003 .028 .02"/>
    <geom type="box" pos=".105 .091 .02" size=".027 .003 .02"/>
    <geom type="box" pos=".105 .149 .02" size=".027 .003 .02"/>
  </worldbody>
  <equality>
    <weld name="fixture" body1="box"/>
    <weld name="hold_lid" body1="lid_driver" body2="lid" active="false"/>
    <weld name="hold_toast" body1="grip" body2="toast" active="false"/>
  </equality>
</mujoco>
"""


def run(dip=False, *, offset=0.0, toast_present=True):
    """Verify a virtual fixture, lid-only opening, pickup and stable release.

    The mocap bodies model ideal gripper poses. There is no SO-101 joint
    trajectory or liquid model in this test.
    """
    model = mujoco.MjModel.from_xml_string(SCENE)
    data = mujoco.MjData(model)
    data.joint("base").qpos[0] += offset
    if not toast_present:
        data.joint("slice").qpos[1] += 0.30
    mujoco.mj_forward(model, data)
    if np.linalg.norm(data.body("box").xpos - [0, 0, 0.01]) > 0.002:
        raise ValueError("Box is outside the fixture")
    origin = data.body("box").xpos.copy()
    base_rotation = data.body("box").xquat.copy()
    max_shift = max_turn = 0.0

    def step():
        nonlocal max_shift, max_turn
        mujoco.mj_step(model, data)
        max_shift = max(
            max_shift, float(np.linalg.norm(data.body("box").xpos - origin))
        )
        dot = abs(np.dot(data.body("box").xquat, base_rotation))
        max_turn = max(max_turn, 2 * math.degrees(math.acos(min(1.0, dot))))
        if max_shift > 0.001 or max_turn > 1.0:
            raise ValueError("Box moved during the task")

    def hold(name, active):
        data.eq_active[model.equality(name).id] = active

    hold("hold_lid", True)
    lid_driver = model.body("lid_driver").mocapid[0]
    for angle in np.linspace(0, math.radians(106), 500):
        data.mocap_quat[lid_driver] = [math.cos(angle / 2), 0, -math.sin(angle / 2), 0]
        step()
    hold("hold_lid", False)
    for _ in range(150):
        step()
    hinge = math.degrees(float(data.joint("hinge").qpos[0]))
    if not 95 <= hinge <= 109:
        raise ValueError("Lid did not stay at the opening stop")

    grip = model.body("grip").mocapid[0]
    toast = data.body("toast").xpos.copy()
    if np.linalg.norm(toast - [0.012, 0, 0.025]) > 0.008:
        raise ValueError("Toast missing from pickup slot")
    data.mocap_pos[grip] = toast
    hold("hold_toast", True)

    def move(destination, pitch=0):
        start = data.mocap_pos[grip].copy()
        initial_pitch = 2 * math.atan2(
            data.mocap_quat[grip, 2], data.mocap_quat[grip, 0]
        )
        for fraction in np.linspace(0, 1, 320):
            data.mocap_pos[grip] = start + fraction * (destination - start)
            angle = initial_pitch + fraction * (math.radians(pitch) - initial_pitch)
            data.mocap_quat[grip] = [math.cos(angle / 2), 0, math.sin(angle / 2), 0]
            step()
        for _ in range(100):
            step()
        if np.linalg.norm(data.body("toast").xpos - destination) > 0.007:
            raise ValueError(
                f"Toast slipped: {data.body('toast').xpos} vs {destination}"
            )

    move(np.array([0.012, 0, 0.13]))
    dipped = False
    if dip:
        move(np.array([0.091, 0.12, 0.13]), pitch=40)
        move(np.array([0.091, 0.12, 0.050]), pitch=40)
        body = data.body("toast")
        corner = body.xpos + body.xmat.reshape(3, 3) @ [0.031, 0.021, -0.005]
        # Check the corner against a virtual liquid surface 36 mm above the table.
        dipped = bool(
            0.080 < corner[0] < 0.130
            and 0.094 < corner[1] < 0.146
            and 0.013 < corner[2] < 0.036
        )
        if not dipped:
            raise ValueError(f"Dry dip waypoint missed: {corner}")
        move(np.array([0.091, 0.12, 0.13]), pitch=40)
    move(np.array([0.20, 0, 0.13]))
    move(np.array([0.20, 0, 0.031]))
    hold("hold_toast", False)
    for _ in range(300):
        step()
    position = data.body("toast").xpos
    if (
        np.linalg.norm(position[:2] - [0.20, 0]) > 0.012
        or abs(position[2] - 0.027) > 0.004
        or np.linalg.norm(data.joint("slice").qvel) > 0.015
    ):
        raise ValueError("Toast did not settle in the tray")
    for height in np.linspace(0.031, 0.13, 200):
        data.mocap_pos[grip, 2] = height
        step()
    if not 95 <= math.degrees(float(data.joint("hinge").qpos[0])) <= 109:
        raise ValueError("Lid moved after release")
    return dict(
        status="SIMULATED",
        arrived=True,
        gripper_retreated=True,
        lid_deg=round(hinge, 1),
        base_shift_mm=round(max_shift * 1000, 3),
        base_rotation_deg=round(max_turn, 3),
        dry_dip=dipped,
        simulation_seconds=round(data.time, 3),
    )
