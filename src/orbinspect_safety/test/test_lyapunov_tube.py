"""Verification tests for Theorem 4 (Lyapunov invariant tracking tube)."""

from __future__ import annotations

import numpy as np

from orbinspect_control.lqr_controller import LQRController
from orbinspect_dynamics.hcw_dynamics import HCWDynamics
from orbinspect_dynamics.nonlinear_orbital_dynamics import (
    ChiefOrbitParameters,
    NonlinearOrbitalDynamics,
    estimate_workspace_hcw_residual_bound,
    lvlh_to_chaser_eci,
)
from orbinspect_safety.lyapunov_tube import (
    DisturbanceBounds,
    compute_lyapunov_tube_certificate,
)


def test_theorem4_lyapunov_equation_and_invariant_set_under_adversarial_disturbances() -> None:
    orbit = ChiefOrbitParameters(enable_j2=True)
    dt = 0.05
    ctrl = LQRController(
        0.008,
        0.08,
        0.06,
        controller_type='lqr',
        mean_motion=orbit.mean_motion,
        control_dt=dt,
    )
    bounds = DisturbanceBounds(
        orbital_accel_bound=5.0e-5,
        actuation_accel_bound=2.0e-4,
        nav_position_bound=0.02,
        nav_velocity_bound=0.002,
    )
    cert = compute_lyapunov_tube_certificate(ctrl, bounds)

    # 1. Verify discrete Lyapunov equation A_cl^T P A_cl - P = -Q holds.
    residual = cert.a_cl.T @ cert.p_matrix @ cert.a_cl - cert.p_matrix + ctrl.q
    assert float(np.max(np.abs(residual))) < 1.0e-8
    assert 0.0 < cert.contraction_gamma < 1.0
    assert 0.0 < cert.position_tube_radius < 0.5
    assert cert.max_feedback_accel > 0.0
    assert cert.max_error_accel > cert.max_feedback_accel + cert.total_accel_disturbance_bound
    expected_cont = (
        cert.position_tube_radius
        + 0.5 * cert.velocity_tube_radius * dt
        + 0.125 * cert.max_error_accel * (dt ** 2)
    )
    assert abs(cert.continuous_position_tube_radius - expected_cont) < 1.0e-12
    assert cert.continuous_position_tube_radius >= cert.position_tube_radius

    # 2. Simulate 1000 steps of worst-case / random bounded disturbances from e_0 = 0.
    rng = np.random.default_rng(7)
    e = np.zeros(6, dtype=float)
    b_d = ctrl.b_d
    k_gain = ctrl.lqr_gain
    assert k_gain is not None

    max_pos_seen = 0.0
    max_vel_seen = 0.0
    for step in range(1000):
        # Alternate worst-case direction (aligned with P e) and random unit spheres.
        if step % 3 == 0 and float(np.linalg.norm(e)) > 1.0e-12:
            pe = cert.p_matrix @ e
            d_a = b_d.T @ pe
            w_a = (d_a / max(1.0e-12, float(np.linalg.norm(d_a)))) * (
                bounds.orbital_accel_bound + bounds.actuation_accel_bound
            )
            d_rp = -(b_d @ k_gain[:, :3]).T @ pe
            nav_p = (d_rp / max(1.0e-12, float(np.linalg.norm(d_rp)))) * bounds.nav_position_bound
            d_rv = -(b_d @ k_gain[:, 3:6]).T @ pe
            nav_v = (d_rv / max(1.0e-12, float(np.linalg.norm(d_rv)))) * bounds.nav_velocity_bound
        else:
            u1 = rng.normal(size=3)
            u2 = rng.normal(size=3)
            u3 = rng.normal(size=3)
            w_a = (u1 / np.linalg.norm(u1)) * (bounds.orbital_accel_bound + bounds.actuation_accel_bound)
            nav_p = (u2 / np.linalg.norm(u2)) * bounds.nav_position_bound
            nav_v = (u3 / np.linalg.norm(u3)) * bounds.nav_velocity_bound

        e = (
            cert.a_cl @ e
            + b_d @ w_a
            - b_d @ k_gain[:, :3] @ nav_p
            - b_d @ k_gain[:, 3:6] @ nav_v
        )
        assert cert.is_inside_invariant_set(e)
        max_pos_seen = max(max_pos_seen, float(np.linalg.norm(e[:3])))
        max_vel_seen = max(max_vel_seen, float(np.linalg.norm(e[3:6])))

    assert max_pos_seen <= cert.position_tube_radius + 1.0e-9
    assert max_vel_seen <= cert.velocity_tube_radius + 1.0e-9


