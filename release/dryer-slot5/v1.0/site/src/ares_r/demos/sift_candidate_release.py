"""Development-only catalog admission for a six-segment no-motion preflight."""
import hashlib
import json
from pathlib import Path

ALIAS = 'demo-3-branch-sift-graspreset-tcp3-v2'
VERSION = 'AC0F0-02_TCP3_ID10_V2.0'
FOLDER = Path('demos/right_arm_sift_pick_reset_tcp3_v2')
PINS = FOLDER/'pinned_inputs.json'
PROOF = FOLDER/'site-preflight.json'
SEGMENTS = frozenset(('pregrasp','contact','lift230','lower230','retreat','center'))


def ready(root):
    root=Path(root)
    try:
        proof=json.loads((root/PROOF).read_text())
        return (proof['candidate']==VERSION and proof['physical_motion'] is False
                and proof['mode']=='PLANNING_AND_NATIVE_VALIDATE_ONLY'
                and proof['object_id']==10 and proof['tool_id']==3
                and set(proof['validated_segments'])==SEGMENTS
                and bool(proof['scene_snapshot_id']) and bool(proof['pointcloud_sha256'])
                and hashlib.sha256((root/PINS).read_bytes()).hexdigest()==proof['inputs_sha256'])
    except (OSError, KeyError, TypeError, ValueError):
        return False


def catalog_entry(root):
    return dict(alias=ALIAS, demo_id='right_arm_sift_pick_reset_tcp3_v2',
                capability_code='AC0F0-02', strategy='sift_pick_reset',
                title='AC0F0-02 · 筛网原位抓放 · ID10 / TCP3',
                tags=['Fetch','Development','Candidate'],delivery_native_ready=False,
                delivered=False,execution_ready=ready(root),
                preparation='筛网在C0原槽，右臂空手且在全局center，底盘与左臂静止，Epic ID10可识别，现场监督和急停可用。',
                verification_note='开发候选：新鲜ID10、230 mm Native ServoJ升降、原位放回及回center。未完成当前配置实机验收。')
