"""Time-varying orbital illumination, slew-rate, and multi-TOF passive-safe SOOA library.

Extends the static 90 s rest-to-rest SOOA abstraction to an astrodynamics-coupled
multi-mode arc library featuring:
  1. Variable time-of-flight (TOF) HCW minimum-energy transfers (trading delta-v
     against transfer time and visibility windows).
  2. Exact closed-form HCW passive-abort free-drift safety auditing (enabled by
     default).
  3. Continuous-time Lyapunov tracking-tube + 1-Lipschitz chord clearance checks.
  4. Attitude slew-rate and exposure dwell feasibility checks.
  5. Time-varying LVLH Sun-vector rotation, Earth cylindrical eclipse, target
     solar incidence, full-mesh shadow raycasting, and camera Sun-exclusion.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import math

import numpy as np

from orbinspect_dynamics.hcw_dynamics import HCWDynamics
from orbinspect_dynamics.nonlinear_orbital_dynamics import EARTH_RADIUS
from orbinspect_guidance.mesh_spatial_index import TriangleSpatialIndex

Vector3 = tuple[float, float, float]
StateVector = tuple[float, float, float, float, float, float]


def hcw_state_transition_matrix(n: float, t: float) -> np.ndarray:
    """Return exact 6x6 closed-form HCW state transition matrix Phi(t)."""
    nt = n * t
    c = math.cos(nt)
    s = math.sin(nt)
    return np.array([
        [4.0 - 3.0 * c, 0.0, 0.0, s / n, 2.0 * (1.0 - c) / n, 0.0],
        [6.0 * (s - nt), 1.0, 0.0, -2.0 * (1.0 - c) / n, (4.0 * s - 3.0 * nt) / n, 0.0],
        [0.0, 0.0, c, 0.0, 0.0, s / n],
        [3.0 * n * s, 0.0, 0.0, c, 2.0 * s, 0.0],
        [-6.0 * n * (1.0 - c), 0.0, 0.0, -2.0 * s, 4.0 * c - 3.0, 0.0],
        [0.0, 0.0, -n * s, 0.0, 0.0, c],
    ], dtype=float)


def rk4_hcw_step_matrices(n: float, dt: float) -> tuple[np.ndarray, np.ndarray]:
    """Return exact linear RK4 discrete matrices (A_d, B_d) for piecewise-constant u."""
    hcw = HCWDynamics(n)
    a_d = np.zeros((6, 6), dtype=float)
    b_d = np.zeros((6, 3), dtype=float)
    zero_u = (0.0, 0.0, 0.0)
    zero_x = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    for col in range(6):
        e_x = [0.0] * 6
        e_x[col] = 1.0
        a_d[:, col] = hcw.rk4_step(e_x, zero_u, dt)
    for col in range(3):
        e_u = [0.0, 0.0, 0.0]
        e_u[col] = 1.0
        b_d[:, col] = hcw.rk4_step(zero_x, e_u, dt)
    return a_d, b_d


@dataclass(frozen=True)
class OrbitalIlluminationModel:
    """Time-varying LVLH Sun-vector, Earth eclipse, and camera glare model."""

    mean_motion: float = 0.0011313666536110225
    initial_sun_phase_rad: float = 0.35
    beta_angle_rad: float = math.radians(20.0)
    orbit_radius_m: float = 6798137.0
    earth_radius_m: float = EARTH_RADIUS
    max_solar_incidence_deg: float = 82.0
    sun_exclusion_angle_deg: float = 25.0
    enable_earth_eclipse: bool = True
    shadow_ray_length_m: float = 400.0
    shadow_surface_offset_m: float = 0.05

    def sun_unit_vector(self, time_s: float) -> Vector3:
        """Return unit vector pointing from station toward the Sun in LVLH at time_s.

        As the chief advances by +n*t around +z (orbit normal), an inertially
        fixed Sun direction rotates by -n*t in the LVLH frame.
        """
        phi = self.initial_sun_phase_rad - self.mean_motion * float(time_s)
        cb = math.cos(self.beta_angle_rad)
        sb = math.sin(self.beta_angle_rad)
        return (cb * math.cos(phi), cb * math.sin(phi), sb)

    def in_earth_eclipse(self, time_s: float) -> bool:
        """Return whether the chief is inside Earth's cylindrical umbra at time_s."""
        if not self.enable_earth_eclipse:
            return False
        sx, sy, sz = self.sun_unit_vector(time_s)
        if sx >= 0.0:
            return False
        # Perpendicular distance from Earth-Sun line is a * sqrt(sy^2 + sz^2).
        perp_dist = self.orbit_radius_m * math.hypot(sy, sz)
        return perp_dist < self.earth_radius_m

    def camera_avoids_sun_glare(
        self,
        boresight_unit: Sequence[float],
        time_s: float,
    ) -> bool:
        """Return whether camera boresight stays outside the Sun-exclusion cone."""
        sx, sy, sz = self.sun_unit_vector(time_s)
        cos_angle = (
            float(boresight_unit[0]) * sx
            + float(boresight_unit[1]) * sy
            + float(boresight_unit[2]) * sz
        )
        return cos_angle <= math.cos(math.radians(self.sun_exclusion_angle_deg))

    def target_illuminated(
        self,
        target_position: Sequence[float],
        target_normal: Sequence[float],
        time_s: float,
        *,
        mesh_index: TriangleSpatialIndex | None = None,
    ) -> bool:
        """Return whether a surface sample receives unobstructed sunlight at time_s."""
        if self.in_earth_eclipse(time_s):
            return False
        sx, sy, sz = self.sun_unit_vector(time_s)
        nx, ny, nz = (
            float(target_normal[0]),
            float(target_normal[1]),
            float(target_normal[2]),
        )
        n_norm = math.sqrt(nx * nx + ny * ny + nz * nz)
        if n_norm <= 0.0:
            return False
        cos_inc = (nx * sx + ny * sy + nz * sz) / n_norm
        if cos_inc < math.cos(math.radians(self.max_solar_incidence_deg)):
            return False
        if mesh_index is not None:
            px, py, pz = (
                float(target_position[0]),
                float(target_position[1]),
                float(target_position[2]),
            )
            eps = self.shadow_surface_offset_m
            start = (
                px + eps * (nx / n_norm),
                py + eps * (ny / n_norm),
                pz + eps * (nz / n_norm),
            )
            end = (
                start[0] + self.shadow_ray_length_m * sx,
                start[1] + self.shadow_ray_length_m * sy,
                start[2] + self.shadow_ray_length_m * sz,
            )
            if mesh_index.intersects_segment(start, end, min_fraction=0.0, max_fraction=1.0):
                return False
        return True


