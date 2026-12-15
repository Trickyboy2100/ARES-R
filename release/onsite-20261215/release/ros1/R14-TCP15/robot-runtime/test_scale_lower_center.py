"""Replay both scale stations without a ROS master or robot."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from contracts import BLOCKS, execution_alias, execution_row, resolve
from milestones import observe
from scale_lower_center import CENTER, LOWER, fetch_route, place_route, profile_for, run_workflow
from transport import run


class Fixture:
    def __init__(self, fail='', start=''):
        self.ops = []
        self.fail, self.start = fail, start

    def check_gripper_communication(self):
        self.ops.append('communication')

    def check_at(self, name):
        self.ops.append(name)
        if self.start and self.start != name:
            raise RuntimeError('SCALE_SAVED_POSE_ARRIVAL_UNVERIFIED')

    def detect(self):
        self.ops.append('scan')
        if self.fail == 'scan':
            raise RuntimeError('SCALE_EPIC_DETECTION_FAILED')
        return [[0,0,1,.7], [-1,0,0,-.2], [0,-1,0,.95], [0,0,0,1]]

    def grasp(self, pre, target):
        assert abs(pre[0,3]-target[0,3]+.055)<1e-9
        self.ops.append('grasp')

    def verify_grasp(self, name):
        self.ops.append(name)

    def lift_withdraw_return(self, grasp, back):
        assert back.tolist()==[-1,0,0]
        self.ops.append('lift_withdraw_return')

    def move_saved(self, name, speed):
        assert speed==100
        self.ops.append(name)
        if self.fail=='lift' and name==CENTER:
            raise RuntimeError('LIFT_FAILED')

    def lift_and_preplace(self,above,speed,center_arrived):
        self.move_saved(CENTER,speed)
        center_arrived()
        self.move(above,'preplace',speed)

    def retreat_and_return(self,retreat,arrived):
        self.move(retreat,'retreat',40)
        arrived()
        if self.fail=='return':
            raise RuntimeError('RETURN_FAILED')
        self.move_saved(LOWER,100)

    def move(self, target, name, speed):
        self.ops.append(name)
        if self.fail == name:
            raise RuntimeError('SCALE_TCP_ARRIVAL_UNVERIFIED')

    def release(self):
        self.ops.append('release')


def goal(row):
    return dict(request_id='test-'+row['ros_code'], block_id=row['ros_code'],
                expected_profile_revision=row['revision'], target_id_or_slot_id='0',
                payload_session_id='', onsite_observer_confirmed=True, prepared_environment_confirmed=True)


def main():
    for code,row in BLOCKS.items():
        if row['family']!='scale_v3': continue
        assert resolve(goal(row)) == row
        alias = execution_alias(row)
        assert execution_row(dict(alias=alias,demo_id=code)) == row
        with TemporaryDirectory() as path:
            out = Path(path)
            fake = Fixture()
            stream = io.StringIO()
            with redirect_stdout(stream):
                run_workflow(row, out, fake)
            assert fake.ops == ([LOWER, 'communication', 'scan', 'grasp', 'pre-withdraw', 'lift_withdraw_return', LOWER, 'lower-center']
                                if row['action']=='F' else
                                [LOWER, 'place-entry', 'scan', CENTER, 'preplace', 'descend', 'release', 'retreat', LOWER]
                                if code=='RA0P0' else
                                [LOWER, 'place-entry', CENTER, 'scan', 'preplace', 'descend', 'release', 'retreat', LOWER])
            proof = json.loads((out/'result.json').read_text())
            assert proof['success'] and proof['terminal_pose']==LOWER
            log = out/'execute.log'
            log.write_text(stream.getvalue())
            _, fields = observe(out, dict(output=str(out), demo_id=code, alias=alias), log, 0)
            assert fields['slot_events'][-1]['stage']=='LOWER_CENTER_CONFIRMED'
            assert fields['slot_events'][-1]['state']=='CONFIRMED'
            assert fields['payload_state']==proof['payload_state']

            feedback = []
            def call(method, *args):
                if method=='demo_console_start':
                    assert args[0]['alias']==alias
                    return dict(run_id='test',state='RUNNING',stage='PREFLIGHT')
                assert method=='slot_run_status'
                return dict(run_id='test',state='SUCCEEDED',result=dict(success=True,
                    terminal_state=proof['state'],payload_state=proof['payload_state']), **fields)
            result = run(goal(row), call, cancelled=lambda: False, feedback=feedback.append, sleep=lambda _:None)
            assert result['success'] and result['block_id']==code
            assert any(event['stage']=='LOWER_CENTER_CONFIRMED' for event in feedback)

            for failed in ('start', 'scan') if row['action']=='F' else ('start','scan','lift','preplace','descend','retreat','return'):
                fake = Fixture(fail=failed, start='bad' if failed=='start' else '')
                try:
                    with redirect_stdout(io.StringIO()):
                        run_workflow(row, out, fake)
                except RuntimeError:
                    failed_proof=json.loads((out/'result.json').read_text())
                    assert not failed_proof['success']
                    if failed=='start':
                        assert fake.ops == [LOWER]
                    if code=='RA0P0' and failed=='scan':
                        assert fake.ops == [LOWER,'place-entry','scan']
                    if failed in ('lift','preplace'):
                        assert 'descend' not in fake.ops and 'release' not in fake.ops
                        assert failed_proof['stage']==('LIFT_TO_CENTER' if failed=='lift' else 'PREPLACE_ABOVE_TARGET')
                    if failed in ('start','scan','descend'):
                        assert 'release' not in fake.ops and 'grasp' not in fake.ops
                    if failed=='retreat':
                        assert failed_proof['payload_state']=='RELEASED_CONFIRMED' and fake.ops[-1]=='retreat'
                    if failed=='return':
                        assert failed_proof['payload_state']=='RELEASED_CONFIRMED'
                        assert failed_proof['stage']=='RETURN_LOWER_CENTER' and fake.ops.count('release')==1
                else:
                    raise AssertionError('fault should terminate the route')
            if row['station']=='A0':
                assert profile_for(out,row)['test_reference']
                continue
            try:
                profile_for(out,row)
            except RuntimeError as error:
                assert str(error).startswith('SCALE_V3_SITE_PROFILE_REQUIRED')
            else:
                raise AssertionError('missing site profile accepted')

    fake = Fixture()
    grasp = fake.detect()
    pre, target, back = fetch_route(grasp)
    assert abs(target[0,3]-pre[0,3]-.055)<1e-9
    assert tuple(back)==(-1,0,0)
    for station, clearance in (('A0', .060), ('C0', .100)):
        above, target, retreat = place_route(grasp, station)
        assert abs(above[2,3]-target[2,3]-clearance)<1e-9
        assert (above[:2,3]==target[:2,3]).all() and (above[:3,:3]==target[:3,:3]).all()
        assert abs(target[0,3]-retreat[0,3]-.040)<1e-9
    print('PASS: four scale routes, exact origins, ROS routes/feedback, failure and release semantics')


if __name__=='__main__':
    main()
