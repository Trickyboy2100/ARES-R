"""No device or ROS access. Exercise the same session API used by Tools."""
import tempfile
import uuid
import json
from pathlib import Path
import unittest
from ares_r.teaching.session import Sessions
from ares_r.teaching import geometry as geo

ROOT=Path(__file__).resolve().parents[1]
P=[700,-200,1000,-90,0,-90]
RAW='320,0,2,2,1,2,16,0,0,0,0,0,100,0,0,0,0,0,110,0,0,0,0,90'

class Observer:
    n=0
    raw=400
    bad=False
    def scan(self,code):
        self.n+=1
        return dict(success=True,raw=RAW,request_id=str(self.n))
    def opening(self,arm):
        return dict(state='SUCCEEDED',arm=arm,actual_raw=self.raw)
    def capture(self,arm):
        if self.bad:raise ValueError('lost')
        return dict(pose=P,arm=arm)
    def snapshot(self,arm):
        return dict(arm=arm,pose=[680, *P[1:]],readbacks=[dict(actual_rad=[0]*6)])

class Collection(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.ob=Observer()
        self.engine=Sessions(ROOT,self.ob,td.name)
        self.s={}

    def do(self,action,**kw):
        self.s=self.engine.call(dict(id=self.s.get('id'),revision=self.s.get('revision'),
                                     action=action,request_id=uuid.uuid4().hex,**kw))
        return self.s
    def start(self,mode='offline'):
        self.do('create',mode=mode,code='RV0P0')
        if mode=='site':
            self.do('scan',onsite=True)
            self.do('choose',shot_rev=2,index=1)
        else:self.do('bind',pose=P)
        self.do('confirm',confirmed=True)

    def test_select_one_frame(self):
        self.do('create',mode='site',code='RV0P0')
        self.do('scan',onsite=True)
        self.assertIsNone(self.s['anchor'])
        self.assertEqual(len(self.s['shot']['options']),2)
        with self.assertRaises(ValueError):self.do('confirm',confirmed=True)
        self.do('choose',index=1,shot_rev=2)
        self.assertEqual(self.s['anchor'],geo.detect(RAW,16,self.engine.world,1))
        self.assertEqual(self.ob.n,1)
        self.do('scan',onsite=True)
        with self.assertRaises(ValueError):self.do('choose',index=1,shot_rev=2)
        self.do('choose',index=0,shot_rev=4)
        self.assertAlmostEqual(self.s['shot']['change']['mm'],10)
        self.do('confirm',confirmed=True)
        self.do('revise',index=0)
        self.assertNotIn('shot',self.s)

    def test_path_interrupt_and_finish(self):
        self.start('site')
        self.do('waypoint',onsite=True)
        self.do('pause',note='换人')
        self.do('resume')
        with self.assertRaises(ValueError):self.do('confirm',confirmed=True)
        self.do('capture',onsite=True)
        rows=self.s['samples']['pre']
        self.assertEqual(len(rows),1)
        self.assertAlmostEqual(rows[0]['line']['stroke_mm'],20)
        self.assertEqual(rows[0]['line']['frames'],2)
        self.assertEqual(self.s['points']['pre']['pose'],rows[0]['pose'])
        self.do('waypoint',onsite=True)
        self.do('abandon')
        self.do('revise',index=1)
        log=self.engine.call(dict(action='archive',id=self.s['id']))['events']
        self.assertEqual(log[-1]['old_samples']['pre'],rows)
        self.assertEqual(log[-2]['archived_path'][0]['arm'],'right')
        self.assertEqual(log[-4]['relative_path'][-1],rows[0]['pose'])
        self.assertEqual(log[-4]['body_path'][-1],P)
        self.assertEqual(len(log[-4]['waypoint_revs']),1)

    def test_empty_and_bad_read(self):
        self.start('site')
        self.do('capture',onsite=True)
        self.do('opening',onsite=True)
        self.assertEqual(self.s['readback']['pct'],40)
        self.ob.raw=65536
        self.do('opening',onsite=True)
        self.assertNotIn('readback',self.s)
        self.ob.raw=0
        self.do('opening',onsite=True)
        self.do('confirm',confirmed=True,requested_opening_pct=100,opening_pct=2)
        event=self.s['confirmed'][-1]
        self.assertEqual((event['reading']['pct'],event['opening_pct'],event['requested_opening_pct']),(0,2,100))
        self.assertNotIn('readback',self.s)

    def test_select_after_failure(self):
        self.start('site')
        self.do('capture',onsite=True)
        self.ob.bad=True
        self.do('capture',onsite=True)
        with self.assertRaises(ValueError):self.do('confirm',confirmed=True)
        self.do('select',index=0)
        self.do('confirm',confirmed=True)
        self.assertEqual(self.s['confirmed'][-1]['point_source'],'SAMPLE_1')

    def test_sparse_path_and_refit(self):
        self.start()
        for d in (0,1,80):
            self.do('waypoint',pose=[640+d,*P[1:]])
            self.do('sample',pose=[700+d,*P[1:]])
        self.assertEqual(self.s['points']['pre']['fit']['excluded'],[2])
        self.assertEqual(self.s['quality'][1]['retained'],2)
        self.assertAlmostEqual(self.s['samples']['pre'][2]['line']['start_spread_mm'],80)
        self.do('omit',index=2)
        self.do('omit',index=1)
        self.assertEqual(self.s['quality'][1]['retained'],1)
        with self.assertRaises(ValueError):self.do('omit',index=0)
        self.do('omit',index=1)
        self.assertEqual(self.s['quality'][1]['retained'],2)
        self.do('save')
        self.assertEqual(len(self.s['versions'][0]['offsets']['evidence']),12)
        self.assertEqual(len(self.s['samples']['pre']),3)

    def test_no_device_or_stale_controls(self):
        self.start()
        for action in ['capture','opening','scan','execute','set','plan']:
            with self.assertRaises(ValueError):self.do(action,onsite=True)
        self.do('waypoint',pose=P)
        with self.assertRaises(ValueError):self.do('sample',path=[P,P])
        self.assertEqual(len(self.s['path_buffer']),1)
        self.do('abandon')
        self.assertNotIn('path_buffer',self.s)

if __name__=='__main__':unittest.main()