def test_theorem4_nonlinear_j2_closed_loop_stays_inside_tube() -> None:
    """Verify real nonlinear two-body + J2 truth trajectory stays inside Lyapunov tube."""
    orbit = ChiefOrbitParameters(enable_j2=True)
    w_orb = estimate_workspace_hcw_residual_bound(orbit, max_position_radius=60.0, max_speed=1.5)
    dt = 0.05
    ctrl = LQRController(
        0.008,
        0.08,
        0.06,
        controller_type='lqr',
        mean_motion=orbit.mean_motion,
        control_dt=dt,
    )
    bounds = DisturbanceBounds(
        orbital_accel_bound=w_orb,
        actuation_accel_bound=1.0e-4,
        nav_position_bound=0.01,
        nav_velocity_bound=0.001,
    )
    cert = compute_lyapunov_tube_certificate(ctrl, bounds)

    hcw = HCWDynamics(orbit.mean_motion)
    nl = NonlinearOrbitalDynamics(orbit)
    rng = np.random.default_rng(123)

    nom_state = (15.0, -30.0, 8.0, 0.05, 0.02, -0.01)
    chief = orbit.initial_chief_eci()
    chaser = lvlh_to_chaser_eci(chief, nom_state)
    true_lvlh = nom_state

    # Propagate 30 s (600 control steps) of nominal trajectory + perturbed nonlinear J2 truth.
    for _ in range(600):
        u_nom = (0.001, -0.0005, 0.0003)
        # Noisy navigation measurement within bounds.
        np_dir = rng.normal(size=3)
        nv_dir = rng.normal(size=3)
        meas_state = (
            true_lvlh[0] + float(np_dir[0] / np.linalg.norm(np_dir)) * bounds.nav_position_bound,
            true_lvlh[1] + float(np_dir[1] / np.linalg.norm(np_dir)) * bounds.nav_position_bound,
            true_lvlh[2] + float(np_dir[2] / np.linalg.norm(np_dir)) * bounds.nav_position_bound,
            true_lvlh[3] + float(nv_dir[0] / np.linalg.norm(nv_dir)) * bounds.nav_velocity_bound,
            true_lvlh[4] + float(nv_dir[1] / np.linalg.norm(nv_dir)) * bounds.nav_velocity_bound,
            true_lvlh[5] + float(nv_dir[2] / np.linalg.norm(nv_dir)) * bounds.nav_velocity_bound,
        )
        u_cmd = ctrl.compute_control(
            meas_state,
            nom_state[:3],
            reference_velocity=nom_state[3:6],
            feedforward_acceleration=u_nom,
        )
        # Add bounded thruster actuation dispersion.
        ua_dir = rng.normal(size=3)
        u_actual = tuple(
            u_cmd[i] + float(ua_dir[i] / np.linalg.norm(ua_dir)) * bounds.actuation_accel_bound
            for i in range(3)
        )
        nom_state = hcw.rk4_step(nom_state, u_nom, dt)
        chief, chaser, true_lvlh = nl.step_pair(chief, chaser, u_actual, dt)

        err = np.asarray(true_lvlh) - np.asarray(nom_state)
        assert float(np.linalg.norm(err[:3])) <= cert.position_tube_radius + 1.0e-9
        assert cert.is_inside_invariant_set(err)
