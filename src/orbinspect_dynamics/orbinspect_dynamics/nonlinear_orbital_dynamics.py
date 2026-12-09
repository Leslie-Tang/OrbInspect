"""Nonlinear two-body + J2 orbital dynamics and LVLH relative-motion mapping.

This module provides a pure-Python/NumPy high-fidelity truth propagator for
evaluating HCW-planned orbital inspection trajectories under realistic orbital
perturbations (nonlinear Keplerian gravity + Earth J2 oblateness) without
requiring external astrodynamics binaries such as Basilisk.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math

import numpy as np

from orbinspect_dynamics.hcw_dynamics import HCWDynamics

Vector3 = tuple[float, float, float]
StateVector = tuple[float, float, float, float, float, float]
ControlVector = tuple[float, float, float]

# WGS-84 / EGM-96 Earth constants (SI units).
EARTH_MU: float = 3.986004418e14  # m^3 / s^2
EARTH_RADIUS: float = 6378137.0  # m
EARTH_J2: float = 1.08262668e-3  # dimensionless


@dataclass(frozen=True)
class ChiefOrbitParameters:
    """Nominal circular/near-circular chief orbit parameters in ECI."""

    semi_major_axis: float = 6798137.0  # ~420 km ISS altitude
    eccentricity: float = 0.0
    inclination_rad: float = math.radians(51.64)
    raan_rad: float = 0.0
    arg_perigee_rad: float = 0.0
    true_anomaly_rad: float = 0.0
    enable_j2: bool = True
    mu: float = EARTH_MU
    r_earth: float = EARTH_RADIUS
    j2: float = EARTH_J2

    @property
    def mean_motion(self) -> float:
        """Return Keplerian mean motion n = sqrt(mu / a^3) in rad/s."""
        return math.sqrt(self.mu / (self.semi_major_axis ** 3))

    def initial_chief_eci(self) -> np.ndarray:
        """Return initial chief ECI state [rx, ry, rz, vx, vy, vz] (m, m/s)."""
        a = self.semi_major_axis
        e = self.eccentricity
        p = a * (1.0 - e * e)
        nu = self.true_anomaly_rad
        r_mag = p / (1.0 + e * math.cos(nu))
        r_pqw = np.array([r_mag * math.cos(nu), r_mag * math.sin(nu), 0.0])
        v_scale = math.sqrt(self.mu / p)
        v_pqw = np.array([-v_scale * math.sin(nu), v_scale * (e + math.cos(nu)), 0.0])

        rot = _pqw_to_eci_matrix(
            self.raan_rad, self.inclination_rad, self.arg_perigee_rad
        )
        return np.concatenate([rot @ r_pqw, rot @ v_pqw])


def _pqw_to_eci_matrix(raan: float, inc: float, argp: float) -> np.ndarray:
    """Return 3x3 direction cosine matrix from perifocal (PQW) to ECI."""
    cO, sO = math.cos(raan), math.sin(raan)
    ci, si = math.cos(inc), math.sin(inc)
    cw, sw = math.cos(argp), math.sin(argp)
    return np.array([
        [cO * cw - sO * sw * ci, -cO * sw - sO * cw * ci, sO * si],
        [sO * cw + cO * sw * ci, -sO * sw + cO * cw * ci, -cO * si],
        [sw * si, cw * si, ci],
    ], dtype=float)


def lvlh_frame_from_chief_eci(
    chief_eci: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Return (C_lvlh_from_eci, omega_lvlh_in_lvlh) from chief ECI state.

    LVLH axes follow the OrbInspect convention:
      - x (radial): unit(r_c)
      - z (cross-track): unit(r_c x v_c)
      - y (along-track): z x x
    """
    r_c = chief_eci[:3]
    v_c = chief_eci[3:6]
    r_norm = float(np.linalg.norm(r_c))
    if r_norm <= 0.0:
        raise ValueError('chief position norm must be positive')
    x_hat = r_c / r_norm
    h_vec = np.cross(r_c, v_c)
    h_norm = float(np.linalg.norm(h_vec))
    if h_norm <= 0.0:
        raise ValueError('chief angular momentum must be nonzero')
    z_hat = h_vec / h_norm
    y_hat = np.cross(z_hat, x_hat)
    c_lvlh_eci = np.vstack([x_hat, y_hat, z_hat])
    omega_eci = h_vec / (r_norm * r_norm)
    omega_lvlh = c_lvlh_eci @ omega_eci
    return c_lvlh_eci, omega_lvlh


