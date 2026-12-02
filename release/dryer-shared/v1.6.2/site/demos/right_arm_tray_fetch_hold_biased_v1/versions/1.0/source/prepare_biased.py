"""Run the existing prepare pipeline with a B-only per-observation composition."""
from pathlib import Path
import sys,hashlib,json
root=Path(__file__).resolve().parents[2];source=root/'scripts/studies/20261022-pick-reset/prepare_pick_reset_bundle.py';text=source.read_text()
needle="json.dumps(p.get('task_tcp_offset_m_rad',[0]*6))"
if text.count(needle)!=1:raise RuntimeError('B_PREPARATION_BOUNDARY_CHANGED')
text=text.replace(needle,'json.dumps(effective_offset(p,E,O))')
text='from calibration_model import effective_offset\n'+text
namespace={'__name__':'__main__','__file__':str(source)}
exec(compile(text,str(source)+'[AA0F0-B]','exec'),namespace)
