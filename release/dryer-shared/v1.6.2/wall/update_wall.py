"""Update only the twelve dryer cards; keep all other cards unchanged."""
import argparse,json
from pathlib import Path
from console_adapter import BLOCKS,definition,VERSION
p=argparse.ArgumentParser();p.add_argument('source',type=Path);p.add_argument('output',type=Path);a=p.parse_args()
v=json.loads(a.source.read_text()); rows={r['native_code']:r for r in BLOCKS}
for item in v['entries']:
 row=rows.pop(item.get('native_code'),None)
 if row is None:continue
 spec=definition(row)
 item.update(launch_alias=spec['alias'],native_status=spec['verification_note'],
  launch_note='原生一键入口已接入，当前版本V'+VERSION+'；各泊位实机验收范围见说明。',
  delivery_native_ready=True,delivery_ros_ready=False,ros_launch_alias='',
  ros_status='ROS旧接口保留，当前共用版本尚未完成ROS实机验收',
  current_parameter_revision='DRYER_SHARED_V1.6.1 + CONSOLE_V1.6.2',
  tags=spec['tags'],hidden=False,hidden_capability=False,epic_config=3,
  milestones=[{'label':'原生入口','state':'done'},{'label':'逐泊位当前版本验收','state':'pending'},{'label':'ROS交付','state':'pending'}])
 item['summary']='识别 → 预抓取55mm → 前伸闭爪 → 抬升70mm/后撤100mm → lower_center持物' if row['action']=='F' else 'lower_center → 识别 → 预放置 → 下降70mm → 松爪 → 后撤55mm → lower_center'
 if row['slot'] in (1,4):item['summary']+='；左列斜向避让与转向'
 elif row['slot'] in (2,3) and row['action']=='P':item['summary']+='；上层先到后撤100mm让位点'
if rows:raise ValueError('MISSING_DRYER_CARDS: '+str(sorted(rows)))
v['revision']=v.get('revision','')+'+DRYER_NATIVE_V'+VERSION
with a.output.open('x') as f:json.dump(v,f,ensure_ascii=False,indent=2);f.write('\n')