def lvlh_to_chaser_eci(
    chief_eci: np.ndarray,
    rel_lvlh: Sequence[float],
) -> np.ndarray:
    """Map LVLH relative state [r_lvlh, v_lvlh] to chaser inertial ECI state."""
    c_lvlh_eci, omega_lvlh = lvlh_frame_from_chief_eci(chief_eci)
    c_eci_lvlh = c_lvlh_eci.T
    r_rel = np.asarray(rel_lvlh[:3], dtype=float)
    v_rel = np.asarray(rel_lvlh[3:6], dtype=float)
    r_chaser = chief_eci[:3] + c_eci_lvlh @ r_rel
    v_chaser = chief_eci[3:6] + c_eci_lvlh @ (v_rel + np.cross(omega_lvlh, r_rel))
    return np.concatenate([r_chaser, v_chaser])


def chaser_eci_to_lvlh(
    chief_eci: np.ndarray,
    chaser_eci: np.ndarray,
) -> StateVector:
    """Map chief and chaser ECI states to LVLH relative state."""
    c_lvlh_eci, omega_lvlh = lvlh_frame_from_chief_eci(chief_eci)
    dr_eci = chaser_eci[:3] - chief_eci[:3]
    dv_eci = chaser_eci[3:6] - chief_eci[3:6]
    r_lvlh = c_lvlh_eci @ dr_eci
    v_lvlh = c_lvlh_eci @ dv_eci - np.cross(omega_lvlh, r_lvlh)
    return (
        float(r_lvlh[0]),
        float(r_lvlh[1]),
        float(r_lvlh[2]),
        float(v_lvlh[0]),
        float(v_lvlh[1]),
        float(v_lvlh[2]),
    )


class NonlinearOrbitalDynamics:
    """Propagate chief and chaser in ECI under two-body + J2 gravity."""

    def __init__(self, orbit: ChiefOrbitParameters | None = None) -> None:
        self.orbit = orbit or ChiefOrbitParameters()
        self.chief_eci = self.orbit.initial_chief_eci()

    def gravitational_acceleration(self, r_eci: np.ndarray) -> np.ndarray:
        """Compute two-body (+ optional J2) gravitational acceleration in ECI."""
        r2 = float(np.dot(r_eci, r_eci))
        r = math.sqrt(r2)
        if r <= 0.0:
            raise ValueError('orbital radius must be positive')
        a_tb = -self.orbit.mu * r_eci / (r2 * r)
        if not self.orbit.enable_j2:
            return a_tb
        z2_r2 = (r_eci[2] * r_eci[2]) / r2
        factor = (
            -1.5
            * self.orbit.j2
            * self.orbit.mu
            * (self.orbit.r_earth ** 2)
            / (r2 * r2 * r)
        )
        a_j2 = factor * np.array([
            r_eci[0] * (1.0 - 5.0 * z2_r2),
            r_eci[1] * (1.0 - 5.0 * z2_r2),
            r_eci[2] * (3.0 - 5.0 * z2_r2),
        ], dtype=float)
        return a_tb + a_j2

    def _eci_derivative(
        self,
        state_eci: np.ndarray,
        accel_eci: np.ndarray,
    ) -> np.ndarray:
        r = state_eci[:3]
        v = state_eci[3:6]
        a = self.gravitational_acceleration(r) + accel_eci
        return np.concatenate([v, a])

    def _rk4_eci(
        self,
        state_eci: np.ndarray,
        accel_eci: np.ndarray,
        dt: float,
    ) -> np.ndarray:
        k1 = self._eci_derivative(state_eci, accel_eci)
        k2 = self._eci_derivative(state_eci + 0.5 * dt * k1, accel_eci)
        k3 = self._eci_derivative(state_eci + 0.5 * dt * k2, accel_eci)
        k4 = self._eci_derivative(state_eci + dt * k3, accel_eci)
        return state_eci + (dt / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4)

    def step_pair(
        self,
        chief_eci: np.ndarray,
        chaser_eci: np.ndarray,
        control_lvlh: Sequence[float],
        dt: float,
    ) -> tuple[np.ndarray, np.ndarray, StateVector]:
        """Advance (chief_eci, chaser_eci) by dt with LVLH control acceleration."""
        if dt <= 0.0:
            raise ValueError('dt must be positive')
        c_lvlh_eci, _ = lvlh_frame_from_chief_eci(chief_eci)
        u_eci = c_lvlh_eci.T @ np.asarray(control_lvlh, dtype=float)
        zero = np.zeros(3, dtype=float)
        next_chief = self._rk4_eci(chief_eci, zero, dt)
        next_chaser = self._rk4_eci(chaser_eci, u_eci, dt)
        next_lvlh = chaser_eci_to_lvlh(next_chief, next_chaser)
        return next_chief, next_chaser, next_lvlh

    def hcw_acceleration_residual(
        self,
        chief_eci: np.ndarray,
        rel_lvlh: Sequence[float],
        control_lvlh: Sequence[float] = (0.0, 0.0, 0.0),
        dt_probe: float = 0.1,
    ) -> np.ndarray:
        """Compute instantaneous LVLH state-derivative residual (nonlinear - HCW).

        Returns a 6-vector residual in [m/s, m/s^2] evaluated by comparing a
        small RK4 step of the nonlinear two-body+J2 truth model against the
        linear HCW model with the chief's nominal mean motion.
        """
        chaser_eci = lvlh_to_chaser_eci(chief_eci, rel_lvlh)
        _, _, next_nl = self.step_pair(chief_eci, chaser_eci, control_lvlh, dt_probe)
        hcw = HCWDynamics(self.orbit.mean_motion)
        next_hcw = hcw.rk4_step(rel_lvlh, control_lvlh, dt_probe)
        return (np.asarray(next_nl) - np.asarray(next_hcw)) / dt_probe


