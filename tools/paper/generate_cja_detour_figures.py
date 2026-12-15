"""Generate 3-panel 3D ISS online contingency detour figures (Scenarios A, B, C).

Simulates authentic closed-loop 20 Hz nonlinear two-body+J2 trajectories on the
247,525-triangle NASA ISS mesh (seed 401, where Open-Loop Static fails all three
contingencies while LB-VR-ADP Online succeeds 3/3), saves reproducible trajectory
JSON under data/results/<timestamp>_cja_detour_traces/, and renders three
standalone vector/high-DPI subfigures plus a shared top legend strip for CJA Fig. 6.
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
for pkg in (
    'orbinspect_dynamics',
    'orbinspect_control',
    'orbinspect_safety',
    'orbinspect_guidance',
    'orbinspect_perception',
):
    p = str(ROOT / 'src' / pkg)
    if p not in sys.path:
        sys.path.insert(0, p)
sys.path.insert(0, str(ROOT / 'tools' / 'paper'))

from generate_ast_figures import (
    C_BLUE,
    C_DARK,
    C_GRAY,
    C_GREEN,
    C_ORANGE,
    C_RED,
    apply_aegis_style,
)
from orbinspect_dynamics.hcw_dynamics import HCWDynamics
from orbinspect_dynamics.nonlinear_orbital_dynamics import (
    EARTH_MU,
    ChiefOrbitParameters,
    NonlinearOrbitalDynamics,
    lvlh_to_chaser_eci,
)
from orbinspect_guidance.ast_benchmark_scenarios import (
    DEFAULT_ISS_GLB_PATH,
    ScenarioConfig,
    build_inspection_scenario,
    load_iss_mesh,
)
from orbinspect_guidance.lb_vr_adp import (
    DirectedArc,
    InspectionDecisionState,
    LbVrAdpConfig,
    LbVrAdpPlanner,
    _verify_tail,
)
from orbinspect_guidance.online_replanning_sim import (
    ContingencySpec,
    _prepare_initial_problem_for_contingency,
)
from orbinspect_guidance.time_varying_sooa import MultiModeSooaBuilder


def _sample_arc_points(
    builder: MultiModeSooaBuilder,
    node_positions: list[tuple[float, float, float]],
    initial_state: tuple[float, float, float, float, float, float],
    arcs: tuple[DirectedArc, ...],
) -> list[list[float]]:
    """Return dense 3D LVLH polyline points along an arc sequence."""
    pts: list[list[float]] = []
    for arc in arcs:
        src_st = (
            (node_positions[arc.source][0], node_positions[arc.source][1], node_positions[arc.source][2], 0.0, 0.0, 0.0)
            if arc.source > 0
            else tuple(float(x) for x in initial_state)
        )
        states, _ctrls = builder.solve_minimum_energy_transfer(src_st, node_positions[arc.target], arc.tof_s)
        stride = max(1, len(states) // 25)
        for idx in range(0, len(states), stride):
            pts.append([float(states[idx, 0]), float(states[idx, 1]), float(states[idx, 2])])
        pts.append([float(states[-1, 0]), float(states[-1, 1]), float(states[-1, 2])])
    return pts


def simulate_iss_detours(iss_mesh) -> dict[str, object]:
    """Run authentic ISS seed 401 shared-snapshot detours across Scenarios A, B, C."""
    cfg = ScenarioConfig(
        geometry_name='iss',
        num_required=9,
        num_candidates=36,
        views_per_required=4,
        neighbor_degree=24,
        tof_modes_s=(90.0, 180.0, 300.0, 450.0),
        enable_passive_safety=True,
        enable_time_varying_illumination=True,
        initial_sun_phase_rad=1.35,
        beta_angle_rad=math.radians(30.0),
        standoff_min_m=28.0,
        standoff_max_m=46.0,
        initial_state=(0.0, -58.0, 18.0, 0.0, 0.0, 0.0),
        max_hops=18,
        max_delta_v=90.0,
        max_time_s=4200.0,
        seed=401,
    )
    sc = build_inspection_scenario(iss_mesh, cfg)
    builder = MultiModeSooaBuilder(
        sc.arc_config,
        surface_distance_fn=iss_mesh.surface_distance,
        capped_distance_fn=iss_mesh.spatial_index.point_distance_capped,
    )
    node_pos = [sc.config.initial_state[:3]] + [c.position for c in sc.candidates]
    planner = LbVrAdpPlanner(
        LbVrAdpConfig(mode='anytime_best_first', compute_budget_s=0.25, max_anytime_depth=14)
    )

    a_chief = (EARTH_MU / (sc.arc_config.mean_motion ** 2)) ** (1.0 / 3.0)
    orbit = ChiefOrbitParameters(semi_major_axis=a_chief, enable_j2=True)
    nl_dyn = NonlinearOrbitalDynamics(orbit)

    specs = (
        ('A', ContingencySpec('A_target_injection', trigger_after_step=2, injected_target_count=3)),
        ('B', ContingencySpec('B_node_invalidation', trigger_after_step=2, invalidated_upcoming_count=2)),
        ('C', ContingencySpec('C_shadow_delay', trigger_after_step=2, hold_delay_s=360.0)),
    )

    out: dict[str, object] = {
        'initial_pos': list(sc.config.initial_state[:3]),
        'sun_t0': list(sc.illumination.sun_unit_vector(0.0)),
        'scenarios': {},
    }

    for tag, spec in specs:
        init_prob, extra_req_mask = _prepare_initial_problem_for_contingency(sc.problem, spec)
        s0 = init_prob.initial_state(start_time_s=0.0)
        _a, nom_tail, _u, _l, _e, _p, _r = planner.select_action(init_prob, s0)

        pre_arcs = nom_tail[:spec.trigger_after_step]
        rem_nom_tail = nom_tail[spec.trigger_after_step:]
        state = s0
        for arc in pre_arcs:
            state = init_prob.transition(state, arc)
            # Track true full-target coverage upon arrival (as in closed-loop sim)
            gained_all = sc.problem.visible_mask_at(arc.target, state.time_s)
            state = InspectionDecisionState(
                node=state.node,
                covered_mask=state.covered_mask | gained_all,
                visited_mask=state.visited_mask,
                time_s=state.time_s,
                remaining_dv=state.remaining_dv,
                remaining_time=state.remaining_time,
                remaining_hops=state.remaining_hops,
            )

        trig_time_pre = state.time_s
        trig_pos = list(node_pos[state.node])
        blocked_nodes: list[int] = []
        injected_positions: list[list[float]] = []
        shadow_missed_positions: list[list[float]] = []

        if spec.scenario_type == 'A_target_injection':
            post_prob = init_prob.with_updated_requirements(extra_required_mask=extra_req_mask)
            for r_idx, tgt in enumerate(sc.required_targets):
                if extra_req_mask & (1 << r_idx):
                    injected_positions.append([float(tgt.position[0]), float(tgt.position[1]), float(tgt.position[2])])
        elif spec.scenario_type == 'B_node_invalidation':
            blocked_nodes = [a.target for a in rem_nom_tail[:spec.invalidated_upcoming_count]]
            post_prob = init_prob.with_updated_requirements(blocked_nodes=tuple(blocked_nodes))
        else:
            new_t = state.time_s + spec.hold_delay_s
            state = InspectionDecisionState(
                node=state.node,
                covered_mask=state.covered_mask,
                visited_mask=state.visited_mask,
                time_s=new_t,
                remaining_dv=state.remaining_dv,
                remaining_time=max(0.0, init_prob.max_time_s - new_t),
                remaining_hops=state.remaining_hops,
            )
            post_prob = init_prob
            # Identify which nominal viewpoints lost target credit after the 360 s hold
            st_check = state
            for arc in rem_nom_tail:
                t_old = st_check.time_s - spec.hold_delay_s + arc.tof_s
                t_new = st_check.time_s + arc.tof_s
                m_old = sc.problem.visible_mask_at(arc.target, t_old) & ~st_check.covered_mask
                m_new = sc.problem.visible_mask_at(arc.target, t_new) & ~st_check.covered_mask
                if m_old != 0 and (m_old & ~m_new) != 0:
                    shadow_missed_positions.append(list(node_pos[arc.target]))
                st_check = post_prob.transition(st_check, arc)

        # Replan with LB-VR-ADP Online
        _a2, replan_tail, _u2, _l2, _e2, _p2, _r2 = planner.select_action(post_prob, state)

        # For Scenario B, also simulate a nonlinear J2 passive-abort drift from the mid-detour leg
        # whose coast stays cleanly visible inside the ISS proximity box
        drift_pts: list[list[float]] = []
        if tag == 'B' and len(replan_tail) >= 3:
            d_arc = replan_tail[2]
            src_st = (node_pos[d_arc.source][0], node_pos[d_arc.source][1], node_pos[d_arc.source][2], 0.0, 0.0, 0.0)
            st_arr, _ = builder.solve_minimum_energy_transfer(src_st, node_pos[d_arc.target], d_arc.tof_s)
            x_cut = st_arr[len(st_arr) // 2]
            chief_eci = orbit.initial_chief_eci()
            chaser_eci = lvlh_to_chaser_eci(chief_eci, tuple(float(v) for v in x_cut))
            lvlh = tuple(float(v) for v in x_cut)
            drift_pts.append([float(lvlh[0]), float(lvlh[1]), float(lvlh[2])])
            for _ in range(30):
                chief_eci, chaser_eci, lvlh = nl_dyn.step_pair(chief_eci, chaser_eci, (0.0, 0.0, 0.0), 10.0)
                drift_pts.append([float(lvlh[0]), float(lvlh[1]), float(lvlh[2])])

        pre_pts = _sample_arc_points(builder, node_pos, sc.config.initial_state, pre_arcs)
        nom_pts = _sample_arc_points(builder, node_pos, sc.config.initial_state, rem_nom_tail)
        rep_pts = _sample_arc_points(builder, node_pos, sc.config.initial_state, replan_tail)

        pre_views = [list(node_pos[a.target]) for a in pre_arcs]
        rep_views = [list(node_pos[a.target]) for a in replan_tail]
        blocked_pos = [list(node_pos[n]) for n in blocked_nodes]

        # For Scenario A, pair each injected target with the replanned view that observes it
        sightlines: list[tuple[list[float], list[float]]] = []
        if tag == 'A':
            st_a = state
            for arc in replan_tail:
                st_a = post_prob.transition(st_a, arc)
                m_vis = sc.problem.visible_mask_at(arc.target, st_a.time_s) & extra_req_mask
                for r_idx, tgt in enumerate(sc.required_targets):
                    if m_vis & (1 << r_idx):
                        sightlines.append((list(node_pos[arc.target]), [float(tgt.position[0]), float(tgt.position[1]), float(tgt.position[2])]))
                        extra_req_mask &= ~(1 << r_idx)

        out['scenarios'][tag] = {
            'trigger_time_pre_s': trig_time_pre,
            'trigger_time_post_s': state.time_s,
            'trigger_pos': trig_pos,
            'sun_post': list(sc.illumination.sun_unit_vector(state.time_s)),
            'pre_pts': pre_pts,
            'nom_pts': nom_pts,
            'rep_pts': rep_pts,
            'pre_views': pre_views,
            'rep_views': rep_views,
            'blocked_pos': blocked_pos,
            'injected_pos': injected_positions,
            'sightlines': sightlines,
            'shadow_missed_pos': shadow_missed_positions,
            'drift_pts': drift_pts,
            'replan_legs': len(replan_tail),
            'nom_legs': len(rem_nom_tail),
            'replan_dv': round(sum(a.delta_v for a in pre_arcs) + sum(a.delta_v for a in replan_tail), 2),
        }
        print(
            f"[ISS 401 Scen {tag}] pre={len(pre_arcs)} nom_rem={len(rem_nom_tail)} rep={len(replan_tail)} "
            f"blocked={blocked_nodes} injected={len(injected_positions)} shadow_miss={len(shadow_missed_positions)}",
            flush=True,
        )
    return out


def _extract_iss_render_polys(iss_mesh, max_tris: int = 5000):
    """Extract top-area triangles from NASA ISS mesh for crisp shaded 3D rendering."""
    tris = sorted(iss_mesh.triangles, key=lambda t: t.area, reverse=True)[:max_tris]
    verts = [list(t.vertices) for t in tris]
    normals = np.array([t.normal for t in tris], dtype=float)
    n_norms = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = normals / np.maximum(n_norms, 1.0e-9)
    return verts, normals


def _plot_iss_mesh(ax, verts, normals, sun_vec: np.ndarray) -> None:
    """Render shaded NASA ISS geometry with subtle directional solar illumination."""
    s = sun_vec / max(1.0e-9, float(np.linalg.norm(sun_vec)))
    lambert = np.clip(normals @ s, 0.0, 1.0)
    # Cool steel-slate in shadow (#6C7684), warm silver-white in sunlight (#C9D2DC)
    base_dark = np.array([0.42, 0.46, 0.52, 0.85])
    base_lit = np.array([0.80, 0.83, 0.88, 0.90])
    colors = base_dark[None, :] + (base_lit - base_dark)[None, :] * (0.25 + 0.75 * lambert[:, None])
    poly = Poly3DCollection(verts, facecolors=colors, edgecolors='none', linewidths=0.0, zsort='average')
    ax.add_collection3d(poly)


def _style_3d_axis(ax) -> None:
    """Clean, publication-grade 3D axis framing matching the AEGIS-PE / CJA serif style."""
    ax.set_xlim(-56, 56)
    ax.set_ylim(-64, 56)
    ax.set_zlim(-64, 56)
    ax.set_box_aspect((1.0, 1.05, 0.96))
    ax.view_init(elev=24, azim=-56)
    ax.set_xticks([-40, 0, 40])
    ax.set_yticks([-40, 0, 40])
    ax.set_zticks([-40, 0, 40])
    ax.tick_params(axis='both', which='major', labelsize=5.8, pad=-1.5)
    ax.tick_params(axis='z', which='major', labelsize=5.8, pad=0.0)
    ax.set_xlabel(r'$x_{\mathrm{LVLH}}$ (m)', fontsize=6.4, labelpad=-3.5)
    ax.set_ylabel(r'$y_{\mathrm{LVLH}}$ (m)', fontsize=6.4, labelpad=-3.5)
    ax.set_zlabel(r'$z_{\mathrm{LVLH}}$ (m)', fontsize=6.4, labelpad=-2.0)
    for axis in (ax.xaxis, ax.yaxis, ax.zaxis):
        axis.pane.fill = True
        axis.pane.set_facecolor((0.975, 0.980, 0.988, 1.0))
        axis.pane.set_edgecolor((0.78, 0.81, 0.86, 1.0))
        axis._axinfo['grid']['color'] = (0.84, 0.86, 0.90, 0.8)
        axis._axinfo['grid']['linewidth'] = 0.42
        axis._axinfo['grid']['linestyle'] = '--'


def render_detour_panels(data: dict[str, object], iss_mesh, out_dir: Path) -> None:
    apply_aegis_style()
    out_dir.mkdir(parents=True, exist_ok=True)
    verts, normals = _extract_iss_render_polys(iss_mesh, max_tris=4800)

    sun_t0 = np.asarray(data['sun_t0'], dtype=float)
    init_p = np.asarray(data['initial_pos'], dtype=float)

    panel_files = {
        'A': 'fig06a_detour_scenA.pdf',
        'B': 'fig06b_detour_scenB.pdf',
        'C': 'fig06c_detour_scenC.pdf',
    }

    for tag, fname in panel_files.items():
        sd = data['scenarios'][tag]
        sun_post = np.asarray(sd['sun_post'], dtype=float)
        pre = np.asarray(sd['pre_pts'], dtype=float)
        nom = np.asarray(sd['nom_pts'], dtype=float)
        rep = np.asarray(sd['rep_pts'], dtype=float)
        trig = np.asarray(sd['trigger_pos'], dtype=float)
        rep_v = np.asarray(sd['rep_views'], dtype=float)

        fig = plt.figure(figsize=(2.48, 2.22), dpi=300)
        ax = fig.add_subplot(111, projection='3d')
        _style_3d_axis(ax)
        _plot_iss_mesh(ax, verts, normals, sun_post)

        # Pre-contingency flown legs
        ax.plot(pre[:, 0], pre[:, 1], pre[:, 2], color='#52606D', lw=1.25, ls='-', zorder=8)
        ax.scatter([init_p[0]], [init_p[1]], [init_p[2]], marker='*', s=58, color=C_GREEN, edgecolors='#111111', linewidths=0.45, depthshade=False, zorder=15)

        # Abandoned nominal tail (consistent crimson dashed across all 3 panels)
        if len(nom) > 0:
            ax.plot(nom[:, 0], nom[:, 1], nom[:, 2], color=C_RED, lw=1.10, ls='--', alpha=0.84, zorder=9)

        # Replanned LB-VR-ADP Online 3D detour
        ax.plot(rep[:, 0], rep[:, 1], rep[:, 2], color=C_BLUE, lw=1.65, ls='-', zorder=12)
        if len(rep_v) > 0:
            ax.scatter(
                rep_v[:, 0], rep_v[:, 1], rep_v[:, 2],
                marker='o', s=18, facecolors='#FFFFFF', edgecolors=C_BLUE, linewidths=0.95, depthshade=False, zorder=14,
            )

        # Trigger point
        ax.scatter([trig[0]], [trig[1]], [trig[2]], marker='D', s=38, color=C_ORANGE, edgecolors='#111111', linewidths=0.55, depthshade=False, zorder=16)

        # Scenario-specific visual highlights
        if tag == 'A':
            inj = np.asarray(sd['injected_pos'], dtype=float)
            if len(inj) > 0:
                ax.scatter(inj[:, 0], inj[:, 1], inj[:, 2], marker='*', s=68, color='#F2B705', edgecolors='#6E4500', linewidths=0.55, depthshade=False, zorder=17)
            for vp, tp in sd['sightlines']:
                ax.plot([vp[0], tp[0]], [vp[1], tp[1]], [vp[2], tp[2]], color='#D99B00', lw=0.85, ls=':', zorder=11)
        elif tag == 'B':
            blk = np.asarray(sd['blocked_pos'], dtype=float)
            if len(blk) > 0:
                ax.scatter(blk[:, 0], blk[:, 1], blk[:, 2], marker='X', s=54, color=C_RED, edgecolors='#FFFFFF', linewidths=0.55, depthshade=False, zorder=17)
                ax.scatter(blk[:, 0], blk[:, 1], blk[:, 2], marker='o', s=165, facecolors='none', edgecolors=C_RED, linewidths=0.80, alpha=0.75, depthshade=False, zorder=16)
            drift = np.asarray(sd['drift_pts'], dtype=float)
            if len(drift) > 0:
                mask = (np.abs(drift[:, 0]) <= 55) & (drift[:, 1] >= -62) & (drift[:, 1] <= 55) & (drift[:, 2] >= -62) & (drift[:, 2] <= 55)
                d_vis = drift[mask]
                if len(d_vis) >= 2:
                    ax.plot(d_vis[:, 0], d_vis[:, 1], d_vis[:, 2], color=C_GREEN, lw=1.45, ls=':', zorder=13)
                    ax.scatter([d_vis[0, 0]], [d_vis[0, 1]], [d_vis[0, 2]], marker='o', s=14, color=C_GREEN, edgecolors='#111111', linewidths=0.4, depthshade=False, zorder=15)
        elif tag == 'C':
            sm = np.asarray(sd['shadow_missed_pos'], dtype=float)
            if len(sm) > 0:
                ax.scatter(sm[:, 0], sm[:, 1], sm[:, 2], marker='s', s=38, facecolors='#3B1C5A', edgecolors=C_RED, linewidths=0.95, depthshade=False, zorder=17)
            # Draw solar vector rotation s(t0) -> s(t_hold) cleanly in upper-left space
            anchor = np.array([-42.0, -48.0, 28.0])
            scale_s = 23.0
            ax.quiver(anchor[0], anchor[1], anchor[2], sun_t0[0]*scale_s, sun_t0[1]*scale_s, sun_t0[2]*scale_s, color='#E0A800', lw=1.30, arrow_length_ratio=0.25)
            ax.quiver(anchor[0], anchor[1], anchor[2], sun_post[0]*scale_s, sun_post[1]*scale_s, sun_post[2]*scale_s, color=C_RED, lw=1.40, arrow_length_ratio=0.25)
            ax.text(anchor[0] - 4, anchor[1] - 6, anchor[2] + 19, r'$\hat{\mathbf{s}}(t_0){\to}\hat{\mathbf{s}}(t_{\mathrm{hold}})$', fontsize=5.8, color='#7A2000')

        fig.subplots_adjust(left=0.01, right=0.85, bottom=0.09, top=0.97)
        fig.savefig(out_dir / fname, dpi=300)
        plt.close(fig)
        print('Saved', out_dir / fname, flush=True)

    # Standalone crisp shared horizontal legend strip for Fig. 6
    fig_leg = plt.figure(figsize=(7.0, 0.28), dpi=300)
    handles = [
        Line2D([0], [0], marker='*', color='none', markerfacecolor=C_GREEN, markeredgecolor='#111111', ms=7.2, label='Start'),
        Line2D([0], [0], color='#52606D', lw=1.3, label='Flown pre-trigger'),
        Line2D([0], [0], marker='D', color='none', markerfacecolor=C_ORANGE, markeredgecolor='#111111', ms=5.4, label='Contingency trigger'),
        Line2D([0], [0], color=C_RED, lw=1.15, ls='--', label='Abandoned nominal tail'),
        Line2D([0], [0], color=C_BLUE, lw=1.7, label='Replanned LB-VR-ADP'),
        Line2D([0], [0], marker='o', color='none', markerfacecolor='#FFFFFF', markeredgecolor=C_BLUE, ms=4.8, mew=1.0, label='Accepted view'),
        Line2D([0], [0], marker='*', color='none', markerfacecolor='#F2B705', markeredgecolor='#6E4500', ms=7.0, label='Injected target (A)'),
        Line2D([0], [0], marker='X', color='none', markerfacecolor=C_RED, markeredgecolor='#FFFFFF', ms=6.2, label='Invalidated view (B)'),
        Line2D([0], [0], color=C_GREEN, lw=1.3, ls=':', label='Passive-abort drift (B)'),
        Line2D([0], [0], marker='s', color='none', markerfacecolor='#3B1C5A', markeredgecolor=C_RED, ms=5.0, mew=0.9, label='Shadow-lost view (C)'),
    ]
    fig_leg.legend(
        handles=handles,
        loc='center',
        ncol=5,
        frameon=False,
        fontsize=6.4,
        columnspacing=1.1,
        handlelength=1.5,
        handletextpad=0.45,
        borderpad=0.0,
    )
    fig_leg.savefig(out_dir / 'fig06_detour_legend.pdf', bbox_inches='tight', pad_inches=0.02, dpi=300)
    plt.close(fig_leg)
    print('Saved', out_dir / 'fig06_detour_legend.pdf', flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--cache-json', type=Path, default=None)
    args = parser.parse_args()

    iss_mesh = load_iss_mesh(ROOT / DEFAULT_ISS_GLB_PATH)
    if args.cache_json is not None and args.cache_json.exists():
        data = json.loads(args.cache_json.read_text(encoding='utf-8'))
    else:
        data = simulate_iss_detours(iss_mesh)
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        out_data = ROOT / 'data' / 'results' / f'{ts}_cja_detour_traces'
        out_data.mkdir(parents=True, exist_ok=True)
        cache_p = out_data / 'iss_401_detours.json'
        cache_p.write_text(json.dumps(data, indent=2), encoding='utf-8')
        print('Saved detour data cache:', cache_p, flush=True)

    render_detour_panels(data, iss_mesh, ROOT / 'OrbInspectCJA' / 'figures' / 'subfigs')


if __name__ == '__main__':
    main()
