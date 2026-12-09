"""ROS 2 Jazzy event-triggered online replanning node for LB-VR-ADP.

Separates pure-Python stateful replanning logic (``OnlineLbVrAdpSession``)
from the ``rclpy.node.Node`` wrapper so the exact same online replanner runs
both inside Ubuntu 24.04 / ROS 2 Jazzy + Gazebo Harmonic and in standalone
pytest verification suites.

Topics (when running under ROS 2 Jazzy):
  - Subscribes: ``/orbinspect/contingency_event`` (std_msgs/String JSON)
    Accepts JSON payloads of the form:
      {"type": "inject_targets", "extra_required_mask": 64}
      {"type": "block_nodes", "blocked_nodes": [4, 7]}
      {"type": "clock_shift", "new_time_s": 1240.0}
      {"type": "advance_leg"}
  - Publishes:
      ``/lb_vr_adp/status`` (std_msgs/String JSON: viability, certified gap, latency)
      ``/lb_vr_adp/active_route`` (std_msgs/String JSON: current certified arc sequence)
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import json
import math
from time import perf_counter

from orbinspect_guidance.lb_vr_adp import (
    DirectedArc,
    InspectionDecisionState,
    LbVrAdpConfig,
    LbVrAdpPlanner,
    TimeVaryingInspectionProblem,
    _verify_tail,
)


@dataclass(frozen=True)
class OnlineSessionSnapshot:
    """Published diagnostic snapshot of the online LB-VR-ADP replanner."""

    mission_time_s: float
    current_node: int
    covered_required: int
    total_required: int
    mission_complete: bool
    viable: bool
    certified_cost: float | None
    certified_lower_bound: float | None
    certified_gap: float | None
    last_replan_latency_s: float
    replan_count: int
    active_route_nodes: tuple[int, ...]
    active_route_tofs: tuple[float, ...]
    last_event: str


class OnlineLbVrAdpSession:
    """Stateful event-triggered online replanning engine (ROS-independent core)."""

    def __init__(
        self,
        problem: TimeVaryingInspectionProblem,
        config: LbVrAdpConfig | None = None,
    ) -> None:
        self.problem = problem
        self.planner = LbVrAdpPlanner(
            config
            or LbVrAdpConfig(
                mode='anytime_best_first',
                compute_budget_s=0.25,
                max_anytime_depth=14,
            )
        )
        self.state: InspectionDecisionState = problem.initial_state(0.0)
        self.active_tail: tuple[DirectedArc, ...] = ()
        self.certified_cost: float = math.inf
        self.certified_lb: float = math.inf
        self.last_replan_latency_s: float = 0.0
        self.replan_count: int = 0
        self.last_event: str = 'initialized'
        self.replan(reason='initial_plan')

    def replan(self, *, reason: str = 'triggered') -> OnlineSessionSnapshot:
        """Invoke LB-VR-ADP online from the current decision state."""
        t0 = perf_counter()
        tail_ok = (
            len(self.active_tail) > 0
            and math.isfinite(_verify_tail(self.problem, self.state, self.active_tail))
        )
        _arc, tail, u_cost, lb_cost, _exp, _prn, _rol = self.planner.select_action(
            self.problem,
            self.state,
            incumbent_tail=self.active_tail if tail_ok else (),
        )
        self.last_replan_latency_s = perf_counter() - t0
        self.active_tail = tail
        self.certified_cost = u_cost
        self.certified_lb = lb_cost
        self.replan_count += 1
        self.last_event = reason
        return self.snapshot()

    def handle_contingency_payload(self, payload: dict[str, object]) -> OnlineSessionSnapshot:
        """Process a JSON contingency event and trigger Theorem 4 viability replanning."""
        ev_type = str(payload.get('type', ''))
        if ev_type == 'inject_targets':
            extra_mask = int(payload.get('extra_required_mask', 0))
            self.problem = self.problem.with_updated_requirements(
                extra_required_mask=extra_mask
            )
            return self.replan(reason=f'inject_targets:{extra_mask}')

        if ev_type == 'block_nodes':
            blocked = tuple(int(x) for x in payload.get('blocked_nodes', ()))  # type: ignore[union-attr]
            self.problem = self.problem.with_updated_requirements(blocked_nodes=blocked)
            # Only replan if carried tail lost viability or is empty (event-triggered!).
            if not self.active_tail or not math.isfinite(
                _verify_tail(self.problem, self.state, self.active_tail)
            ):
                return self.replan(reason=f'block_nodes:{blocked}')
            self.last_event = f'block_nodes_tail_still_viable:{blocked}'
            return self.snapshot()

        if ev_type == 'clock_shift':
            new_time = float(payload.get('new_time_s', self.state.time_s))
            self.state = InspectionDecisionState(
                node=self.state.node,
                covered_mask=self.state.covered_mask,
                visited_mask=self.state.visited_mask,
                time_s=new_time,
                remaining_dv=self.state.remaining_dv,
                remaining_time=max(0.0, self.problem.max_time_s - new_time),
                remaining_hops=self.state.remaining_hops,
            )
            if not self.active_tail or not math.isfinite(
                _verify_tail(self.problem, self.state, self.active_tail)
            ):
                return self.replan(reason=f'clock_shift_replan:{new_time:.1f}s')
            self.last_event = f'clock_shift_tail_still_viable:{new_time:.1f}s'
            return self.snapshot()

        if ev_type == 'advance_leg' and self.active_tail:
            arc = self.active_tail[0]
            self.state = self.problem.transition(self.state, arc)
            self.active_tail = self.active_tail[1:]
            self.last_event = f'advanced_to_node:{arc.target}'
            if not self.problem.goal_reached(self.state) and not self.active_tail:
                return self.replan(reason='tail_exhausted')
            return self.snapshot()

        self.last_event = f'ignored_event:{ev_type}'
        return self.snapshot()

    def snapshot(self) -> OnlineSessionSnapshot:
        """Return an immutable JSON-serializable status snapshot."""
        req = self.problem.required_mask
        cov = (self.state.covered_mask & req).bit_count()
        tot = req.bit_count()
        complete = self.problem.goal_reached(self.state)
        viable = complete or (len(self.active_tail) > 0 and math.isfinite(self.certified_cost))
        gap: float | None = None
        if math.isfinite(self.certified_cost) and math.isfinite(self.certified_lb) and self.certified_lb > 1.0e-12:
            gap = max(0.0, (self.certified_cost - self.certified_lb) / self.certified_lb)
        return OnlineSessionSnapshot(
            mission_time_s=self.state.time_s,
            current_node=self.state.node,
            covered_required=cov,
            total_required=tot,
            mission_complete=complete,
            viable=viable,
            certified_cost=self.certified_cost if math.isfinite(self.certified_cost) else None,
            certified_lower_bound=self.certified_lb if math.isfinite(self.certified_lb) else None,
            certified_gap=gap,
            last_replan_latency_s=self.last_replan_latency_s,
            replan_count=self.replan_count,
            active_route_nodes=tuple(a.target for a in self.active_tail),
            active_route_tofs=tuple(a.tof_s for a in self.active_tail),
            last_event=self.last_event,
        )


def main(args: Sequence[str] | None = None) -> None:
    """Entry point for ROS 2 Jazzy online LB-VR-ADP replanning node."""
    import rclpy
    from rclpy.executors import ExternalShutdownException
    from rclpy.node import Node
    from std_msgs.msg import String

    from orbinspect_guidance.ast_benchmark_scenarios import (
        DEFAULT_ISS_GLB_PATH,
        ScenarioConfig,
        build_inspection_scenario,
        build_modular_satellite_mesh,
        load_iss_mesh,
    )

    class OnlineLbVrAdpNode(Node):
        """ROS 2 Jazzy node wrapping OnlineLbVrAdpSession."""

        def __init__(self) -> None:
            super().__init__('online_lb_vr_adp_node')
            self.declare_parameter('geometry_name', 'modular_satellite')
            self.declare_parameter('compute_budget_s', 0.25)
            self.declare_parameter('max_anytime_depth', 14)
            self.declare_parameter('enable_passive_safety', True)
            self.declare_parameter('publish_rate_hz', 2.0)

            geom = str(self.get_parameter('geometry_name').value)
            budget = float(self.get_parameter('compute_budget_s').value)
            depth = int(self.get_parameter('max_anytime_depth').value)
            passive = bool(self.get_parameter('enable_passive_safety').value)
            rate = float(self.get_parameter('publish_rate_hz').value)

            mesh = (
                load_iss_mesh(DEFAULT_ISS_GLB_PATH)
                if geom == 'iss'
                else build_modular_satellite_mesh()
            )
            sc = build_inspection_scenario(
                mesh,
                ScenarioConfig(
                    geometry_name=geom,
                    enable_passive_safety=passive,
                    enable_time_varying_illumination=True,
                ),
            )
            self.session = OnlineLbVrAdpSession(
                sc.problem,
                LbVrAdpConfig(
                    mode='anytime_best_first',
                    compute_budget_s=budget,
                    max_anytime_depth=depth,
                ),
            )
            self.status_pub = self.create_publisher(String, '/lb_vr_adp/status', 10)
            self.route_pub = self.create_publisher(String, '/lb_vr_adp/active_route', 10)
            self.create_subscription(
                String,
                '/orbinspect/contingency_event',
                self._on_contingency,
                10,
            )
            self.create_timer(1.0 / max(0.1, rate), self._publish)

        def _on_contingency(self, msg: String) -> None:
            try:
                payload = json.loads(msg.data)
            except json.JSONDecodeError:
                self.get_logger().warning(f'Invalid contingency JSON: {msg.data}')
                return
            snap = self.session.handle_contingency_payload(payload)
            self.get_logger().info(
                f'Handled {snap.last_event}: viable={snap.viable} '
                f'latency={snap.last_replan_latency_s * 1000.0:.1f}ms'
            )
            self._publish()

        def _publish(self) -> None:
            snap = self.session.snapshot()
            self.status_pub.publish(String(data=json.dumps(snap.__dict__, sort_keys=True)))
            self.route_pub.publish(
                String(
                    data=json.dumps({
                        'nodes': list(snap.active_route_nodes),
                        'tofs': list(snap.active_route_tofs),
                    })
                )
            )

    rclpy.init(args=args)
    node = OnlineLbVrAdpNode()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
