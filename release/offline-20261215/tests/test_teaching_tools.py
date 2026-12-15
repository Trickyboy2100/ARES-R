"""Tools regression suite. No controllers, SDK, Epic server, or ROS graph."""
from pathlib import Path
import tempfile
import unittest
import uuid
import json
import shutil
import threading
import concurrent.futures
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from ares_r.teaching import geometry as geo
from ares_r.teaching.workflows import FLOWS
from ares_r.teaching.session import Sessions,current
from ares_r.teaching.api import command

ROOT=Path(__file__).resolve().parents[1]
P=[700,-200,1000,-90,0,-90]
RAW='320,0,1,1,1,2,16,0,0,0,0,0,100,0,0,0,0,0'


class Fake:
    def scan(self,epic_id):
        return dict(raw=RAW,success=True)
    def capture(self,arm):
        return dict(pose=P,center_distances={'center':dict(mm=1,deg=1)})
    def plan(self,arm,point):
        return dict(motion_sent=False,goal=point)


class Tools(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        (self.root/'config').mkdir()
        shutil.copyfile(ROOT/'config/robot_world.json',self.root/'config/robot_world.json')
        self.engine=Sessions(self.root)
        self.s={}

    def do(self,action,**kw):
        req=dict(action=action,id=self.s.get('id'),revision=self.s.get('revision'),request_id=uuid.uuid4().hex)
        req.update(kw)
        self.s=self.engine.call(req)
        return self.s

    def start(self):
        self.do('create',code='RV0P0')
        self.do('bind',pose=P)
        self.do('confirm',confirmed=True)

    def test_three_workflows(self):
        for code in FLOWS:
            self.do('create',code=code)
            self.do('bind',pose=P)
            while current(self.s):
                step=current(self.s)
                if step['frame'] in ('BODY','D'):
                    self.do('sample',pose=P)
                self.do('confirm',confirmed=True)
            self.assertEqual(self.s['state'],'COMPLETE')
            self.do('save',name='v1')
            session=self.s
            v=session['versions'][0]
            self.assertTrue(v['reference']['complete'])
            self.assertFalse(v['execution_bound'])
            self.assertEqual(len(session['confirmed']),len(FLOWS[code]['steps']))
            self.assertTrue(all(c['state']=='OPERATOR_RECORDED' for c in session['confirmed']))
            self.do('revise',index=0)
            self.assertFalse(self.s['points'])
            restored=self.engine.call(dict(action='preview',id=session['id'],version=v['id'],pose=P))
            for k,point in restored['targets'].items():
                np.testing.assert_allclose(geo.matrix(point),geo.matrix(P),atol=1e-8)
            self.assertTrue(self.engine.call(dict(action='archive',id=session['id']))['events'][-1]['old_confirmed'])

    def test_r14_stages(self):
        path=ROOT/'tests/fixtures/stages.json'
        reference=json.loads(path.read_text())
        for code,f in FLOWS.items():
            contract=next(x for x in reference['offline_preparation'] if x['block_id']==code)
            self.assertEqual(contract['epic_id'],f['epic'])
            self.assertEqual([x['stage'] for x in contract['stage_contract']],
                             list(dict.fromkeys(t['stage'] for t in f['steps'])))

    def test_journal(self):
        self.start()
        self.do('sample',path=[P,[710,-200,1000,-90,0,-90]])
        self.do('pause',note='停止记录')
        with self.assertRaises(ValueError):self.do('confirm',confirmed=True)
        self.engine=Sessions(self.root)
        self.do('resume')
        self.do('revise',index=1)
        self.assertFalse(self.s['samples'])
        log=self.engine.call(dict(action='archive',id=self.s['id']))['events']
        self.assertEqual(log[3]['body_path'][0],P)
        self.assertAlmostEqual(log[3]['sample']['line']['stroke_mm'],10)

    def test_parallel_duplicates(self):
        self.start()
        args=dict(id=self.s['id'],action='sample',revision=self.s['revision'],pose=P,request_id='same')
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            rows=list(pool.map(self.engine.call,[args]*4))
        self.assertEqual([len(r['samples']['pre']) for r in rows],[1]*4)
        with self.assertRaises(ValueError):self.engine.call(dict(args,note='changed'))
        with self.assertRaises(ValueError):self.engine.call(dict(args,request_id='stale'))

    def test_fit(self):
        fit=geo.fit([[0,0,0,0,0,179],[.2,0,0,0,0,-179],[50,0,0,0,0,50]])
        self.assertEqual(fit['excluded'],[2])
        self.assertAlmostEqual(abs(fit['pose'][5]),180)
        self.start()
        for x in [0,1,99]:self.do('sample',pose=[x,0,0,0,0,0])
        self.do('select',index=2)
        self.assertAlmostEqual(self.s['targets']['pre'][0],99)
        self.do('select')
        self.assertAlmostEqual(self.s['targets']['pre'][0],.5)
        with self.assertRaises(ValueError):self.do('sample',pose=[0]*5+[float('nan')])

    def test_normalize(self):
        self.start()
        while current(self.s)['key']!='push_end':
            if current(self.s)['frame']=='D':self.do('sample',pose=P)
            self.do('confirm',confirmed=True)
        self.do('sample',pose=[750,-198,1003,-90,0,-91])
        self.do('straighten')
        np.testing.assert_allclose(self.s['targets']['push_end'],[750,-200,1000,-90,0,-90],atol=1e-9)
        self.assertEqual(len(self.s['samples']['push_end']),1)

    def test_detection(self):
        self.do('create',code='RV0P0')
        self.do('bind',raw=RAW)
        self.assertIsNotNone(self.s['anchor'])
        for raw in ['000,3020',RAW.replace(',16,',',17,'),RAW.replace('320,0','320,1'),
                    RAW.replace('320,0,1,1','320,0,2,2')+',0,0,0,0,0,0']:
            self.do('bind',raw=raw)
            self.assertIsNone(self.s['anchor'])
            with self.assertRaises(ValueError):self.do('confirm',confirmed=True)

    def test_rigid_rebase(self):
        rng=np.random.default_rng(42)
        for _ in range(100):
            a,p,b=[rng.uniform(-180,180,6).tolist() for i in range(3)]
            result=geo.project(b,geo.relative(a,p))
            np.testing.assert_allclose(geo.matrix(result),geo.matrix(b)@np.linalg.inv(geo.matrix(a))@geo.matrix(p),atol=1e-8)
        m=geo.project(P,[0,0,0,0,0,20])
        stats=geo.review('RV0P0',dict(seat=m),'X')
        self.assertAlmostEqual(abs(stats['length_tilt_deg']),20)
        self.assertAlmostEqual(stats['forward_tilt_deg'],0)

    def test_observer(self):
        self.engine=Sessions(self.root,Fake())
        self.do('create',code='RV0P0',mode='site')
        with self.assertRaises(ValueError):self.do('bind',pose=P)
        self.do('scan',onsite=True)
        self.do('confirm',confirmed=True)
        with self.assertRaises(ValueError):self.do('sample',pose=P)
        self.do('capture',onsite=True)
        self.assertIn('center',self.s['samples']['pre'][0]['near'])
        with self.assertRaises(ValueError):self.do('plan',onsite=True,anchor_revision=0)
        self.do('plan',onsite=True,anchor_revision=self.s['anchor_revision'])
        self.assertFalse(self.s['plans']['pre']['motion_sent'])
        self.do('offset',pose=P)
        self.assertFalse(self.s['plans'])
        for op in ['execute','gripper','base_move','motion_execute','auto_recover']:
            with self.assertRaises(ValueError):self.do(op)

    def test_terminal(self):
        row=command(self.engine.call,['tools','RV0P0-Teach'])
        self.assertEqual(command(self.engine.call,['tools','get',row['id']])['mode'],'offline')

    def test_epic_site_frame_without_socket(self):
        from ares_r.teaching.site import Site
        from ares_r.adapters.epic import EpicClient
        profile=dict(arm='right',purpose='pick',command='320,2,1,1,1,0',camera_id=1,
                     space_id=2,object_id=1,output_frame='right_arm_base_candidate',
                     translation_unit='mm',rotation_unit='deg',orientation_convention='ZYX',
                     approach_axis='+z',tool_revision='test',calibration_revision='fixture')
        cfg=dict(host='offline.invalid',port=5700,task_profiles=dict(right_pick=profile),
                 default_pick_profile='right_pick',default_place_profile='right_pick')
        (self.root/'config/system.json').write_text(json.dumps(dict(epic=cfg)))
        console=SimpleNamespace(lock=threading.RLock(),active=lambda:False)
        fake=SimpleNamespace(root=self.root,roundtrip=SimpleNamespace(check_physical_access=lambda _:None),
                             physical_status=lambda:None,_console=lambda:console,_physical_guard=threading.Lock(),
                             _physical_process=None,_base_running=False)
        self.engine=Sessions(self.root,Site(fake))
        self.do('create',code='RV0P0',mode='site')
        with patch.object(EpicClient,'_exchange',return_value=RAW) as exchange:
            self.do('scan',onsite=True)
            exchange.assert_called_once_with('320,2,16,1,1,0')
        self.assertEqual(self.s['detection']['frame'],'right_arm_base_candidate')
        with patch.object(EpicClient,'_exchange',return_value='000,3020'):
            self.do('scan',onsite=True)
        self.assertIsNone(self.s['anchor'])
        self.assertTrue(self.s['issue'])

    def test_pause_after_release(self):
        self.start()
        while current(self.s)['key']!='clear':
            if current(self.s)['frame']=='D':self.do('sample',pose=P)
            self.do('confirm',confirmed=True)
        self.do('pause',note='松爪后暂停')
        self.assertIn('已有松爪',self.s['interruption']['hint'])
        self.do('resume')
        self.assertEqual(current(self.s)['key'],'clear')

if __name__=='__main__':unittest.main()