def boresight_slew_angle_rad(
    source_boresight: Sequence[float],
    target_boresight: Sequence[float],
) -> float:
    """Return minimum angular slew (rad) between two unit camera boresights."""
    b1 = np.asarray(source_boresight, dtype=float)
    b2 = np.asarray(target_boresight, dtype=float)
    n1 = float(np.linalg.norm(b1))
    n2 = float(np.linalg.norm(b2))
    if n1 <= 0.0 or n2 <= 0.0:
        return 0.0
    cos_val = float(np.dot(b1, b2) / (n1 * n2))
    return math.acos(max(-1.0, min(1.0, cos_val)))


@dataclass(frozen=True)
class MultiModeArcConfig:
    """Parameters for constructing and auditing variable-TOF passive-safe SOOAs."""

    mean_motion: float = 0.0011313666536110225
    tof_modes_s: tuple[float, ...] = (90.0, 180.0, 300.0, 420.0)
    integration_dt: float = 3.0
    max_acceleration: float = 0.060
    feedback_acceleration_margin: float = 0.008  # reserves u_fb_max so ||u_ff - K(e+delta)|| <= u_max
    max_speed: float = 2.0
    vehicle_radius: float = 0.80
    safety_margin: float = 2.0
    lyapunov_tube_radius: float = 0.25
    terminal_position_tolerance: float = 0.5
    terminal_velocity_tolerance: float = 0.05
    enable_passive_safety: bool = True
    passive_drift_horizon_s: float = 600.0
    passive_drift_step_s: float = 15.0
    passive_clearance_margin: float = 2.0
    max_slew_rate_rad_s: float = math.radians(2.0)  # 2 deg/s spacecraft slew
    dwell_time_s: float = 15.0
    # Composite graph stage cost weights: l = w_dv*dv + w_t*tau + w_e*rms + w_a
    weight_delta_v: float = 5.0
    weight_time: float = 0.015
    weight_rms_error: float = 0.05
    weight_action: float = 0.05


