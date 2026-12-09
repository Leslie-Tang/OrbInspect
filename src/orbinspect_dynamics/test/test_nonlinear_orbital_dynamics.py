"""Unit tests for nonlinear two-body + J2 orbital dynamics and HCW residuals."""

from __future__ import annotations

import numpy as np

from orbinspect_dynamics.hcw_dynamics import HCWDynamics
from orbinspect_dynamics.nonlinear_orbital_dynamics import (
    ChiefOrbitParameters,
    NonlinearOrbitalDynamics,
    chaser_eci_to_lvlh,
    estimate_workspace_hcw_residual_bound,
    lvlh_to_chaser_eci,
)


def test_lvlh_eci_roundtrip_exact() -> None:
    orbit = ChiefOrbitParameters()
    chief_eci = orbit.initial_chief_eci()
    rel = (18.5, -42.0, 12.25, -0.04, 0.11, -0.02)
    chaser_eci = lvlh_to_chaser_eci(chief_eci, rel)
    recovered = chaser_eci_to_lvlh(chief_eci, chaser_eci)
    assert np.allclose(recovered, rel, atol=1.0e-9, rtol=1.0e-9)


def test_two_body_matches_hcw_at_close_range() -> None:
    orbit = ChiefOrbitParameters(enable_j2=False, eccentricity=0.0)
    dyn = NonlinearOrbitalDynamics(orbit)
    hcw = HCWDynamics(orbit.mean_motion)
    chief = orbit.initial_chief_eci()
    rel = (10.0, -25.0, 5.0, 0.02, -0.03, 0.01)
    chaser = lvlh_to_chaser_eci(chief, rel)
    control = (0.002, -0.001, 0.0005)
    dt = 1.0
    hcw_state = rel
    for _ in range(60):
        chief, chaser, nl_state = dyn.step_pair(chief, chaser, control, dt)
        hcw_state = hcw.rk4_step(hcw_state, control, dt)
    pos_err = float(np.linalg.norm(np.asarray(nl_state[:3]) - np.asarray(hcw_state[:3])))
    assert pos_err < 0.02


def test_j2_residual_bounded_by_workspace_estimate() -> None:
    orbit = ChiefOrbitParameters(enable_j2=True)
    bound = estimate_workspace_hcw_residual_bound(
        orbit, max_position_radius=80.0, max_speed=2.0
    )
    assert 1.0e-7 < bound < 1.0e-3

    dyn = NonlinearOrbitalDynamics(orbit)
    rng = np.random.default_rng(42)
    chief = orbit.initial_chief_eci()
    for _ in range(40):
        r = rng.uniform(-40.0, 40.0, size=3)
        v = rng.uniform(-1.0, 1.0, size=3)
        rel = tuple(float(x) for x in np.concatenate([r, v]))
        res = dyn.hcw_acceleration_residual(chief, rel, dt_probe=0.1)
        acc_norm = float(np.linalg.norm(res[3:6]))
        assert acc_norm <= bound
