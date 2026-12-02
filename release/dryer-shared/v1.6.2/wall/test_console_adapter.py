"""No controller, network, subprocess or robot motion. Test the adapter boundary."""
import json, tempfile, threading, unittest
from pathlib import Path
from types import SimpleNamespace
import console_adapter as a

class FakeBase:
    def __init__(self, root, outcome):
        self.root=Path(root);self.outcome=outcome;self.job={'output':str(root),'strategy':a.STRATEGY};self.child=None
        self.lock=threading.RLock();self.cancel=threading.Event();self.token='owned';self.thread=None;self.stops=0
        self.backend=SimpleNamespace(operations_stop=self.stop,physical_status=lambda:{'state':'IDLE'})
    def stop(self):self.stops+=1
    def request_stop(self):self.cancel.set()
    def update(self,**v):self.job.update(v)
    def event(self,*v):pass
    def catalog(self):return {'demos':[{'alias':'old'}]}
    def start(self,b):return b
    def _run(self,s):self.job['legacy_called']=True
    def command(self,args,name,**kwargs):
        assert '--execute' in args
        assert kwargs['env_extra']['ARES_DRYER_RUN_OUTPUT']==str(self.root/'business')
        assert '--slot' in args and '--action' in args
        self.args=args
        out=self.root/'business';out.mkdir()
        self.job['stage']='OPEN_PREGRASP_ADVANCE_CLOSE'
        if self.outcome=='fault':
            (self.root/'dryer.log').write_text('CONTROLLER_NOT_HEALTHY errcode=983072')
            (out/'result.json').write_text(json.dumps({'error':'errcode=983072','stage':'OPEN_PREGRASP_ADVANCE_CLOSE'}))
            raise RuntimeError('failed')
        if self.outcome=='stop':raise RuntimeError('STOP_REQUESTED')
        if self.outcome=='missing':return
        action=args[args.index('--action')+1]; slot=int(args[args.index('--slot')+1])
        row=next(r for r in a.BLOCKS if r['slot']==slot and r['action']==action)
        (out/'result.json').write_text(json.dumps({'function':row['native_code'],'state':'HOLD_LOWER_CENTER' if action=='F' else 'COMPLETED'}))

class Tests(unittest.TestCase):
    def test_all_twelve_native_runs_and_terminal_results(self):
        for row in a.BLOCKS:
            with tempfile.TemporaryDirectory() as d:
                c=a.install(FakeBase)(d,'ok');c._run_and_finalize(a.definition(row))
                self.assertEqual(c.job['state'],'SUCCEEDED');self.assertIsNone(c.token)
                self.assertEqual(c.stops,0)
    def test_failure_stop_missing_proof(self):
        for outcome,state in [('fault','FAULT'),('stop','STOPPED'),('missing','FAULT')]:
            with tempfile.TemporaryDirectory() as d:
                c=a.install(FakeBase)(d,outcome);c._run_and_finalize(a.definition(a.BLOCKS[0]))
                self.assertEqual(c.job['state'],state);self.assertEqual(c.stops,1)
                if outcome=='fault':
                    self.assertEqual(c.job['failure_diagnostics']['code'],'JAKA_983072')
                    self.assertEqual(c.job['failure_diagnostics']['phase'],'OPEN_PREGRASP_ADVANCE_CLOSE')
    def test_partial_line_and_legacy(self):
        with tempfile.TemporaryDirectory() as d:
            c=a.install(FakeBase)(d,'ok');p=Path(d)/'log';p.write_text('{"progress":"START","stage":"SCAN_ID3"}')
            self.assertEqual(c._tail_progress(p,0),0)
            p.write_text(p.read_text()+'\n');self.assertGreater(c._tail_progress(p,0),0)
            self.assertEqual(c.job['stage'],'SCAN_ID3')
            c._run({'strategy':'old'});self.assertTrue(c.job['legacy_called'])
            with self.assertRaises(RuntimeError):c.start({'alias':'function-AB2F5-v1.0'})
    def test_catalog_truthful(self):
        with tempfile.TemporaryDirectory() as d:
            entries=a.install(FakeBase)(d,'ok').catalog()['demos'][1:]
            self.assertEqual(len(entries),12)
            self.assertEqual(len({x['alias'] for x in entries}),12)
            for x in entries:
                self.assertTrue(x['delivery_native_ready']);self.assertFalse(x['delivery_ros_ready']);self.assertNotIn('Golden',x['tags'])
    def test_real_failure_segment(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);business=root/'business';business.mkdir();pid='a'*32
            (business/'pick-sequence-plan.json').write_text(json.dumps({'plan_id':pid}))
            p=root/'worklog/evidence/manual-pose'/pid/'execute/segment-2-execute';p.mkdir(parents=True)
            (p/'movel-native.jsonl').write_text('{"event":"dispatch"}\n')
            r=a.sequence_detail(root,business,'AB1F4');self.assertEqual(r['stage'],'ADVANCE_GRASP');self.assertTrue(r['segment_motion_dispatched']);self.assertFalse(r['segment_arrival_confirmed'])

if __name__=='__main__':unittest.main()
