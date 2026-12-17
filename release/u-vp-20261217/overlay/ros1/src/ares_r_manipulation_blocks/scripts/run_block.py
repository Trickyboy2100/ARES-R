#!/usr/bin/env python3
"""Run a functional block using the catalog currently published by the robot."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import subprocess
import sys
import uuid
from urllib.request import Request, urlopen


STATUS_LABELS = {
    'DELIVERED': '已交付实机入口',
    'AVAILABLE_FOR_TEST': '实机调试入口已开',
    'PENDING_BINDING': '生产实机入口未开',
    'OFFLINE_PREPARATION': '离线流程',
}
STATION_LABELS = {
    'A': 'A 工位 · 料盘天平',
    'B': 'B 工位 · 烘干机',
    'C': 'C 工位 · 筛网天平',
    'D': 'D 工位 · 除尘收料',
    'U': 'U 工位 · 试块上料',
    'V': 'V 工位 · 抗折台',
    'W': 'W 工位 · 抗压台',
    'UTILITY': '通用操作',
}
REASON_LABELS = {
    'DMP_STATION_BINDING_PENDING': 'D 工位的泊位与执行版本待核对',
    'NO_RUNTIME_BINDING': '待接入执行器',
    'UNKNOWN_SLOT_BLOCK': '线上执行器尚未登记此功能',
    'PROFILE_REVISION_MISMATCH': '线上执行器版本与目录不一致',
}


def station_key(code):
    return 'UTILITY' if code.startswith('RAW') else code[1:2]


def station_sort(row):
    code = row['block_id']
    return station_key(code), code[4:] if code.startswith('RB') else '', code


def developer_options(code, row):
    options = ['核对工位和运行配置']
    if row['status'] == 'OFFLINE_PREPARATION':
        return '核对离线阶段和验收项'
    if code.startswith('RB'):
        options.append('ID3 视觉采样')
    if code in ('RAWU0-08', 'RAWU0-09'):
        options.append('无运动规划')
    if row['callable']:
        options.append('可从原入口启动实机')
    return ' / '.join(options)


def format_catalog(catalog, *, developer=False):
    rows = catalog['functions']
    ready = sum(row.get('callable') is True for row in rows)
    view = '开发调试目录' if developer else '生产 ROS 目录'
    lines = [f"ARES-R {view} · {catalog['production_release']}",
             f'共 {len(rows)} 项 · 允许执行完整动作 {ready} 项']
    by_status = defaultdict(list)
    for row in rows:
        by_status[row['status']].append(row)

    for status in dict.fromkeys((*STATUS_LABELS, *by_status)):
        group = by_status.get(status)
        if not group:
            continue
        lines += ['', f'{STATUS_LABELS.get(status, status)}（{len(group)} 项）']
        by_reason = defaultdict(list)
        for row in sorted(group, key=station_sort):
            reason = row.get('reason')
            by_reason[reason].append(row)
        for reason, entries in by_reason.items():
            if reason and reason != 'OFFLINE_PREPARATION_ONLY':
                lines.append('  ' + REASON_LABELS.get(reason, reason))
            by_station = defaultdict(list)
            for row in entries:
                by_station[station_key(row['block_id'])].append(row)
            for station, station_rows in by_station.items():
                if len(by_station) > 1:
                    lines.append('  ' + STATION_LABELS.get(station, station))
                for row in station_rows:
                    code = row['block_id']
                    name = row.get('name') or '名称待登记'
                    options = f'  ·  {developer_options(code, row)}' if developer else ''
                    if code in ('RD1F0','RD1P0','RD2F0','RD2P0'):
                        options+='  ·  '+('可实机 --pre 停留' if row.get('approach_callable') else
                                          '预点未开放 '+str(row.get('approach_reason','')))
                    lines.append(f'    {code:<10} {name}{options}')

    lines += ['', '实机预点停留  run_block.py 功能编号 --pre（A/B/C 取放、RU0F0～3、目录中已开放的 D 预点）']
    lines += ['', '查看单项版本和原始状态  run_block.py 功能编号 --describe']
    if developer:
        lines += ['开发检查  run_block.py --dev 功能编号 --check',
                  '烘干机采样  run_block.py --dev 功能编号 --scan',
                  '双臂无运动预览  run_block.py --dev RAWU0-08 --preview']
    else:
        lines.append('查看开发调试入口  run_block.py --dev --list')
    return '\n'.join(lines)


def developer_command(block_id, operation):
    for root in Path(__file__).resolve().parents:
        helper = root / 'scripts/ops/ros_block_dev.py'
        if (root / 'ros/current/BLOCKS.json').is_file() and helper.is_file():
            return root, [str(root / '.venv/bin/python'), str(helper), block_id, operation]
    raise RuntimeError('开发预检需要在 ARES-R 工控机上运行')


def run_developer(block_id, operation):
    root, command = developer_command(block_id, operation)
    return subprocess.call(command, cwd=root)


def request_status(request_id):
    # The physical backend binds to loopback. This lookup is for the robot host.
    data=json.dumps(dict(method='slot_lookup_request',args=[request_id])).encode()
    req=Request('http://127.0.0.1:8766/v1/call',data=data,headers={'Content-Type':'application/json'})
    with urlopen(req,timeout=5) as response:
        return json.load(response)


def main():
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument('block_id',nargs='?')
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--list',action='store_true')
    modes.add_argument('--describe',action='store_true')
    modes.add_argument('--request-status',metavar='REQUEST_ID')
    modes.add_argument('--check',action='store_true',help='developer: check the implementation and site profile')
    modes.add_argument('--scan',action='store_true',help='developer: collect a dryer ID3 detection without arm motion')
    modes.add_argument('--pre',action='store_true',help='physical approach only: stop at pregrasp/preplace, no automatic continuation')
    modes.add_argument('--preview',action='store_true',help='developer: prepare a supported plan without motion')
    parser.add_argument('--dev',action='store_true',help='show or run developer diagnostics')
    list_format=parser.add_mutually_exclusive_group()
    list_format.add_argument('--json',action='store_true',help='with --list: print the live catalog as JSON')
    list_format.add_argument('--compact',action='store_true',help='with --list: keep the original four columns')
    parser.add_argument('--request-id')
    parser.add_argument('--payload-session-id',default='')
    args=parser.parse_args()
    if (args.json or args.compact) and not args.list:
        parser.error('--json and --compact require --list')
    if (args.check or args.scan or args.preview) and not args.dev:
        parser.error('--check, --scan and --preview require --dev')
    if args.dev and not (args.list or args.describe or args.check or args.scan or args.preview):
        parser.error('--dev requires --list, --describe, --check, --scan or --preview')

    if args.request_status is not None:
        report=request_status(args.request_status)
        print(json.dumps(report,ensure_ascii=False,indent=2))
        return 0 if report.get('run_id') else 2
    if not args.block_id and not args.list:
        parser.error('provide a block ID or --list')

    import rospy
    from std_srvs.srv import Trigger

    rospy.init_node('ares_function_client',anonymous=True,disable_signals=True)
    path='/ares_r/dryer/get_catalog'
    rospy.wait_for_service(path,timeout=5)
    reply=rospy.ServiceProxy(path,Trigger)()
    if not reply.success:
        raise RuntimeError(reply.message)
    catalog=json.loads(reply.message)
    rows={row['block_id']:row for row in catalog['functions']}
    if args.list:
        if args.json:
            print(json.dumps(catalog,ensure_ascii=False,indent=2))
        elif args.compact:
            for code in sorted(rows,key=lambda code:(code.startswith('RAW'),code[1:3],code[3:])):
                row=rows[code]
                print(' '.join(filter(None,(code,row['status'],row.get('expected_profile_revision'),row.get('reason')))))
        else:
            print(format_catalog(catalog, developer=args.dev))
        return 0

    row=rows.get(args.block_id)
    if row is None:
        if args.block_id=='RD1F1':
            parser.error('D1 左列料盘取料编号为 RD1F0，请先用 --describe 核对开放范围')
        parser.error('unknown function '+args.block_id)
    if args.describe:
        print(json.dumps(row,ensure_ascii=False,indent=2))
        return 0
    if args.check or args.scan or args.preview:
        operation = 'check' if args.check else 'scan' if args.scan else 'preview'
        return run_developer(args.block_id, operation)
    target=str(row.get('target_id_or_slot_id',''))
    is_d=args.block_id in ('RD1F0','RD1P0','RD2F0','RD2P0')
    if is_d and not args.pre and not row.get('callable'):
        parser.error('D_FULL_DISABLED: '+str(row.get('reason')))
    if args.pre:
        if is_d:
            if row.get('approach_mode')!='PRE_V1' or row.get('approach_callable') is not True:
                parser.error('D_PRE_DISABLED: '+str(row.get('approach_reason','SITE_PROFILE_REQUIRED')))
        elif row.get('approach_mode')!='PRE_V1' or not row.get('callable') or args.block_id not in (
                {'RA0F0','RA0P0','RC0F0','RC0P0','RU0F0','RU0F1','RU0F2','RU0F3'} |
                {f'RB{(i-1)%3+1}{a}{i}' for a in 'FP' for i in range(1,7)}):
            parser.error('PRE_ONLY_UNSUPPORTED_OR_UNAVAILABLE')
        if args.payload_session_id:
            parser.error('PRE_ONLY_NO_SESSION_MUTATION')
        target='PRE_V1/'+target
        print('PRE_V1 · 实机预抓取开爪或持物到预放置，停在预点，无自动续跑',flush=True)
    import actionlib
    from ares_r_manipulation_blocks.msg import RunBlockAction, RunBlockGoal

    client=actionlib.SimpleActionClient('/ares_r/dryer/run_block',RunBlockAction)
    if not client.wait_for_server(rospy.Duration(5)):
        raise RuntimeError('ACTION_UNAVAILABLE')
    request_id=args.request_id or uuid.uuid4().hex
    print(json.dumps(dict(request_id=request_id,block_id=args.block_id)),flush=True)

    if args.block_id=='RV0P0':
        print('RV0P0 落点复核通过后自动松爪。承托由现场和外部程序监护。',flush=True)
    def feedback(message):
        print(json.dumps({key:getattr(message,key) for key in message.__slots__},ensure_ascii=False),flush=True)

    client.send_goal(RunBlockGoal(block_id=args.block_id,request_id=request_id,
                                 expected_profile_revision=row.get('expected_profile_revision',''),
                                 target_id_or_slot_id=target,
                                 payload_session_id=args.payload_session_id, onsite_observer_confirmed=True,
                                 prepared_environment_confirmed=True),feedback_cb=feedback)
    cancelled = False
    try:
        done=client.wait_for_result(rospy.Duration(560))
    except KeyboardInterrupt:
        cancelled = True
        client.cancel_goal()
        done=client.wait_for_result(rospy.Duration(20))
    result=client.get_result() if done else None
    if result is None:
        if not cancelled:
            client.cancel_goal()
        print(json.dumps(dict(success=False,code='TERMINAL_RESULT_UNVERIFIED',request_id=request_id)))
        return 2
    report = {key:getattr(result,key) for key in result.__slots__}
    print(json.dumps(report,ensure_ascii=False))
    if args.pre and result.success:
        end='PREGRASP_REACHED' if args.block_id[3]=='F' else 'PREPLACE_REACHED'
        if result.block_id!=args.block_id or result.code!=end or result.terminal_state!=end or result.transport_handoff_ready:
            raise RuntimeError('PRE_ONLY_RECEIPT_MISMATCH')
    return 0 if result.success else 2


if __name__=='__main__':
    try:
        sys.exit(main())
    except (RuntimeError,OSError,ValueError) as error:
        print(json.dumps(dict(success=False,code='INTERFACE_UNAVAILABLE',error=str(error)),ensure_ascii=False))
        sys.exit(2)
