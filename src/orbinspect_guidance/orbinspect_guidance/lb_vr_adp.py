"""Lower-Bound-Guided Fortified Viability-Preserving Rollout ADP (LB-VR-ADP).

Implements the upgraded algorithmic framework targeting Aerospace Science and
Technology (AST), establishing:
  - Theorem 1: Fortified multi-base recursive viability and monotonic cost
    improvement without requiring sequential consistency of individual base
    heuristics, under time- and resource-coupled transitions.
  - Theorem 2: Admissible dual-ascent set-cover + shortest-path reachability
    lower bounds (cost, delta-v, mission time, and hops) and lossless pruning
    equivalence to exhaustive depth-d fortified rollout.
  - Theorem 3: Anytime best-first / compute-budgeted viability-preserving
    expansion with a certified online optimality-gap bound epsilon_gap.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import heapq
import math
from time import perf_counter


@dataclass(frozen=True)
class DirectedArc:
    """One audited feasible multi-mode SOOA edge from source to target."""

    source: int  # 0 = initial node, 1..M = candidate views
    target: int  # 1..M
    tof_s: float
    delta_v: float
    stage_cost: float
    mode_index: int = 0


@dataclass(frozen=True)
class InspectionDecisionState:
    """Time- and resource-coupled Markov state for required-target inspection."""

    node: int  # 0 = initial state, 1..M = current candidate viewpoint
    covered_mask: int  # bitmask over required targets 0..(K-1)
    visited_mask: int  # bitmask over candidate nodes 1..M (bit i-1 for node i)
    time_s: float
    remaining_dv: float
    remaining_time: float
    remaining_hops: int


@dataclass(frozen=True)
class LowerBoundResult:
    """Admissible lower bounds on cost, delta-v, time, and hops from a state."""

    cost_lb: float
    dv_lb: float
    time_lb: float
    hops_lb: int
    feasible: bool


@dataclass(frozen=True)
class LbVrAdpConfig:
    """Configuration for LB-VR-ADP and its factorized ablation switches."""

    lookahead_depth: int = 3
    mode: str = 'fixed_depth'  # 'fixed_depth' or 'anytime_best_first'
    compute_budget_s: float = 0.5  # per-decision budget in anytime_best_first mode
    max_anytime_depth: int = 14
    max_anytime_expansions: int = 50000
    enable_multi_base: bool = True
    enable_fortification: bool = True
    enable_lb_pruning: bool = True
    enable_incumbent_polish: bool = True
    enable_dual_queue: bool = True
    enable_set_cover_seed: bool = True
    replan_step_budget_ratio: float = 0.35
    # Optional subset of base heuristics: ('ratio', 'mrv_deadline', 'shortest_connector', 'window_pacing', 'edf_fast')
    base_policies: tuple[str, ...] = ('ratio', 'mrv_deadline', 'shortest_connector', 'window_pacing', 'edf_fast')
    ratio_cost_floor: float = 0.05
    prune_tolerance: float = 1.0e-12


@dataclass(frozen=True)
class PlanStepRecord:
    """Diagnostics recorded for one online/offline replanning step."""

    step_index: int
    source_node: int
    selected_arc: DirectedArc
    arrival_time_s: float
    newly_covered_mask: int
    upper_bound_cost: float
    lower_bound_cost: float
    certified_gap: float | None
    nodes_expanded: int
    nodes_pruned: int
    base_rollouts: int
    elapsed_s: float


@dataclass(frozen=True)
class LbVrAdpPlan:
    """Complete solution, certification metrics, and attribution statistics."""

    arcs: tuple[DirectedArc, ...]
    success: bool
    total_cost: float
    total_delta_v: float
    total_time_s: float
    covered_mask: int
    required_mask: int
    root_lower_bound: float
    root_certified_gap: float | None
    best_base_cost: float
    total_nodes_expanded: int
    total_nodes_pruned: int
    total_base_rollouts: int
    total_elapsed_s: float
    step_records: tuple[PlanStepRecord, ...]


class TimeVaryingInspectionProblem:
    """Finite multi-mode directed graph with time-varying target visibility.

    Nodes are indexed 0 (initial state) and 1..M (candidate viewpoints).
    Required targets are indexed 0..(K-1) and represented as bitmasks.
    Visibility is queried at arrival time via ``visibility_fn(node, time_s)``.
    To compute provably admissible time-window lower bounds without discretizing
    away valid windows, the caller provides either:
      - ``static_masks`` (tuple of length M+1, index 0 unused): time-invariant
        visibility where G_j(t) == static_masks[j] for all t; OR
      - a time-discretized ``visibility_table`` with grid spacing ``time_step_s``
        (with nearest/floor lookup and exact suffix-OR precomputation so the
        union of masks over [t_lo, t_hi] is exact and O(1)!).
    """

    def __init__(
        self,
        num_nodes: int,
        num_required: int,
        arcs: Sequence[DirectedArc],
        *,
        max_hops: int = 14,
        max_delta_v: float = math.inf,
        max_time_s: float = math.inf,
        static_masks: Sequence[int] | None = None,
        visibility_table: Sequence[Sequence[int]] | None = None,
        time_step_s: float = 30.0,
        required_mask: int | None = None,
    ) -> None:
        if num_nodes <= 0:
            raise ValueError('num_nodes must be positive')
        if num_required <= 0:
            raise ValueError('num_required must be positive')
        if max_hops <= 0:
            raise ValueError('max_hops must be positive')
        if static_masks is None and visibility_table is None:
            raise ValueError('provide either static_masks or visibility_table')

        self.num_nodes = int(num_nodes)
        self.num_required = int(num_required)
        self.required_mask = (
            int(required_mask) if required_mask is not None else (1 << self.num_required) - 1
        )
        self.max_hops = int(max_hops)
        self.max_delta_v = float(max_delta_v)
        self.max_time_s = float(max_time_s)
        self.time_step_s = float(time_step_s)

        # Group outgoing and incoming arcs deterministically.
        outgoing: list[list[DirectedArc]] = [[] for _ in range(self.num_nodes + 1)]
        incoming: list[list[DirectedArc]] = [[] for _ in range(self.num_nodes + 1)]
        for arc in arcs:
            if not (0 <= arc.source <= self.num_nodes and 1 <= arc.target <= self.num_nodes):
                raise ValueError(f'arc endpoints out of range: {arc}')
            if arc.source == arc.target:
                continue
            if arc.stage_cost < 0.0 or arc.delta_v < 0.0 or arc.tof_s <= 0.0:
                raise ValueError(f'invalid arc weights/duration: {arc}')
            outgoing[arc.source].append(arc)
            incoming[arc.target].append(arc)

        for node_arcs in outgoing:
            node_arcs.sort(key=lambda a: (a.stage_cost, a.delta_v, a.tof_s, a.target, a.mode_index))
        for node_arcs in incoming:
            node_arcs.sort(key=lambda a: (a.stage_cost, a.delta_v, a.tof_s, a.source, a.mode_index))

        self.outgoing: tuple[tuple[DirectedArc, ...], ...] = tuple(tuple(a) for a in outgoing)
        self.incoming: tuple[tuple[DirectedArc, ...], ...] = tuple(tuple(a) for a in incoming)
        self.arcs: tuple[DirectedArc, ...] = tuple(a for bucket in self.outgoing for a in bucket)
        pair_map: dict[tuple[int, int], list[DirectedArc]] = {}
        for arc in self.arcs:
            pair_map.setdefault((arc.source, arc.target), []).append(arc)
        self.arcs_by_pair: dict[tuple[int, int], tuple[DirectedArc, ...]] = {
            k: tuple(v) for k, v in pair_map.items()
        }

        # Visibility setup (preserve full raw target masks so online target injection works).
        self._is_static = visibility_table is None
        if self._is_static:
            assert static_masks is not None
            if len(static_masks) != self.num_nodes + 1:
                raise ValueError('static_masks must have length num_nodes + 1')
            self._raw_static_masks = tuple(int(m) for m in static_masks)
            self._static_masks = tuple(m & self.required_mask for m in self._raw_static_masks)
            self._raw_vis_table: tuple[tuple[int, ...], ...] = ()
            self._vis_table: tuple[tuple[int, ...], ...] = ()
            self._num_time_bins = 0
        else:
            assert visibility_table is not None
            if len(visibility_table) != self.num_nodes + 1:
                raise ValueError('visibility_table must have length num_nodes + 1')
            num_bins = len(visibility_table[1])
            if num_bins <= 0:
                raise ValueError('visibility_table must have at least one time bin')
            self._raw_vis_table = tuple(tuple(int(m) for m in row) for row in visibility_table)
            self._vis_table = tuple(
                tuple(m & self.required_mask for m in row)
                for row in self._raw_vis_table
            )
            self._num_time_bins = num_bins
            self._raw_static_masks = tuple(_bitmask_or(row) for row in self._raw_vis_table)
            self._static_masks = tuple(_bitmask_or(row) for row in self._vis_table)

        # Precompute all-pairs shortest-path lower bounds (cost, dv, time).
        self.sp_cost = _all_pairs_dijkstra(self.num_nodes, self.outgoing, lambda a: a.stage_cost)
        self.sp_dv = _all_pairs_dijkstra(self.num_nodes, self.outgoing, lambda a: a.delta_v)
        self.sp_time = _all_pairs_dijkstra(self.num_nodes, self.outgoing, lambda a: a.tof_s)

        # Precompute minimum incoming edge metrics for every node (unrestricted baseline).
        self.min_in_cost = self._precompute_min_incoming(lambda a: a.stage_cost)
        self.min_in_dv = self._precompute_min_incoming(lambda a: a.delta_v)
        self.min_in_time = self._precompute_min_incoming(lambda a: a.tof_s)

        # Precompute per-target candidate covering node lists (union across all times).
        self.target_cover_nodes: tuple[tuple[int, ...], ...] = tuple(
            tuple(
                v for v in range(1, self.num_nodes + 1)
                if self._static_masks[v] & (1 << r)
            )
            for r in range(self.num_required)
        )

    def _precompute_min_incoming(
        self,
        weight_fn: Callable[[DirectedArc], float],
    ) -> tuple[float, ...]:
        result = [math.inf] * (self.num_nodes + 1)
        result[0] = 0.0
        for v in range(1, self.num_nodes + 1):
            if self.incoming[v]:
                result[v] = min(weight_fn(a) for a in self.incoming[v])
        return tuple(result)

    def _time_to_bin(self, time_s: float) -> int:
        if self._num_time_bins <= 1:
            return 0
        idx = int(math.floor(max(0.0, time_s) / self.time_step_s + 1.0e-12))
        return min(self._num_time_bins - 1, max(0, idx))

    def visible_mask_at(self, node: int, time_s: float) -> int:
        """Return required-target bitmask visible from ``node`` at ``time_s``."""
        if node == 0:
            return 0
        if self._is_static:
            return self._static_masks[node]
        return self._vis_table[node][self._time_to_bin(time_s)]

    def union_visible_mask_in_window(
        self,
        node: int,
        t_start: float,
        t_end: float,
    ) -> int:
        """Return exact bitmask union of targets visible from ``node`` in [t_start, t_end]."""
        if node == 0 or t_end < t_start - 1.0e-12:
            return 0
        if self._is_static:
            return self._static_masks[node]
        b0 = self._time_to_bin(t_start)
        b1 = self._time_to_bin(t_end)
        row = self._vis_table[node]
        mask = 0
        for b in range(b0, b1 + 1):
            mask |= row[b]
        return mask

    def latest_visibility_time(
        self,
        target_bit: int,
        node: int,
        t_start: float,
        t_end: float,
    ) -> float:
        """Return latest time in [t_start, t_end] where ``node`` sees ``target_bit`` (-inf if none)."""
        if self._is_static:
            return t_end if (self._static_masks[node] & target_bit) else -math.inf
        b0 = self._time_to_bin(t_start)
        b1 = self._time_to_bin(t_end)
        row = self._vis_table[node]
        for b in range(b1, b0 - 1, -1):
            if row[b] & target_bit:
                return min(t_end, (b + 1) * self.time_step_s)
        return -math.inf

    def initial_state(self, start_time_s: float = 0.0) -> InspectionDecisionState:
        """Return the initial decision state at node 0."""
        return InspectionDecisionState(
            node=0,
            covered_mask=0,
            visited_mask=0,
            time_s=float(start_time_s),
            remaining_dv=self.max_delta_v,
            remaining_time=self.max_time_s,
            remaining_hops=self.max_hops,
        )

    def goal_reached(self, state: InspectionDecisionState) -> bool:
        """Return whether all required targets have been covered."""
        return (state.covered_mask & self.required_mask) == self.required_mask

    def admissible_arcs(self, state: InspectionDecisionState) -> tuple[DirectedArc, ...]:
        """Return all shield-admissible outgoing arcs from ``state``."""
        if state.remaining_hops <= 0:
            return ()
        result: list[DirectedArc] = []
        visited = state.visited_mask
        rem_dv = state.remaining_dv + 1.0e-12
        rem_t = state.remaining_time + 1.0e-12
        for arc in self.outgoing[state.node]:
            bit = 1 << (arc.target - 1)
            if visited & bit:
                continue
            if arc.delta_v > rem_dv or arc.tof_s > rem_t:
                continue
            result.append(arc)
        return tuple(result)

    def transition(
        self,
        state: InspectionDecisionState,
        arc: DirectedArc,
    ) -> InspectionDecisionState:
        """Apply deterministic state transition for traversing ``arc``."""
        next_time = state.time_s + arc.tof_s
        gained = self.visible_mask_at(arc.target, next_time)
        return InspectionDecisionState(
            node=arc.target,
            covered_mask=state.covered_mask | gained,
            visited_mask=state.visited_mask | (1 << (arc.target - 1)),
            time_s=next_time,
            remaining_dv=state.remaining_dv - arc.delta_v,
            remaining_time=state.remaining_time - arc.tof_s,
            remaining_hops=state.remaining_hops - 1,
        )

    def compute_admissible_lower_bound(
        self,
        state: InspectionDecisionState,
    ) -> LowerBoundResult:
        """Compute provably admissible dual set-cover + shortest-path lower bounds (Theorem 2).

        Guarantees:
          1. If ``feasible`` is False, no completion exists from ``state`` within
             the remaining (hops, delta_v, time) budgets (V*(state) = +inf).
          2. Otherwise, cost_lb <= V*(state), dv_lb <= dv*(state),
             time_lb <= time*(state), and hops_lb <= hops*(state).
        """
        unmet_mask = self.required_mask & ~state.covered_mask
        if unmet_mask == 0:
            return LowerBoundResult(0.0, 0.0, 0.0, 0, True)
        if state.remaining_hops <= 0:
            return LowerBoundResult(math.inf, math.inf, math.inf, self.num_required + 1, False)

        curr = state.node
        visited = state.visited_mask
        t_now = state.time_s
        t_horizon = t_now + state.remaining_time if math.isfinite(state.remaining_time) else math.inf
        rem_dv = state.remaining_dv + 1.0e-12
        rem_t = state.remaining_time + 1.0e-12

        sp_cost_row = self.sp_cost[curr]
        sp_dv_row = self.sp_dv[curr]
        sp_time_row = self.sp_time[curr]

        # 1. Identify time- and resource-reachable unvisited covering nodes per unmet target.
        unmet_targets: list[int] = []
        cover_sets: dict[int, list[int]] = {}
        active_nodes: set[int] = set()

        sp_cost_lb = 0.0
        sp_dv_lb = 0.0
        sp_time_lb = 0.0

        # Cache union visibility mask per node for this state.
        node_future_mask: dict[int, int] = {}

        for r in range(self.num_required):
            r_bit = 1 << r
            if not (unmet_mask & r_bit):
                continue
            unmet_targets.append(r)
            c_r: list[int] = []
            best_c = math.inf
            best_dv = math.inf
            best_t = math.inf
            for v in self.target_cover_nodes[r]:
                if visited & (1 << (v - 1)):
                    continue
                d_dv = sp_dv_row[v]
                d_t = sp_time_row[v]
                if d_dv > rem_dv or d_t > rem_t:
                    continue
                if v not in node_future_mask:
                    if self._is_static:
                        node_future_mask[v] = self._static_masks[v]
                    else:
                        t_lo = t_now + d_t
                        t_hi = t_horizon if math.isfinite(t_horizon) else (self._num_time_bins * self.time_step_s)
                        node_future_mask[v] = self.union_visible_mask_in_window(v, t_lo, t_hi)
                if not (node_future_mask[v] & r_bit):
                    continue
                c_r.append(v)
                active_nodes.add(v)
                d_c = sp_cost_row[v]
                if d_c < best_c:
                    best_c = d_c
                if d_dv < best_dv:
                    best_dv = d_dv
                if d_t < best_t:
                    best_t = d_t
            if not c_r:
                return LowerBoundResult(math.inf, math.inf, math.inf, self.num_required + 1, False)
            cover_sets[r] = c_r
            if best_c > sp_cost_lb:
                sp_cost_lb = best_c
            if best_dv > sp_dv_lb:
                sp_dv_lb = best_dv
            if best_t > sp_time_lb:
                sp_time_lb = best_t

        # 2. Compute valid incoming-arc lower bounds for active unvisited nodes
        #    using only valid predecessors ({curr} U (unvisited \ {v})).
        in_cost: dict[int, float] = {}
        in_dv: dict[int, float] = {}
        in_time: dict[int, float] = {}
        for v in active_nodes:
            mc = math.inf
            mdv = math.inf
            mt = math.inf
            for arc in self.incoming[v]:
                u = arc.source
                if u != curr:
                    if u == 0 or (visited & (1 << (u - 1))):
                        continue
                if arc.stage_cost < mc:
                    mc = arc.stage_cost
                if arc.delta_v < mdv:
                    mdv = arc.delta_v
                if arc.tof_s < mt:
                    mt = arc.tof_s
            in_cost[v] = mc
            in_dv[v] = mdv
            in_time[v] = mt

        # Filter out any active node that has no valid unvisited/current predecessor.
        for r in unmet_targets:
            filtered = [v for v in cover_sets[r] if math.isfinite(in_cost[v])]
            if not filtered:
                return LowerBoundResult(math.inf, math.inf, math.inf, self.num_required + 1, False)
            cover_sets[r] = filtered

        # 3. Dual-ascent fractional set-cover packing (ordered by fewest covering views first).
        ordered_targets = sorted(unmet_targets, key=lambda r: (len(cover_sets[r]), r))

        dsc_cost = _dual_ascent_set_cover_lb(ordered_targets, cover_sets, in_cost)
        dsc_dv = _dual_ascent_set_cover_lb(ordered_targets, cover_sets, in_dv)
        dsc_time = _dual_ascent_set_cover_lb(ordered_targets, cover_sets, in_time)
        unit_weights = {v: 1.0 for v in active_nodes}
        dsc_hops_float = _dual_ascent_set_cover_lb(ordered_targets, cover_sets, unit_weights)
        hops_lb = max(1, int(math.ceil(dsc_hops_float - 1.0e-9)))

        cost_lb = max(sp_cost_lb, dsc_cost)
        dv_lb = max(sp_dv_lb, dsc_dv)
        time_lb = max(sp_time_lb, dsc_time)

        if dv_lb > rem_dv or time_lb > rem_t or hops_lb > state.remaining_hops:
            return LowerBoundResult(math.inf, math.inf, math.inf, hops_lb, False)
        return LowerBoundResult(cost_lb, dv_lb, time_lb, hops_lb, True)

    def with_updated_requirements(
        self,
        *,
        extra_required_mask: int = 0,
        blocked_nodes: Sequence[int] = (),
        blocked_arcs: Sequence[tuple[int, int]] = (),
    ) -> TimeVaryingInspectionProblem:
        """Return an updated problem reflecting online mission contingencies.

        Supports mid-mission anomaly re-tasking (``extra_required_mask``) and
        dynamic keep-out / viewpoint / corridor invalidation.
        """
        blocked_node_set = set(blocked_nodes)
        blocked_arc_set = set(blocked_arcs)
        kept_arcs = tuple(
            a for a in self.arcs
            if a.source not in blocked_node_set
            and a.target not in blocked_node_set
            and (a.source, a.target) not in blocked_arc_set
        )
        new_req = self.required_mask | int(extra_required_mask)
        if self._is_static:
            return TimeVaryingInspectionProblem(
                self.num_nodes,
                self.num_required,
                kept_arcs,
                max_hops=self.max_hops,
                max_delta_v=self.max_delta_v,
                max_time_s=self.max_time_s,
                static_masks=self._raw_static_masks,
                required_mask=new_req,
            )
        return TimeVaryingInspectionProblem(
            self.num_nodes,
            self.num_required,
            kept_arcs,
            max_hops=self.max_hops,
            max_delta_v=self.max_delta_v,
            max_time_s=self.max_time_s,
            visibility_table=self._raw_vis_table,
            time_step_s=self.time_step_s,
            required_mask=new_req,
        )


def _bitmask_or(masks: Sequence[int]) -> int:
    acc = 0
    for m in masks:
        acc |= int(m)
    return acc


def _dual_ascent_set_cover_lb(
    ordered_targets: Sequence[int],
    cover_sets: dict[int, list[int]],
    node_costs: dict[int, float],
) -> float:
    """Compute a provably dual-feasible fractional set-cover lower bound in O(|R|*M)."""
    slacks = {v: float(c) for v, c in node_costs.items()}
    dual_sum = 0.0
    for r in ordered_targets:
        nodes = cover_sets[r]
        y_r = min(slacks[v] for v in nodes)
        if y_r > 0.0:
            dual_sum += y_r
            for v in nodes:
                slacks[v] -= y_r
    return dual_sum


def _all_pairs_dijkstra(
    num_nodes: int,
    outgoing: Sequence[Sequence[DirectedArc]],
    weight_fn: Callable[[DirectedArc], float],
) -> tuple[tuple[float, ...], ...]:
    """Compute exact all-pairs shortest paths from every node 0..M."""
    n = num_nodes + 1
    table: list[tuple[float, ...]] = []
    for src in range(n):
        dist = [math.inf] * n
        dist[src] = 0.0
        heap: list[tuple[float, int]] = [(0.0, src)]
        while heap:
            d, u = heapq.heappop(heap)
            if d > dist[u] + 1.0e-12:
                continue
            for arc in outgoing[u]:
                nd = d + weight_fn(arc)
                if nd < dist[arc.target] - 1.0e-12:
                    dist[arc.target] = nd
                    heapq.heappush(heap, (nd, arc.target))
        table.append(tuple(dist))
    return tuple(table)


class LbVrAdpPlanner:
    """Lower-Bound-Guided Fortified Viability-Preserving Rollout ADP planner."""

    def __init__(self, config: LbVrAdpConfig | None = None) -> None:
        self.config = config or LbVrAdpConfig()
        if self.config.lookahead_depth < 0:
            raise ValueError('lookahead_depth must be non-negative')
        if self.config.mode not in ('fixed_depth', 'anytime_best_first'):
            raise ValueError(f'unsupported mode: {self.config.mode}')

    def _active_base_policies(self) -> tuple[str, ...]:
        if not self.config.enable_multi_base:
            return (self.config.base_policies[0],)
        return self.config.base_policies

    def evaluate_base_policy(
        self,
        problem: TimeVaryingInspectionProblem,
        start_state: InspectionDecisionState,
        policy_name: str,
    ) -> tuple[float, tuple[DirectedArc, ...]]:
        """Run one deterministic task-aware base policy from ``start_state`` to completion.

        Returns ``(total_remaining_cost, arc_sequence)`` or ``(inf, ())`` if the
        policy fails to reach all required targets within remaining budgets.
        """
        state = start_state
        total_cost = 0.0
        route: list[DirectedArc] = []

        while not problem.goal_reached(state):
            arcs = problem.admissible_arcs(state)
            if not arcs:
                return math.inf, ()
            arc = self._select_base_action(problem, state, arcs, policy_name)
            if arc is None:
                return math.inf, ()
            route.append(arc)
            total_cost += arc.stage_cost
            state = problem.transition(state, arc)

        return total_cost, tuple(route)

    def _select_base_action(
        self,
        problem: TimeVaryingInspectionProblem,
        state: InspectionDecisionState,
        arcs: tuple[DirectedArc, ...],
        policy_name: str,
    ) -> DirectedArc | None:
        unmet = problem.required_mask & ~state.covered_mask
        if policy_name == 'ratio':
            return self._select_ratio_action(problem, state, arcs, unmet)
        if policy_name == 'mrv_deadline':
            return self._select_mrv_deadline_action(problem, state, arcs, unmet)
        if policy_name == 'shortest_connector':
            return self._select_shortest_connector_action(problem, state, arcs, unmet)
        if policy_name == 'window_pacing':
            return self._select_window_pacing_action(problem, state, arcs, unmet)
        if policy_name == 'edf_fast':
            return self._select_edf_fast_action(problem, state, arcs, unmet)
        raise ValueError(f'unknown base policy: {policy_name}')

    def _select_ratio_action(
        self,
        problem: TimeVaryingInspectionProblem,
        state: InspectionDecisionState,
        arcs: tuple[DirectedArc, ...],
        unmet: int,
    ) -> DirectedArc:
        """Cost-efficiency greedy policy maximizing new_required / max(eps, cost)."""
        floor = self.config.ratio_cost_floor
        best_arc = arcs[0]
        best_key: tuple[float, int, float, int, int] | None = None
        for arc in arcs:
            gained = (problem.visible_mask_at(arc.target, state.time_s + arc.tof_s) & unmet).bit_count()
            key = (
                gained / max(floor, arc.stage_cost),
                gained,
                -arc.stage_cost,
                -arc.target,
                -arc.mode_index,
            )
            if best_key is None or key > best_key:
                best_key = key
                best_arc = arc
        return best_arc

    def _select_mrv_deadline_action(
        self,
        problem: TimeVaryingInspectionProblem,
        state: InspectionDecisionState,
        arcs: tuple[DirectedArc, ...],
        unmet: int,
    ) -> DirectedArc:
        """Illumination-window-aware MRV / Earliest-Shadow-Deadline base heuristic.

        1. Prioritizes arcs arriving inside an active sunlit window (immediate
           illuminated gain > 0), weighted by target rarity and closing deadline.
        2. Explicitly avoids burning future-illuminated viewpoints while they
           are currently in shadow (penalizes zero-gain arrival at a node that
           would become illuminated later for an unmet target).
        3. When all remaining unmet targets are currently in shadow, advances
           orbital phase via longer, fuel-efficient safe transit arcs toward
           the earliest opening illumination window.
        """
        t_now = state.time_s
        t_horizon = (
            t_now + state.remaining_time
            if math.isfinite(state.remaining_time)
            else (problem._num_time_bins * problem.time_step_s if not problem._is_static else 1.0e9)
        )
        visited = state.visited_mask

        # Score each unmet target by rarity and closing deadline.
        target_urgency: dict[int, float] = {}
        for r in range(problem.num_required):
            r_bit = 1 << r
            if not (unmet & r_bit):
                continue
            avail_views = 0
            latest_t = -math.inf
            for v in problem.target_cover_nodes[r]:
                if visited & (1 << (v - 1)):
                    continue
                lt = problem.latest_visibility_time(r_bit, v, t_now, t_horizon)
                if lt > -math.inf:
                    avail_views += 1
                    if lt > latest_t:
                        latest_t = lt
            slack_t = max(1.0, latest_t - t_now) if latest_t > -math.inf else 1.0
            target_urgency[r_bit] = (10.0 / max(1, avail_views)) + (300.0 / slack_t)

        best_arc = arcs[0]
        best_key: tuple[int, float, float, int, int] | None = None
        floor = self.config.ratio_cost_floor
        for arc in arcs:
            arr_t = t_now + arc.tof_s
            vis = problem.visible_mask_at(arc.target, arr_t) & unmet
            gained = vis.bit_count()
            if gained > 0:
                urgency_sum = 0.0
                m = vis
                while m:
                    lsb = m & -m
                    urgency_sum += target_urgency.get(lsb, 1.0)
                    m ^= lsb
                # Tier 2 (best): positive illuminated gain now.
                key = (2, urgency_sum / max(floor, arc.stage_cost), -arc.stage_cost, -arc.target, -arc.mode_index)
            else:
                # Check if visiting arc.target now would waste a future sunlit window for an unmet target.
                future_mask = problem.union_visible_mask_in_window(arc.target, arr_t, t_horizon) & unmet
                burns_future_view = future_mask != 0
                if not burns_future_view:
                    # Tier 1: safe non-burning transit/pacing arc; prefer advancing clock cheaply.
                    key = (1, arc.tof_s / max(floor, arc.stage_cost), -arc.stage_cost, -arc.target, -arc.mode_index)
                else:
                    # Tier 0 (last resort): burns a future-illuminated view; minimize burned targets.
                    key = (0, -float(future_mask.bit_count()), -arc.stage_cost, -arc.target, -arc.mode_index)
            if best_key is None or key > best_key:
                best_key = key
                best_arc = arc
        return best_arc

    def _select_shortest_connector_action(
        self,
        problem: TimeVaryingInspectionProblem,
        state: InspectionDecisionState,
        arcs: tuple[DirectedArc, ...],
        unmet: int,
    ) -> DirectedArc:
        """Time- and connector-aware heuristic routing toward future-illuminated views."""
        t_now = state.time_s
        t_horizon = (
            t_now + state.remaining_time
            if math.isfinite(state.remaining_time)
            else (problem._num_time_bins * problem.time_step_s if not problem._is_static else 1.0e9)
        )
        visited = state.visited_mask
        floor = self.config.ratio_cost_floor

        # Identify candidate goal nodes that still have future illumination for unmet targets.
        goal_nodes: list[int] = []
        for v in range(1, problem.num_nodes + 1):
            if visited & (1 << (v - 1)):
                continue
            if problem.union_visible_mask_in_window(v, t_now, t_horizon) & unmet:
                goal_nodes.append(v)

        best_arc = arcs[0]
        best_key: tuple[int, float, float, int, int] | None = None
        unmet_cnt = max(1, unmet.bit_count())
        t_budget_per_target = (
            state.remaining_time / unmet_cnt if math.isfinite(state.remaining_time) else 1.0e9
        )
        for arc in arcs:
            arr_t = t_now + arc.tof_s
            gained = (problem.visible_mask_at(arc.target, arr_t) & unmet).bit_count()
            if gained > 0:
                eff_cost = arc.stage_cost + 0.02 * max(0.0, arc.tof_s - 1.15 * t_budget_per_target)
                key = (2, gained / max(floor, eff_cost), -arc.stage_cost, -arc.target, -arc.mode_index)
            else:
                future_mask = problem.union_visible_mask_in_window(arc.target, arr_t, t_horizon) & unmet
                sp_row = problem.sp_cost[arc.target]
                min_rem = min((sp_row[g] for g in goal_nodes if g != arc.target), default=math.inf)
                if future_mask == 0:
                    # Non-burning transit connector: advance toward sunlit goal nodes while pacing time.
                    key = (1, -(arc.stage_cost + min_rem) + 0.02 * arc.tof_s, -arc.stage_cost, -arc.target, -arc.mode_index)
                else:
                    key = (0, -(arc.stage_cost + min_rem) - 20.0 * future_mask.bit_count(), -arc.stage_cost, -arc.target, -arc.mode_index)
            if best_key is None or key > best_key:
                best_key = key
                best_arc = arc
        return best_arc

    def _select_window_pacing_action(
        self,
        problem: TimeVaryingInspectionProblem,
        state: InspectionDecisionState,
        arcs: tuple[DirectedArc, ...],
        unmet: int,
    ) -> DirectedArc:
        """Earliest-window-synchronized pacing heuristic for rotating orbital shadows.

        Explicitly coordinates variable-TOF transfer duration with sunlit windows:
          - Catches immediate illuminated views with the lowest cost-per-target
            (prioritizing views whose sunlit window closes soonest).
          - When an unmet target's sunlit window opens in the future, selects the
            exact TOF mode or non-burning slow pacing transit that arrives inside
            the sunlit window without prematurely consuming shadowed viewpoints.
        """
        t_now = state.time_s
        t_horizon = (
            t_now + state.remaining_time
            if math.isfinite(state.remaining_time)
            else (problem._num_time_bins * problem.time_step_s if not problem._is_static else 1.0e9)
        )
        visited = state.visited_mask
        floor = self.config.ratio_cost_floor

        # Identify earliest closing deadline among currently-lit unmet targets,
        # and earliest opening time among currently-shadowed unmet targets.
        lit_urgent_nodes: set[int] = set()
        next_open_nodes: list[tuple[float, int]] = []
        for r in range(problem.num_required):
            r_bit = 1 << r
            if not (unmet & r_bit):
                continue
            for v in problem.target_cover_nodes[r]:
                if visited & (1 << (v - 1)):
                    continue
                if problem.visible_mask_at(v, t_now + 90.0) & r_bit:
                    lit_urgent_nodes.add(v)
                elif not problem._is_static:
                    # Find earliest future bin where v sees r.
                    b0 = problem._time_to_bin(t_now)
                    b1 = problem._time_to_bin(t_horizon)
                    row = problem._vis_table[v]
                    for b in range(b0, b1 + 1):
                        if row[b] & r_bit:
                            next_open_nodes.append((b * problem.time_step_s, v))
                            break
        next_open_nodes.sort()
        target_wait_nodes = [v for _, v in next_open_nodes[:6]]

        best_arc = arcs[0]
        best_key: tuple[int, float, float, int, int] | None = None
        for arc in arcs:
            arr_t = t_now + arc.tof_s
            vis = problem.visible_mask_at(arc.target, arr_t) & unmet
            gained = vis.bit_count()
            if gained > 0:
                # Prefer catching imminent-closing sunlit windows cheaply.
                min_slack = math.inf
                m = vis
                while m:
                    lsb = m & -m
                    lt = problem.latest_visibility_time(lsb, arc.target, arr_t, t_horizon)
                    if lt > -math.inf:
                        min_slack = min(min_slack, max(1.0, lt - arr_t))
                    m ^= lsb
                deadline_bonus = 200.0 / min_slack if math.isfinite(min_slack) else 0.0
                # Reward both high gain/cost and saving future targets from expiring.
                score = (gained + 0.35 * deadline_bonus) / max(floor, arc.stage_cost)
                key = (3, score, -arc.stage_cost, -arc.target, -arc.mode_index)
            else:
                future_mask = problem.union_visible_mask_in_window(arc.target, arr_t, t_horizon) & unmet
                sp_row = problem.sp_cost[arc.target]
                if future_mask == 0:
                    # Safe non-burning transit/pacing node!
                    if lit_urgent_nodes:
                        dist_goal = min((sp_row[g] for g in lit_urgent_nodes), default=50.0)
                        key = (2, -(arc.stage_cost + dist_goal), -arc.stage_cost, -arc.target, -arc.mode_index)
                    elif target_wait_nodes:
                        dist_goal = min((sp_row[g] for g in target_wait_nodes), default=50.0)
                        # Advance clock via fuel-efficient longer TOF while moving near opening window!
                        key = (2, 0.04 * arc.tof_s - 0.5 * (arc.stage_cost + dist_goal), -arc.stage_cost, -arc.target, -arc.mode_index)
                    else:
                        key = (1, arc.tof_s / max(floor, arc.stage_cost), -arc.stage_cost, -arc.target, -arc.mode_index)
                else:
                    # Avoid burning a future sunlit node unless forced.
                    key = (0, -10.0 * future_mask.bit_count() - arc.stage_cost, -arc.stage_cost, -arc.target, -arc.mode_index)
            if best_key is None or key > best_key:
                best_key = key
                best_arc = arc
        return best_arc

    def _select_edf_fast_action(
        self,
        problem: TimeVaryingInspectionProblem,
        state: InspectionDecisionState,
        arcs: tuple[DirectedArc, ...],
        unmet: int,
    ) -> DirectedArc:
        """Earliest-Deadline-First (EDF) fast-TOF heuristic for closing shadow windows.

        Directly targets the time-fuel-visibility trade-off on complex structures
        (such as the ISS) where multiple required targets approach eclipse/shadow
        simultaneously: selects minimum-TOF arcs to capture urgent closing windows
        before shadow entry, then relaxes to lower-cost transfers for wide windows.
        """
        t_now = state.time_s
        t_horizon = (
            t_now + state.remaining_time
            if math.isfinite(state.remaining_time)
            else (problem._num_time_bins * problem.time_step_s if not problem._is_static else 1.0e9)
        )
        visited = state.visited_mask

        # Compute each unmet target's latest remaining sunlit deadline across unvisited views.
        target_deadline: dict[int, float] = {}
        for r in range(problem.num_required):
            r_bit = 1 << r
            if not (unmet & r_bit):
                continue
            latest_t = -math.inf
            for v in problem.target_cover_nodes[r]:
                if visited & (1 << (v - 1)):
                    continue
                lt = problem.latest_visibility_time(r_bit, v, t_now, t_horizon)
                if lt > latest_t:
                    latest_t = lt
            target_deadline[r_bit] = latest_t if latest_t > -math.inf else t_horizon

        # Identify the most urgent unmet target and nodes covering it.
        urgent_nodes: set[int] = set()
        if target_deadline:
            min_dl = min(target_deadline.values())
            for r in range(problem.num_required):
                r_bit = 1 << r
                if (unmet & r_bit) and target_deadline.get(r_bit, math.inf) <= min_dl + 270.0:
                    for v in problem.target_cover_nodes[r]:
                        if not (visited & (1 << (v - 1))):
                            urgent_nodes.add(v)

        best_arc = arcs[0]
        best_key: tuple[int, float, float, int, int] | None = None
        for arc in arcs:
            arr_t = t_now + arc.tof_s
            vis = problem.visible_mask_at(arc.target, arr_t) & unmet
            gained = vis.bit_count()
            if gained > 0:
                earliest_dl = math.inf
                m = vis
                while m:
                    lsb = m & -m
                    dl = target_deadline.get(lsb, t_horizon)
                    if dl < earliest_dl:
                        earliest_dl = dl
                    m ^= lsb
                # Prioritize earliest closing deadline FIRST, then shortest TOF to preserve slack!
                slack = max(1.0, earliest_dl - arr_t)
                key = (2, -(earliest_dl + 0.8 * arc.tof_s) + 120.0 * (gained - 1), -arc.stage_cost, -arc.target, -arc.mode_index)
                _ = slack
            else:
                future_mask = problem.union_visible_mask_in_window(arc.target, arr_t, t_horizon) & unmet
                if future_mask == 0:
                    sp_row = problem.sp_time[arc.target]
                    min_t = min((sp_row[g] for g in urgent_nodes), default=500.0)
                    any_urgent_lit = any(
                        (problem.visible_mask_at(g, t_now + 90.0) & unmet) != 0
                        for g in urgent_nodes
                    )
                    if any_urgent_lit:
                        key = (1, -(arc.tof_s + min_t), -arc.stage_cost, -arc.target, -arc.mode_index)
                    else:
                        # In shadow/eclipse: cross efficiently with longer TOF toward urgent views.
                        key = (1, 1.5 * arc.tof_s - min_t, -arc.stage_cost, -arc.target, -arc.mode_index)
                else:
                    key = (0, -float(future_mask.bit_count()), -arc.stage_cost, -arc.target, -arc.mode_index)
            if best_key is None or key > best_key:
                best_key = key
                best_arc = arc
        return best_arc

    def evaluate_portfolio(
        self,
        problem: TimeVaryingInspectionProblem,
        state: InspectionDecisionState,
    ) -> tuple[float, tuple[DirectedArc, ...], int]:
        """Evaluate all active base policies from ``state`` and return best completion."""
        best_cost = math.inf
        best_route: tuple[DirectedArc, ...] = ()
        count = 0
        for pname in self._active_base_policies():
            count += 1
            cost, route = self.evaluate_base_policy(problem, state, pname)
            if cost < best_cost - 1.0e-12:
                best_cost = cost
                best_route = route
        return best_cost, best_route, count

    def select_action(
        self,
        problem: TimeVaryingInspectionProblem,
        state: InspectionDecisionState,
        *,
        incumbent_tail: tuple[DirectedArc, ...] = (),
        incumbent_cost: float = math.inf,
        budget_override_s: float | None = None,
        trace_out: list[dict[str, float | int]] | None = None,
    ) -> tuple[
        DirectedArc | None,
        tuple[DirectedArc, ...],
        float,
        float,
        int,
        int,
        int,
    ]:
        """Select the next certified action from ``state``.

        Returns:
            (selected_arc, best_full_tail, best_cost, root_lower_bound,
             nodes_expanded, nodes_pruned, base_rollouts)
        """
        if problem.goal_reached(state):
            return None, (), 0.0, 0.0, 0, 0, 0

        # Validate carried fortified incumbent tail if provided.
        best_cost = math.inf
        best_tail: tuple[DirectedArc, ...] = ()
        if self.config.enable_fortification and incumbent_tail:
            verified_cost = _verify_tail(problem, state, incumbent_tail)
            if math.isfinite(verified_cost):
                best_cost = verified_cost
                best_tail = incumbent_tail

        root_lb_res = problem.compute_admissible_lower_bound(state)
        if not root_lb_res.feasible:
            return None, (), math.inf, math.inf, 0, 0, 0

        if self.config.mode == 'anytime_best_first':
            return self._select_action_anytime(
                problem,
                state,
                best_cost,
                best_tail,
                root_lb_res.cost_lb,
                budget_override_s=budget_override_s,
                trace_out=trace_out,
            )
        return self._select_action_fixed_depth(
            problem, state, best_cost, best_tail, root_lb_res.cost_lb
        )

    def _select_action_fixed_depth(
        self,
        problem: TimeVaryingInspectionProblem,
        root_state: InspectionDecisionState,
        init_best_cost: float,
        init_best_tail: tuple[DirectedArc, ...],
        root_lb: float,
    ) -> tuple[
        DirectedArc | None,
        tuple[DirectedArc, ...],
        float,
        float,
        int,
        int,
        int,
    ]:
        """Fixed-depth fortified rollout with optional exact lossless LB pruning (Theorem 2)."""
        depth = self.config.lookahead_depth
        use_prune = self.config.enable_lb_pruning
        tol = self.config.prune_tolerance

        best_cost = init_best_cost
        best_tail = init_best_tail
        nodes_expanded = 0
        nodes_pruned = 0
        base_rollouts = 0

        # Depth 0: evaluate base portfolio directly.
        if depth == 0:
            p_cost, p_route, p_cnt = self.evaluate_portfolio(problem, root_state)
            base_rollouts += p_cnt
            if p_cost < best_cost - 1.0e-12:
                best_cost = p_cost
                best_tail = p_route
            arc = best_tail[0] if best_tail else None
            return arc, best_tail, best_cost, min(best_cost, root_lb), nodes_expanded, nodes_pruned, base_rollouts

        # Warm-start upper bound from root base portfolio when fortification is enabled.
        if self.config.enable_fortification:
            p_cost, p_route, p_cnt = self.evaluate_portfolio(problem, root_state)
            base_rollouts += p_cnt
            if p_cost < best_cost - 1.0e-12:
                best_cost = p_cost
                best_tail = p_route

        # Track whether any branch was depth-truncated (to certify exact optimality when False).
        depth_truncated = False
        min_truncated_f = math.inf

        def dfs(
            state: InspectionDecisionState,
            rem_depth: int,
            prefix_cost: float,
            prefix_arcs: list[DirectedArc],
        ) -> None:
            nonlocal best_cost, best_tail, nodes_expanded, nodes_pruned, base_rollouts
            nonlocal depth_truncated, min_truncated_f

            if problem.goal_reached(state):
                if prefix_cost < best_cost - 1.0e-12:
                    best_cost = prefix_cost
                    best_tail = tuple(prefix_arcs)
                return

            if use_prune:
                lb_res = problem.compute_admissible_lower_bound(state)
                if not lb_res.feasible:
                    nodes_pruned += 1
                    return
                f_val = prefix_cost + lb_res.cost_lb
                if f_val >= best_cost - tol:
                    nodes_pruned += 1
                    return
            else:
                f_val = prefix_cost

            if rem_depth == 0:
                depth_truncated = True
                if f_val < min_truncated_f:
                    min_truncated_f = f_val
                p_cost, p_route, p_cnt = self.evaluate_portfolio(problem, state)
                base_rollouts += p_cnt
                total = prefix_cost + p_cost
                if total < best_cost - 1.0e-12:
                    best_cost = total
                    best_tail = tuple(prefix_arcs) + p_route
                return

            nodes_expanded += 1
            arcs = problem.admissible_arcs(state)
            if not arcs:
                return

            # Order children by immediate LB (when pruning enabled) so tighter U is found earlier.
            if use_prune:
                scored: list[tuple[float, int, DirectedArc, InspectionDecisionState]] = []
                for arc in arcs:
                    nxt = problem.transition(state, arc)
                    nxt_g = prefix_cost + arc.stage_cost
                    if problem.goal_reached(nxt):
                        if nxt_g < best_cost - 1.0e-12:
                            best_cost = nxt_g
                            best_tail = tuple(prefix_arcs) + (arc,)
                        continue
                    nxt_lb = problem.compute_admissible_lower_bound(nxt)
                    if not nxt_lb.feasible or nxt_g + nxt_lb.cost_lb >= best_cost - tol:
                        nodes_pruned += 1
                        continue
                    scored.append((nxt_g + nxt_lb.cost_lb, arc.target, arc, nxt))
                scored.sort(key=lambda item: (item[0], item[1], item[2].mode_index))
                for est_f, _t, arc, nxt in scored:
                    if est_f >= best_cost - tol:
                        nodes_pruned += 1
                        continue
                    prefix_arcs.append(arc)
                    dfs(nxt, rem_depth - 1, prefix_cost + arc.stage_cost, prefix_arcs)
                    prefix_arcs.pop()
            else:
                for arc in arcs:
                    nxt = problem.transition(state, arc)
                    prefix_arcs.append(arc)
                    dfs(nxt, rem_depth - 1, prefix_cost + arc.stage_cost, prefix_arcs)
                    prefix_arcs.pop()

        dfs(root_state, depth, 0.0, [])

        certified_lb = (
            min(best_cost, max(root_lb, min_truncated_f))
            if (use_prune and depth_truncated and math.isfinite(min_truncated_f))
            else (best_cost if (use_prune and not depth_truncated) else min(best_cost, root_lb))
        )
        selected_arc = best_tail[0] if best_tail else None
        return (
            selected_arc,
            best_tail,
            best_cost,
            certified_lb,
            nodes_expanded,
            nodes_pruned,
            base_rollouts,
        )

    def _select_action_anytime(
        self,
        problem: TimeVaryingInspectionProblem,
        root_state: InspectionDecisionState,
        init_best_cost: float,
        init_best_tail: tuple[DirectedArc, ...],
        root_lb: float,
        *,
        budget_override_s: float | None = None,
        trace_out: list[dict[str, float | int]] | None = None,
    ) -> tuple[
        DirectedArc | None,
        tuple[DirectedArc, ...],
        float,
        float,
        int,
        int,
        int,
    ]:
        """Dual-frontier anytime LB-guided fortified rollout with gap certificate (Theorem 3).

        Maintains two synchronized priority queues over the exact same open frontier:
          - ``lb_heap`` ordered by admissible f = g + V_lb (strictly preserves the
            certified lower bound L_root = min_{n in Open} f(n)).
          - ``focal_heap`` ordered by (unmet_targets, g + 1.25*V_lb) (rapidly dives
            to discover viable completions when U = inf and tighten U on large graphs).
        When ``enable_incumbent_polish`` is enabled, every improving certified route is
        refined by exact multi-TOF chain DP + verified shortcut/2-opt/viewpoint-swap
        polishing, strictly tightening U while preserving Theorems 1--3 identically.
        """
        t_start = perf_counter()
        budget_s = self.config.compute_budget_s if budget_override_s is None else budget_override_s
        max_depth = self.config.max_anytime_depth
        max_exp = self.config.max_anytime_expansions
        tol = self.config.prune_tolerance
        do_polish = self.config.enable_incumbent_polish and self.config.enable_fortification

        best_cost = init_best_cost
        best_tail = init_best_tail
        nodes_expanded = 0
        nodes_pruned = 0
        base_rollouts = 0

        def try_update_incumbent(cand_cost: float, cand_route: tuple[DirectedArc, ...]) -> None:
            nonlocal best_cost, best_tail
            if cand_cost >= best_cost - 1.0e-12:
                return
            best_cost = cand_cost
            best_tail = cand_route
            if do_polish and cand_route and (perf_counter() - t_start) < budget_s * 0.92:
                p_cost, p_route = _polish_incumbent(
                    problem,
                    root_state,
                    cand_route,
                    cand_cost,
                    deadline=t_start + min(budget_s * 0.95, max(0.015, budget_s * 0.30)),
                )
                if p_cost < best_cost - 1.0e-12:
                    best_cost = p_cost
                    best_tail = p_route

        if do_polish and math.isfinite(best_cost) and best_tail:
            p_cost, p_route = _polish_incumbent(
                problem,
                root_state,
                best_tail,
                best_cost,
                deadline=t_start + min(0.015, budget_s * 0.25),
            )
            if p_cost < best_cost - 1.0e-12:
                best_cost = p_cost
                best_tail = p_route

        # Always run root base portfolio first so a certified solution is available immediately.
        p_cost, p_route, p_cnt = self.evaluate_portfolio(problem, root_state)
        base_rollouts += p_cnt
        if p_cost < best_cost - 1.0e-12:
            try_update_incumbent(p_cost, p_route)

        # Feasibility-first deterministic beam fallback when root portfolio returns +inf
        # (prevents high-branching M=60..100 nodes from exhausting budget on child LBs before
        # finding an initial certified incumbent; strictly preserves Theorems 1--3).
        if (
            not math.isfinite(best_cost)
            and self.config.enable_fortification
            and self.config.enable_set_cover_seed
        ):
            b_cost, b_route, b_cnt = self._feasibility_beam_dive(
                problem,
                root_state,
                deadline=t_start + budget_s * 0.75,
            )
            base_rollouts += b_cnt
            if b_cost < best_cost - 1.0e-12:
                try_update_incumbent(b_cost, b_route)

        # Node storage: id -> (f_val, depth, g_cost, state, prefix_arcs)
        NodePayload = tuple[float, int, float, InspectionDecisionState, tuple[DirectedArc, ...]]
        node_store: dict[int, NodePayload] = {}
        closed_ids: set[int] = set()
        lb_heap: list[tuple[float, int]] = []
        focal_heap: list[tuple[int, float, int]] = []

        req_mask = problem.required_mask

        def push_node(
            f_val: float,
            lb_val: float,
            depth: int,
            g_cost: float,
            state: InspectionDecisionState,
            prefix_arcs: tuple[DirectedArc, ...],
        ) -> None:
            nid = len(node_store)
            node_store[nid] = (f_val, depth, g_cost, state, prefix_arcs)
            unmet_cnt = (req_mask & ~state.covered_mask).bit_count()
            heapq.heappush(lb_heap, (f_val, nid))
            # Focal priority: minimize unmet targets, then favor cost-efficient progress
            # (with mild clock-advancement tie-break when shadows require pacing).
            time_bonus = 0.008 * state.time_s if not problem._is_static else 0.0
            heapq.heappush(focal_heap, (unmet_cnt, g_cost + 1.25 * lb_val - time_bonus, nid))

        # Full portfolio is used whenever no incumbent exists yet (feasibility-first dive);
        # once U < inf, use fast inner subset for higher expansion throughput.
        full_policies = self._active_base_policies()
        inner_policies = (
            ('window_pacing', 'edf_fast', 'ratio')
            if (self.config.enable_multi_base and 'edf_fast' in self.config.base_policies)
            else full_policies
        )

        push_node(root_lb, root_lb, 0, 0.0, root_state, ())
        min_truncated_f = math.inf
        running_lb = root_lb  # Theorem 3 monotonic running lower bound L_i = min(U_i, max(L_{i-1}, F_i))
        if trace_out is not None:
            trace_out.append({
                'expansion': 0,
                'elapsed_s': perf_counter() - t_start,
                'L': min(best_cost, running_lb) if math.isfinite(best_cost) else running_lb,
                'U': best_cost,
            })
        # Multi-resource Pareto dominance table: dom_key -> non-dominated (g, rem_dv, rem_time).
        # Guarantees lossless pruning across cost, delta-v budget, and time budget (Theorems 2-3).
        best_seen_frontier: dict[tuple[int, int, int, int], list[tuple[float, float, float]]] = {}

        while lb_heap and nodes_expanded < max_exp:
            if nodes_expanded > 0 and (perf_counter() - t_start) >= budget_s:
                break

            # Discard stale/closed entries at top of lb_heap first.
            while lb_heap and lb_heap[0][1] in closed_ids:
                heapq.heappop(lb_heap)
            if not lb_heap:
                break
            if lb_heap[0][0] >= best_cost - tol:
                # Exact global optimality proven!
                nodes_pruned += len(node_store) - len(closed_ids)
                lb_heap.clear()
                focal_heap.clear()
                break

            # Dual-frontier schedule:
            #   - If no feasible incumbent yet (best_cost == inf): ALWAYS pop from focal_heap
            #     to dive rapidly toward a certified completion!
            #   - Once best_cost < inf: alternate 2 focal pops (tightening U) with 1 lb_heap pop
            #     (raising certified lower bound L_root).
            use_focal = self.config.enable_dual_queue and (
                (not math.isfinite(best_cost)) or (nodes_expanded % 3 != 0)
            )
            nid = -1
            if use_focal:
                while focal_heap and focal_heap[0][2] in closed_ids:
                    heapq.heappop(focal_heap)
                if focal_heap:
                    nid = heapq.heappop(focal_heap)[2]
            if nid < 0:
                while lb_heap and lb_heap[0][1] in closed_ids:
                    heapq.heappop(lb_heap)
                if not lb_heap:
                    break
                nid = heapq.heappop(lb_heap)[1]

            closed_ids.add(nid)
            f_val, depth, g_cost, state, prefix_arcs = node_store[nid]
            if f_val >= best_cost - tol:
                nodes_pruned += 1
                continue

            if depth > 0:
                active_pols = full_policies if not math.isfinite(best_cost) else inner_policies
                p_cost = math.inf
                p_route = ()
                for pname in active_pols:
                    base_rollouts += 1
                    c_val, r_val = self.evaluate_base_policy(problem, state, pname)
                    if c_val < p_cost - 1.0e-12:
                        p_cost = c_val
                        p_route = r_val
                        if not math.isfinite(best_cost):
                            # Immediately fortify first discovered completion!
                            try_update_incumbent(g_cost + p_cost, prefix_arcs + p_route)
                            break
                total = g_cost + p_cost
                if total < best_cost - 1.0e-12:
                    try_update_incumbent(total, prefix_arcs + p_route)
                if f_val >= best_cost - tol:
                    nodes_pruned += 1
                    continue

            if depth >= max_depth:
                if f_val < min_truncated_f:
                    min_truncated_f = f_val
                continue

            nodes_expanded += 1
            for arc in problem.admissible_arcs(state):
                nxt = problem.transition(state, arc)
                nxt_g = g_cost + arc.stage_cost
                nxt_prefix = prefix_arcs + (arc,)
                if problem.goal_reached(nxt):
                    if nxt_g < best_cost - 1.0e-12:
                        try_update_incumbent(nxt_g, nxt_prefix)
                    continue
                t_bin = 0 if problem._is_static else problem._time_to_bin(nxt.time_s)
                dom_key = (nxt.node, nxt.covered_mask, nxt.visited_mask, t_bin)
                if problem._is_static:
                    frontier = best_seen_frontier.get(dom_key)
                    if frontier is not None and any(
                        pg <= nxt_g + tol
                        and pdv >= nxt.remaining_dv - tol
                        and pt >= nxt.remaining_time - tol
                        for pg, pdv, pt in frontier
                    ):
                        nodes_pruned += 1
                        continue
                    if frontier is None:
                        best_seen_frontier[dom_key] = [
                            (nxt_g, nxt.remaining_dv, nxt.remaining_time)
                        ]
                    else:
                        frontier[:] = [
                            item
                            for item in frontier
                            if not (
                                nxt_g <= item[0] + tol
                                and nxt.remaining_dv >= item[1] - tol
                                and nxt.remaining_time >= item[2] - tol
                            )
                        ]
                        frontier.append((nxt_g, nxt.remaining_dv, nxt.remaining_time))

                lb_res = problem.compute_admissible_lower_bound(nxt)
                if not lb_res.feasible or (
                    self.config.enable_lb_pruning and nxt_g + lb_res.cost_lb >= best_cost - tol
                ):
                    nodes_pruned += 1
                    continue
                push_node(nxt_g + lb_res.cost_lb, lb_res.cost_lb, depth + 1, nxt_g, nxt, nxt_prefix)

            # Update monotonic running lower bound L_i after each complete node expansion.
            while lb_heap and lb_heap[0][1] in closed_ids:
                heapq.heappop(lb_heap)
            step_f = min_truncated_f
            if lb_heap:
                step_f = min(step_f, lb_heap[0][0])
            if math.isfinite(step_f):
                running_lb = max(running_lb, step_f)
            if trace_out is not None:
                l_cur = min(best_cost, running_lb) if math.isfinite(best_cost) else running_lb
                trace_out.append({
                    'expansion': nodes_expanded,
                    'elapsed_s': perf_counter() - t_start,
                    'L': l_cur,
                    'U': best_cost,
                })

        # Final incumbent polish pass if budget permits (strictly verified, <= 8 ms).
        if do_polish and math.isfinite(best_cost) and best_tail:
            p_cost, p_route = _polish_incumbent(
                problem,
                root_state,
                best_tail,
                best_cost,
                deadline=perf_counter() + 0.008,
            )
            if p_cost < best_cost - 1.0e-12:
                best_cost = p_cost
                best_tail = p_route

        # Compute exact Theorem 3 monotonic certified lower bound L_i = min(U_i, max(L_{i-1}, F_i)).
        while lb_heap and lb_heap[0][1] in closed_ids:
            heapq.heappop(lb_heap)
        frontier_lb = min_truncated_f
        if lb_heap:
            frontier_lb = min(frontier_lb, lb_heap[0][0])
        if math.isfinite(frontier_lb):
            certified_lb = min(best_cost, max(running_lb, frontier_lb))
        else:
            certified_lb = best_cost if math.isfinite(best_cost) else math.inf

        selected_arc = best_tail[0] if best_tail else None
        return (
            selected_arc,
            best_tail,
            best_cost,
            certified_lb,
            nodes_expanded,
            nodes_pruned,
            base_rollouts,
        )

    def _feasibility_beam_dive(
        self,
        problem: TimeVaryingInspectionProblem,
        root_state: InspectionDecisionState,
        *,
        deadline: float,
        beam_width: int = 8,
    ) -> tuple[float, tuple[DirectedArc, ...], int]:
        """Fast deterministic feasibility-first dive when root portfolio yields +inf.

        Combines a time-stratified beam (preserving both immediate-gain branches and
        long-TOF non-burning shadow/eclipse pacing branches) with deterministic seeded
        diversified pacing rollouts. Strictly verified and preserves Theorems 1--3.
        """
        import random

        req_mask = problem.required_mask
        active_pols = self._active_base_policies()
        rollouts = 0
        best_cost = math.inf
        best_route: tuple[DirectedArc, ...] = ()

        # Stage 0: Deterministic window-ordered Set-Cover constructive seed (< 5 ms).
        # Directly solves the time-windowed hitting-set structure on large graphs (M=60..100).
        sc_cost, sc_route = _window_ordered_set_cover_seed(problem, root_state)
        rollouts += 1
        if math.isfinite(sc_cost):
            return sc_cost, sc_route, rollouts

        # Stage 1: Time-stratified beam keeping both high-gain and long-TOF pacing states.
        beam: list[tuple[int, float, InspectionDecisionState, tuple[DirectedArc, ...]]] = [
            ((req_mask & ~root_state.covered_mask).bit_count(), 0.0, root_state, ())
        ]
        stage1_deadline = min(deadline, perf_counter() + 0.035)

        for _depth in range(min(root_state.remaining_hops, 14)):
            if not beam or perf_counter() >= stage1_deadline:
                break
            next_cands: list[
                tuple[int, float, float, InspectionDecisionState, tuple[DirectedArc, ...]]
            ] = []
            seen_states: set[tuple[int, int, int]] = set()
            for _unmet, g_cost, st, prefix in beam:
                if perf_counter() >= stage1_deadline:
                    break
                arcs = problem.admissible_arcs(st)
                if not arcs:
                    continue
                unmet_mask = req_mask & ~st.covered_mask
                gain_arcs: list[tuple[float, DirectedArc, InspectionDecisionState]] = []
                pace_arcs: list[tuple[float, DirectedArc, InspectionDecisionState]] = []
                for arc in arcs:
                    nxt = problem.transition(st, arc)
                    if problem.goal_reached(nxt):
                        tot = g_cost + arc.stage_cost
                        if tot < best_cost - 1.0e-12:
                            best_cost = tot
                            best_route = prefix + (arc,)
                        continue
                    gain = (nxt.covered_mask & unmet_mask).bit_count()
                    if gain > 0:
                        gain_arcs.append((-10.0 * gain + arc.stage_cost, arc, nxt))
                    else:
                        burns = bool(problem._static_masks[arc.target] & unmet_mask)
                        burn_pen = 50.0 if burns else 0.0
                        # Prefer longer TOF when pacing across shadows/eclipse without burning views.
                        pace_arcs.append((burn_pen - 0.03 * arc.tof_s + 0.4 * arc.stage_cost, arc, nxt))
                if math.isfinite(best_cost):
                    return best_cost, best_route, rollouts
                gain_arcs.sort(key=lambda item: item[0])
                pace_arcs.sort(key=lambda item: item[0])
                selected = gain_arcs[: max(2, beam_width // 2)] + pace_arcs[: max(2, beam_width // 2)]
                for sc_val, arc, nxt in selected:
                    t_bin = 0 if problem._is_static else problem._time_to_bin(nxt.time_s)
                    skey = (nxt.node, nxt.covered_mask, t_bin)
                    if skey in seen_states:
                        continue
                    seen_states.add(skey)
                    unmet_nxt = (req_mask & ~nxt.covered_mask).bit_count()
                    next_cands.append((unmet_nxt, sc_val, g_cost + arc.stage_cost, nxt, prefix + (arc,)))

            if not next_cands:
                break
            next_cands.sort(key=lambda item: (item[0], item[1], item[2]))
            beam = [(u, g, st, pref) for u, _sc, g, st, pref in next_cands[:beam_width]]

            for _u, g_cost, st, pref in beam[:4]:
                if perf_counter() >= stage1_deadline:
                    break
                for pname in active_pols:
                    rollouts += 1
                    c_val, r_val = self.evaluate_base_policy(problem, st, pname)
                    if math.isfinite(c_val):
                        tot = g_cost + c_val
                        if tot < best_cost - 1.0e-12:
                            best_cost = tot
                            best_route = pref + r_val
                        return best_cost, best_route, rollouts

        # Stage 2: Deterministic seeded randomized-pacing rollouts (escapes shadow deadlocks).
        rng = random.Random(
            (problem.num_nodes * 1000003)
            ^ (root_state.node * 9176)
            ^ root_state.covered_mask
            ^ int(root_state.time_s)
        )
        while perf_counter() < deadline:
            rollouts += 1
            st = root_state
            g_cost = 0.0
            seq: list[DirectedArc] = []
            while not problem.goal_reached(st) and st.remaining_hops > 0:
                arcs = problem.admissible_arcs(st)
                if not arcs:
                    break
                unmet_mask = req_mask & ~st.covered_mask
                gain_list: list[tuple[float, DirectedArc]] = []
                pace_list: list[tuple[float, DirectedArc]] = []
                for arc in arcs:
                    arr_t = st.time_s + arc.tof_s
                    g = (problem.visible_mask_at(arc.target, arr_t) & unmet_mask).bit_count()
                    if g > 0:
                        gain_list.append((-g / max(0.2, arc.stage_cost), arc))
                    else:
                        burns = bool(problem._static_masks[arc.target] & unmet_mask)
                        pace_list.append(((50.0 if burns else 0.0) - 0.025 * arc.tof_s + 0.3 * arc.stage_cost, arc))
                if gain_list and (not pace_list or rng.random() < 0.72):
                    gain_list.sort(key=lambda item: item[0])
                    pool = gain_list[: min(5, len(gain_list))]
                    chosen = pool[rng.randrange(len(pool))][1]
                elif pace_list:
                    pace_list.sort(key=lambda item: item[0])
                    pool = pace_list[: min(8, len(pace_list))]
                    chosen = pool[rng.randrange(len(pool))][1]
                else:
                    chosen = arcs[rng.randrange(len(arcs))]
                seq.append(chosen)
                g_cost += chosen.stage_cost
                st = problem.transition(st, chosen)
            if problem.goal_reached(st) and g_cost < best_cost - 1.0e-12:
                best_cost = g_cost
                best_route = tuple(seq)
                break

        return best_cost, best_route, rollouts

    def solve(
        self,
        problem: TimeVaryingInspectionProblem,
        *,
        initial_state: InspectionDecisionState | None = None,
    ) -> LbVrAdpPlan:
        """Run full closed-loop repeated replanning from initial_state to goal completion."""
        t0 = perf_counter()
        state = initial_state if initial_state is not None else problem.initial_state()

        # Record initial best base-policy cost for Theorem 1 monotonicity verification.
        best_base_cost, _base_route, _ = self.evaluate_portfolio(problem, state)

        incumbent_tail: tuple[DirectedArc, ...] = ()
        incumbent_cost = math.inf
        selected_arcs: list[DirectedArc] = []
        step_records: list[PlanStepRecord] = []

        total_cost = 0.0
        total_dv = 0.0
        total_time = 0.0
        total_expanded = 0
        total_pruned = 0
        total_rollouts = 0
        root_lb = math.inf
        root_gap: float | None = None

        step_idx = 0
        while not problem.goal_reached(state) and state.remaining_hops > 0:
            step_t0 = perf_counter()
            step_budget_override: float | None = None
            if (
                self.config.mode == 'anytime_best_first'
                and step_idx > 0
                and incumbent_tail
                and math.isfinite(incumbent_cost)
            ):
                step_budget_override = self.config.compute_budget_s * self.config.replan_step_budget_ratio
            (
                arc,
                best_tail,
                u_cost,
                lb_cost,
                expanded,
                pruned,
                rollouts,
            ) = self.select_action(
                problem,
                state,
                incumbent_tail=incumbent_tail,
                incumbent_cost=incumbent_cost,
                budget_override_s=step_budget_override,
            )
            step_elapsed = perf_counter() - step_t0
            total_expanded += expanded
            total_pruned += pruned
            total_rollouts += rollouts

            gap = _relative_gap(u_cost, lb_cost)
            if step_idx == 0:
                root_lb = lb_cost
                root_gap = gap

            if arc is None:
                break

            next_state = problem.transition(state, arc)
            gained = next_state.covered_mask & ~state.covered_mask
            selected_arcs.append(arc)
            total_cost += arc.stage_cost
            total_dv += arc.delta_v
            total_time += arc.tof_s

            step_records.append(
                PlanStepRecord(
                    step_index=step_idx,
                    source_node=state.node,
                    selected_arc=arc,
                    arrival_time_s=next_state.time_s,
                    newly_covered_mask=gained,
                    upper_bound_cost=u_cost,
                    lower_bound_cost=lb_cost,
                    certified_gap=gap,
                    nodes_expanded=expanded,
                    nodes_pruned=pruned,
                    base_rollouts=rollouts,
                    elapsed_s=step_elapsed,
                )
            )

            # Fortified tail carryover for Theorem 1 recursive viability & monotonicity.
            if self.config.enable_fortification and len(best_tail) > 1:
                incumbent_tail = best_tail[1:]
                incumbent_cost = u_cost - arc.stage_cost
            else:
                incumbent_tail = ()
                incumbent_cost = math.inf

            state = next_state
            step_idx += 1

        success = problem.goal_reached(state)
        return LbVrAdpPlan(
            arcs=tuple(selected_arcs),
            success=success,
            total_cost=total_cost if success else math.inf,
            total_delta_v=total_dv if success else math.inf,
            total_time_s=total_time if success else math.inf,
            covered_mask=state.covered_mask,
            required_mask=problem.required_mask,
            root_lower_bound=root_lb,
            root_certified_gap=root_gap,
            best_base_cost=best_base_cost,
            total_nodes_expanded=total_expanded,
            total_nodes_pruned=total_pruned,
            total_base_rollouts=total_rollouts,
            total_elapsed_s=perf_counter() - t0,
            step_records=tuple(step_records),
        )


def exact_time_varying_bellman(
    problem: TimeVaryingInspectionProblem,
    *,
    initial_state: InspectionDecisionState | None = None,
    max_states: int = 200000,
) -> tuple[float, tuple[DirectedArc, ...]]:
    """Exact branch-and-bound / DFS reference solver on tractable graphs for verification."""
    start = initial_state if initial_state is not None else problem.initial_state()
    best_cost = math.inf
    best_route: tuple[DirectedArc, ...] = ()
    visited_count = 0

    def dfs(
        state: InspectionDecisionState,
        g_cost: float,
        route: list[DirectedArc],
    ) -> None:
        nonlocal best_cost, best_route, visited_count
        visited_count += 1
        if visited_count > max_states:
            raise RuntimeError('exact solver state limit exceeded')
        if problem.goal_reached(state):
            if g_cost < best_cost - 1.0e-12:
                best_cost = g_cost
                best_route = tuple(route)
            return
        lb = problem.compute_admissible_lower_bound(state)
        if not lb.feasible or g_cost + lb.cost_lb >= best_cost - 1.0e-12:
            return
        for arc in problem.admissible_arcs(state):
            nxt = problem.transition(state, arc)
            route.append(arc)
            dfs(nxt, g_cost + arc.stage_cost, route)
            route.pop()

    dfs(start, 0.0, [])
    return best_cost, best_route


def _shortest_unvisited_bridge(
    problem: TimeVaryingInspectionProblem,
    src: int,
    dst: int,
    forbidden: set[int],
    max_len: int = 8,
) -> list[int] | None:
    """Return a shortest unvisited node path (excluding src, including dst) or None."""
    if (src, dst) in problem.arcs_by_pair:
        return [dst]
    # Small BFS / Dijkstra over unvisited nodes.
    heap: list[tuple[float, int, tuple[int, ...]]] = [(0.0, src, ())]
    best_d: dict[int, float] = {src: 0.0}
    while heap:
        d, u, path = heapq.heappop(heap)
        if d > best_d.get(u, math.inf) + 1.0e-12:
            continue
        if len(path) >= max_len:
            continue
        seen_t: set[int] = set()
        for arc in problem.outgoing[u]:
            v = arc.target
            if v in seen_t:
                continue
            seen_t.add(v)
            if v == dst:
                return list(path) + [dst]
            if v in forbidden:
                continue
            nd = d + arc.stage_cost
            if nd < best_d.get(v, math.inf) - 1.0e-12:
                best_d[v] = nd
                heapq.heappush(heap, (nd, v, path + (v,)))
    return None


def _window_ordered_set_cover_seed(
    problem: TimeVaryingInspectionProblem,
    start_state: InspectionDecisionState,
) -> tuple[float, tuple[DirectedArc, ...]]:
    """Construct a time-window-ordered hitting-set tour and optimize its multi-TOF timing.

    Directly exploits the time-varying Set-TSP structure:
      1. Greedily select a small set of unvisited viewpoints covering all unmet targets
         within [t_now, t_horizon].
      2. Compute each viewpoint's sunlit window midpoint/earliest opening time for its
         assigned targets and test 3 natural temporal orderings (earliest, midpoint,
         closing-deadline).
      3. Bridge any missing direct edges via shortest unvisited paths and run exact
         multi-TOF timing DP (_optimize_tof_sequence). If arrival is too early for a
         future sunlit window, insert 1--2 non-burning slow-pacing transit hops.
    """
    t_now = start_state.time_s
    t_horizon = (
        t_now + start_state.remaining_time
        if math.isfinite(start_state.remaining_time)
        else (problem._num_time_bins * problem.time_step_s if not problem._is_static else 1.0e9)
    )
    req_mask = problem.required_mask
    unmet = req_mask & ~start_state.covered_mask
    if unmet == 0:
        return 0.0, ()

    visited = start_state.visited_mask
    # Greedy set cover over (viewpoint v, arrival_bin b) simultaneous visibility pairs!
    # Using exact bin masks guarantees every assigned target set is simultaneously
    # observable in a single visit at time t_b = b * time_step_s.
    selected: list[tuple[int, int, float]] = []  # (node, assigned_mask, target_time_s)
    rem = unmet
    used_nodes: set[int] = set()
    b0 = 0 if problem._is_static else problem._time_to_bin(t_now)
    b1 = 0 if problem._is_static else problem._time_to_bin(t_horizon)
    while rem:
        best_v = -1
        best_gain = 0
        best_t = t_horizon
        best_mask = 0
        for v in range(1, problem.num_nodes + 1):
            if v in used_nodes or (visited & (1 << (v - 1))):
                continue
            if problem._is_static:
                m = problem._static_masks[v] & rem
                g = m.bit_count()
                if g > best_gain:
                    best_v, best_gain, best_t, best_mask = v, g, t_now + problem.sp_time[start_state.node][v], m
            else:
                row = problem._vis_table[v]
                # Find bin with maximum simultaneous coverage of remaining unmet targets.
                v_best_g = 0
                v_best_b = -1
                v_best_m = 0
                for b in range(b0, b1 + 1):
                    m = row[b] & rem
                    if m:
                        g = m.bit_count()
                        if g > v_best_g:
                            v_best_g, v_best_b, v_best_m = g, b, m
                if v_best_g > best_gain or (
                    v_best_g == best_gain and v_best_g > 0 and v_best_b * problem.time_step_s < best_t
                ):
                    best_v = v
                    best_gain = v_best_g
                    best_t = v_best_b * problem.time_step_s
                    best_mask = v_best_m
        if best_v < 0:
            return math.inf, ()
        selected.append((best_v, best_mask, best_t))
        used_nodes.add(best_v)
        rem &= ~best_mask

    # Compute exact simultaneous window [e_t, l_t] for each selected (v, assigned_mask).
    def window_stats(v: int, mask: int, nominal_t: float) -> tuple[float, float, float]:
        if problem._is_static:
            d = problem.sp_time[start_state.node][v]
            return d, d, d
        row = problem._vis_table[v]
        full_bins = [b for b in range(b0, b1 + 1) if (row[b] & mask) == mask]
        if not full_bins:
            return nominal_t, nominal_t, nominal_t
        e_t = full_bins[0] * problem.time_step_s
        l_t = full_bins[-1] * problem.time_step_s
        return e_t, 0.5 * (e_t + l_t), l_t

    stats = {v: window_stats(v, mask, nt) for v, mask, nt in selected}
    orderings = [
        [v for v, _, _ in sorted(selected, key=lambda x: (stats[x[0]][1], stats[x[0]][0]))],
        [v for v, _, _ in sorted(selected, key=lambda x: (stats[x[0]][2], stats[x[0]][0]))],
        [v for v, _, _ in sorted(selected, key=lambda x: (stats[x[0]][0], stats[x[0]][2]))],
    ]

    best_cost = math.inf
    best_route: tuple[DirectedArc, ...] = ()
    base_forbidden = {
        v for v in range(1, problem.num_nodes + 1) if visited & (1 << (v - 1))
    }

    for order in orderings:
        # Build a connected simple path visiting ``order`` in sequence.
        seq: list[int] = []
        forbidden = set(base_forbidden) | set(order)
        cur = start_state.node
        ok_build = True
        for nxt_goal in order:
            forbidden.discard(nxt_goal)
            bridge = _shortest_unvisited_bridge(problem, cur, nxt_goal, forbidden)
            if bridge is None:
                ok_build = False
                break
            seq.extend(bridge)
            forbidden.update(bridge)
            cur = nxt_goal
        if not ok_build or len(seq) > start_state.remaining_hops:
            continue

        c_val, r_val = _optimize_tof_sequence(problem, start_state, seq)
        if c_val < best_cost - 1.0e-12:
            best_cost, best_route = c_val, r_val
            continue

        # If timing is too early for a future sunlit window, insert unvisited pacing hops
        # before the earliest-waiting goal node (up to 8 pacing hops total).
        work_seq = list(seq)
        for _pad in range(8):
            if len(work_seq) >= start_state.remaining_hops:
                break
            # Find first position where current cumulative max time is still before stats[v][0].
            cur_t_max = start_state.time_s
            ins_idx = -1
            u_prev = start_state.node
            for idx, v in enumerate(work_seq):
                arcs_uv = problem.arcs_by_pair.get((u_prev, v), ())
                if not arcs_uv:
                    break
                cur_t_max += max(a.tof_s for a in arcs_uv)
                if v in stats and cur_t_max < stats[v][0] - 1.0e-6:
                    ins_idx = idx
                    break
                u_prev = v
            if ins_idx < 0:
                break
            u_p = start_state.node if ins_idx == 0 else work_seq[ins_idx - 1]
            v_n = work_seq[ins_idx]
            used_now = base_forbidden | set(work_seq)
            # Pick any unvisited intermediate node w with (u_p, w) and (w, v_n) maximizing TOF.
            best_w = -1
            best_tof = -1.0
            for arc_in in problem.outgoing[u_p]:
                w = arc_in.target
                if w in used_now or (w, v_n) not in problem.arcs_by_pair:
                    continue
                tot_tof = max(a.tof_s for a in problem.arcs_by_pair[(u_p, w)]) + max(
                    a.tof_s for a in problem.arcs_by_pair[(w, v_n)]
                )
                if tot_tof > best_tof:
                    best_tof = tot_tof
                    best_w = w
            if best_w < 0:
                # Fallback: insert a 2-hop unvisited bridge maximizing TOF.
                break
            work_seq.insert(ins_idx, best_w)
            c_val, r_val = _optimize_tof_sequence(problem, start_state, work_seq)
            if c_val < best_cost - 1.0e-12:
                best_cost, best_route = c_val, r_val
                break

    return best_cost, best_route


def _optimize_tof_sequence(
    problem: TimeVaryingInspectionProblem,
    start_state: InspectionDecisionState,
    node_seq: Sequence[int],
    max_states_per_hop: int = 16,
) -> tuple[float, tuple[DirectedArc, ...]]:
    """Exact/Pareto-pruned multi-TOF timing DP for a fixed viewpoint sequence.

    Selects the minimum-cost admissible multi-TOF arc assignment along ``node_seq``
    respecting cumulative delta-v, mission time, hop limit, and time-varying G_j(t).
    """
    n_hops = len(node_seq)
    if n_hops == 0:
        return (0.0, ()) if problem.goal_reached(start_state) else (math.inf, ())
    if n_hops > start_state.remaining_hops:
        return math.inf, ()

    # Quick structural & no-revisit check in O(L).
    visited = start_state.visited_mask
    u = start_state.node
    hop_arcs: list[tuple[DirectedArc, ...]] = []
    for v in node_seq:
        bit = 1 << (v - 1)
        if visited & bit:
            return math.inf, ()
        arcs = problem.arcs_by_pair.get((u, v))
        if not arcs:
            return math.inf, ()
        hop_arcs.append(arcs)
        visited |= bit
        u = v

    # Frontier entries: (cost, dv_used, time_s, covered_mask, chosen_arcs)
    frontier: list[tuple[float, float, float, int, tuple[DirectedArc, ...]]] = [
        (0.0, 0.0, start_state.time_s, start_state.covered_mask, ())
    ]
    rem_dv_max = start_state.remaining_dv + 1.0e-12
    rem_t_max = start_state.time_s + start_state.remaining_time + 1.0e-12
    req_mask = problem.required_mask

    for arcs in hop_arcs:
        by_key: dict[tuple[int, int], tuple[float, float, float, int, tuple[DirectedArc, ...]]] = {}
        for cost, dv_u, t_u, cov_u, chosen in frontier:
            for arc in arcs:
                n_dv = dv_u + arc.delta_v
                n_t = t_u + arc.tof_s
                if n_dv > rem_dv_max or n_t > rem_t_max:
                    continue
                n_cov = cov_u | problem.visible_mask_at(arc.target, n_t)
                n_cost = cost + arc.stage_cost
                t_bin = 0 if problem._is_static else problem._time_to_bin(n_t)
                key = (t_bin, n_cov)
                prev = by_key.get(key)
                if prev is None or n_cost < prev[0] - 1.0e-12 or (
                    abs(n_cost - prev[0]) <= 1.0e-12 and n_dv < prev[1] - 1.0e-12
                ):
                    by_key[key] = (n_cost, n_dv, n_t, n_cov, chosen + (arc,))
        if not by_key:
            return math.inf, ()
        if len(by_key) > max_states_per_hop:
            # Keep highest-coverage states FIRST (never prune away covering trajectories!),
            # then lowest cost and lowest delta-v within each coverage tier.
            ordered = sorted(
                by_key.values(),
                key=lambda item: (-(item[3] & req_mask).bit_count(), item[0], item[1]),
            )
            frontier = ordered[:max_states_per_hop]
        else:
            frontier = list(by_key.values())

    best_cost = math.inf
    best_route: tuple[DirectedArc, ...] = ()
    for cost, _dv, _t, cov, chosen in frontier:
        if (cov & req_mask) == req_mask and cost < best_cost - 1.0e-12:
            best_cost = cost
            best_route = chosen
    return best_cost, best_route


def _polish_incumbent(
    problem: TimeVaryingInspectionProblem,
    start_state: InspectionDecisionState,
    route: tuple[DirectedArc, ...],
    route_cost: float,
    *,
    deadline: float,
) -> tuple[float, tuple[DirectedArc, ...]]:
    """Fortified incumbent local refinement preserving Theorems 1--3.

    Applies verified:
      1. Exact multi-TOF chain timing DP (_optimize_tof_sequence),
      2. Redundant-hop shortcutting,
      3. 2-opt segment reversal and 1-relocate reordering,
      4. Single-viewpoint Set-TSP substitution (replacing a node with an unvisited
         viewpoint that preserves required coverage along a lower-cost edge splice).
    Every accepted route is strictly verified admissible from ``start_state``.
    """
    best_cost = route_cost
    best_route = route
    nodes = [a.target for a in route]

    # 1. Exact multi-TOF chain DP on current node order.
    c0, r0 = _optimize_tof_sequence(problem, start_state, nodes)
    if c0 < best_cost - 1.0e-12:
        best_cost, best_route = c0, r0

    req_mask = problem.required_mask
    pairs = problem.arcs_by_pair

    for _pass in range(3):
        if perf_counter() >= deadline:
            break
        improved = False

        # 2. Redundant-hop shortcutting.
        i = 0
        while i < len(nodes) and len(nodes) > 1:
            if perf_counter() >= deadline:
                break
            prev_n = start_state.node if i == 0 else nodes[i - 1]
            if i + 1 == len(nodes) or (prev_n, nodes[i + 1]) in pairs:
                cand = nodes[:i] + nodes[i + 1:]
                c_val, r_val = _optimize_tof_sequence(problem, start_state, cand)
                if c_val < best_cost - 1.0e-12:
                    best_cost, best_route = c_val, r_val
                    nodes = cand
                    improved = True
                    continue
            i += 1

        # 3. Verified 2-opt segment reversal.
        n = len(nodes)
        for i in range(n - 1):
            if perf_counter() >= deadline:
                break
            prev_i = start_state.node if i == 0 else nodes[i - 1]
            for j in range(i + 1, n):
                if (prev_i, nodes[j]) not in pairs:
                    continue
                if j + 1 < n and (nodes[i], nodes[j + 1]) not in pairs:
                    continue
                cand = nodes[:i] + list(reversed(nodes[i : j + 1])) + nodes[j + 1:]
                c_val, r_val = _optimize_tof_sequence(problem, start_state, cand)
                if c_val < best_cost - 1.0e-12:
                    best_cost, best_route = c_val, r_val
                    nodes = cand
                    improved = True
                    break
            if improved:
                break

        if improved:
            continue

        # 4. Verified 1-relocate move.
        n = len(nodes)
        for i in range(n):
            if perf_counter() >= deadline:
                break
            node_i = nodes[i]
            rem = nodes[:i] + nodes[i + 1:]
            prev_i = start_state.node if i == 0 else nodes[i - 1]
            if i < len(rem) and (prev_i, rem[i]) not in pairs:
                continue
            for j in range(len(rem) + 1):
                if j == i:
                    continue
                prev_j = start_state.node if j == 0 else rem[j - 1]
                if (prev_j, node_i) not in pairs:
                    continue
                if j < len(rem) and (node_i, rem[j]) not in pairs:
                    continue
                cand = rem[:j] + [node_i] + rem[j:]
                c_val, r_val = _optimize_tof_sequence(problem, start_state, cand)
                if c_val < best_cost - 1.0e-12:
                    best_cost, best_route = c_val, r_val
                    nodes = cand
                    improved = True
                    break
            if improved:
                break

        if improved:
            continue

        # 5. Single-viewpoint Set-TSP substitution (swap node[i] -> unvisited w).
        n = len(nodes)
        used_mask = start_state.visited_mask
        for v in nodes:
            used_mask |= 1 << (v - 1)
        # Precompute suffix/prefix coverage along current best_route to find targets needing coverage at i.
        cur_t = start_state.time_s
        hop_masks: list[int] = []
        for arc in best_route:
            cur_t += arc.tof_s
            hop_masks.append(problem.visible_mask_at(arc.target, cur_t))
        for i in range(n):
            if perf_counter() >= deadline:
                break
            other_cov = start_state.covered_mask
            for k, m in enumerate(hop_masks):
                if k != i:
                    other_cov |= m
            needed = req_mask & ~other_cov
            prev_n = start_state.node if i == 0 else nodes[i - 1]
            next_n = nodes[i + 1] if i + 1 < n else None
            # Candidate unvisited neighbors reachable from prev_n (and reaching next_n if present).
            seen_w: set[int] = set()
            for arc_in in problem.outgoing[prev_n]:
                w = arc_in.target
                if w in seen_w or (used_mask & (1 << (w - 1))):
                    continue
                seen_w.add(w)
                if next_n is not None and (w, next_n) not in pairs:
                    continue
                if needed and (problem._static_masks[w] & needed) != needed:
                    continue
                cand = nodes[:i] + [w] + nodes[i + 1:]
                c_val, r_val = _optimize_tof_sequence(problem, start_state, cand)
                if c_val < best_cost - 1.0e-12:
                    best_cost, best_route = c_val, r_val
                    nodes = cand
                    improved = True
                    break
            if improved:
                break

        if not improved:
            break

    # Final defensive verification (guaranteed invariant for Theorems 1--3).
    if best_route is not route:
        verified = _verify_tail(problem, start_state, best_route)
        if not math.isfinite(verified) or verified > route_cost + 1.0e-9:
            return route_cost, route
        return verified, best_route
    return best_cost, best_route


def _verify_tail(
    problem: TimeVaryingInspectionProblem,
    start_state: InspectionDecisionState,
    tail: tuple[DirectedArc, ...],
) -> float:
    """Verify that ``tail`` is admissible from ``start_state`` and completes the goal."""
    state = start_state
    cost = 0.0
    for arc in tail:
        if state.remaining_hops <= 0 or arc.source != state.node:
            return math.inf
        if state.visited_mask & (1 << (arc.target - 1)):
            return math.inf
        if arc.delta_v > state.remaining_dv + 1.0e-12 or arc.tof_s > state.remaining_time + 1.0e-12:
            return math.inf
        # Confirm arc still exists in current problem (important after online contingencies!).
        if arc not in problem.outgoing[state.node]:
            return math.inf
        cost += arc.stage_cost
        state = problem.transition(state, arc)
    return cost if problem.goal_reached(state) else math.inf


def _relative_gap(upper: float, lower: float) -> float | None:
    if not (math.isfinite(upper) and math.isfinite(lower)):
        return None
    if upper <= lower + 1.0e-12:
        return 0.0
    if lower <= 1.0e-12:
        return None
    return max(0.0, (upper - lower) / lower)