@dataclass(frozen=True)
class AuditedMultiModeArc:
    """One audited directed SOOA edge for a specific (source, target, tof_s) mode."""

    source_index: int  # 0 = initial state, 1..M = candidate views
    target_index: int  # 1..M
    tof_s: float
    delta_v: float
    stage_cost: float
    rms_distance: float
    min_continuous_clearance: float
    passive_drift_margin: float | None
    peak_acceleration: float
    max_speed: float
    terminal_position_error: float
    terminal_velocity_error: float
    slew_time_s: float
    feasible: bool
    rejection_reasons: tuple[str, ...] = ()


class MultiModeSooaBuilder:
    """Build and audit variable-TOF passive-safe HCW arcs with cached BVP maps."""

    def __init__(
        self,
        config: MultiModeArcConfig,
        *,
        surface_distance_fn: Callable[[Vector3], float],
        segment_intersects_fn: Callable[[Vector3, Vector3], bool] | None = None,
        bounding_sphere: tuple[Vector3, float] | None = None,
        capped_distance_fn: Callable[[Vector3, float], float] | None = None,
    ) -> None:
        self.config = config
        self._surface_distance = surface_distance_fn
        self._segment_intersects = segment_intersects_fn
        self._bounding_sphere = bounding_sphere
        self._capped_distance = capped_distance_fn
        self._a_d, self._b_d = rk4_hcw_step_matrices(
            config.mean_motion, config.integration_dt
        )
        self._bvp_cache: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        self._drift_stms: tuple[np.ndarray, ...] = self._build_drift_stms()

    def _query_distance_at_least(self, point: Vector3, threshold: float) -> float:
        """Return exact distance if < threshold, or an exact lower bound >= threshold."""
        lb_d = self._sphere_lower_bound_distance(point)
        if lb_d >= threshold:
            return lb_d
        if self._capped_distance is not None:
            return float(self._capped_distance(point, threshold))
        return float(self._surface_distance(point))

    def _sphere_lower_bound_distance(self, point: Vector3) -> float:
        """Exact O(1) lower bound on surface distance from mesh bounding sphere."""
        if self._bounding_sphere is None:
            return -math.inf
        center, radius = self._bounding_sphere
        return math.dist(point, center) - radius

    def _build_drift_stms(self) -> tuple[np.ndarray, ...]:
        if not self.config.enable_passive_safety or self.config.passive_drift_horizon_s <= 0.0:
            return ()
        steps = max(
            1,
            int(math.ceil(self.config.passive_drift_horizon_s / self.config.passive_drift_step_s)),
        )
        return tuple(
            hcw_state_transition_matrix(
                self.config.mean_motion,
                min(self.config.passive_drift_horizon_s, k * self.config.passive_drift_step_s),
            )
            for k in range(1, steps + 1)
        )

    def _bvp_operators(self, steps: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Return cached (A_d^K, B_K, B_K^T (B_K B_K^T)^{-1}) for minimum-energy BVP."""
        cached = self._bvp_cache.get(steps)
        if cached is not None:
            return cached
        a_pow = np.eye(6, dtype=float)
        # B_K columns in reverse order: [A^{K-1} B, ..., A B, B]
        blocks = []
        for _ in range(steps):
            blocks.append(a_pow @ self._b_d)
            a_pow = self._a_d @ a_pow
        blocks.reverse()
        b_k = np.hstack(blocks)  # 6 x (3*steps)
        gram = b_k @ b_k.T  # 6 x 6
        pinv_t = np.linalg.solve(gram, b_k).T  # (3*steps) x 6
        result = (a_pow, b_k, pinv_t)
        self._bvp_cache[steps] = result
        return result

    def solve_minimum_energy_transfer(
        self,
        source_state: Sequence[float],
        target_position: Sequence[float],
        tof_s: float,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Solve minimum-energy piecewise-constant HCW transfer to rest at target.

        Returns (states[0..K] of shape (K+1, 6), controls[0..K-1] of shape (K, 3)).
        """
        dt = self.config.integration_dt
        steps = max(2, int(round(tof_s / dt)))
        a_k, _b_k, pinv_t = self._bvp_operators(steps)
        x0 = np.asarray(source_state, dtype=float)
        x_goal = np.array([
            float(target_position[0]),
            float(target_position[1]),
            float(target_position[2]),
            0.0,
            0.0,
            0.0,
        ], dtype=float)
        u_flat = pinv_t @ (x_goal - a_k @ x0)
        controls = u_flat.reshape(steps, 3)

        states = np.empty((steps + 1, 6), dtype=float)
        states[0] = x0
        for k in range(steps):
            states[k + 1] = self._a_d @ states[k] + self._b_d @ controls[k]
        return states, controls

    def audit_arc(
        self,
        source_index: int,
        target_index: int,
        source_state: Sequence[float],
        target_position: Sequence[float],
        source_boresight: Sequence[float],
        target_boresight: Sequence[float],
        tof_s: float,
    ) -> AuditedMultiModeArc:
        """Generate and audit a single (source, target, tof_s) SOOA candidate."""
        cfg = self.config
        dt = cfg.integration_dt
        states, controls = self.solve_minimum_energy_transfer(
            source_state, target_position, tof_s
        )
        u_norms = np.linalg.norm(controls, axis=1)
        peak_accel = float(np.max(u_norms))
        delta_v = float(np.sum(u_norms) * dt)

        post_states = states[1:]
        v_norms = np.linalg.norm(post_states[:, 3:6], axis=1)
        max_speed = float(np.max(v_norms))

        target_pos_arr = np.asarray(target_position, dtype=float)
        pos_diffs = post_states[:, :3] - target_pos_arr
        rms_distance = float(math.sqrt(float(np.mean(np.sum(pos_diffs * pos_diffs, axis=1)))))
        terminal_pos_err = float(np.linalg.norm(post_states[-1, :3] - target_pos_arr))
        terminal_vel_err = float(np.linalg.norm(post_states[-1, 3:6]))

        # Slew-rate + dwell audit.
        slew_angle = boresight_slew_angle_rad(source_boresight, target_boresight)
        slew_time = (
            slew_angle / cfg.max_slew_rate_rad_s
            if cfg.max_slew_rate_rad_s > 0.0
            else 0.0
        )

        # Early check of cheap kinematic/slew constraints before expensive mesh audits.
        reasons: list[str] = []
        max_ff_accel = max(0.0, cfg.max_acceleration - cfg.feedback_acceleration_margin)
        if peak_accel > max_ff_accel + 1.0e-9:
            reasons.append('acceleration')
        if max_speed > cfg.max_speed + 1.0e-9:
            reasons.append('speed')
        if terminal_pos_err > cfg.terminal_position_tolerance + 1.0e-9:
            reasons.append('terminal_position')
        if terminal_vel_err > cfg.terminal_velocity_tolerance + 1.0e-9:
            reasons.append('terminal_velocity')
        if slew_time + cfg.dwell_time_s > tof_s + 1.0e-9:
            reasons.append('slew_dwell')

        # Continuous-time Lyapunov tube + 1-Lipschitz chord clearance audit.
        base_clearance_req = (
            cfg.vehicle_radius + cfg.safety_margin + cfg.lyapunov_tube_radius
        )
        max_pos_norm = float(np.max(np.linalg.norm(states[:, :3], axis=1)))
        a_nom_max = (
            peak_accel
            + 3.0 * (cfg.mean_motion ** 2) * max_pos_norm
            + 2.0 * cfg.mean_motion * max_speed
        )
        curvature_pad = 0.125 * a_nom_max * (dt ** 2)

        min_cont_clearance = math.inf
        swept_hit = False
        endpoint_dists: list[float] = []
        if not reasons:
            active_cutoff = base_clearance_req + 0.5 * cfg.max_speed * dt + curvature_pad + 1.0
            for s in states:
                pt = (float(s[0]), float(s[1]), float(s[2]))
                endpoint_dists.append(self._query_distance_at_least(pt, active_cutoff))
            for k in range(len(states) - 1):
                p0 = (float(states[k, 0]), float(states[k, 1]), float(states[k, 2]))
                p1 = (float(states[k + 1, 0]), float(states[k + 1, 1]), float(states[k + 1, 2]))
                seg_len = math.dist(p0, p1)
                seg_clearance = (
                    min(endpoint_dists[k], endpoint_dists[k + 1])
                    - 0.5 * seg_len
                    - curvature_pad
                    - base_clearance_req
                )
                if seg_clearance < min_cont_clearance:
                    min_cont_clearance = seg_clearance
                # Only run BVH swept intersection when segment is near the mesh.
                if (
                    self._segment_intersects is not None
                    and min(endpoint_dists[k], endpoint_dists[k + 1]) <= 0.5 * seg_len + base_clearance_req + 1.0
                    and self._segment_intersects(p0, p1)
                ):
                    swept_hit = True
                    min_cont_clearance = min(min_cont_clearance, -base_clearance_req)
                    break
            if min_cont_clearance < 0.0 or swept_hit:
                reasons.append('tube_clearance')

        # Exact closed-form HCW passive-abort free-drift audit (only for active-feasible arcs).
        passive_margin: float | None = None
        if not reasons and cfg.enable_passive_safety and self._drift_stms:
            passive_req = (
                cfg.vehicle_radius
                + cfg.passive_clearance_margin
                + cfg.lyapunov_tube_radius
            )
            drift_dt = cfg.passive_drift_step_s
            # Audit start, quarter/mid/three-quarter, and terminal states along the transfer.
            n_st = len(states)
            sample_stride = max(1, (n_st - 1) // 4)
            audit_indices = sorted(set(range(0, n_st, sample_stride)) | {n_st - 1})
            passive_margin = math.inf
            for idx in audit_indices:
                x_init = states[idx]
                prev_pos = (float(x_init[0]), float(x_init[1]), float(x_init[2]))
                prev_dist = endpoint_dists[idx]
                for stm in self._drift_stms:
                    x_drift = stm @ x_init
                    curr_pos = (float(x_drift[0]), float(x_drift[1]), float(x_drift[2]))
                    seg_len = math.dist(prev_pos, curr_pos)
                    drift_v = float(np.linalg.norm(x_drift[3:6]))
                    drift_r = float(np.linalg.norm(x_drift[:3]))
                    drift_a = 3.0 * (cfg.mean_motion ** 2) * drift_r + 2.0 * cfg.mean_motion * drift_v
                    drift_curv = 0.125 * drift_a * (drift_dt ** 2)
                    safe_threshold = 0.5 * seg_len + drift_curv + passive_req
                    curr_dist = self._query_distance_at_least(curr_pos, safe_threshold + 0.5)
                    drift_clear = min(prev_dist, curr_dist) - safe_threshold
                    if drift_clear < passive_margin:
                        passive_margin = drift_clear
                    if (
                        self._segment_intersects is not None
                        and min(prev_dist, curr_dist) <= safe_threshold + 0.5
                        and self._segment_intersects(prev_pos, curr_pos)
                    ):
                        passive_margin = min(passive_margin, -passive_req)
                    prev_pos = curr_pos
                    prev_dist = curr_dist
                    if passive_margin < 0.0:
                        break
                if passive_margin < 0.0:
                    break
            if passive_margin < 0.0:
                reasons.append('passive_drift')

        stage_cost = (
            cfg.weight_delta_v * delta_v
            + cfg.weight_time * tof_s
            + cfg.weight_rms_error * rms_distance
            + cfg.weight_action
        )

        return AuditedMultiModeArc(
            source_index=source_index,
            target_index=target_index,
            tof_s=float(tof_s),
            delta_v=delta_v,
            stage_cost=stage_cost,
            rms_distance=rms_distance,
            min_continuous_clearance=min_cont_clearance,
            passive_drift_margin=passive_margin,
            peak_acceleration=peak_accel,
            max_speed=max_speed,
            terminal_position_error=terminal_pos_err,
            terminal_velocity_error=terminal_vel_err,
            slew_time_s=slew_time,
            feasible=not reasons,
            rejection_reasons=tuple(reasons),
        )
