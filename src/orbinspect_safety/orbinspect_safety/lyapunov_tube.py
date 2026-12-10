"""Lyapunov invariant tracking-tube and continuous-time clearance certificate.

Implements the mathematical certificate behind Theorem 4:
For discrete-time closed-loop tracking error dynamics

    e_{k+1} = A_cl e_k + G_w w_k,   ||w_k||_2 <= w_bar,

where A_cl = A_d - B_d K is Schur-stable, the discrete Lyapunov equation

    A_cl^T P A_cl - P = -Q_L   (P > 0, Q_L > 0)

defines the P-norm contraction factor

    gamma = sqrt(lambda_max(P^{-1/2} A_cl^T P A_cl P^{-1/2}))
          = sqrt(1 - lambda_min(P^{-1/2} Q_L P^{-1/2})) < 1.

Consequently, the ellipsoidal set E(P, rho_inf) = {e : ||e||_P <= rho_inf} with

    rho_inf = (||P^{1/2} G_w||_2 * w_bar) / (1 - gamma)

is positively invariant under all bounded disturbances ||w_k||_2 <= w_bar.
Projecting E(P, rho_inf) onto position and velocity subspaces gives exact
Euclidean tube radii r_tube and v_tube, which combine with the 1-Lipschitz
swept-segment bound to certify continuous-time collision-free clearance.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math

import numpy as np
from scipy.linalg import solve_discrete_lyapunov, sqrtm

from orbinspect_control.lqr_controller import LQRController


@dataclass(frozen=True)
class DisturbanceBounds:
    """Bounded perturbation parameters entering the closed-loop error dynamics."""

    orbital_accel_bound: float = 2.0e-5  # m/s^2 (nonlinear two-body + J2 residual)
    actuation_accel_bound: float = 2.0e-4  # m/s^2 (thruster magnitude/alignment error)
    nav_position_bound: float = 0.02  # m (navigation position estimation error)
    nav_velocity_bound: float = 0.002  # m/s (navigation velocity estimation error)

    def __post_init__(self) -> None:
        for name in (
            'orbital_accel_bound',
            'actuation_accel_bound',
            'nav_position_bound',
            'nav_velocity_bound',
        ):
            if getattr(self, name) < 0.0:
                raise ValueError(f'{name} must be non-negative')


@dataclass(frozen=True)
class LyapunovTubeCertificate:
    """Positively invariant tracking-tube radii and Lyapunov certification data."""

    p_matrix: np.ndarray
    a_cl: np.ndarray
    contraction_gamma: float
    disturbance_gain_accel: float
    disturbance_gain_nav_pos: float
    disturbance_gain_nav_vel: float
    step_disturbance_p_bound: float
    invariant_p_radius: float
    position_tube_radius: float
    velocity_tube_radius: float
    continuous_position_tube_radius: float
    control_dt: float
    total_accel_disturbance_bound: float
    max_feedback_accel: float = 0.0
    max_error_accel: float = 0.0

    def is_inside_invariant_set(self, error_state: Sequence[float]) -> bool:
        """Return whether a 6D error vector lies inside E(P, rho_inf)."""
        err = np.asarray(error_state, dtype=float)
        if err.shape != (6,):
            raise ValueError('error_state must have length 6')
        p_norm = math.sqrt(max(0.0, float(err.T @ self.p_matrix @ err)))
        return p_norm <= self.invariant_p_radius + 1.0e-12

    def required_nominal_clearance(
        self,
        *,
        vehicle_radius: float,
        safety_margin: float,
        nominal_segment_length: float,
        nominal_max_accel: float,
        sample_dt: float,
    ) -> float:
        """Return minimum nominal endpoint surface distance guaranteeing continuous-time safety.

        By the 1-Lipschitz property of Euclidean distance to a closed mesh and
        quadratic chord-to-curve error bound on [t_k, t_{k+1}]:

            d_mesh(r(t)) >= min(d_k, d_{k+1})
                            - 0.5 * ||r_{k+1} - r_k||_2
                            - 0.125 * a_nom_max * sample_dt^2
                            - r_tube_cont.
        """
        if vehicle_radius < 0.0 or safety_margin < 0.0:
            raise ValueError('vehicle_radius and safety_margin must be non-negative')
        if nominal_segment_length < 0.0 or nominal_max_accel < 0.0 or sample_dt <= 0.0:
            raise ValueError('invalid segment parameters')
        chord_half = 0.5 * nominal_segment_length
        curvature_term = 0.125 * nominal_max_accel * (sample_dt ** 2)
        return (
            vehicle_radius
            + safety_margin
            + self.continuous_position_tube_radius
            + chord_half
            + curvature_term
        )


def compute_lyapunov_tube_certificate(
    controller: LQRController,
    disturbances: DisturbanceBounds,
    *,
    q_lyapunov: np.ndarray | None = None,
) -> LyapunovTubeCertificate:
    """Compute the exact discrete Lyapunov invariant tube for an LQR tracker.

    The closed-loop discrete error dynamics under bounded orbital acceleration
    disturbance w_a, actuation disturbance w_u, and navigation error
    (delta_r, delta_v) fed through -K are:

        e_{k+1} = (A_d - B_d K) e_k + B_d (w_a + w_u) - B_d K [delta_r; delta_v].

    Applying triangle inequality in the P-norm yields the exact minimal
    invariant P-radius rho_inf and exact Euclidean projections r_tube, v_tube.
    """
    if controller.lqr_gain is None:
        raise ValueError('Lyapunov tube certificate requires an LQR/MPC controller with lqr_gain')

    a_d = np.asarray(controller.a_d, dtype=float)
    b_d = np.asarray(controller.b_d, dtype=float)
    k_gain = np.asarray(controller.lqr_gain, dtype=float)
    a_cl = a_d - b_d @ k_gain

    spectral_radius = float(np.max(np.abs(np.linalg.eigvals(a_cl))))
    if spectral_radius >= 1.0:
        raise ValueError(
            f'closed-loop matrix A_cl is not Schur stable (rho={spectral_radius:.6f})'
        )

    if q_lyapunov is None:
        # Match state scaling of LQR Q so P is well-conditioned across pos/vel.
        q_mat = np.asarray(controller.q, dtype=float).copy()
    else:
        q_mat = np.asarray(q_lyapunov, dtype=float)
        if q_mat.shape != (6, 6):
            raise ValueError('q_lyapunov must be 6x6')

    # solve_discrete_lyapunov(A, Q) solves A X A^T - X = -Q; pass A_cl^T for A_cl^T P A_cl - P = -Q.
    p_mat = solve_discrete_lyapunov(a_cl.T, q_mat)
    p_mat = 0.5 * (p_mat + p_mat.T)

    eigvals_p = np.linalg.eigvalsh(p_mat)
    if float(np.min(eigvals_p)) <= 0.0:
        raise RuntimeError('Lyapunov solution P is not positive definite')

    p_half = np.real(sqrtm(p_mat))
    p_inv = np.linalg.inv(p_mat)
    p_inv_half = np.real(sqrtm(p_inv))

    # Exact P-norm contraction factor: ||P^{1/2} A_cl P^{-1/2}||_2 < 1.
    m_mat = p_half @ a_cl @ p_inv_half
    gamma = float(np.linalg.norm(m_mat, ord=2))
    if gamma >= 1.0:
        raise RuntimeError(f'unexpected non-contractive P-norm factor gamma={gamma:.6f}')

    # Exact induced 2-to-P disturbance channel gains.
    g_accel = b_d  # 6x3
    g_nav_pos = -b_d @ k_gain[:, :3]  # 6x3
    g_nav_vel = -b_d @ k_gain[:, 3:6]  # 6x3

    gain_accel = float(np.linalg.norm(p_half @ g_accel, ord=2))
    gain_nav_pos = float(np.linalg.norm(p_half @ g_nav_pos, ord=2))
    gain_nav_vel = float(np.linalg.norm(p_half @ g_nav_vel, ord=2))

    total_accel_w = disturbances.orbital_accel_bound + disturbances.actuation_accel_bound
    step_p_bound = (
        gain_accel * total_accel_w
        + gain_nav_pos * disturbances.nav_position_bound
        + gain_nav_vel * disturbances.nav_velocity_bound
    )
    rho_inf = step_p_bound / (1.0 - gamma)

    # Exact Euclidean projection radii: max_{e^T P e <= rho^2} ||C e||_2 = rho * sqrt(lambda_max(C P^{-1} C^T)).
    r_tube = rho_inf * math.sqrt(float(np.max(np.linalg.eigvalsh(p_inv[:3, :3]))))
    v_tube = rho_inf * math.sqrt(float(np.max(np.linalg.eigvalsh(p_inv[3:6, 3:6]))))

    # Worst-case LQR feedback acceleration norm on E(P, rho_inf) with bounded nav noise:
    #   ||-K_d (e + delta)||_2 <= ||K_{d,r}||_2 (r_tube + e_bar_r) + ||K_{d,v}||_2 (v_tube + e_bar_v).
    k_r_norm = float(np.linalg.norm(k_gain[:, :3], ord=2))
    k_v_norm = float(np.linalg.norm(k_gain[:, 3:6], ord=2))
    max_feedback_accel = (
        k_r_norm * (r_tube + disturbances.nav_position_bound)
        + k_v_norm * (v_tube + disturbances.nav_velocity_bound)
    )

    # Rigorous continuous-time tracking-error acceleration bound on [t_k, t_{k+1}]:
    #   ||ddot{e}_r(t)||_2 <= 3 n^2 r_tube + 2 n v_tube + u_fb_max + w_bar_a.
    n_orb = float(controller.mean_motion)
    max_error_accel = (
        3.0 * (n_orb ** 2) * r_tube
        + 2.0 * n_orb * v_tube
        + max_feedback_accel
        + total_accel_w
    )

    # Inter-sample continuous-time position excursion over half a control step dt/2.
    dt = float(controller.control_dt)
    r_tube_cont = r_tube + 0.5 * v_tube * dt + 0.125 * max_error_accel * (dt ** 2)

    return LyapunovTubeCertificate(
        p_matrix=p_mat,
        a_cl=a_cl,
        contraction_gamma=gamma,
        disturbance_gain_accel=gain_accel,
        disturbance_gain_nav_pos=gain_nav_pos,
        disturbance_gain_nav_vel=gain_nav_vel,
        step_disturbance_p_bound=step_p_bound,
        invariant_p_radius=rho_inf,
        position_tube_radius=r_tube,
        velocity_tube_radius=v_tube,
        continuous_position_tube_radius=r_tube_cont,
        control_dt=dt,
        total_accel_disturbance_bound=total_accel_w,
        max_feedback_accel=max_feedback_accel,
        max_error_accel=max_error_accel,
    )
