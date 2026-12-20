"""Offline MuJoCo experiment only. No network, servo or physical dispatch."""

from arm import ROOT, HOME, build_job, Job
import numpy as np
import mujoco as mj


def make():
    s = mj.MjSpec.from_file(str(ROOT / "robots/so101/robot.urdf"))
    s.compiler.fusestatic = False
    s.add_exclude(bodyname1="base_link", bodyname2="shoulder_link")
    box = mj.mjtGeom.mjGEOM_BOX
    s.worldbody.add_geom(
        name="surface",
        type=box,
        size=[0.18, 0.23, 0.01],
        pos=[0.285, 0, -0.01],
        friction=[0.5, 0.005, 0.0001],
    )
    for sign in (-1, 1):
        s.worldbody.add_geom(
            name="rail" + str(sign),
            type=box,
            size=[0.124, 0.004, 0.006],
            pos=[0.263, 0.001 + sign * 0.051, 0.006],
            friction=[0.15, 0.005, 0.0001],
        )
    b = s.worldbody.add_body(name="prop", pos=[0.237, 0.001, 0.0325])
    b.add_freejoint()
    b.add_geom(
        name="A",
        type=box,
        size=[0.04, 0.04, 0.0325],
        mass=0.030,
        friction=[0.5, 0.005, 0.0001],
    )
    m = s.compile()
    return m


# Simulation study only. Offline typed jobs, no RUA client.
def transfer():
    m = make()
    gid = m.geom("A").id
    d = mj.MjData(m)
    mj.mj_setConst(m, d)
    home = np.deg2rad(HOME + [0])
    d.qpos[:6] = home
    start = d.qpos[6:9].copy()
    mj.mj_forward(m, d)
    poses = [
        [0, -63, 73, 62, -92],
        [0, -43, 64, 51, -92],
        [0, -24.5, 51.5, 45, -92],
        [0, -9.5, 37, 44.5, -92],
        [0, 0, 26, 46, -92],
        [0, -24.5, 51.5, 45, -92],
        HOME,
    ]
    job = Job.model_validate_json(
        build_job(
            [dict(via=[], goal=p, speed=0.95, grip=None) for p in poses]
        ).model_dump_json()
    )
    faults = set()
    touched = False
    for i, step in enumerate(job.steps):
        move = step.arms["arm"]
        goal = np.array([*move.goal.joints, home[-1]])
        initial = d.qpos[:6].copy()
        dist = np.max(np.abs(goal - initial))
        duration = max(0.25, 2 * dist / move.max_joint_speed, np.sqrt(6 * dist / 5))
        count = int(np.ceil(duration / m.opt.timestep))
        for k in range(1, count + 1 + (300 if i == 6 else 90)):
            u = min(k / count, 1)
            ref = initial + (goal - initial) * (10 * u**3 - 15 * u**4 + 6 * u**5)
            vel = (goal - initial) * 30 * u**2 * (1 - u) ** 2 / duration
            acc = np.zeros(m.nv)
            acc[:6] = 2200 * (ref - d.qpos[:6]) + 90 * (vel - d.qvel[:6])
            mj.mj_mulM(m, d, d.qfrc_applied, acc)
            d.qfrc_applied[:6] += d.qfrc_bias[:6]
            d.qfrc_applied[6:] = 0
            mj.mj_step(m, d)
            if (
                not np.isfinite(d.qpos).all()
                or np.any(d.qpos[:6] < m.jnt_range[:6, 0])
                or np.any(d.qpos[:6] > m.jnt_range[:6, 1])
            ):
                faults.add("limit")
            for c in d.contact:
                g1, g2 = sorted(c.geom)
                if gid not in (g1, g2):
                    faults.add("touch:" + str((int(g1), int(g2))))
                elif m.geom_bodyid[g1] in (6, 8):
                    touched = True
                elif m.geom_bodyid[g1] != 0:
                    faults.add("wrong link")
            if abs(d.qpos[7] - 0.001) > 0.07:
                faults.add("outside")
            if faults:
                raise RuntimeError("Unsafe simulated trajectory")
        if np.max(abs(d.qpos[:6] - goal)) > 0.035:
            faults.add("tracking")
    end = d.qpos[6:9].copy()
    if np.max(abs(d.qpos[:6] - home)) > 0.01:
        faults.add("return")
    if not touched:
        faults.add("miss")
    if np.linalg.norm(d.qvel[6:9]) > 0.01:
        faults.add("drift")
    if (
        abs(end[0] - 0.315) > 0.015
        or abs(end[1] - 0.001) > 0.012
        or abs(end[2] - 0.0325) > 0.002
    ):
        faults.add("bay")

    if faults:
        raise RuntimeError("Simulated arrival could not be verified")
    return dict(
        status="SIMULATED",
        gesture="stage_snack",
        returned_home=True,
        arrived=True,
        travel_mm=round(float((end - start)[0] * 1000), 1),
        simulation_seconds=round(d.time, 3),
    )
