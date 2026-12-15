"""Candidate -> fresh session -> observation -> stage report. No devices or network."""
from pathlib import Path
import tempfile
import unittest
import uuid
import numpy as np
from ares_r.teaching.workflows import FLOWS
from ares_r.teaching.session import Sessions,current
from ares_r.teaching import geometry as geo
from ares_r.teaching.replay import segments

ROOT=Path(__file__).resolve().parents[1]
A=[700,-200,1000,-90,0,-90]
B=[714,-211,1001,-90,0,-85]


class Validation(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine=Sessions(ROOT,workspace=tmp.name)
        self.s={}

    def do(self,action,**kw):
        self.s=self.engine.call(dict(id=self.s.get('id'),revision=self.s.get('revision'),
                                     request_id=uuid.uuid4().hex,action=action,**kw))
        return self.s

    def teach(self,code,mode='offline'):
        self.do('create',code=code,axis='X',mode=mode)
        if mode=='site':
            self.do('scan',onsite=True)
        else:
            self.do('bind',pose=A)
        while current(self.s):
            step=current(self.s)
            k=step['key']
            if code=='RV0P0' and k in ('pre','align','seat'):
                self.do('suggest',seat=[0]*6,lead_mm=50,rise_mm=15)
            elif k=='turn':
                self.do('suggest',angle=-90)
            elif code=='RW0P0' and k=='push_start1':
                self.do('brush',pose=[20,0,100,0,0,90])
                self.do('tip',pose=[660,-100,1000,0,0,90])
            elif code=='RW0P0' and k=='push_end1':
                self.do('tip',pose=[700,-100,1000,0,0,90])
            elif k.endswith('2'):
                self.do('suggest')
            elif step['frame'] in ('D','BODY'):
                self.do('offset',pose=[10,self.s['cursor']*5,0,0,0,0])
            self.do('confirm',confirmed=True,opening_pct=100 if k=='turn' else None)
        self.do('save',name='v1')
        return self.s

    def fork(self,code):
        parent=self.teach(code)
        self.do('trial',version=parent['versions'][0]['id'])
        self.assertNotEqual(parent['id'],self.s['id'])
        self.assertFalse(self.s['anchor'])
        self.assertFalse(self.s['targets'])
        self.assertFalse(self.s['confirmed'])
        self.do('bind',pose=B)
        self.do('confirm',confirmed=True)
        return parent

    def test_trial(self):
        for code in FLOWS:
            parent=self.fork(code)
            with self.assertRaises(ValueError):self.do('offset',pose=A)
            with self.assertRaises(ValueError):self.do('confirm',confirmed=True)
            while current(self.s):
                step=current(self.s)
                k=step['key']
                if k in self.s['targets']:
                    target=self.s['targets'][k]
                    base=parent['targets'][k]
                    expected=geo.project(B,geo.relative(A,base)) if step['frame']=='D' else base
                    np.testing.assert_allclose(geo.matrix(target),geo.matrix(expected),atol=1e-8)
                    actual=target.copy()
                    actual[0]+=1.25
                    self.do('measure',pose=actual)
                self.do('confirm',confirmed=True)
            self.assertTrue(all(r['state']=='RECORDED' for r in self.s['report']))
            self.assertAlmostEqual(max(r.get('max_mm',0) for r in self.s['report']),1.25)
            saved=self.engine.call(dict(action='get',id=parent['id']))
            self.assertEqual(parent,saved)
            self.do('revise',index=0)
            self.assertEqual(self.s['measured'],{})
            self.assertFalse(self.s['targets'])
            self.assertEqual(self.s['points'],parent['points'])

    def test_w_tip(self):
        self.teach('RW0P0')
        d=self.s['diagnostics']
        for n in ('1','2'):
            self.assertAlmostEqual(d['metrics']['第'+n+'次刷端行程']['mm'],40)
            np.testing.assert_allclose(d['tips']['push_start'+n],[660,-100,1000,0,0,90],atol=1e-8)
        self.assertEqual(self.s['points']['brush_pick2']['source'],'COPY_brush_pick1')
        self.assertEqual(self.s['points']['give']['frame'],'BODY')

    def test_v(self):
        self.teach('RV0P0')
        self.assertAlmostEqual(self.s['review']['twist_deg'],-90)
        np.testing.assert_allclose(self.s['targets']['pre'][:3],[650,-200,1015],atol=1e-8)
        np.testing.assert_allclose(self.s['targets']['align'][:3],[650,-200,1000],atol=1e-8)
        self.assertAlmostEqual(self.s['diagnostics']['metrics']['放置行程']['mm'],50)
        self.fork('RV0F0')
        for k in ('right_pre','left_pre','right_grasp','left_grasp'):
            target=self.s['targets'][k].copy()
            if k=='left_grasp':target[2]+=3
            self.do('measure',pose=target)
            self.do('confirm',confirmed=True)
        self.assertAlmostEqual(self.s['diagnostics']['metrics']['双臂配对偏差']['mm'],3)

    def test_interruption_matrix(self):
        attempts=0
        for code in FLOWS:
            self.fork(code)
            cursor=self.s['cursor']
            for row in FLOWS[code]['steps']:
                for fault in ('before','uncertain'):
                    self.do('simulate',stop=row['key'],failure=fault)
                    attempts+=1
                    sim=self.s['simulation']
                    self.assertFalse(sim['motion_sent'])
                    self.assertIsNone(sim['physical_success'])
                    last=sim['segments'][-1]
                    self.assertIn(row['key'],last['keys'])
                    self.assertEqual(last['after'],last['before'] if fault=='before' else None)
                    self.assertEqual(self.s['cursor'],cursor)
            self.do('simulate')
            sim=self.s['simulation']
            self.assertEqual(len(sim['segments']),len(segments(code)))
            self.assertEqual(sim['outcome'],'SIMULATED')
            final=sim['final']
            if code=='RV0P0':self.assertEqual(final['whole'],'INSERTED')
            if code=='RV0F0':
                self.assertEqual(final,dict(left='HALF_2',right='HALF_1'))
                self.assertEqual(len(sim['segments']),4)
            if code=='RW0P0':
                self.assertEqual(final,dict(left='EMPTY',right='EMPTY',piece1='INSERTED',
                                            piece2='INSERTED',brush='PARKED',second_ready=True))
                both=next(x for x in sim['segments'] if x['keys']==['receive'])
                self.assertEqual(both['after']['left'],both['after']['right'])
        self.assertEqual(attempts,88)

    def test_failed_read(self):
        class Observer:
            fail=False
            def scan(self,code):
                if self.fail:raise TimeoutError('scan failed')
                return dict(success=True,raw='320,0,1,1,1,2,16,0,0,0,0,0,100,0,0,0,0,0')
            def capture(self,arm):
                if self.fail:raise TimeoutError('no read')
                return dict(pose=A)
        observer=Observer()
        self.engine.observer=observer
        self.teach('RV0P0','site')
        self.do('trial',version=self.s['versions'][0]['id'])
        self.do('scan',onsite=True)
        observer.fail=True
        self.do('scan',onsite=True)
        self.assertFalse(self.s['targets'])
        observer.fail=False
        self.do('scan',onsite=True)
        self.do('confirm',confirmed=True)
        self.do('measure',onsite=True)
        self.assertTrue(self.s['measured'])
        observer.fail=True
        self.do('measure',onsite=True)
        self.assertFalse(self.s['measured'])
        with self.assertRaises(ValueError):self.do('confirm',confirmed=True)

    def test_trial_source_immutable(self):
        self.do('create',code='RV0P0')
        self.do('save')
        with self.assertRaises(ValueError):self.do('trial',version=self.s['versions'][0]['id'])
        self.fork('RV0P0')
        self.do('measure',pose=A)
        self.do('measure',pose=B)
        archive=self.engine.call(dict(action='archive',id=self.s['id']))
        self.assertEqual([x['measurement']['actual'] for x in archive['events'] if 'measurement' in x],[A,B])
        self.assertFalse(archive['motion_sent'])

    def test_examples_and_terminal(self):
        from ares_r.teaching.examples import example
        from ares_r.teaching.api import command
        for code in FLOWS:
            row=example(self.engine.call,code)
            self.assertEqual(row['mode'],'offline')
            self.assertEqual(row['simulation']['outcome'],'SIMULATED')
            trial=row['trial']
            result=command(self.engine.call,['tools','trial',trial['parent'],trial['version']])
            report=command(self.engine.call,['tools','report',result['id']])
            self.assertFalse(report['motion_sent'])
            self.assertEqual(report['trial']['version'],trial['version'])
            self.assertTrue(all(v['state']=='PENDING' for v in report['report']))

if __name__=='__main__':unittest.main()
