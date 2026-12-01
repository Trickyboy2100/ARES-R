"""Generic scene-aware free-space arm motion contracts and hard validation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from enum import Enum
import hashlib
import threading
import json
import math
from pathlib import Path
import time
from typing import Callable, Mapping, Optional, Sequence
import uuid

from .local_scene_service import LocalSceneService, ScenePolicy, _atomic_json


class OrientationMode(str, Enum):
    FREE = "FREE"
    CURRENT = "CURRENT"
    BODY_FORWARD_HORIZONTAL = "BODY_FORWARD_HORIZONTAL"
    LEVEL_YAW_FREE = "LEVEL_YAW_FREE"
    LEVEL_YAW_TARGET = "LEVEL_YAW_TARGET"
    EXPLICIT = "EXPLICIT"
    TERMINAL_EXPLICIT = "TERMINAL_EXPLICIT"


class StartClearanceState(str, Enum):
    START_COLLISION = "START_COLLISION"
    START_NEAR_OBSTACLE = "START_NEAR_OBSTACLE"
    NORMAL = "NORMAL"


@dataclass(frozen=True)
class MotionConstraints:
    orientation: OrientationMode = OrientationMode.FREE
    explicit_rotation: Optional[Sequence[Sequence[float]]] = None
    central_exclusion: Optional[bool] = None
    keepout_ids: tuple = ()
    #: 声明为「不要当自由空间障碍」的场景对象 id。worker 会把它们从碰撞世界里移除，
    #: 并在名字不存在时 fail-closed。用于现场确认属误检的体素（如腕部自观测残影）。
    ignore_cuboid_ids: tuple = ()
    attached_object_revision: Optional[str] = None
    attached_object_geometry: Optional[Mapping[str, object]] = None
    gripper_max_opening_percent: Optional[int] = None
    active_sphere_cell_m: Optional[float] = None
    gripper_component_geometry: bool = False
    gripper_component_inflation_m: float = 0.0
    contact_bypass_policy_id: Optional[str] = None
    environment_avoidance: str = 'AUTO'


@dataclass(frozen=True)
class MotionGoal:
    """Versioned runtime target in the robot BODY frame."""

    position_m: Sequence[float]
    frame: str = "BODY"
    orientation: OrientationMode = OrientationMode.LEVEL_YAW_FREE
    yaw_target_rad: Optional[float] = None
    explicit_rotation: Optional[Sequence[Sequence[float]]] = None
    position_tolerance_m: float = 0.003
    orientation_tolerance_deg: float = 3.0
    source: str = "runtime"
    ik_seed_joints_rad: Optional[Sequence[Sequence[float]]] = None
    schema_version: int = 1

    def validate(self) -> None:
        if self.schema_version != 1 or self.frame != "BODY":
            raise ValueError("MotionGoal v1 requires BODY frame")
        if self.ik_seed_joints_rad is not None:
            if len(self.ik_seed_joints_rad)>4 or any(len(q)!=6 or not all(math.isfinite(float(v)) for v in q) for q in self.ik_seed_joints_rad):
                raise ValueError('at most four finite six-joint IK seeds required')
        if (len(self.position_m) != 3 or
                not all(math.isfinite(float(v)) for v in self.position_m)):
            raise ValueError("three finite BODY target coordinates required")
        if not 0 < float(self.position_tolerance_m) <= 0.05:
            raise ValueError("invalid target position tolerance")
        if not 0 < float(self.orientation_tolerance_deg) <= 10:
            raise ValueError("invalid target orientation tolerance")
        if self.orientation is OrientationMode.LEVEL_YAW_TARGET:
            if self.yaw_target_rad is None or not math.isfinite(float(self.yaw_target_rad)):
                raise ValueError("LEVEL_YAW_TARGET requires finite yaw_target_rad")
        elif self.yaw_target_rad is not None:
            raise ValueError("yaw_target_rad is only valid for LEVEL_YAW_TARGET")
        if self.orientation in (OrientationMode.EXPLICIT, OrientationMode.TERMINAL_EXPLICIT):
            rotation = self.explicit_rotation
            if rotation is None or len(rotation) != 3 or any(len(row) != 3 for row in rotation):
                raise ValueError("EXPLICIT MotionGoal requires a 3x3 rotation")


@dataclass(frozen=True)
class MotionRequest:
    arm: str
    goal_joints_rad: Optional[Sequence[float]] = None
    goal: Optional[MotionGoal] = None
    goal_pose_body_m_rad: Optional[Sequence[float]] = None
    constraints: MotionConstraints = field(default_factory=MotionConstraints)
    speed_profile: str = "global_free_space_0_20"
    scene_policy: ScenePolicy = ScenePolicy.AUTO_FRESH
    request_label: str = "free_space_motion"
    start_joints_rad: Optional[Sequence[float]] = None
    physical_state: str = "OBSERVED"
    planning_mode: str = "QUALITY"
    #: Opt-in hard level-TCP manifold.  When set, the worker builds continuous
    #: level IK seeds from the start to the goal and uses them as the only goal
    #: candidates, so cuRobo optimizes a path that can stay level instead of
    #: paying for a tilted plan that the post-hoc level gate rejects.
    #: Requires EXPLICIT / LEVEL_YAW_FREE / LEVEL_YAW_TARGET orientation.
    hard_level_manifold: Optional[Mapping[str, object]] = None

    def validate(self) -> None:
        if self.planning_mode not in ('FAST','QUALITY'):
            raise ValueError('planning_mode must be FAST or QUALITY')
        if self.constraints.environment_avoidance not in ('AUTO', 'ON', 'OFF'):
            raise ValueError('environment avoidance must be AUTO, ON or OFF')
        if self.constraints.central_exclusion is not None and type(self.constraints.central_exclusion) is not bool:
            raise ValueError('central exclusion must be boolean')
        if self.arm not in ("left", "right"):
            raise ValueError("arm must be left or right")
        if self.goal_joints_rad is None and self.goal is None:
            raise ValueError("runtime MotionGoal or six goal joints required")
        if self.goal_joints_rad is not None and (
                len(self.goal_joints_rad) != 6 or
                not all(math.isfinite(float(v)) for v in self.goal_joints_rad)):
            raise ValueError("six finite goal joints required")
        if self.start_joints_rad is not None and (
                len(self.start_joints_rad) != 6 or
                not all(math.isfinite(float(v)) for v in self.start_joints_rad)):
            raise ValueError("simulated start requires six finite joints")
        if self.physical_state not in ("OBSERVED", "SIMULATED_FOR_SCHEME_REHEARSAL"):
            raise ValueError("invalid physical_state provenance")
        if self.start_joints_rad is not None and self.physical_state != "SIMULATED_FOR_SCHEME_REHEARSAL":
            raise ValueError("start override is allowed only for an explicit simulated rehearsal")
        if self.goal is not None:
            self.goal.validate()
        if self.constraints.orientation in (OrientationMode.EXPLICIT,
                                             OrientationMode.TERMINAL_EXPLICIT):
            rotation = self.constraints.explicit_rotation
            if rotation is None or len(rotation) != 3 or any(len(row) != 3 for row in rotation):
                raise ValueError("explicit orientation requires a 3x3 rotation")
        attached = self.constraints.attached_object_geometry
        if attached is not None:
            from ares_r.manipulation.attached_collision import verify_attached_collision
            verify_attached_collision(attached, self.constraints.attached_object_revision)
        elif self.constraints.attached_object_revision not in (None, "none"):
            raise ValueError("attached object revision requires collision geometry")
        opening = self.constraints.gripper_max_opening_percent
        if opening is not None and (type(opening) is not int or not 0 <= opening <= 100):
            raise ValueError("gripper maximum opening must be an integer percent")
        cell = self.constraints.active_sphere_cell_m
        if cell is not None and not 0.015 <= float(cell) <= 0.060:
            raise ValueError("active collision sphere cell must be 15..60 mm")
        if self.constraints.gripper_component_geometry and opening is None:
            raise ValueError("component gripper geometry requires known opening")
        component_inflation = float(self.constraints.gripper_component_inflation_m)
        if not 0.0 <= component_inflation <= 0.008:
            raise ValueError("component gripper inflation must be 0..8 mm")
        if self.constraints.contact_bypass_policy_id is not None:
            raise ValueError("generic free-space motion cannot request contact bypass")
        if self.hard_level_manifold is not None:
            if not isinstance(self.hard_level_manifold, Mapping):
                raise ValueError("hard_level_manifold must be a mapping")
            effective = (self.goal.orientation if self.goal is not None
                         else self.constraints.orientation)
            if effective not in (OrientationMode.EXPLICIT,
                                 OrientationMode.LEVEL_YAW_FREE,
                                 OrientationMode.LEVEL_YAW_TARGET):
                raise ValueError("hard_level_manifold requires EXPLICIT or "
                                 "LEVEL_YAW_FREE/LEVEL_YAW_TARGET orientation")


@dataclass(frozen=True)
class ClearancePolicy:
    revision: str
    preferred_clearance_m: float
    hard_collision_floor_m: float = 0.0
    escape_dip_tolerance_m: float = 0.002

    def validate(self) -> None:
        # Zero preferred margin removes the optimization preference, not the
        # strictly-positive hard collision check in evaluate_hard_validity.
        if not (0 <= self.hard_collision_floor_m <= self.preferred_clearance_m <= 0.10):
            raise ValueError("invalid planner clearance policy")
        if not 0 <= self.escape_dip_tolerance_m <= 0.01:
            raise ValueError("invalid near-start escape tolerance")


def evaluate_hard_validity(plan: Mapping[str, object], policy: ClearancePolicy) -> dict:
    """Validate penetration/binding semantics without imposing preferred margin.

    The preferred clearance is planner policy.  This check only rejects modeled
    penetration or an escape that moves materially deeper toward an obstacle.
    """
    policy.validate()
    independent = plan.get("independent_dense_validation") or {}
    start = float(plan.get("clearance_m", {}).get("start", -math.inf))
    goal = float(plan.get("clearance_m", {}).get("goal", -math.inf))
    minimum = float(independent.get("min_clearance_m", -math.inf))
    trace = [float(v) for v in plan.get("planner_clearance_trace_m", [])]
    collision_free = bool(independent.get("collision_free")) and minimum > policy.hard_collision_floor_m
    if start <= policy.hard_collision_floor_m:
        state = StartClearanceState.START_COLLISION
    elif start < policy.preferred_clearance_m:
        state = StartClearanceState.START_NEAR_OBSTACLE
    else:
        state = StartClearanceState.NORMAL
    escape_ok = True
    recovery = None
    if state is StartClearanceState.START_NEAR_OBSTACLE:
        observed = trace or [start, minimum, goal]
        escape_ok = min(observed) >= max(
            policy.hard_collision_floor_m,
            start - policy.escape_dip_tolerance_m)
        recovery_target = min(policy.preferred_clearance_m, max(start, goal))
        recovery = max(observed) >= recovery_target - 1e-9
        escape_ok = escape_ok and recovery
    hard_valid = (plan.get("observed_result") == "SUCCESS" and collision_free and
                  state is not StartClearanceState.START_COLLISION and escape_ok)
    return {
        "hard_valid": hard_valid,
        "start_clearance_state": state.value,
        "start_gap_m": start,
        "goal_gap_m": goal,
        "hard_min_gap_m": minimum,
        "preferred_clearance_m": policy.preferred_clearance_m,
        "preferred_clearance_achieved": minimum >= policy.preferred_clearance_m,
        "escape_non_decreasing": escape_ok,
        "escape_recovery_achieved": recovery,
        "planner_policy_revision": policy.revision,
        "validator_role": "HARD_COLLISION_AND_BINDING_ONLY",
    }


class SceneAwareMotionService:
    """One task-level entry point for all collision-aware free-space motion."""

    def __init__(self, config: Mapping[str, object], local_scene: LocalSceneService,
                 planner: Callable[[MotionRequest, Mapping[str, object], Path], Mapping[str, object]],
                 packager: Optional[Callable] = None,
                 *, state_path="logs/scene_aware_motion.json",
                 clearance_policy: Optional[ClearancePolicy] = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.config = config
        self.local_scene = local_scene
        self.planner = planner
        self.packager = packager
        self.state_path = Path(state_path)
        self.clock = clock
        self._publication_guard=threading.RLock();self._generation=0
        self.clearance_policy = clearance_policy or ClearancePolicy(
            revision="scene-aware-clearance-v1", preferred_clearance_m=0.030)
        if not self.state_path.exists():
            self._write({"state": "IDLE", "execution_state": "IDLE", "plan_id": None})

    def _read(self):
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def _write(self, value):
        result = dict(value, updated_at_unix=self.clock())
        _atomic_json(self.state_path, result)
        return result

    def status(self):
        value = self._read()
        value["scene"] = self.local_scene.status()
        return value

    def invalidate_plans(self, reason: str):
        with self._publication_guard:
            self._generation+=1
            cancel=getattr(self.planner,'cancel',None)
            if callable(cancel):cancel()
            value = self._read()
            value.update(state="STALE", execution_state="STOPPED", reason=str(reason), plan_id=None)
            return self._write(value)

    def plan(self, request: MotionRequest) -> dict:
        with self._publication_guard:
            generation=self._generation
            reset=getattr(self.planner,'reset_cancellation',None)
            cancel_token=reset() if callable(reset) else None
        request.validate()
        from ares_r.operations import OperationsRegistry
        operations = OperationsRegistry().read()
        constraints = request.constraints
        request = replace(request, constraints=replace(constraints,
            central_exclusion=(operations['policy']['central_exclusion']
                if constraints.central_exclusion is None else constraints.central_exclusion),
            environment_avoidance=(operations['policy']['environment_avoidance']
                if constraints.environment_avoidance == 'AUTO' else constraints.environment_avoidance)))
        self.config = dict(self.config, operations_policy_revision=operations['revision'])
        scene = self.local_scene.ensure_fresh(
            "MOTION_REQUEST:%s" % request.request_label, request.scene_policy,
            active_arm=request.arm, **({"attachment":request.constraints.attached_object_geometry}
                if request.constraints.attached_object_geometry is not None else {}))
        if scene["state"] != "READY":
            raise RuntimeError("fresh local scene required")
        plan_id = "PLAN_" + uuid.uuid4().hex
        output = Path("worklog/evidence/scene-aware-motion") / plan_id
        with self._publication_guard:
            if generation!=self._generation:raise RuntimeError('JOB_CANCELLED: admission revoked')
            self._write({"state": "PLANNING", "execution_state": "IDLE",
                         "plan_id": plan_id, "scene_epoch": scene["scene_epoch"],
                         "scene_snapshot_id": scene["scene_snapshot_id"]})
        try:
            plan = dict(self.planner(request,scene,output,cancelled=cancel_token.is_set) if isinstance(cancel_token,threading.Event) else self.planner(request,scene,output))
            plan['operations_policy_revision'] = operations['revision']
            limits = operations.get('software_limits', {})
            rows = plan.get('trajectory_points_rad') or []
            for row in rows:
                if limits.get('joint_lower_rad') is not None and any(
                        q < lo or q > hi for q,lo,hi in zip(row,
                        limits['joint_lower_rad'], limits['joint_upper_rad'])):
                    raise RuntimeError('trajectory violates configured software joint limits')
                if limits.get('max_joint_delta_rad') is not None and any(
                        abs(q-start) > limits['max_joint_delta_rad'] for q,start in zip(row,rows[0])):
                    raise RuntimeError('trajectory exceeds configured software joint displacement')
            validity = evaluate_hard_validity(plan, self.clearance_policy)
            if not validity["hard_valid"]:
                raise RuntimeError("hard trajectory validation failed: %s" % validity)
        except Exception as exc:
            with self._publication_guard:
                if generation==self._generation:
                    self._write({"state": "FAILED", "execution_state": "IDLE",
                                 "plan_id": None, "reason": "%s:%s" % (type(exc).__name__, exc)})
            raise
        trajectory = plan.get("trajectory_points_rad") or []
        digest_value = hashlib.sha256(json.dumps(trajectory, separators=(",", ":")).encode()).hexdigest()
        package = None
        package_error = None
        if self.packager is not None:
            try:
                package = self.packager(request, scene, output, plan, validity)
            except Exception as exc:
                # A collision-valid planning result remains useful for preview and
                # diagnosis even when native execution packaging rejects it (for
                # example, a site soft-limit or timing envelope).  Never arm such
                # a result for execution, but do not strand the backend in
                # PLANNING or discard the cuRobo trajectory.
                package_error = "%s:%s" % (type(exc).__name__, exc)
        request_payload = asdict(request)
        request_payload["scene_policy"] = request.scene_policy.value
        request_payload["constraints"]["orientation"] = request.constraints.orientation.value
        if request.goal is not None:
            request_payload["goal"]["orientation"] = request.goal.orientation.value
        handle = {
            "schema_version": 1,
            "plan_id": plan_id,
            "arm": request.arm,
            "request": request_payload,
            "scene_epoch": scene["scene_epoch"],
            "scene_snapshot_id": scene["scene_snapshot_id"],
            "scene_digest": scene["scene_digest"],
            "pointcloud_sha256": scene["pointcloud_sha256"],
            "base_pose_revision": scene["base_pose_revision"],
            "trajectory_hash": (package["candidate"]["trajectory_hash"] if package else
                                "sha256:" + digest_value),
            "planner_clearance_policy": asdict(self.clearance_policy),
            "hard_validity": validity,
            "plan_artifact": str(output),
            "package_dir": package["package_dir"] if package else None,
            "execution_package_ready": package is not None,
            "execution_package_error": package_error,
            "created_at_unix": self.clock(),
            "operations_policy_revision": self.config.get('operations_policy_revision'),
            "planning_world_digest": plan.get('planning_world_digest'),
            "environment_avoidance_policy": plan.get('environment_avoidance_policy'),
            "planning_mode":request.planning_mode,
            "planner_timing_s":plan.get('timing_s'),
            "latency_contract":plan.get('latency_contract'),
        }
        with self._publication_guard:
            if generation!=self._generation:raise RuntimeError('JOB_CANCELLED: late plan publication denied')
            output.mkdir(parents=True, exist_ok=True)
            _atomic_json(output / "plan_handle.json", handle)
            self._write({"state": "READY",
                         "execution_state": ("ARMED" if package else "PREVIEW_ONLY"),
                         "execution_package_error": package_error,
                         "plan_id": plan_id,
                         "plan_handle": str(output / "plan_handle.json"),
                         "scene_epoch": scene["scene_epoch"],
                         "scene_snapshot_id": scene["scene_snapshot_id"],
                         "planner_timing_s": plan.get("timing_s")})
        return handle

    def preview(self, plan_id: Optional[str] = None) -> dict:
        current = self._read()
        if current.get("state") != "READY" or not current.get("plan_handle"):
            raise RuntimeError("no ready scene-aware plan")
        handle = json.loads(Path(current["plan_handle"]).read_text())
        if handle.get('operations_policy_revision') is not None:
            from ares_r.operations import OperationsRegistry
            if OperationsRegistry().read()['revision'] != handle['operations_policy_revision']:
                self.invalidate_plans('OPERATIONS_REVISION_CHANGED')
                raise RuntimeError('operations configuration changed; replan required')
        if plan_id is not None and handle["plan_id"] != plan_id:
            raise RuntimeError("plan handle mismatch")
        scene = self.local_scene.snapshot()
        if (scene["scene_epoch"] != handle["scene_epoch"] or
                scene["scene_snapshot_id"] != handle["scene_snapshot_id"]):
            self.invalidate_plans("SCENE_CHANGED")
            raise RuntimeError("plan is stale after scene change")
        return handle

    def execute(self, plan_id: str):
        """Execution is supplied by the native route in the hardware adapter phase."""
        handle = self.preview(plan_id)
        raise RuntimeError("generic native executor not installed for %s" % handle["plan_id"])

    def stop(self):
        return self.invalidate_plans("OPERATOR_STOP")


def build_services(config: Mapping[str, object], *, scene_state_path=None,
                   motion_state_path=None):
    """Construct the shared backend used by ART, scripts and the Web UI."""
    from .scene_aware_planner import PersistentCuroboPlanner, load_profile
    from .scene_aware_execution import GenericNativePackager
    profile = load_profile()
    merged = dict(config)
    merged["scene_aware_motion"] = {
        "scene_ttl_s": profile["scene_ttl_s"],
        "evidence_directory": "worklog/evidence/scene-aware-motion",
        "central_exclusion": profile.get("central_exclusion", {
            "enabled": True, "half_width_m": .070,
            "revision": "CENTRAL_EXCLUSION_LEGACY_DEFAULT"}),
    }
    scene = LocalSceneService(merged, state_path=scene_state_path)
    values = profile["planner"]
    clearance = ClearancePolicy(
        revision=values["profile_revision"],
        preferred_clearance_m=float(values["preferred_clearance_m"]),
        hard_collision_floor_m=float(values["hard_collision_floor_m"]),
        escape_dip_tolerance_m=float(values["escape_dip_tolerance_m"]),
    )
    motion = SceneAwareMotionService(
        merged, scene, PersistentCuroboPlanner(config, profile),
        GenericNativePackager(config, profile),
        state_path=motion_state_path or "logs/scene_aware_motion.json",
        clearance_policy=clearance)
    return scene, motion
