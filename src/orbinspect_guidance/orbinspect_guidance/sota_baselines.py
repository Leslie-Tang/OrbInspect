"""External SOTA baseline planners on the shared TimeVaryingInspectionProblem interface.

Provides fair, well-tuned external comparators for Aerospace Science and
Technology (AST) benchmarking against LB-VR-ADP:
  1. Time-varying multi-mode MILP (SciPy/HiGHS) with big-M time-window coupling.
  2. Adaptive Large Neighborhood Search (ALNS) for time-constrained Set-TSP,
     with dynamic-programming TOF mode optimization along candidate tours.
  3. Viability-Shielded Monte Carlo Tree Search (MCTS / UCT) under matched
     per-step online compute budgets.
  4. Online Reactive Next-Best-View (NBV) with shortest-connector recovery.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math
import random
from time import perf_counter

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

from orbinspect_guidance.lb_vr_adp import (
    DirectedArc,
    InspectionDecisionState,
    LbVrAdpConfig,
    LbVrAdpPlanner,
    TimeVaryingInspectionProblem,
)


@dataclass(frozen=True)
class BaselineResult:
    """Unified output record for comparing external SOTA baselines with LB-VR-ADP."""

    method: str
    arcs: tuple[DirectedArc, ...]
    success: bool
    total_cost: float
    total_delta_v: float
    total_time_s: float
    covered_mask: int
    required_mask: int
    elapsed_s: float
    proven_optimal: bool = False
    lower_bound: float | None = None
    iterations: int = 0
    notes: str = ''


def verify_arc_sequence(
    problem: TimeVaryingInspectionProblem,
    arcs: Sequence[DirectedArc],
    *,
    initial_state: InspectionDecisionState | None = None,
) -> tuple[bool, float, float, float, int]:
    """Independently simulate and verify an arc sequence against all problem constraints."""
    state = initial_state if initial_state is not None else problem.initial_state()
    total_cost = 0.0
    total_dv = 0.0
    total_time = 0.0
    for arc in arcs:
        if state.remaining_hops <= 0 or arc.source != state.node:
            return False, math.inf, math.inf, math.inf, state.covered_mask
        if state.visited_mask & (1 << (arc.target - 1)):
            return False, math.inf, math.inf, math.inf, state.covered_mask
        if arc.delta_v > state.remaining_dv + 1.0e-9 or arc.tof_s > state.remaining_time + 1.0e-9:
            return False, math.inf, math.inf, math.inf, state.covered_mask
        if arc not in problem.outgoing[state.node]:
            return False, math.inf, math.inf, math.inf, state.covered_mask
        total_cost += arc.stage_cost
        total_dv += arc.delta_v
        total_time += arc.tof_s
        state = problem.transition(state, arc)
    ok = problem.goal_reached(state)
    return ok, (total_cost if ok else math.inf), (total_dv if ok else math.inf), (total_time if ok else math.inf), state.covered_mask


# ---------------------------------------------------------------------------
# 1. Online Reactive Next-Best-View (NBV) Baseline
# ---------------------------------------------------------------------------

def solve_online_nbv(
    problem: TimeVaryingInspectionProblem,
    *,
    initial_state: InspectionDecisionState | None = None,
) -> BaselineResult:
    """Reactive online NBV planner with shortest-safe-connector recovery."""
    t0 = perf_counter()
    cfg = LbVrAdpConfig(
        lookahead_depth=0,
        enable_multi_base=False,
        enable_fortification=False,
        enable_lb_pruning=False,
        base_policies=('shortest_connector',),
    )
    plan = LbVrAdpPlanner(cfg).solve(problem, initial_state=initial_state)
    return BaselineResult(
        method='online_nbv',
        arcs=plan.arcs,
        success=plan.success,
        total_cost=plan.total_cost,
        total_delta_v=plan.total_delta_v,
        total_time_s=plan.total_time_s,
        covered_mask=plan.covered_mask,
        required_mask=plan.required_mask,
        elapsed_s=perf_counter() - t0,
        iterations=len(plan.arcs),
    )


# ---------------------------------------------------------------------------
# 2. Time-Varying Multi-Mode MILP Reference (SciPy/HiGHS)
# ---------------------------------------------------------------------------

def solve_time_varying_milp(
    problem: TimeVaryingInspectionProblem,
    *,
    initial_state: InspectionDecisionState | None = None,
    time_limit_s: float = 15.0,
) -> BaselineResult:
    """Solve multi-mode time- and budget-constrained Set-TSP via HiGHS MILP."""
    t0 = perf_counter()
    start = initial_state if initial_state is not None else problem.initial_state()
    if problem.goal_reached(start):
        return BaselineResult(
            method='milp_highs',
            arcs=(),
            success=True,
            total_cost=0.0,
            total_delta_v=0.0,
            total_time_s=0.0,
            covered_mask=start.covered_mask,
            required_mask=problem.required_mask,
            elapsed_s=perf_counter() - t0,
            proven_optimal=True,
            lower_bound=0.0,
        )

    # Filter active unvisited nodes and admissible arcs from start state.
    root_node = start.node
    unvisited = [
        v for v in range(1, problem.num_nodes + 1)
        if not (start.visited_mask & (1 << (v - 1)))
    ]
    unvisited_set = set(unvisited)
    valid_sources = unvisited_set | {root_node}
    arcs = [
        a for a in problem.arcs
        if a.source in valid_sources and a.target in unvisited_set
    ]
    if not arcs or start.remaining_hops <= 0:
        return BaselineResult(
            method='milp_highs',
            arcs=(),
            success=False,
            total_cost=math.inf,
            total_delta_v=math.inf,
            total_time_s=math.inf,
            covered_mask=start.covered_mask,
            required_mask=problem.required_mask,
            elapsed_s=perf_counter() - t0,
            notes='no_admissible_arcs',
        )

    node_to_idx = {v: idx for idx, v in enumerate(unvisited)}
    n_u = len(unvisited)
    n_a = len(arcs)

    # Variables:
    #   x_a in {0,1} for a in 0..n_a-1 (arc selected)
    #   y_i in {0,1} for i in 0..n_u-1 (node i is terminal sink)
    #   z_i in {0,1} for i in 0..n_u-1 (node i is visited)
    #   T_i in [t0, t_max] for i in 0..n_u-1 (arrival time at node i; also breaks subtours since tof > 0!)
    # If time-varying:
    #   w_{i,b} in {0,1} for active (i, b) time-bin visibility slots.
    t_start = start.time_s
    max_possible_time = sum(max((a.tof_s for a in problem.incoming[v]), default=0.0) for v in unvisited)
    t_cap = (
        t_start + start.remaining_time
        if math.isfinite(start.remaining_time)
        else t_start + max(1.0, max_possible_time)
    )
    big_m_t = max(100.0, (t_cap - t_start) + max(a.tof_s for a in arcs))

    off_y = n_a
    off_z = off_y + n_u
    off_t = off_z + n_u
    off_w = off_t + n_u

    w_slots: list[tuple[int, int, int]] = []  # (u_idx, bin_idx, mask)
    if not problem._is_static:
        b_min = problem._time_to_bin(t_start)
        b_max = problem._time_to_bin(t_cap)
        for i, v in enumerate(unvisited):
            row = problem._vis_table[v]
            for b in range(b_min, b_max + 1):
                if row[b] & (problem.required_mask & ~start.covered_mask):
                    w_slots.append((i, b, row[b]))
    n_w = len(w_slots)
    n_vars = off_w + n_w

    c = np.zeros(n_vars, dtype=float)
    integrality = np.zeros(n_vars, dtype=int)
    lb = np.zeros(n_vars, dtype=float)
    ub = np.ones(n_vars, dtype=float)

    for a_idx, arc in enumerate(arcs):
        c[a_idx] = arc.stage_cost
        integrality[a_idx] = 1
    integrality[off_y:off_t] = 1
    lb[off_t:off_w] = t_start
    ub[off_t:off_w] = t_cap
    if n_w > 0:
        integrality[off_w:n_vars] = 1

    rows: list[int] = []
    cols: list[int] = []
    vals: list[float] = []
    lo_list: list[float] = []
    hi_list: list[float] = []

    def add_con(coeffs: dict[int, float], lo: float, hi: float) -> None:
        r_idx = len(lo_list)
        for col, val in coeffs.items():
            if val != 0.0:
                rows.append(r_idx)
                cols.append(col)
                vals.append(float(val))
        lo_list.append(float(lo))
        hi_list.append(float(hi))

    in_arcs: list[list[int]] = [[] for _ in range(n_u)]
    out_arcs: list[list[int]] = [[] for _ in range(n_u)]
    root_out: list[int] = []
    for a_idx, arc in enumerate(arcs):
        t_idx = node_to_idx[arc.target]
        in_arcs[t_idx].append(a_idx)
        if arc.source == root_node:
            root_out.append(a_idx)
        else:
            out_arcs[node_to_idx[arc.source]].append(a_idx)

    # 1. Exactly one arc leaves root_node, and exactly one node is terminal sink.
    add_con({a_idx: 1.0 for a_idx in root_out}, 1.0, 1.0)
    add_con({off_y + i: 1.0 for i in range(n_u)}, 1.0, 1.0)

    # 2. Node visit & flow conservation: sum(in) = z_i, sum(out) + y_i = z_i.
    for i in range(n_u):
        d_in = {a_idx: 1.0 for a_idx in in_arcs[i]}
        d_in[off_z + i] = -1.0
        add_con(d_in, 0.0, 0.0)

        d_out = {a_idx: 1.0 for a_idx in out_arcs[i]}
        d_out[off_y + i] = 1.0
        d_out[off_z + i] = -1.0
        add_con(d_out, 0.0, 0.0)

    # 3. Hop budget: sum(z_i) <= remaining_hops.
    add_con({off_z + i: 1.0 for i in range(n_u)}, 0.0, float(start.remaining_hops))

    # 4. Delta-v budget (if finite).
    if math.isfinite(start.remaining_dv):
        add_con({a_idx: arcs[a_idx].delta_v for a_idx in range(n_a)}, 0.0, start.remaining_dv + 1.0e-9)

    # 5. Arrival time propagation (eliminates all cycles because tof_s > 0!).
    for a_idx, arc in enumerate(arcs):
        j = node_to_idx[arc.target]
        if arc.source == root_node:
            # T_j >= t_start + tof - M(1 - x_a)  =>  T_j - M x_a >= t_start + tof - M
            add_con({off_t + j: 1.0, a_idx: -big_m_t}, t_start + arc.tof_s - big_m_t, math.inf)
            # T_j <= t_start + tof + M(1 - x_a)  =>  T_j + M x_a <= t_start + tof + M
            add_con({off_t + j: 1.0, a_idx: big_m_t}, -math.inf, t_start + arc.tof_s + big_m_t)
        else:
            i = node_to_idx[arc.source]
            # T_j - T_i - M x_a >= tof - M
            add_con({off_t + j: 1.0, off_t + i: -1.0, a_idx: -big_m_t}, arc.tof_s - big_m_t, math.inf)
            # T_j - T_i + M x_a <= tof + M
            add_con({off_t + j: 1.0, off_t + i: -1.0, a_idx: big_m_t}, -math.inf, arc.tof_s + big_m_t)

    # 6. Required target coverage constraints.
    unmet_mask = problem.required_mask & ~start.covered_mask
    if problem._is_static:
        for r in range(problem.num_required):
            r_bit = 1 << r
            if not (unmet_mask & r_bit):
                continue
            cov = {
                off_z + i: 1.0
                for i, v in enumerate(unvisited)
                if problem._static_masks[v] & r_bit
            }
            if not cov:
                return BaselineResult(
                    method='milp_highs',
                    arcs=(),
                    success=False,
                    total_cost=math.inf,
                    total_delta_v=math.inf,
                    total_time_s=math.inf,
                    covered_mask=start.covered_mask,
                    required_mask=problem.required_mask,
                    elapsed_s=perf_counter() - t0,
                    proven_optimal=True,
                    notes='infeasible_missing_visibility',
                )
            add_con(cov, 1.0, math.inf)
    else:
        # Link w_{i,b} to z_i and arrival time T_i in [b*dt, (b+1)*dt - eps].
        w_by_node: list[list[int]] = [[] for _ in range(n_u)]
        dt = problem.time_step_s
        eps = 1.0e-4
        for w_idx, (i, b, _mask) in enumerate(w_slots):
            w_col = off_w + w_idx
            w_by_node[i].append(w_col)
            b_lo = b * dt
            b_hi = (b + 1) * dt - eps if b < problem._num_time_bins - 1 else t_cap
            # T_i >= b_lo - M(1 - w) => T_i - M w >= b_lo - M
            add_con({off_t + i: 1.0, w_col: -big_m_t}, b_lo - big_m_t, math.inf)
            # T_i <= b_hi + M(1 - w) => T_i + M w <= b_hi + M
            add_con({off_t + i: 1.0, w_col: big_m_t}, -math.inf, b_hi + big_m_t)
        for i in range(n_u):
            if w_by_node[i]:
                d_w = {col: 1.0 for col in w_by_node[i]}
                d_w[off_z + i] = -1.0
                add_con(d_w, -math.inf, 0.0)
        for r in range(problem.num_required):
            r_bit = 1 << r
            if not (unmet_mask & r_bit):
                continue
            cov = {
                off_w + w_idx: 1.0
                for w_idx, (_i, _b, mask) in enumerate(w_slots)
                if mask & r_bit
            }
            if not cov:
                return BaselineResult(
                    method='milp_highs',
                    arcs=(),
                    success=False,
                    total_cost=math.inf,
                    total_delta_v=math.inf,
                    total_time_s=math.inf,
                    covered_mask=start.covered_mask,
                    required_mask=problem.required_mask,
                    elapsed_s=perf_counter() - t0,
                    proven_optimal=True,
                    notes='infeasible_missing_time_window',
                )
            add_con(cov, 1.0, math.inf)

    a_mat = coo_matrix((vals, (rows, cols)), shape=(len(lo_list), n_vars)).tocsc()
    constraints = LinearConstraint(a_mat, np.asarray(lo_list), np.asarray(hi_list))
    res = milp(
        c=c,
        integrality=integrality,
        bounds=Bounds(lb, ub),
        constraints=constraints,
        options={'time_limit': float(time_limit_s), 'mip_rel_gap': 1.0e-6},
    )
    elapsed = perf_counter() - t0
    mip_lb = float(res.mip_dual_bound) if getattr(res, 'mip_dual_bound', None) is not None else None

    if res.x is None:
        return BaselineResult(
            method='milp_highs',
            arcs=(),
            success=False,
            total_cost=math.inf,
            total_delta_v=math.inf,
            total_time_s=math.inf,
            covered_mask=start.covered_mask,
            required_mask=problem.required_mask,
            elapsed_s=elapsed,
            proven_optimal=(res.status == 2),
            lower_bound=mip_lb,
            notes=f'status={res.status}:{res.message}',
        )

    # Reconstruct path deterministically from selected binary arc variables.
    chosen_by_src: dict[int, DirectedArc] = {}
    for a_idx, arc in enumerate(arcs):
        if res.x[a_idx] > 0.5:
            chosen_by_src[arc.source] = arc

    route: list[DirectedArc] = []
    curr = root_node
    seen: set[int] = {curr}
    while curr in chosen_by_src and len(route) <= start.remaining_hops:
        arc = chosen_by_src[curr]
        route.append(arc)
        if arc.target in seen:
            break
        seen.add(arc.target)
        curr = arc.target

    ok, cost, dv, t_tot, cov_mask = verify_arc_sequence(problem, route, initial_state=start)
    return BaselineResult(
        method='milp_highs',
        arcs=tuple(route) if ok else (),
        success=ok,
        total_cost=cost,
        total_delta_v=dv,
        total_time_s=t_tot,
        covered_mask=cov_mask,
        required_mask=problem.required_mask,
        elapsed_s=elapsed,
        proven_optimal=(res.status == 0 and ok),
        lower_bound=mip_lb,
        notes=f'status={res.status}',
    )


# ---------------------------------------------------------------------------
# 3. Adaptive Large Neighborhood Search (ALNS) for Time-Constrained Set-TSP
# ---------------------------------------------------------------------------

def _optimize_modes_along_nodes(
    problem: TimeVaryingInspectionProblem,
    start: InspectionDecisionState,
    node_seq: Sequence[int],
) -> tuple[bool, float, tuple[DirectedArc, ...]]:
    """Find best feasible multi-mode arc assignment along a fixed node visit order.

    Uses pruned label-setting DP over the small sequence of hops so ALNS can
    exploit variable-TOF trade-offs fairly against LB-VR-ADP.
    """
    if not node_seq or len(node_seq) > start.remaining_hops:
        return False, math.inf, ()

    # Pair lookup cache for outgoing arcs between (u, v).
    # Labels: (cost, time_s, dv_used, covered_mask, arc_tuple)
    frontier: list[tuple[float, float, float, int, tuple[DirectedArc, ...]]] = [
        (0.0, start.time_s, 0.0, start.covered_mask, ())
    ]
    prev = start.node
    t_limit = start.time_s + start.remaining_time if math.isfinite(start.remaining_time) else math.inf
    dv_limit = start.remaining_dv

    for nxt in node_seq:
        pair_arcs = [a for a in problem.outgoing[prev] if a.target == nxt]
        if not pair_arcs:
            return False, math.inf, ()
        next_frontier: list[tuple[float, float, float, int, tuple[DirectedArc, ...]]] = []
        for g_c, t_now, dv_now, cov, path in frontier:
            for arc in pair_arcs:
                nt = t_now + arc.tof_s
                ndv = dv_now + arc.delta_v
                if nt > t_limit + 1.0e-9 or ndv > dv_limit + 1.0e-9:
                    continue
                ncov = cov | problem.visible_mask_at(nxt, nt)
                next_frontier.append((g_c + arc.stage_cost, nt, ndv, ncov, path + (arc,)))
        if not next_frontier:
            return False, math.inf, ()
        # Keep Pareto/top labels per covered_mask to keep DP super fast.
        next_frontier.sort(key=lambda item: (item[0], item[1], item[2]))
        by_mask: dict[int, list[tuple[float, float, float, int, tuple[DirectedArc, ...]]]] = {}
        pruned: list[tuple[float, float, float, int, tuple[DirectedArc, ...]]] = []
        for item in next_frontier:
            bucket = by_mask.setdefault(item[3], [])
            # Skip dominated (higher cost AND higher time AND higher dv with same coverage).
            if any(b[0] <= item[0] + 1e-12 and b[1] <= item[1] + 1e-12 and b[2] <= item[2] + 1e-12 for b in bucket):
                continue
            if len(bucket) < 4:
                bucket.append(item)
                pruned.append(item)
        frontier = pruned
        prev = nxt

    best_cost = math.inf
    best_path: tuple[DirectedArc, ...] = ()
    for g_c, _t, _dv, cov, path in frontier:
        if (cov & problem.required_mask) == problem.required_mask and g_c < best_cost:
            best_cost = g_c
            best_path = path
    return math.isfinite(best_cost), best_cost, best_path


def solve_alns_set_tsp(
    problem: TimeVaryingInspectionProblem,
    *,
    initial_state: InspectionDecisionState | None = None,
    time_limit_s: float = 1.5,
    max_iterations: int = 800,
    seed: int = 0,
) -> BaselineResult:
    """Adaptive Large Neighborhood Search (ALNS) with mode-DP and 2-opt intensification."""
    t0 = perf_counter()
    rng = random.Random(seed)
    start = initial_state if initial_state is not None else problem.initial_state()
    if problem.goal_reached(start):
        return BaselineResult(
            method='alns_set_tsp',
            arcs=(),
            success=True,
            total_cost=0.0,
            total_delta_v=0.0,
            total_time_s=0.0,
            covered_mask=start.covered_mask,
            required_mask=problem.required_mask,
            elapsed_s=perf_counter() - t0,
        )

    # Precompute pair adjacency minimum cost for fast repair heuristics.
    adj_min: dict[tuple[int, int], float] = {}
    for u in range(problem.num_nodes + 1):
        for arc in problem.outgoing[u]:
            key = (u, arc.target)
            if key not in adj_min or arc.stage_cost < adj_min[key]:
                adj_min[key] = arc.stage_cost

    # Initialize from best heuristic solution across the 3 fast base policies.
    init_planner = LbVrAdpPlanner(
        LbVrAdpConfig(lookahead_depth=0, enable_multi_base=True, enable_fortification=False)
    )
    init_cost, init_arcs, _ = init_planner.evaluate_portfolio(problem, start)
    best_arcs: tuple[DirectedArc, ...] = init_arcs
    best_cost = init_cost
    curr_nodes = [a.target for a in init_arcs]
    curr_cost = init_cost

    unvisited_pool = [
        v for v in range(1, problem.num_nodes + 1)
        if not (start.visited_mask & (1 << (v - 1)))
    ]

    def repair_sequence(partial: list[int], mode: str) -> list[int]:
        seq = list(partial)
        used = set(seq)
        # First remove any unreachable broken links if needed.
        for _ in range(start.remaining_hops - len(seq)):
            ok_now, _, _ = _optimize_modes_along_nodes(problem, start, seq)
            if ok_now:
                break
            # Compute currently covered mask using optimistic/best prefix simulation.
            cov = start.covered_mask
            for v in seq:
                cov |= problem._static_masks[v]
            unmet = problem.required_mask & ~cov
            candidates = [v for v in unvisited_pool if v not in used]
            if not candidates:
                break

            scored_insertions: list[tuple[float, int, int]] = []
            for v in candidates:
                gain = (problem._static_masks[v] & unmet).bit_count() if unmet else 0
                if unmet and gain == 0 and len(seq) >= start.remaining_hops - 1:
                    continue
                best_pos = -1
                best_delta = math.inf
                second_delta = math.inf
                for pos in range(len(seq) + 1):
                    prev_n = start.node if pos == 0 else seq[pos - 1]
                    if (prev_n, v) not in adj_min:
                        continue
                    c_in = adj_min[(prev_n, v)]
                    if pos < len(seq):
                        nxt_n = seq[pos]
                        if (v, nxt_n) not in adj_min:
                            continue
                        old_edge = adj_min.get((prev_n, nxt_n), 50.0)
                        delta = c_in + adj_min[(v, nxt_n)] - old_edge
                    else:
                        delta = c_in
                    if delta < best_delta:
                        second_delta = best_delta
                        best_delta = delta
                        best_pos = pos
                    elif delta < second_delta:
                        second_delta = delta
                if best_pos >= 0:
                    eff_gain = max(0.25, float(gain))
                    if mode == 'regret2' and math.isfinite(second_delta):
                        score = -(second_delta - best_delta) / eff_gain + 0.1 * best_delta / eff_gain
                    else:
                        score = best_delta / eff_gain
                    scored_insertions.append((score, v, best_pos))

            if not scored_insertions:
                break
            scored_insertions.sort(key=lambda x: x[0])
            pick_idx = 0 if (mode == 'greedy' or len(scored_insertions) == 1) else rng.randrange(min(3, len(scored_insertions)))
            _sc, chosen_v, chosen_pos = scored_insertions[pick_idx]
            seq.insert(chosen_pos, chosen_v)
            used.add(chosen_v)
        return seq

    def local_2opt_and_prune(seq: list[int], cur_c: float, cur_a: tuple[DirectedArc, ...]) -> tuple[list[int], float, tuple[DirectedArc, ...]]:
        best_s = list(seq)
        best_c = cur_c
        best_a = cur_a
        # Prune redundant nodes.
        idx = 0
        while idx < len(best_s) and len(best_s) > 1:
            cand = best_s[:idx] + best_s[idx + 1:]
            ok, c_val, a_val = _optimize_modes_along_nodes(problem, start, cand)
            if ok and c_val < best_c - 1.0e-9:
                best_s, best_c, best_a = cand, c_val, a_val
            else:
                idx += 1
        # 2-opt segment reversals.
        n = len(best_s)
        for i in range(n - 1):
            for j in range(i + 1, n):
                cand = best_s[:i] + list(reversed(best_s[i:j + 1])) + best_s[j + 1:]
                ok, c_val, a_val = _optimize_modes_along_nodes(problem, start, cand)
                if ok and c_val < best_c - 1.0e-9:
                    best_s, best_c, best_a = cand, c_val, a_val
        return best_s, best_c, best_a

    # Operator adaptive weights.
    destroy_weights = [1.0, 1.0, 1.0]  # random, worst_cost, swap_view
    repair_weights = [1.0, 1.0]  # greedy, regret2
    temp = max(5.0, 0.15 * best_cost) if math.isfinite(best_cost) else 20.0
    iters = 0

    while iters < max_iterations and (perf_counter() - t0) < time_limit_s:
        iters += 1
        d_op = rng.choices([0, 1, 2], weights=destroy_weights, k=1)[0]
        r_op = rng.choices([0, 1], weights=repair_weights, k=1)[0]

        if not curr_nodes:
            partial: list[int] = []
        elif d_op == 0:
            # Random removal of 1..min(3, len) nodes.
            k_rem = rng.randint(1, min(3, len(curr_nodes)))
            drop = set(rng.sample(range(len(curr_nodes)), k_rem))
            partial = [v for i, v in enumerate(curr_nodes) if i not in drop]
        elif d_op == 1:
            # Worst-cost node removal.
            k_rem = rng.randint(1, min(2, len(curr_nodes)))
            margins = []
            for i, v in enumerate(curr_nodes):
                prev_n = start.node if i == 0 else curr_nodes[i - 1]
                c_val = adj_min.get((prev_n, v), 100.0)
                if i + 1 < len(curr_nodes):
                    c_val += adj_min.get((v, curr_nodes[i + 1]), 100.0)
                margins.append((c_val, i))
            margins.sort(reverse=True)
            drop = {idx for _, idx in margins[:k_rem]}
            partial = [v for i, v in enumerate(curr_nodes) if i not in drop]
        else:
            # Viewpoint replacement: drop one node and replace with an alternative covering view.
            pos = rng.randrange(len(curr_nodes))
            partial = curr_nodes[:pos] + curr_nodes[pos + 1:]

        cand_seq = repair_sequence(partial, 'greedy' if r_op == 0 else 'regret2')
        ok, cand_cost, cand_arcs = _optimize_modes_along_nodes(problem, start, cand_seq)
        if not ok:
            temp *= 0.995
            continue

        if cand_cost < best_cost - 1.0e-9:
            cand_seq, cand_cost, cand_arcs = local_2opt_and_prune(cand_seq, cand_cost, cand_arcs)

        reward = 0.0
        if cand_cost < best_cost - 1.0e-9:
            best_cost = cand_cost
            best_arcs = cand_arcs
            curr_nodes = cand_seq
            curr_cost = cand_cost
            reward = 5.0
        elif cand_cost < curr_cost - 1.0e-9:
            curr_nodes = cand_seq
            curr_cost = cand_cost
            reward = 2.0
        elif math.isfinite(curr_cost) and rng.random() < math.exp(-(cand_cost - curr_cost) / max(1.0e-6, temp)):
            curr_nodes = cand_seq
            curr_cost = cand_cost
            reward = 0.5

        if reward > 0.0:
            destroy_weights[d_op] = 0.85 * destroy_weights[d_op] + 0.15 * reward
            repair_weights[r_op] = 0.85 * repair_weights[r_op] + 0.15 * reward
        temp *= 0.992

    ok, cost, dv, t_tot, cov_mask = verify_arc_sequence(problem, best_arcs, initial_state=start)
    return BaselineResult(
        method='alns_set_tsp',
        arcs=best_arcs if ok else (),
        success=ok,
        total_cost=cost,
        total_delta_v=dv,
        total_time_s=t_tot,
        covered_mask=cov_mask,
        required_mask=problem.required_mask,
        elapsed_s=perf_counter() - t0,
        iterations=iters,
    )


# ---------------------------------------------------------------------------
# 4. Viability-Shielded Monte Carlo Tree Search (MCTS / UCT)
# ---------------------------------------------------------------------------

class _MctsNode:
    __slots__ = ('state', 'parent', 'arc_from_parent', 'g_cost', 'untried', 'children', 'visits', 'best_cost', 'sum_reward')

    def __init__(
        self,
        state: InspectionDecisionState,
        parent: _MctsNode | None,
        arc_from_parent: DirectedArc | None,
        g_cost: float,
        untried: list[DirectedArc],
    ) -> None:
        self.state = state
        self.parent = parent
        self.arc_from_parent = arc_from_parent
        self.g_cost = g_cost
        self.untried = untried
        self.children: list[_MctsNode] = []
        self.visits = 0
        self.best_cost = math.inf
        self.sum_reward = 0.0


def solve_shielded_mcts(
    problem: TimeVaryingInspectionProblem,
    *,
    initial_state: InspectionDecisionState | None = None,
    compute_budget_per_step_s: float = 0.25,
    exploration_c: float = 1.4,
    seed: int = 0,
) -> BaselineResult:
    """Online Viability-Shielded MCTS / UCT under matched per-step compute budget."""
    t0 = perf_counter()
    rng = random.Random(seed)
    state = initial_state if initial_state is not None else problem.initial_state()
    helper = LbVrAdpPlanner(
        LbVrAdpConfig(lookahead_depth=0, enable_multi_base=False, enable_fortification=False)
    )

    route: list[DirectedArc] = []
    total_iters = 0

    while not problem.goal_reached(state) and state.remaining_hops > 0:
        step_t0 = perf_counter()
        adm = list(problem.admissible_arcs(state))
        if not adm:
            break
        rng.shuffle(adm)
        root = _MctsNode(state, None, None, 0.0, adm)
        best_step_cost = math.inf
        best_step_tail: tuple[DirectedArc, ...] = ()

        # Seed MCTS scale reference with one fast rollout.
        init_c, init_r = helper.evaluate_base_policy(problem, state, 'ratio')
        cost_scale = init_c if math.isfinite(init_c) and init_c > 1.0 else 100.0
        if math.isfinite(init_c):
            best_step_cost = init_c
            best_step_tail = init_r

        while (perf_counter() - step_t0) < compute_budget_per_step_s:
            total_iters += 1
            node = root
            prefix: list[DirectedArc] = []

            # Selection
            while not node.untried and node.children and not problem.goal_reached(node.state):
                log_n = math.log(max(1, node.visits))
                best_child = max(
                    node.children,
                    key=lambda ch: (
                        (ch.sum_reward / max(1, ch.visits))
                        + exploration_c * math.sqrt(log_n / max(1, ch.visits))
                    ),
                )
                node = best_child
                assert node.arc_from_parent is not None
                prefix.append(node.arc_from_parent)

            # Expansion
            if node.untried and not problem.goal_reached(node.state):
                arc = node.untried.pop()
                nxt = problem.transition(node.state, arc)
                nxt_adm = list(problem.admissible_arcs(nxt))
                rng.shuffle(nxt_adm)
                child = _MctsNode(nxt, node, arc, node.g_cost + arc.stage_cost, nxt_adm)
                node.children.append(child)
                node = child
                prefix.append(arc)

            # Simulation (epsilon-greedy rollout for exploration + task completion)
            if problem.goal_reached(node.state):
                sim_cost = 0.0
                sim_tail: tuple[DirectedArc, ...] = ()
            elif rng.random() < 0.7:
                sim_cost, sim_tail = helper.evaluate_base_policy(problem, node.state, 'ratio')
            else:
                sim_cost, sim_tail = _random_guided_rollout(problem, node.state, rng)

            full_cost = node.g_cost + sim_cost
            if math.isfinite(full_cost):
                reward = max(0.05, min(1.0, cost_scale / max(1.0e-6, full_cost)))
                if full_cost < best_step_cost - 1.0e-12:
                    best_step_cost = full_cost
                    best_step_tail = tuple(prefix) + sim_tail
            else:
                reward = 0.0

            # Backpropagation
            back: _MctsNode | None = node
            while back is not None:
                back.visits += 1
                back.sum_reward += reward
                if full_cost < back.best_cost:
                    back.best_cost = full_cost
                back = back.parent

        if best_step_tail:
            chosen = best_step_tail[0]
        elif root.children:
            chosen = max(root.children, key=lambda ch: ch.visits).arc_from_parent
            assert chosen is not None
        else:
            break
        route.append(chosen)
        state = problem.transition(state, chosen)

    ok, cost, dv, t_tot, cov_mask = verify_arc_sequence(problem, route, initial_state=initial_state)
    return BaselineResult(
        method='shielded_mcts',
        arcs=tuple(route) if ok else (),
        success=ok,
        total_cost=cost,
        total_delta_v=dv,
        total_time_s=t_tot,
        covered_mask=cov_mask,
        required_mask=problem.required_mask,
        elapsed_s=perf_counter() - t0,
        iterations=total_iters,
    )


def _random_guided_rollout(
    problem: TimeVaryingInspectionProblem,
    start: InspectionDecisionState,
    rng: random.Random,
) -> tuple[float, tuple[DirectedArc, ...]]:
    """Semi-random rollout preferring immediate gain with stochastic exploration."""
    state = start
    cost = 0.0
    arcs: list[DirectedArc] = []
    while not problem.goal_reached(state) and state.remaining_hops > 0:
        adm = problem.admissible_arcs(state)
        if not adm:
            return math.inf, ()
        unmet = problem.required_mask & ~state.covered_mask
        pos = [a for a in adm if (problem.visible_mask_at(a.target, state.time_s + a.tof_s) & unmet)]
        pool = pos if pos else list(adm)
        # Pick among top 3 cheapest in pool.
        pool.sort(key=lambda a: a.stage_cost)
        chosen = pool[rng.randrange(min(3, len(pool)))]
        arcs.append(chosen)
        cost += chosen.stage_cost
        state = problem.transition(state, chosen)
    return (cost, tuple(arcs)) if problem.goal_reached(state) else (math.inf, ())
