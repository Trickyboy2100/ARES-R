"""Dependency-free HTTP/WebSocket frontend over the canonical backend."""

from __future__ import annotations

import argparse
import base64
import hashlib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import struct
import sys
import time
from urllib.parse import urlparse

import numpy as np

from ares_r.cli import load_config
from ares_r.scene_aware_dispatch import SceneAwareDispatcher
from ares_r.canonical_backend import CanonicalBackendClient
from ares_r.runtime_identity import runtime_identity
from ares_r.webui.function_validation import capabilities_with_validation
from ares_r.webui.ros_console_adapter import start_ros_block, web_catalog


ROOT = Path(__file__).resolve().parents[3]
INDEX = Path(__file__).with_name("index.html")


def scene_payload(dispatcher):
    scene = dispatcher.scene_status();motion = dispatcher.motion_status()
    result = {"scene_epoch": scene.get("scene_epoch"),
              "scene_snapshot_id": scene.get("scene_snapshot_id"),
              "base_pose_revision": scene.get("base_pose_revision"),
              "pointcloud_age_s": scene.get("age_s"),
              "calibration_revision": scene.get("calibration_revision"),
              "timings": scene.get("timings_s"), "pointcloud": [],
              "collision_primitives": [], "robot_geometry": [],
              "target_pose": None, "trajectory": [], "trajectory_metrics": None}
    directory = scene.get("scene_dir")
    if directory and Path(directory).exists():
        from ares_r.perception.body_pointcloud import scene_display_cloud
        root = Path(directory)
        cloud, result["pointcloud_kind"] = scene_display_cloud(root)
        if cloud.exists():
            with np.load(cloud) as values:
                points = values["points_body_m"]
            stride = max(1, (len(points)+11999)//12000)
            result["pointcloud"] = points[::stride].round(4).tolist()
        report = root / "scene/scene_report.json"
        if report.exists():
            result["collision_primitives"] = json.loads(report.read_text()).get("objects", [])
        geometry = root / "whole_robot_geometry.json"
        if geometry.exists():
            result["robot_geometry"] = json.loads(geometry.read_text()).get("boxes", [])
    handle_path = motion.get("plan_handle")
    if handle_path and Path(handle_path).exists():
        handle = json.loads(Path(handle_path).read_text())
        result["target_pose"] = handle["request"].get("goal_pose_body_m_rad")
        planning = Path(handle["plan_artifact"]) / "planning.json"
        if planning.exists():
            plan = json.loads(planning.read_text())
            result["trajectory"] = plan.get("tcp_path_body_m", [])
            result["trajectory_metrics"] = {
                "clearance": plan.get("clearance_m"),
                "limiting_object": plan.get("path_limiting_object_id"),
                "path": plan.get("path_metrics"),
                "hard_validity": handle.get("hard_validity")}
    # Display-only annotations are never planner targets or execution requests.
    result['display_markers'] = []
    if hasattr(dispatcher, 'operations_status'):
        for name, point in dispatcher.operations_status().get('keypoints', {}).items():
            result['display_markers'].append(dict(point, name=name,
                stale=point.get('base_pose_revision') != scene.get('base_pose_revision')))
    return result


def system_status(dispatcher):
    scene=dispatcher.scene_status();motion=dispatcher.motion_status()
    identity=(dispatcher.system_info() if hasattr(dispatcher,"system_info") else
              runtime_identity(ROOT))
    return {"BASE": "MOVING" if scene.get("reason")=="BASE_MOVING" else "SETTLED",
            "SCENE": scene.get("state", "INVALID"),
            "PLANNER": motion.get("state", "IDLE"),
            "EXECUTION": motion.get("execution_state", "IDLE"),
            "base_pose_revision": scene.get("base_pose_revision"),
            "scene_epoch": scene.get("scene_epoch"),
            "scene_snapshot_id": scene.get("scene_snapshot_id"),
            "pointcloud_age_s": scene.get("age_s"),
            "scan_timing_s": scene.get("timings_s"),
            "planner_timing_s": motion.get("planner_timing_s"),"system_info":identity,
            "central_exclusion_enabled":identity["central_exclusion"]["enabled"]}


def _ws_frame(payload):
    data=json.dumps(payload,separators=(",",":")).encode()
    header=bytearray([0x81])
    if len(data)<126:header.append(len(data))
    elif len(data)<65536:header.extend([126]);header.extend(struct.pack("!H",len(data)))
    else:header.extend([127]);header.extend(struct.pack("!Q",len(data)))
    return bytes(header)+data


class Handler(BaseHTTPRequestHandler):
    dispatcher = None

    def _json(self, value, status=200):
        data=json.dumps(value,indent=2).encode()
        self.send_response(status);self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)

    def _body(self):
        length=int(self.headers.get("Content-Length","0"))
        return json.loads(self.rfile.read(length) or b"{}")

    def _websocket(self, payload_fn):
        key=self.headers.get("Sec-WebSocket-Key")
        if not key:return self._json({"error":"websocket upgrade required"},426)
        accept=base64.b64encode(hashlib.sha1((key+"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        self.send_response(101);self.send_header("Upgrade","websocket")
        self.send_header("Connection","Upgrade");self.send_header("Sec-WebSocket-Accept",accept);self.end_headers()
        try:
            while True:
                self.wfile.write(_ws_frame(payload_fn()));self.wfile.flush();time.sleep(1)
        except (BrokenPipeError,ConnectionResetError):pass

    def do_GET(self):
        if urlparse(self.path).path in ('/skills','/skills/'):
            from ares_r.skill_studio.api import serve_page
            return serve_page(self)
        if urlparse(self.path).path in ('/tools','/tools/'):
            from ares_r.teaching.api import serve_page
            return serve_page(self)
        path=urlparse(self.path).path
        if path=='/api/operations/task-release':
            from ares_r.webui.task_release import handle
            return handle(self,ROOT)
        if path=='/api/operations/u-start':
            from ares_r.webui.u_start import status
            return self._json(status(ROOT))
        if path=='/api/operations/d2-offset':
            try:
                from ares_r.webui.d2_live import status
                return self._json(status(ROOT))
            except Exception as exc:
                return self._json({'error':str(exc)},409)
        if path=="/demo-handbook":
            data=INDEX.with_name('demo_handbook.html').read_bytes()
            self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8')
            self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        elif path=="/demo-console":
            data=INDEX.with_name('demo_console.html').read_bytes()
            self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8')
            self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        elif path=="/api/demo-console/catalog":self._json(web_catalog(self.dispatcher))
        elif path=="/api/scene/slam-settings":self._json(self.dispatcher.slam_settings())
        elif path=="/api/demo-console/status":
            from ares_r.demos.failure_summary import failure_summary
            status = self.dispatcher.demo_console_status()
            status['failure_summary'] = failure_summary(status)
            self._json(status)
        elif path=="/api/demo-console/scene":self._json(self.dispatcher.demo_console_scene())
        elif path=="/api/workbench":
            from ares_r.demo_workbench import snapshot
            self._json(snapshot(ROOT))
        elif path=="/workbench":
            data=INDEX.with_name('workbench.html').read_bytes()
            self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8')
            self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        elif path=="/api/demo-console/capabilities":
            self._json(capabilities_with_validation(ROOT, INDEX.with_name("demo_wall_catalog.json")))
        elif path in ("/static/demo-wall.js", "/static/demo-wall.css"):
            filename, content_type = {
                "/static/demo-wall.js": ('demo_wall.js', 'application/javascript; charset=utf-8'),
                "/static/demo-wall.css": ('demo_wall.css', 'text/css; charset=utf-8'),
            }[path]
            data=INDEX.with_name(filename).read_bytes()
            self.send_response(200);self.send_header('Content-Type',content_type)
            self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        elif path in ('/static/control-workspace.css','/static/control-workspace.js'):
            name = 'control_workspace.css' if path.endswith('.css') else 'control_workspace.js'
            data=INDEX.with_name(name).read_bytes()
            self.send_response(200);self.send_header('Content-Type','text/css; charset=utf-8' if name.endswith('.css') else 'application/javascript; charset=utf-8')
            self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        elif path=="/static/gripper-panel.js":
            data=INDEX.with_name('gripper_panel.js').read_bytes()
            self.send_response(200);self.send_header('Content-Type','application/javascript; charset=utf-8')
            self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        elif path=="/api/operations/saved-poses":
            self._json(self.dispatcher.saved_pose_catalog())
        elif path=="/static/saved-pose-panel.js":
            data=INDEX.with_name('saved_pose_panel.js').read_bytes()
            self.send_response(200);self.send_header('Content-Type','application/javascript; charset=utf-8')
            self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        elif path=="/static/manual-pose-panel.js":
            data=INDEX.with_name('manual_pose_panel.js').read_bytes()
            self.send_response(200);self.send_header('Content-Type','application/javascript; charset=utf-8')
            self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        elif path=="/static/mirror-panel.js":
            data=INDEX.with_name('mirror_panel.js').read_bytes()
            self.send_response(200);self.send_header('Content-Type','application/javascript; charset=utf-8')
            self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        elif path=="/static/base-motion-panel.js":
            data=INDEX.with_name('base_motion_panel.js').read_bytes()
            self.send_response(200);self.send_header('Content-Type','application/javascript; charset=utf-8')
            self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        elif path=="/api/operations/base-motion-control":
            try:self._json(self.dispatcher.base_motion_control())
            except Exception as exc:self._json({"error":str(exc)},503)
        elif path=="/static/roundtrip-panel.js":
            data=INDEX.with_name('roundtrip_panel.js').read_bytes()
            self.send_response(200);self.send_header('Content-Type','application/javascript; charset=utf-8')
            self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        elif path=="/api/demo/roundtrip/status":self._json(self.dispatcher.roundtrip_status())
        elif path=="/operations":
            data=INDEX.with_name('operations.html').read_bytes()
            self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8')
            self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
        elif path=="/":
            data=INDEX.read_bytes();self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8")
            self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)
        elif path=="/api/system/status":self._json(system_status(self.dispatcher))
        elif path=="/api/operations":self._json(self.dispatcher.operations_status())
        elif path=="/api/operations/run-status":self._json(self.dispatcher.physical_status())
        elif path=="/api/scene/status":self._json(self.dispatcher.scene_status())
        elif path=="/api/motion/status":self._json(self.dispatcher.motion_status())
        elif path=="/api/scene/data":self._json(scene_payload(self.dispatcher))
        elif path=="/api/demos":self._json(self.dispatcher.demo_list())
        elif path=="/api/demo/status":self._json(self.dispatcher.demo_status())
        elif path=="/api/studio/skills":self._json(self.dispatcher.skill_list())
        elif path=="/api/studio/schemes":self._json(self.dispatcher.scheme_list())
        elif path=="/api/studio/tasks":self._json(self.dispatcher.task_list())
        elif path=="/api/studio/task/status":self._json(self.dispatcher.task_status())
        elif path.startswith("/api/studio/skill/"):
            try:self._json(self.dispatcher.skill_show(path.rsplit("/",1)[-1]))
            except Exception as exc:self._json({"error":str(exc)},404)
        elif path.startswith("/api/studio/scheme/"):
            try:self._json(self.dispatcher.scheme_show(path.rsplit("/",1)[-1]))
            except Exception as exc:self._json({"error":str(exc)},404)
        elif path.startswith("/api/demo/"):
            try:self._json(self.dispatcher.demo_inspect(path.rsplit("/",1)[-1]))
            except Exception as exc:self._json({"error":str(exc)},404)
        elif path=="/api/events":self._websocket(lambda:system_status(self.dispatcher))
        elif path=="/api/scene/stream":self._websocket(lambda:scene_payload(self.dispatcher))
        elif path.startswith("/api/motion/"):
            try:self._json(self.dispatcher.motion_preview(path.rsplit("/",1)[-1]))
            except Exception as exc:self._json({"error":str(exc)},409)
        else:self._json({"error":"not found"},404)

    def do_POST(self):
        path=urlparse(self.path).path
        if path=='/api/operations/task-release':
            from ares_r.webui.task_release import handle
            return handle(self,ROOT,write=True)
        try:
            if path=='/api/operations/d2-offset':
                from ares_r.webui.d2_live import post
                try:return self._json(post(self,ROOT))
                except ValueError as exc:return self._json({'error':str(exc)},409)
            if path=='/api/skills':
                from ares_r.skill_studio.api import post
                return post(self,self.dispatcher.skill_studio)
            if path=='/api/tools':
                from ares_r.teaching.api import post
                return post(self,self.dispatcher.tools)
            body=self._body()
            if path=="/api/operations/manual-jog/prepare":value=self.dispatcher.manual_jog_prepare(body)
            elif path=="/api/operations/arm-power":value=self.dispatcher.arm_power(body)
            elif path=="/api/operations/tcp":value=self.dispatcher.manual_tcp(body)
            elif path=="/api/operations/gripper":value=self.dispatcher.manual_gripper(body)
            elif path=="/api/operations/mirror":value=self.dispatcher.joint_mirror(body)
            elif path=="/api/demo-console/start":
                if body.get("transport")=="ros":
                    value=start_ros_block(ROOT, self.dispatcher, body)
                else:
                    value=self.dispatcher.demo_console_start(body)
            elif path=="/api/demo-console/stop":value=self.dispatcher.demo_console_stop()
            elif path=="/api/scene/slam-settings":value=self.dispatcher.slam_settings(body)
            elif path=="/api/demo-console/recover":value=self.dispatcher.demo_console_recover(body)
            elif path=="/api/workbench/draft":
                from ares_r.demo_workbench import task_draft
                value=task_draft(body["direction"],body["slots"],{},ROOT)
            elif path=="/api/demo/roundtrip/start":value=self.dispatcher.roundtrip_start(body)
            elif path=="/api/demo/roundtrip/settings":value=self.dispatcher.roundtrip_settings(body)
            elif path=="/api/demo/roundtrip/stop":value=self.dispatcher.roundtrip_stop(body)
            elif path=="/api/demo/roundtrip/resume":value=self.dispatcher.roundtrip_resume(body)
            elif path=="/api/demo/roundtrip/command-status":value=self.dispatcher.roundtrip_command_status(body)
            elif path=="/api/scene/scan":value=self.dispatcher.scene_scan(True,body.get("arm","right"))
            elif path=="/api/operations/update":value=self.dispatcher.operations_update(body['action'], body['body'])
            elif path=="/api/operations/select":value=self.dispatcher.berth_select(body['operation'])
            elif path=="/api/operations/detect-corner":value=self.dispatcher.berth_detect_corner()
            elif path=="/api/operations/target":value=self.dispatcher.berth_target(body['slot_id'])
            elif path=="/api/operations/offset-convert":value=self.dispatcher.operations_offset_convert(body)
            elif path=="/api/operations/telemetry":value=self.dispatcher.robot_telemetry()
            elif path=="/api/operations/jog":value=self.dispatcher.jog_plan(body)
            elif path=="/api/operations/record":value=self.dispatcher.save_trajectory(body)
            elif path=="/api/operations/base-preview":value=self.dispatcher.base_preview(body)
            elif path=="/api/operations/base-motion-control":
                if self.headers.get_content_type()!='application/json':
                    return self._json({"error":"JSON_REQUIRED"},415)
                value=self.dispatcher.base_motion_control(body)
            elif path=="/api/operations/base-move":value=self.dispatcher.base_move(body)
            elif path=="/api/operations/pick-reset-timing/start":value=self.dispatcher.start_pick_reset_timing(body)
            elif path=="/api/operations/execute":value=self.dispatcher.motion_execute(body)
            elif path=="/api/operations/stop":value=self.dispatcher.operations_stop()
            elif path=="/api/scene/invalidate":value=self.dispatcher.scene_invalidate(body.get("reason","WEBUI"))
            elif path=="/api/operations/saved-poses/prepare":value=self.dispatcher.saved_pose_prepare(body)
            elif path=="/api/operations/saved-poses/capture":value=self.dispatcher.saved_pose_capture(body)
            elif path=="/api/operations/manual-pose/prepare":value=self.dispatcher.manual_pose_prepare(body)
            elif path=="/api/operations/manual-pose/execute":value=self.dispatcher.manual_pose_execute(body)
            elif path=="/api/motion/plan":value=self.dispatcher.motion_plan(body)
            elif path=="/api/motion/plan-center":
                if body.get("arm","right")!="right":raise ValueError("center shortcut is commissioned for right arm only")
                value=self.dispatcher.motion_plan_right_center()
            elif path=="/api/motion/stop":value=self.dispatcher.motion_stop()
            elif path=="/api/task/ab/run-next":value=self.dispatcher.ab_plan_next(body["destination"])
            elif path=="/api/demo/select":value=self.dispatcher.demo_select(body["demo_id"])
            elif path=="/api/demo/prepare":value=self.dispatcher.demo_prepare(body.get("demo_id"))
            elif path=="/api/demo/stop":value=self.dispatcher.demo_stop()
            elif path=="/api/studio/scheme/clone":value=self.dispatcher.scheme_clone(body["source"],body["new_id"])
            elif path=="/api/studio/scheme/validate":value=self.dispatcher.scheme_validate(body["scheme"])
            elif path=="/api/studio/scheme/preview":value=self.dispatcher.scheme_preview(body["scheme"])
            elif path=="/api/studio/scheme/save":value=self.dispatcher.scheme_save(body["scheme"])
            elif path=="/api/studio/task/prepare":value=self.dispatcher.task_prepare(body["task_id"])
            elif path=="/api/studio/task/replay":value=self.dispatcher.task_replay(body["task_id"])
            elif path=="/api/studio/task/stop":value=self.dispatcher.task_stop()
            elif path=="/api/studio/task/run":raise RuntimeError("physical task run locked in P3.9")
            elif path=="/api/demo/execute":
                raise RuntimeError("supervised demo execution requires ART/TTY; select here, then use demo run in ART")
            elif path=="/api/art/command":value=self.dispatcher.dispatch(body["command"])
            elif path.endswith("/execute"):
                raise RuntimeError("supervised execution requires ART/TTY confirmation")
            else:return self._json({"error":"not found"},404)
            self._json(value)
        except Exception as exc:self._json({"error":"%s: %s"%(type(exc).__name__,exc)},409)

    def log_message(self, pattern, *args):
        sys.stderr.write("WEBUI "+pattern%args+"\n")


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--host",default="127.0.0.1");parser.add_argument("--port",type=int,default=8765)
    parser.add_argument("--config",default="config/system.json");args=parser.parse_args()
    backend_url=os.environ.get("ARES_R_BACKEND_URL")
    Handler.dispatcher=CanonicalBackendClient(backend_url)
    server=ThreadingHTTPServer((args.host,args.port),Handler)
    print("ARES-R scene-aware UI: http://%s:%d"%(args.host,args.port),flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()


if __name__=="__main__":main()
