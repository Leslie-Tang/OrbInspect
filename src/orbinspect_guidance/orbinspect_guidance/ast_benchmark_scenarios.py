"""Multi-geometry (NASA ISS + modular satellite) multi-TOF scenario generator.

Generates physics-authentic, time-varying orbital inspection scenarios using:
  1. Full 247,525-triangle NASA ISS glTF mesh (or a second 3D triangulated
     modular servicing satellite mesh for cross-geometry generality).
  2. Automated Lyapunov-tube-safe and passive-drift-safe viewpoint generation
     with redundant coverage per required target plus connecting transit nodes.
  3. Multi-TOF variable-duration HCW SOOA construction with enabled passive-abort
     safety and attitude slew+dwell feasibility.
  4. Time-varying LVLH Sun-vector, Earth cylindrical eclipse, camera glare,
     and full-mesh BVH solar shadow visibility tables.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math
from pathlib import Path
import random
from time import perf_counter

import numpy as np

from orbinspect_guidance.lb_vr_adp import (
    DirectedArc,
    TimeVaryingInspectionProblem,
)
from orbinspect_guidance.mesh_spatial_index import TriangleSpatialIndex
from orbinspect_guidance.offline_coverage_planner import (
    IssMeshGeometry,
    MeshTriangle,
)
from orbinspect_guidance.time_varying_sooa import (
    AuditedMultiModeArc,
    MultiModeArcConfig,
    MultiModeSooaBuilder,
    OrbitalIlluminationModel,
)
from orbinspect_perception.inspection_target_manager import InspectionTarget
from orbinspect_perception.visibility_checker import CameraModel

Vector3 = tuple[float, float, float]
StateVector = tuple[float, float, float, float, float, float]

DEFAULT_ISS_GLB_PATH = Path(
    'src/orbinspect_description/models/iss_real/meshes/ISS_stationary.glb'
)


def _box_triangles(
    center: Vector3,
    size: Vector3,
) -> list[MeshTriangle]:
    """Return 12 outward-oriented MeshTriangles forming an axis-aligned box."""
    cx, cy, cz = center
    hx, hy, hz = size[0] / 2.0, size[1] / 2.0, size[2] / 2.0
    v = (
        (cx - hx, cy - hy, cz - hz),  # 0
        (cx + hx, cy - hy, cz - hz),  # 1
        (cx + hx, cy + hy, cz - hz),  # 2
        (cx - hx, cy + hy, cz - hz),  # 3
        (cx - hx, cy - hy, cz + hz),  # 4
        (cx + hx, cy - hy, cz + hz),  # 5
        (cx + hx, cy + hy, cz + hz),  # 6
        (cx - hx, cy + hy, cz + hz),  # 7
    )
    faces = (
        ((0, 3, 2, 1), (0.0, 0.0, -1.0)),
        ((4, 5, 6, 7), (0.0, 0.0, 1.0)),
        ((0, 1, 5, 4), (0.0, -1.0, 0.0)),
        ((2, 3, 7, 6), (0.0, 1.0, 0.0)),
        ((0, 4, 7, 3), (-1.0, 0.0, 0.0)),
        ((1, 2, 6, 5), (1.0, 0.0, 0.0)),
    )
    tris: list[MeshTriangle] = []
    for (i0, i1, i2, i3), normal in faces:
        for a, b, c in ((v[i0], v[i1], v[i2]), (v[i0], v[i2], v[i3])):
            e1 = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
            e2 = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
            cross = (
                e1[1] * e2[2] - e1[2] * e2[1],
                e1[2] * e2[0] - e1[0] * e2[2],
                e1[0] * e2[1] - e1[1] * e2[0],
            )
            area = 0.5 * math.sqrt(cross[0] ** 2 + cross[1] ** 2 + cross[2] ** 2)
            centroid = (
                (a[0] + b[0] + c[0]) / 3.0,
                (a[1] + b[1] + c[1]) / 3.0,
                (a[2] + b[2] + c[2]) / 3.0,
            )
            tris.append(
                MeshTriangle(
                    vertices=(a, b, c),
                    centroid=centroid,
                    normal=normal,
                    area=area,
                )
            )
    return tris


def build_modular_satellite_mesh() -> IssMeshGeometry:
    """Construct a second 3D triangulated spacecraft geometry (modular servicing satellite).

    Features a central bus, twin 26 m solar array wings, forward docking
    adapter, aft propulsion module, and high-gain antenna boom (~240 triangles
    after face subdivision for rich surface sampling).
    """
    components: tuple[tuple[Vector3, Vector3], ...] = (
        ((0.0, 0.0, 0.0), (6.0, 5.0, 5.0)),          # Central spacecraft bus
        ((0.0, 4.5, 0.0), (3.0, 4.0, 3.0)),          # Forward docking adapter
        ((0.0, -4.5, 0.0), (4.0, 4.0, 3.5)),         # Aft propulsion module
        ((-16.0, 0.0, 0.0), (26.0, 5.5, 0.5)),       # Port solar wing
        ((16.0, 0.0, 0.0), (26.0, 5.5, 0.5)),        # Starboard solar wing
        ((0.0, 0.0, 5.5), (1.4, 1.4, 6.0)),          # High-gain antenna mast
        ((0.0, 0.5, 9.0), (4.8, 1.0, 4.8)),          # High-gain antenna reflector
        ((0.0, 0.0, -5.0), (2.2, 3.5, 5.0)),         # Nadir payload / radiator bay
    )
    raw_tris: list[MeshTriangle] = []
    for center, size in components:
        raw_tris.extend(_box_triangles(center, size))

    # Subdivide large triangles once so surface-sample positions distribute smoothly.
    subdivided: list[MeshTriangle] = []
    for tri in raw_tris:
        if tri.area <= 18.0:
            subdivided.append(tri)
            continue
        a, b, c = tri.vertices
        ab = ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5, (a[2] + b[2]) * 0.5)
        bc = ((b[0] + c[0]) * 0.5, (b[1] + c[1]) * 0.5, (b[2] + c[2]) * 0.5)
        ca = ((c[0] + a[0]) * 0.5, (c[1] + a[1]) * 0.5, (c[2] + a[2]) * 0.5)
        for v0, v1, v2 in ((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca)):
            centroid = (
                (v0[0] + v1[0] + v2[0]) / 3.0,
                (v0[1] + v1[1] + v2[1]) / 3.0,
                (v0[2] + v1[2] + v2[2]) / 3.0,
            )
            subdivided.append(
                MeshTriangle(
                    vertices=(v0, v1, v2),
                    centroid=centroid,
                    normal=tri.normal,
                    area=tri.area * 0.25,
                )
            )

    triangles = tuple(subdivided)
    total_area = sum(t.area for t in triangles)
    spatial_index = TriangleSpatialIndex(t.vertices for t in triangles)
    return IssMeshGeometry(
        triangles=triangles,
        spatial_index=spatial_index,
        total_area=total_area,
    )


def load_iss_mesh(
    path: Path = DEFAULT_ISS_GLB_PATH,
    scale: float = 1.065,
) -> IssMeshGeometry:
    """Load the full 247,525-triangle NASA ISS glTF mesh."""
    return IssMeshGeometry.load(path, scale=scale, occlusion_max_triangles=0)


@dataclass(frozen=True)
class CandidateNodeGeometry:
    """Geometry and boresight of one generated candidate inspection viewpoint."""

    node_index: int  # 1..M
    position: Vector3
    boresight: Vector3
    source_target_index: int
    clearance_m: float
    geometric_required_mask: int


@dataclass(frozen=True)
class ScenarioConfig:
    """Configuration for building one physics-authentic AST benchmark scenario."""

    geometry_name: str = 'modular_satellite'  # 'iss' or 'modular_satellite'
    num_required: int = 9
    num_candidates: int = 33
    surface_sample_count: int = 90
    views_per_required: int = 3
    neighbor_degree: int = 18  # max outgoing neighbors audited per node
    tof_modes_s: tuple[float, ...] = (90.0, 180.0, 300.0)
    enable_passive_safety: bool = True
    passive_drift_horizon_s: float = 600.0
    enable_time_varying_illumination: bool = True
    enable_earth_eclipse: bool = False  # default sunlit arc with rotating shadows
    initial_sun_phase_rad: float = 0.45
    beta_angle_rad: float = math.radians(25.0)
    time_bin_s: float = 90.0
    max_time_s: float = 2700.0
    max_delta_v: float = 40.0
    max_hops: int = 14
    lyapunov_tube_radius: float = 0.25
    camera_min_range: float = 4.0
    camera_max_range: float = 54.0
    standoff_min_m: float = 18.0
    standoff_max_m: float = 36.0
    min_view_separation_m: float = 3.5
    initial_state: StateVector = (0.0, -40.0, 10.0, 0.0, 0.0, 0.0)
    seed: int = 42


@dataclass(frozen=True)
class BuiltInspectionScenario:
    """Complete physics-audited benchmark scenario ready for all planners."""

    config: ScenarioConfig
    problem: TimeVaryingInspectionProblem
    required_targets: tuple[InspectionTarget, ...]
    candidates: tuple[CandidateNodeGeometry, ...]
    illumination: OrbitalIlluminationModel
    arc_config: MultiModeArcConfig
    total_audited_arcs: int
    feasible_arcs: int
    passive_rejected_arcs: int
    tube_rejected_arcs: int
    build_elapsed_s: float


def _unit(v: Sequence[float]) -> Vector3:
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if n <= 1.0e-12:
        return (0.0, 1.0, 0.0)
    return (float(v[0] / n), float(v[1] / n), float(v[2] / n))


def _camera_basis(boresight: Vector3) -> tuple[Vector3, Vector3]:
    up_ref = (0.0, 0.0, 1.0) if abs(boresight[2]) < 0.92 else (1.0, 0.0, 0.0)
    right = _unit((
        boresight[1] * up_ref[2] - boresight[2] * up_ref[1],
        boresight[2] * up_ref[0] - boresight[0] * up_ref[2],
        boresight[0] * up_ref[1] - boresight[1] * up_ref[0],
    ))
    up = _unit((
        right[1] * boresight[2] - right[2] * boresight[1],
        right[2] * boresight[0] - right[0] * boresight[2],
        right[0] * boresight[1] - right[1] * boresight[0],
    ))
    return right, up


def _target_geometrically_visible(
    view_pos: Vector3,
    boresight: Vector3,
    target: InspectionTarget,
    camera: CameraModel,
    mesh: IssMeshGeometry,
) -> bool:
    rel = (
        target.position[0] - view_pos[0],
        target.position[1] - view_pos[1],
        target.position[2] - view_pos[2],
    )
    dist = math.sqrt(rel[0] ** 2 + rel[1] ** 2 + rel[2] ** 2)
    if dist < camera.min_range or dist > camera.max_range:
        return False
    fwd = rel[0] * boresight[0] + rel[1] * boresight[1] + rel[2] * boresight[2]
    if fwd <= 0.0:
        return False
    right, up = _camera_basis(boresight)
    h_comp = abs(rel[0] * right[0] + rel[1] * right[1] + rel[2] * right[2])
    v_comp = abs(rel[0] * up[0] + rel[1] * up[1] + rel[2] * up[2])
    if h_comp > fwd * math.tan(math.radians(camera.horizontal_fov_deg) * 0.5):
        return False
    if v_comp > fwd * math.tan(math.radians(camera.vertical_fov_deg) * 0.5):
        return False
    # Surface normal incidence check.
    to_cam = (-rel[0] / dist, -rel[1] / dist, -rel[2] / dist)
    tn = _unit(target.normal)
    cos_inc = to_cam[0] * tn[0] + to_cam[1] * tn[1] + to_cam[2] * tn[2]
    if cos_inc < math.cos(math.radians(camera.max_view_angle_deg)):
        return False
    return not mesh.line_of_sight_blocked(view_pos, target.position)


def _select_farthest_required_targets(
    all_targets: Sequence[InspectionTarget],
    count: int,
    seed: int,
) -> tuple[InspectionTarget, ...]:
    """Deterministically select spatially dispersed required targets on the mesh."""
    if count >= len(all_targets):
        return tuple(all_targets)
    rng = random.Random(seed)
    # Start near centroid + deterministic seed perturbation.
    cx = sum(t.position[0] for t in all_targets) / len(all_targets)
    cy = sum(t.position[1] for t in all_targets) / len(all_targets)
    cz = sum(t.position[2] for t in all_targets) / len(all_targets)
    start_idx = min(
        range(len(all_targets)),
        key=lambda i: math.dist(all_targets[i].position, (cx, cy, cz)) + rng.uniform(0.0, 2.0),
    )
    chosen = [start_idx]
    chosen_set = {start_idx}
    while len(chosen) < count:
        best_i = -1
        best_d = -1.0
        for i in range(len(all_targets)):
            if i in chosen_set:
                continue
            min_d = min(math.dist(all_targets[i].position, all_targets[j].position) for j in chosen)
            if min_d > best_d:
                best_d = min_d
                best_i = i
        if best_i < 0:
            break
        chosen.append(best_i)
        chosen_set.add(best_i)
    return tuple(all_targets[i] for i in chosen)


def _sample_cone_direction(normal: Vector3, max_angle_rad: float, rng: random.Random) -> Vector3:
    n = _unit(normal)
    r, u = _camera_basis(n)
    cos_theta = rng.uniform(math.cos(max_angle_rad), 1.0)
    sin_theta = math.sqrt(max(0.0, 1.0 - cos_theta * cos_theta))
    phi = rng.uniform(0.0, 2.0 * math.pi)
    return _unit((
        n[0] * cos_theta + (r[0] * math.cos(phi) + u[0] * math.sin(phi)) * sin_theta,
        n[1] * cos_theta + (r[1] * math.cos(phi) + u[1] * math.sin(phi)) * sin_theta,
        n[2] * cos_theta + (r[2] * math.cos(phi) + u[2] * math.sin(phi)) * sin_theta,
    ))


def build_inspection_scenario(
    mesh: IssMeshGeometry,
    config: ScenarioConfig,
) -> BuiltInspectionScenario:
    """Build a complete multi-TOF, passive-safe, time-varying inspection scenario."""
    t0 = perf_counter()
    rng = random.Random(config.seed)
    camera = CameraModel(
        horizontal_fov_deg=70.0,
        vertical_fov_deg=50.0,
        min_range=config.camera_min_range,
        max_range=config.camera_max_range,
        max_view_angle_deg=60.0,
    )
    arc_config = MultiModeArcConfig(
        tof_modes_s=config.tof_modes_s,
        lyapunov_tube_radius=config.lyapunov_tube_radius,
        enable_passive_safety=config.enable_passive_safety,
        passive_drift_horizon_s=config.passive_drift_horizon_s,
    )
    illum = OrbitalIlluminationModel(
        mean_motion=arc_config.mean_motion,
        initial_sun_phase_rad=config.initial_sun_phase_rad,
        beta_angle_rad=config.beta_angle_rad,
        enable_earth_eclipse=config.enable_earth_eclipse,
    )

    sample_set = mesh.sample_targets(max(config.surface_sample_count, config.num_required * 4))
    all_targets = sample_set.targets

    # Filter surface samples that actually have at least one unobstructed external viewpoint.
    min_node_clearance = (
        arc_config.vehicle_radius
        + arc_config.safety_margin
        + arc_config.lyapunov_tube_radius
        + 1.0
    )

    observable_targets: list[InspectionTarget] = []
    illum_check_times = (
        tuple((b + 0.5) * config.time_bin_s for b in range(max(2, int(math.ceil(config.max_time_s / config.time_bin_s)))))
        if config.enable_time_varying_illumination
        else ()
    )
    for tgt in all_targets:
        n_dir = _unit(tgt.normal)
        test_pos = (
            tgt.position[0] + 24.0 * n_dir[0],
            tgt.position[1] + 24.0 * n_dir[1],
            tgt.position[2] + 24.0 * n_dir[2],
        )
        bore = _unit((
            tgt.position[0] - test_pos[0],
            tgt.position[1] - test_pos[1],
            tgt.position[2] - test_pos[2],
        ))
        if mesh.surface_distance(test_pos) < min_node_clearance or not _target_geometrically_visible(
            test_pos, bore, tgt, camera, mesh
        ):
            continue
        if illum_check_times:
            # Require target to receive sunlight during at least one bin in the mission pass.
            if not any(
                illum.target_illuminated(tgt.position, tgt.normal, tm, mesh_index=mesh.spatial_index)
                for tm in illum_check_times[::2]
            ):
                continue
        observable_targets.append(tgt)

    # Fallback if strict 24 m probe missed targets on ISS.
    if len(observable_targets) < config.num_required:
        observable_targets = list(all_targets)

    required_targets = _select_farthest_required_targets(
        observable_targets, config.num_required, config.seed
    )

    # Generate candidate viewpoints: redundant views per required target + transit connectors.
    candidates: list[CandidateNodeGeometry] = []
    min_sep = config.min_view_separation_m

    def try_add_view_for_target(tgt: InspectionTarget, src_idx: int, desired: int) -> None:
        added = 0
        for _attempt in range(desired * 30):
            if added >= desired or len(candidates) >= config.num_candidates:
                break
            d_dir = _sample_cone_direction(tgt.normal, math.radians(38.0), rng)
            dist = rng.uniform(config.standoff_min_m, config.standoff_max_m)
            pos = (
                tgt.position[0] + dist * d_dir[0],
                tgt.position[1] + dist * d_dir[1],
                tgt.position[2] + dist * d_dir[2],
            )
            clearance = mesh.surface_distance(pos)
            if clearance < min_node_clearance:
                continue
            if any(math.dist(pos, c.position) < min_sep for c in candidates):
                continue
            bore = _unit((
                tgt.position[0] - pos[0],
                tgt.position[1] - pos[1],
                tgt.position[2] - pos[2],
            ))
            if not _target_geometrically_visible(pos, bore, tgt, camera, mesh):
                continue
            # Compute geometric visibility mask over all required targets.
            g_mask = 0
            for r_idx, r_tgt in enumerate(required_targets):
                if _target_geometrically_visible(pos, bore, r_tgt, camera, mesh):
                    g_mask |= (1 << r_idx)
            candidates.append(
                CandidateNodeGeometry(
                    node_index=len(candidates) + 1,
                    position=pos,
                    boresight=bore,
                    source_target_index=src_idx,
                    clearance_m=clearance,
                    geometric_required_mask=g_mask,
                )
            )
            added += 1

    for r_idx, r_tgt in enumerate(required_targets):
        try_add_view_for_target(r_tgt, r_idx, config.views_per_required)

    # Fill remaining candidate slots up to num_candidates with distributed connector/redundant views.
    pool_idx = 0
    guard = 0
    while len(candidates) < config.num_candidates and guard < config.num_candidates * 4:
        guard += 1
        tgt = observable_targets[pool_idx % len(observable_targets)]
        pool_idx += 1
        try_add_view_for_target(tgt, -1, 1)

    num_nodes = len(candidates)
    if num_nodes == 0:
        raise RuntimeError('failed to generate any safe candidate viewpoints')

    # Ensure initial state is well outside keep-out.
    init_state = config.initial_state
    init_pos = (init_state[0], init_state[1], init_state[2])
    init_bore = _unit((-init_pos[0], -init_pos[1], -init_pos[2]))

    # Compute exact bounding sphere from root BVH AABB for O(1) safe-region quick-accept.
    root_node = mesh.spatial_index._nodes[mesh.spatial_index._root]
    bmin, bmax = root_node.bounds_min, root_node.bounds_max
    sphere_center = (
        0.5 * (bmin[0] + bmax[0]),
        0.5 * (bmin[1] + bmax[1]),
        0.5 * (bmin[2] + bmax[2]),
    )
    sphere_radius = 0.5 * math.dist(bmin, bmax)

    # Build multi-TOF audited arcs (using k-nearest neighbors for large M scaling).
    builder = MultiModeSooaBuilder(
        arc_config,
        surface_distance_fn=mesh.surface_distance,
        segment_intersects_fn=mesh.segment_crosses_surface,
        bounding_sphere=(sphere_center, sphere_radius),
        capped_distance_fn=mesh.spatial_index.point_distance_capped,
    )

    node_positions: list[Vector3] = [init_pos] + [c.position for c in candidates]
    node_boresights: list[Vector3] = [init_bore] + [c.boresight for c in candidates]

    directed_arcs: list[DirectedArc] = []
    total_audited = 0
    feasible_count = 0
    passive_rejected = 0
    tube_rejected = 0

    k_deg = min(num_nodes, config.neighbor_degree)
    for src in range(num_nodes + 1):
        src_state: StateVector = (
            init_state
            if src == 0
            else (
                node_positions[src][0],
                node_positions[src][1],
                node_positions[src][2],
                0.0,
                0.0,
                0.0,
            )
        )
        # Always consider all neighbors from initial state 0, and k nearest from candidate nodes.
        targets_to_audit = [j for j in range(1, num_nodes + 1) if j != src]
        if src > 0 and len(targets_to_audit) > k_deg:
            targets_to_audit.sort(key=lambda j: math.dist(node_positions[src], node_positions[j]))
            targets_to_audit = targets_to_audit[:k_deg]

        for dst in targets_to_audit:
            for mode_idx, tof in enumerate(arc_config.tof_modes_s):
                total_audited += 1
                res: AuditedMultiModeArc = builder.audit_arc(
                    src,
                    dst,
                    src_state,
                    node_positions[dst],
                    node_boresights[src],
                    node_boresights[dst],
                    tof,
                )
                if res.feasible:
                    feasible_count += 1
                    directed_arcs.append(
                        DirectedArc(
                            source=src,
                            target=dst,
                            tof_s=res.tof_s,
                            delta_v=res.delta_v,
                            stage_cost=res.stage_cost,
                            mode_index=mode_idx,
                        )
                    )
                else:
                    if 'passive_drift' in res.rejection_reasons:
                        passive_rejected += 1
                    if 'tube_clearance' in res.rejection_reasons:
                        tube_rejected += 1

    # Build static or time-varying illumination + BVH shadow visibility table.
    if not config.enable_time_varying_illumination:
        static_masks = [0] + [c.geometric_required_mask for c in candidates]
        problem = TimeVaryingInspectionProblem(
            num_nodes=num_nodes,
            num_required=len(required_targets),
            arcs=directed_arcs,
            max_hops=config.max_hops,
            max_delta_v=config.max_delta_v,
            max_time_s=config.max_time_s,
            static_masks=static_masks,
        )
    else:
        # Only include time bins strictly within [0, max_time_s] so required targets
        # are genuinely observable before the mission time horizon.
        num_bins = max(2, int(math.floor(config.max_time_s / config.time_bin_s)))
        # Precompute per-target illumination per time bin (avoids redundant BVH shadow casts!).
        target_lit: list[list[bool]] = []
        for b in range(num_bins):
            t_mid = (b + 0.5) * config.time_bin_s
            lit_row = [
                illum.target_illuminated(
                    tgt.position, tgt.normal, t_mid, mesh_index=mesh.spatial_index
                )
                for tgt in required_targets
            ]
            target_lit.append(lit_row)

        vis_table: list[list[int]] = [[0] * num_bins]
        for c in candidates:
            row = [0] * num_bins
            g_mask = c.geometric_required_mask
            for b in range(num_bins):
                t_mid = (b + 0.5) * config.time_bin_s
                if not illum.camera_avoids_sun_glare(c.boresight, t_mid):
                    row[b] = 0
                    continue
                mask = 0
                lit_row = target_lit[b]
                for r_idx in range(len(required_targets)):
                    bit = 1 << r_idx
                    if (g_mask & bit) and lit_row[r_idx]:
                        mask |= bit
                row[b] = mask
            vis_table.append(row)

        # Ensure scenario has non-empty visibility for all required targets if illumination
        # phase placed a sample permanently in self-shadow: only keep required targets that
        # are illuminated in at least one bin, OR report exact mask in required_mask.
        ever_visible_mask = 0
        for row in vis_table[1:]:
            for m in row:
                ever_visible_mask |= m
        req_mask = ever_visible_mask if ever_visible_mask > 0 else ((1 << len(required_targets)) - 1)

        problem = TimeVaryingInspectionProblem(
            num_nodes=num_nodes,
            num_required=len(required_targets),
            arcs=directed_arcs,
            max_hops=config.max_hops,
            max_delta_v=config.max_delta_v,
            max_time_s=config.max_time_s,
            visibility_table=vis_table,
            time_step_s=config.time_bin_s,
            required_mask=req_mask,
        )

    return BuiltInspectionScenario(
        config=config,
        problem=problem,
        required_targets=required_targets,
        candidates=tuple(candidates),
        illumination=illum,
        arc_config=arc_config,
        total_audited_arcs=total_audited,
        feasible_arcs=feasible_count,
        passive_rejected_arcs=passive_rejected,
        tube_rejected_arcs=tube_rejected,
        build_elapsed_s=perf_counter() - t0,
    )
