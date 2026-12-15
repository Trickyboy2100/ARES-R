"""Both U variants, stage breaks, handoffs, re-detection, stale batches. No hardware."""
import tempfile,unittest,uuid
from pathlib import Path
import numpy as np
from ares_r.teaching.workflows import ALL
from ares_r.teaching import geometry as geo,line
from ares_r.teaching.session import Sessions,current
from ares_r.teaching.replay import simulate
from ares_r.teaching.api import command

ROOT=Path(__file__).resolve().parents[1]
P=[750,-200,950,0,135,0]
Q=[730,-195,930,0,135,15]
def raw(count,duplicates=False,objects=None):
    fields=[320,0,count,objects if objects is not None else count,1,2,14,0,0,0,0,0]
    for i in range(count):
        fields.extend([410,-390 if duplicates else -390+i*75,-380,180,0,40])
    return ','.join(map(str,fields))

class Observer:
    def scan(self,code):return dict(success=True,request_id='same',raw=raw(1).replace(',14,',','+str(code)+','))
    def opening(self,arm):
        if arm=='left':raise TimeoutError('no read')
        return dict(state='SUCCEEDED',arm=arm,actual_raw=220)

class Batch(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.engine=Sessions(ROOT,Observer(),workspace=td.name)
        self.s={}

    def do(self,action,**kw):
        self.s=self.engine.call(dict(id=self.s.get('id'),revision=self.s.get('revision'),
            action=action,request_id=uuid.uuid4().hex,**kw))
        return self.s

    def begin(self,code):
        self.do('create',code=code,batch='specimen 1')
        self.bind(code)
    def bind(self,code):
        if code==line.U[1]:
            self.do('bind',raw=raw(3),expected_count=3,slot='U1 upper')
            self.do('choose',shot_rev=self.s['shot']['rev'],index=1)
        else:self.do('bind',pose=P)
    def step(self):
        step=current(self.s)
        if step['frame'] in ('D','BODY'):
            if self.s['line'].get('reference'):self.do('suggest')
            else:self.do('sample',pose=P)
        self.do('confirm',confirmed=True)

    def test_u_geometry(self):
        for code in line.U:
            self.begin(code)
            while current(self.s):self.step()
            self.assertEqual(self.s['line']['expected']['right'],'整块')
            if code==line.U[0]:
                self.assertTrue(self.s['line']['approach']['compatible'])
                np.testing.assert_allclose(self.s['points']['u_pre']['pose'][:3],[0,0,-55],atol=1e-8)
            else:self.assertEqual(self.s['line']['remaining_hint'],2)
            np.testing.assert_allclose(self.s['line']['lift']['delta'],[0,0,5 if code==line.U[0] else 15],atol=1e-8)
            self.do('save')
            self.do('trial',version=self.s['versions'][0]['id'])
            self.bind(code)
            self.do('simulate')
            self.assertEqual(self.s['simulation']['final']['right'],'WHOLE')
        self.assertFalse(line.approach([0,0,0,180,0,0])['compatible'])

    def test_quantity(self):
        self.do('create',code=line.U[1])
        for i in (3,2,1):
            self.do('bind',raw=raw(i),expected_count=i,slot='U1')
            self.assertEqual(len(self.s['shot']['options']),i)
            self.assertEqual(self.s['anchor'] is None,i>1)
        for text in [raw(3,True),raw(3,objects=1),raw(2),raw(3).replace(',14,',',12,')]:
            self.do('bind',raw=text,expected_count=3,slot='U1')
            self.assertTrue(self.s['issue'])
            self.assertIsNone(self.s['anchor'])
            self.assertNotIn('shot',self.s)

    def test_tilted_rescan(self):
        self.begin('RU0F0')
        while current(self.s):self.step()
        self.do('save')
        self.do('trial',version=self.s['versions'][0]['id'])
        self.do('bind',pose=[710,-205,950,0,145,5])
        points=self.s['targets']
        np.testing.assert_allclose(np.subtract(points['u_lift'],points['u_grasp']),[0,0,5,0,0,0])
        self.do('bind',pose=[710,-205,950,0,180,0])
        self.do('simulate')
        sim=self.s['simulation']
        self.assertEqual(sim['outcome'],'INTERRUPTED')
        self.assertEqual(len(sim['segments']),1)
        self.assertNotIn('final',sim)
        self.assertEqual(command(self.engine.call,['tools','line_review',self.s['id']])['review'][0]['cursor'],0)

    def test_roll_and_mixed_readings(self):
        for axis in 'XYZ':
            step=[0]*6
            step['XYZ'.index(axis)+3]=-3
            twist=line.twist_summary(P,[P,geo.project(P,step)],axis)
            self.assertAlmostEqual(twist['max_deg'],3)
            self.assertEqual(twist['ambiguous'],0)
        twist=line.twist_summary(P,[geo.project(P,[0,0,0,180,0,0])],'Z')
        self.assertIsNone(twist['max_deg'])
        self.assertEqual(twist['ambiguous'],1)
        self.begin('RV0F0')
        for i in range(3):self.step()
        self.s['pair']={'left':None,'right':dict(raw=0,pct=0)}
        self.assertIn('排查空抓',''.join(line.details(self.s,{})['alerts']))

    def test_second_scan_retry(self):
        self.begin('RW0P0')
        while current(self.s)['key']!='ready':self.step()
        orig=self.s['targets']['seat1']
        self.do('bind',raw='bad response')
        self.assertIsNone(self.s['anchor'])
        self.assertEqual(self.s['targets']['seat1'],orig)
        with self.assertRaises(ValueError):self.do('confirm',confirmed=True)
        self.do('bind',pose=Q)
        self.assertEqual(self.s['targets']['seat1'],orig)
        self.step()
        self.do('suggest')
        self.assertEqual(self.s['points']['pre1']['pose'],self.s['points']['pre2']['pose'])
        self.assertGreater(geo.distance(self.s['targets']['pre1'],self.s['targets']['pre2'])['mm'],1)

    def test_linked_chains(self):
        for u in line.U:
            self.begin(u)
            ids=[]
            for code in (u,'RV0P0','RV0F0','RW0P0'):
                self.assertEqual(self.s['code'],code)
                ids.append(self.s['id'])
                self.assertEqual(self.s['batch'],'specimen 1')
                if code!=u:
                    self.assertFalse(self.s['anchor'])
                    self.assertFalse(self.s['points'])
                    self.bind(code)
                while current(self.s):
                    if current(self.s)['key']=='ready':
                        first=self.s['targets']['seat1']
                        self.do('bind',pose=Q)
                        self.assertEqual(self.s['targets']['seat1'],first)
                    self.step()
                    if self.s['confirmed'][-1]['key']=='right_grasp':
                        self.assertEqual(self.s['line']['expected'],dict(left='空手',right='第一半块'))
                    if self.s['confirmed'][-1]['key']=='receive':
                        self.assertEqual(self.s['line']['expected'],dict(left='第二半块',right='第二半块'))
                if code!='RW0P0':
                    with self.assertRaises(ValueError):self.do('handoff')
                    self.do('handoff',confirmed=True)
            out=self.engine.call(dict(id=ids[1],action='line_archive'))
            check=self.engine.call(dict(id=ids[2],action='line_review'))
            self.assertEqual(check['review'],out['review'])
            self.assertNotIn('stations',check)
            self.assertTrue(out['recording_complete'])
            self.assertEqual([x['session']['id'] for x in out['stations']],ids)
            self.assertIsNone(out['physical_success'])
            self.assertEqual(self.s['line']['expected'],dict(left='空手',right='空手'))
            self.do('revise',index=13)
            self.assertEqual(self.s['anchor'],P)
            self.assertNotIn('first_scan',self.s)
            self.assertFalse(self.engine.call(dict(id=ids[0],action='line_archive'))['recording_complete'])

    def test_all_interruptions(self):
        total=0
        for code,flow in ALL.items():
            self.begin(code)
            for step in flow['steps']:
                self.assertEqual(current(self.s)['key'],step['key'])
                for when in ('before','unknown','after'):
                    idx=self.s['cursor']
                    self.do('incident',left='不确定',right='不确定',when=when,note='检查')
                    self.assertEqual(self.s['state'],'PAUSED')
                    with self.assertRaises(ValueError):self.do('resume')
                    self.do('resume',checked=True)
                    self.assertEqual(self.s['cursor'],idx)
                    self.assertFalse(self.s['motion_sent'])
                    total+=1
                self.step()
            self.do('save')
            self.do('trial',version=self.s['versions'][0]['id'])
            self.bind(code)
            for step in flow['steps']:
                for fault in ('before','uncertain'):
                    report=simulate(self.s,self.s['targets'],step['key'],fault)
                    self.assertFalse(report['motion_sent'])
                    self.assertEqual(report['outcome'],'INTERRUPTED')
                    self.assertTrue(report['recovery'])
        self.assertEqual(total,180)

    def test_partial_pair(self):
        self.do('create',code='RV0F0',mode='site')
        self.do('scan',onsite=True)
        self.do('confirm',confirmed=True)
        self.do('pair',onsite=True)
        self.assertEqual(self.s['pair']['right']['pct'],22)
        self.assertIsNone(self.s['pair']['left'])
        self.assertTrue(self.s['issue'])
        self.do('pause')
        self.assertNotIn('pair',self.s)

    def test_stale(self):
        self.do('create',code='RU0F0',mode='site')
        self.do('scan',onsite=True)
        self.assertIsNotNone(self.s['anchor'])
        self.do('scan',onsite=True)
        self.assertIsNone(self.s['anchor'])
        self.assertNotIn('shot',self.s)
        self.assertIn('旧请求',self.s['issue'])

    def test_art(self):
        for code in line.U:
            result=command(self.engine.call,['tools',code])
            self.assertEqual(result['mode'],'offline')
            self.assertFalse(result['motion_sent'])
        self.assertEqual(len(self.engine.call(dict(action='list'))['flows']),5)

if __name__=='__main__':unittest.main()
