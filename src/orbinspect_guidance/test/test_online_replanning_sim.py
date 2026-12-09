"""Unit tests for Phase 3 closed-loop nonlinear J2 online replanning (Scenarios A-C)."""

from __future__ import annotations

import json

from orbinspect_guidance.ast_benchmark_scenarios import (
    ScenarioConfig,
    build_inspection_scenario,
    build_modular_satellite_mesh,
)
from orbinspect_guidance.online_lb_vr_adp_node import OnlineLbVrAdpSession
from orbinspect_guidance.online_replanning_sim import (
    ContingencySpec,
    run_closed_loop_online_mission,
)


def _build_test_satellite_scenario(seed: int = 101):
    mesh = build_modular_satellite_mesh()
    cfg = ScenarioConfig(
        geometry_name='modular_satellite',
        num_required=9,
        num_candidates=33,
        views_per_required=3,
        neighbor_degree=18,
        tof_modes_s=(90.0, 180.0, 300.0, 450.0),
        enable_passive_safety=True,
        enable_time_varying_illumination=True,
        standoff_min_m=18.0,
        standoff_max_m=34.0,
        initial_state=(0.0, -40.0, 10.0, 0.0, 0.0, 0.0),
        max_hops=18,
        max_delta_v=80.0,
        max_time_s=3800.0,
        seed=seed,
    )
    return mesh, build_inspection_scenario(mesh, cfg)


def test_scenario_a_target_injection_online_beats_open_loop_and_stays_in_tube() -> None:
    mesh, sc = _build_test_satellite_scenario(101)
    spec = ContingencySpec(
        scenario_type='A_target_injection',
        trigger_after_step=2,
        injected_target_count=3,
    )
    res_static = run_closed_loop_online_mission(
        sc, mesh, spec, 'open_loop_static', seed=101, step_budget_s=0.20, control_dt=0.1
    )
    res_online = run_closed_loop_online_mission(
        sc, mesh, spec, 'lb_vr_adp_online', seed=101, step_budget_s=0.20, control_dt=0.1, record_trace=True
    )
    assert res_online.success
    assert res_online.required_covered == res_online.required_total
    assert res_online.tube_violation_count == 0
    assert res_online.safety_violation_count == 0
    assert res_online.min_mesh_clearance_m > 0.0
    assert res_online.replan_count >= 1
    assert len(res_online.trace) > 20
    # Open-loop static should miss injected targets or underperform online replanning.
    assert res_static.required_covered <= res_online.required_covered


def test_scenario_b_node_invalidation_online_avoids_blocked_views() -> None:
    mesh, sc = _build_test_satellite_scenario(101)
    spec = ContingencySpec(
        scenario_type='B_node_invalidation',
        trigger_after_step=2,
        invalidated_upcoming_count=2,
    )
    res_static = run_closed_loop_online_mission(
        sc, mesh, spec, 'open_loop_static', seed=101, step_budget_s=0.20, control_dt=0.1
    )
    res_online = run_closed_loop_online_mission(
        sc, mesh, spec, 'lb_vr_adp_online', seed=101, step_budget_s=0.20, control_dt=0.1
    )
    assert res_static.blocked_node_violation
    assert not res_static.success
    assert res_online.success
    assert not res_online.blocked_node_violation
    assert res_online.tube_violation_count == 0
    assert res_online.safety_violation_count == 0


def test_scenario_c_shadow_delay_online_replanning_and_ros_session() -> None:
    mesh, sc = _build_test_satellite_scenario(101)
    spec = ContingencySpec(
        scenario_type='C_shadow_delay',
        trigger_after_step=2,
        hold_delay_s=360.0,
    )
    res_online = run_closed_loop_online_mission(
        sc, mesh, spec, 'lb_vr_adp_online', seed=101, step_budget_s=0.20, control_dt=0.1
    )
    assert res_online.success
    assert res_online.tube_violation_count == 0
    assert res_online.safety_violation_count == 0

    # Also verify ROS-independent OnlineLbVrAdpSession event handling & JSON export.
    session = OnlineLbVrAdpSession(sc.problem)
    s0 = session.snapshot()
    assert s0.viable and len(s0.active_route_nodes) >= 1
    s1 = session.handle_contingency_payload({'type': 'advance_leg'})
    assert s1.current_node == s0.active_route_nodes[0]
    blocked_next = list(s1.active_route_nodes[:1])
    s2 = session.handle_contingency_payload({'type': 'block_nodes', 'blocked_nodes': blocked_next})
    assert s2.viable
    assert all(n not in blocked_next for n in s2.active_route_nodes)
    # Confirm snapshot serializes cleanly for ROS std_msgs/String publishing.
    encoded = json.dumps(s2.__dict__)
    assert '"viable": true' in encoded
