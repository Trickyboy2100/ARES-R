"""Explicit operator observations only. No robot, gripper or base command sender."""
import json
import time
from contextlib import contextmanager
from pathlib import Path

from . import geometry as geo


class Site:
    def __init__(self, backend):
        self.backend = backend
        self.root = Path(backend.root)

    @contextmanager
    def idle(self):
        backend = self.backend
        backend.roundtrip.check_physical_access({})
        backend.physical_status()
        console = backend._console()
        with console.lock, backend._physical_guard:
            if console.active() or backend._base_running or backend._physical_process is not None:
                raise RuntimeError('现场已有任务，请等待其结束')
            yield

    def scan(self, epic_id):
        from ares_r.adapters.epic import EpicClient
        if epic_id not in (12,14,16,17,18):
            raise ValueError('不支持该检测编号')
        config=json.loads((self.root/'config/system.json').read_text())['epic']
        config['detection_max_attempts']=1
        command='320,2,%d,1,1,0' % epic_id
        config['task_profiles']['right_pick'].update(object_id=epic_id,command=command)
        with self.idle():
            client=EpicClient(config)
            try:
                profile=client.profiles['right_pick']
                if (profile.output_frame not in ('right_base','right_arm_base_candidate') or
                        (profile.command,profile.arm,profile.translation_unit,profile.rotation_unit,
                         profile.orientation_convention)!=(command,'right','mm','deg','ZYX')):
                    raise ValueError('视觉命令、单位或输出坐标系不匹配')
                result=client._detect_profile('right_pick','tools')
                return dict(raw=result.raw_response,request_id=result.request_id,
                            success=result.success,error=result.error,command=command,
                            frame=profile.output_frame,calibration=profile.calibration_revision,time=time.time())
            finally:
                client.close()

    def opening(self, arm):
        return self.backend.manual_gripper(dict(operation='read', arm=arm))

    def snapshot(self, arm):
        # A trace sample is never treated as evidence of arrival.
        return self.capture(arm, stationary=False)

    def capture(self, arm, stationary=True):
        from ares_r.motion.controller_read_lease import controller_read_lease
        from ares_r.motion.tcp_profile import load_site_tcp, xyz_rpy_matrix
        with self.idle(), controller_read_lease('/tmp/ares-r-'+arm+'-servo.lock'):
            profile=load_site_tcp(self.root)
            a=profile.read(self.root,[arm])[arm]
            b=profile.read(self.root,[arm])[arm] if stationary else a
            drift=geo.distance(a['tcp_mm_rad'][:3]+[0]*3,b['tcp_mm_rad'][:3]+[0]*3)['mm']
            if stationary and (b['captured_at_unix']<=a['captured_at_unix'] or drift>0.5):
                raise ValueError('末端位置仍有变化，请停稳后重新读取')
            if stationary and (max(abs(x-y) for x,y in zip(a['actual_rad'],b['actual_rad']))>.001
                    or not b.get('in_position',True) or not a.get('in_position',True)):
                raise ValueError('请松开 Free，待机械臂停稳后记录')
            world=json.loads((self.root/'config/robot_world.json').read_text())
            tcp=xyz_rpy_matrix(b['tcp_mm_rad'],mm=True)
            tcp[:3,3] *= 1000
            point=geo.pose(geo.mount(world,arm) @ tcp)
            result=dict(arm=arm,pose=point,tcp_revision=profile.revision,readbacks=[a,b])
            if not stationary:
                return dict(result,readbacks=[b])
            result['stability']=dict(drift_mm=drift,span_s=b['captured_at_unix']-a['captured_at_unix'],
                                     joint_rad=max(abs(x-y) for x,y in zip(a['actual_rad'],b['actual_rad'])))
            saved=self.root/'config/manual_saved_poses.json'
            if saved.is_file():
                poses=json.loads(saved.read_text())['poses']
                near={}
                for name in ('center','lower_center'):
                    row=poses.get(arm+'/'+name)
                    if row and row.get('tool_mm_rad') and row.get('T_body_tcp'):
                        matrix=profile.tool(arm).rebase_saved_pose(row['T_body_tcp'],row['tool_mm_rad'])
                        matrix[:3,3]*=1000
                        near[name]=geo.distance(point,geo.pose(matrix))
                result['center_distances']=near
            return result

    def plan(self, arm, point):
        # Use the existing backend's prepare-only path. Never expose an execution token.
        from ares_r.motion.tcp_profile import load_site_tcp, xyz_rpy_matrix
        result=self.backend.manual_pose_prepare(dict(arm=arm,pose=point,frame='BODY',
            translation_unit='mm',rotation_unit='deg',control_mode='JAKA_MOVEL',
            environment_avoidance='ON'))
        evidence=self.root/'worklog/evidence/manual-pose'/result['plan_id']/'prepare/prepared.json'
        prepared=json.loads(evidence.read_text())
        m=prepared['manifest']
        if m['arm']!=arm or result['manifest_hash']!=prepared['manifest_hash']:
            raise ValueError('预规划回执不一致')
        load_site_tcp(self.root).tool(arm).require(dict(m['observation']['arms'][arm],
                                                       controller_ip=m['controller_ip']))
        target=xyz_rpy_matrix(m['target_body_m_rad'])
        target[:3,3]*=1000
        residual=geo.distance(geo.pose(target),point)
        if residual['mm']>0.001 or residual['deg']>0.001:
            raise ValueError('规划目标与示教点不一致')
        return dict(goal_joints_rad=result['goal_joints_rad'],kind=result['preview_kind'],
                    body_m_rad=result['target_body_m_rad'],at=time.time(),motion_sent=False)

