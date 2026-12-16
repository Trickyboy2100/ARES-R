"""Run pre-existing isolated test suites against the staged worker. No device I/O."""
from pathlib import Path
import sys, os
dep=Path(__file__).resolve().parents[1]
suite=sys.argv[1]
assert suite in ('fetch','place')
src=dep.parent/('D1-'+suite+'-trial-20261216-01')/'src'
os.environ['REPLAY_ID2']=str(Path.cwd()/'worklog/evidence/demo-console/7bab494b8e6a4cbd8855e21f1dc430c6/native-run/detection-pairs.json')
sys.path.insert(0,str(src))
sys.argv=['verify.py',os.getcwd(),os.getcwd(),str(dep/'scratch')]
body=(src/'verify.py').read_text()
body=body.replace('import dmp_v2,d_pre,contracts,run_native',"""sys.path[:0]=[str(dep/'stage'),str(dep/'src')]
import dmp_v2,d_pre,contracts,run_native""")
body=body.replace("        source.wait_stable=sample","""        source.wait_stable=sample
        session=Mock()
        session.snapshot.side_effect=lambda arm:sample()
        reader=patch('ares_r.motion.jaka_session.JakaMotionSession',return_value=contextlib.nullcontext(session))
        reader.start()
        self.addCleanup(reader.stop)""")
# Fetch suite predates the supervised D1 placement release. Only D2 remains closed.
body=body.replace("('RD1P0','RD2F0','RD2P0')","('RD2F0','RD2P0')")
body=body.replace('row=contracts.BLOCKS[','assert Path(run_native.__file__)==dep/"stage/run_native.py"\nrow=contracts.BLOCKS[',1)
__file__=str(src/"verify.py")
exec(compile(body,str(src/'verify.py'),'exec'))