def estimate_workspace_hcw_residual_bound(
    orbit: ChiefOrbitParameters,
    *,
    max_position_radius: float = 80.0,
    max_speed: float = 2.0,
    dt_probe: float = 0.1,
    safety_factor: float = 1.35,
) -> float:
    """Compute a conservative upper bound (m/s^2) on ||a_nonlinear - a_HCW||_2.

    Propagates the chief under full two-body + J2 gravity across one orbital
    period (capturing osculating J2 eccentricity and nodal-rate drift) and
    evaluates the relative acceleration mismatch across workspace extremes.
    """
    if max_position_radius <= 0.0 or max_speed < 0.0 or safety_factor < 1.0:
        raise ValueError('invalid workspace residual bound arguments')
    dyn = NonlinearOrbitalDynamics(orbit)
    period_s = 2.0 * math.pi / orbit.mean_motion
    # Sample 5 propagated chief states along one full J2-perturbed orbit.
    chief_states: list[np.ndarray] = [orbit.initial_chief_eci()]
    curr = chief_states[0].copy()
    zero = np.zeros(3, dtype=float)
    seg_dt = 30.0
    steps_per_quarter = max(1, int(round((0.25 * period_s) / seg_dt)))
    for _ in range(4):
        for _s in range(steps_per_quarter):
            curr = dyn._rk4_eci(curr, zero, seg_dt)
        chief_states.append(curr.copy())

    max_res = 0.0
    signs = (-1.0, 1.0)
    r_comp = max_position_radius / math.sqrt(3.0)
    v_comp = max_speed / math.sqrt(3.0)
    for chief_eci in chief_states:
        for sx in signs:
            for sy in signs:
                for sz in signs:
                    rel = (
                        sx * r_comp,
                        sy * r_comp,
                        sz * r_comp,
                        sx * v_comp,
                        sy * v_comp,
                        sz * v_comp,
                    )
                    res = dyn.hcw_acceleration_residual(
                        chief_eci, rel, dt_probe=dt_probe
                    )
                    acc_res = float(np.linalg.norm(res[3:6]))
                    if acc_res > max_res:
                        max_res = acc_res
    return safety_factor * max_res
