"""Shared failure representation and offline replay for dryer fetch/place."""
import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re


@dataclass(frozen=True)
class Failure:
    state: str
    code: str
    message: str
    stage: str | None = None
    http_status: int | None = None
    log_path: str | None = None

    def as_dict(self):
        return asdict(self)


def classify(detail, *, stage=None, http_status=None, log_path=None,
             operator_stopped=False):
    """Classify explicit evidence. Transport and stage stay separate from cause."""
    detail = detail.replace(r"\n", "\n")
    id12_failure = re.search(r'(?m)^(?:RuntimeError: )?U0_ID12_DETECTION_FAILED:[ \t]*(\S[^\r\n]*)', detail)
    if id12_failure and not operator_stopped:
        error = id12_failure[1]
        return Failure('FAILED','U0_ID12_DETECTION_FAILED','Epic ID12 检测失败：'+error,
                       stage,http_status,log_path)
    u0_mismatch=re.search(r'U0_PREGRASP_IK_TARGET_MISMATCH: ([0-9.]+) mm / ([0-9.]+) deg',detail)
    if u0_mismatch and not operator_stopped:
        return Failure('FAILED','U0_PREGRASP_IK_TARGET_MISMATCH',
                       f'预抓取关节解与 TCP 目标相差 {u0_mismatch[1]} mm / {u0_mismatch[2]}°，未执行该轨迹',
                       stage,http_status,log_path)
    if not operator_stopped and re.search(r'GRASP_NOT_CONFIRMED:\s*\[\s*0(?:\.0+)?(?:,\s*0(?:\.0+)?){3}\s*\]', detail):
        return Failure('FAILED','GRASP_NOT_CONFIRMED','闭爪后连续四次读数为 0，未确认持物。请核对夹指与物料位置。',
                       stage,http_status,log_path)
    rules = (
        (r'MOTION_ACK_UNCERTAIN', 'MOTION_ACK_UNCERTAIN', '运动提交回执不完整，是否执行未知，请按原任务查状态'),
        (r'MOTION_STATUS_UNAVAILABLE', 'MOTION_STATUS_UNAVAILABLE', '运动提交后无法获取状态，停稳与到位均未确认'),
        (r'Motion ownership changed', 'MOTION_OWNER_CHANGED', '当前计划编号与提交时不符，请核对任务归属'),
        (r'ID3_PAIR_MISMATCH', 'ID3_PAIR_MISMATCH', 'ID3 多次有效检测的位置或姿态不一致'),
        (r'ID3_STALE_SAMPLE', 'ID3_STALE_SAMPLE', 'ID3 回包重复，缺少独立的新观测'),
        (r'ID3_INSUFFICIENT_FRESH_PAIR', 'ID3_INSUFFICIENT_FRESH_PAIR', 'ID3 有效读数不足以配对'),
        (r'ID3_NO_VALID_OBSERVATION', 'ID3_NO_VALID_OBSERVATION', 'ID3 无有效检测，请核对工件和相机返回值'),
        (r'\bGRIPPER_CLOSED_ZERO_WINDOW\b','GRIPPER_CLOSED_ZERO_WINDOW','闭爪后未确认持物，连续回读 0/0/0/0。请核对夹指和物料位置'),
        (r'\bGRIPPER_INVALID_FRAME\b','GRIPPER_INVALID_FRAME','夹爪读帧无效，不能判定空抓'),
        (r'\bGRIPPER_READBACK_INCOMPLETE\b','GRIPPER_READBACK_INCOMPLETE','夹爪回读不足，持物状态未知'),
        (r'(?:DMP_V2_|SCALE_|U0_)?GRASP_NOT_CONFIRMED\b', 'GRASP_NOT_CONFIRMED', '闭爪后未确认持物，检查夹爪回读和物料位置'),
        (r'ARES_TCP_ID_MISMATCH', 'ARES_TCP_ID_MISMATCH', '当前工具槽和任务工具不一致，请核对相应手臂的工具选择'),
        (r'ARES_TCP_CALIBRATION_MISMATCH', 'ARES_TCP_CALIBRATION_MISMATCH', '当前工具标定值与现场工具表不一致'),
        (r'right gripper response length 0, expected [0-9]+', 'GRIPPER_NO_RESPONSE',
         '右夹爪串口未回包，检查夹爪电源及 RS485；未自动重发夹爪动作'),
        (r'native 150-degree per-joint excursion cap', 'NATIVE_JOINT_EXCURSION_CAP',
         '该轨迹至少一个关节偏离起点超过 150°，未发出该段运动指令'),
        (r'\bHARD_PATH_INVALID_right\b', 'CUROBO_NO_VALID_RIGHT_PATH',
         'cuRobo 未生成通过硬碰撞和路径校验的右臂轨迹'),
        (r'\bU0_ID12_APPROACH_NOT_OBLIQUE_FORWARD\b', 'U0_ID12_APPROACH_NOT_OBLIQUE_FORWARD',
         'ID12目标局部Z+方向不符合前方斜下方进给'),
        (r'\bU0_CENTER_ROLL_PATH_REJECTED\b', 'U0_CENTER_ROLL_PATH_REJECTED',
         '回center的候选轨迹滚转超限，准备阶段拒绝'),
        (r'\bU0_TCP_ROLL_NEAR_SINGULAR\b', 'U0_TCP_ROLL_NEAR_SINGULAR',
         '夹爪进给轴接近反向，无法唯一核对局部 Z 滚转'),
        (r'\bU0_CENTER_ARRIVAL_UNVERIFIED\b', 'U0_CENTER_ARRIVAL_UNVERIFIED',
         '夹持回center后位置或roll到位未确认'),
        (r'\bU0_CENTER_HOLD_UNVERIFIED\b', 'U0_CENTER_HOLD_UNVERIFIED',
         'center到位后夹持回读未确认'),
        (r'\bU0_PREGRASP_TCP_ARRIVAL_UNVERIFIED\b', 'U0_PREGRASP_TCP_ARRIVAL_UNVERIFIED',
         '实测 TCP 未到预抓取目标，未开始下降和闭爪'),
        (r'\bU0_GRASP_TCP_ARRIVAL_UNVERIFIED\b', 'U0_GRASP_TCP_ARRIVAL_UNVERIFIED',
         '实测 TCP 未到抓取目标，未继续执行下一阶段'),
        (r'\bU0_LIFT_TCP_ARRIVAL_UNVERIFIED\b', 'U0_LIFT_TCP_ARRIVAL_UNVERIFIED',
         '抬升终点未通过实际 TCP 到位回读'),
        (r'\bINVALID_SEQUENCE_GRIPPERS\b|\bSEQUENCE_GRIPPER_ORDER\b',
         'INVALID_SEQUENCE_GRIPPERS', '放置序列的夹爪释放位置不符合控制器执行契约'),
        (r"\bSEQUENCE_LENGTH\b", "SEQUENCE_LENGTH", "多点运动要求 2–5 个目标，单点应使用独立 MoveL"),
        (r'\bSITE_JOINT_LIMIT\b', 'SITE_JOINT_LIMIT', 'JAKA 逆解或运动回读超出现场关节限位'),
        (r'\bJOINT_LIMIT_IK\b', 'JOINT_LIMIT_IK', '连续逆解超出现场关节限位'),
        (r'\bSPECIALIZED_IK_CONTINUITY_UNRESOLVED\b', 'IK_CONTINUITY_UNRESOLVED', '细分后仍无法保持关节分支连续'),
        (r'WITHDRAW_ARRIVAL_TIMEOUT', 'WITHDRAW_ARRIVAL_TIMEOUT', '后撤未在限时内确认到位'),
        (r'round corner rc=2', 'WITHDRAW_CORNER_RC_2', '后撤的圆角操作返回 rc=2'),
        (r'NATIVE_RIGHT_FAILED:\s*tracking error', 'NATIVE_TRACKING_ERROR', '右臂 Native 执行触发跟踪误差'),
        (r'\bSTART_CHANGED\b', 'START_CHANGED', 'JAKA 准备时实际起始状态已变化'),
        (r'undefined symbol|symbol lookup error', 'JAKA_LIBRARY_SYMBOL_ERROR', 'JAKA 原生库缺少所需符号'),
        (r'Epic error 3020|000,3020', 'EPIC_3020', 'Epic 未检测出结果'),
        (r'Grasp readback inconclusive|Gripper did not settle', 'GRASP_READBACK_UNCONFIRMED', '夹持回读未确认稳定'),
        (r'Stable gripper position does not confirm grasp', 'GRASP_NOT_CONFIRMED', '夹爪稳定读数未确认持物'),
        (r'\bINVALID_GOAL_COLLISION\b', 'INVALID_GOAL_COLLISION', '目标位姿被碰撞校验拒绝'),
        (r'\bINVALID_START_COLLISION\b', 'INVALID_START_COLLISION', '起始位姿被碰撞校验拒绝'),
        (r'RuntimeError: CONTROLLER_IK_FAILED:', 'CONTROLLER_PROBE_FAILED', '控制器准备探测失败，查阅探测日志'),
    )
    controller = re.search(r'CONTROLLER_NOT_HEALTHY errcode=(-?\d+)', detail)
    if controller and not operator_stopped:
        message = ('JAKA 直线运动到目标位置失败（983072 / 0x0F0020）' if controller[1]=='983072'
                   else 'JAKA 控制器状态未通过，错误码 ' + controller[1])
        return Failure('FAILED', 'JAKA_' + controller[1], message, stage, http_status, log_path)
    if http_status is None:
        match = re.search(r'HTTP(?: Error)? (\d{3})', detail)
        if match:
            http_status = int(match[1])
    if operator_stopped:
        return Failure('STOPPED', 'OPERATOR_STOPPED', '操作员停止任务', stage, http_status, log_path)
    for pattern, code, message in rules:
        if re.search(pattern, detail):
            return Failure('FAILED', code, message, stage, http_status, log_path)
    if 'STOP_REQUESTED' in detail:
        return Failure('STOPPED', 'STOP_REQUESTED', '收到任务停止请求', stage, http_status, log_path)
    if 'MANUAL_PREPARE_FAILED' in detail:
        return Failure('FAILED', 'MOTION_PREPARE_CAUSE_UNAVAILABLE',
                       '运动准备失败，当前响应缺少主因，请查看完整日志',
                       stage, http_status, log_path)
    return Failure('FAILED', 'UNKNOWN_FAILURE', '现有记录不足以确认失败原因',
                   stage, http_status, log_path)


def replay(text):
    """Decode historical terminal command boundaries without guessing internal stages."""
    commands = re.split(r'(?m)^.*\$\s+PYTHONPATH=src .*?/(\w+\.py)\s+[^\n]*\n', text)
    for command, detail in zip(commands[1::2], commands[2::2]):
        operator_stopped = bool(re.search(r'\^C|KeyboardInterrupt: Signal 2', detail))
        if 'Traceback' not in detail and not operator_stopped:
            continue
        log = re.search(r'log=(/[^\n]+?\.log)', detail)
        yield dict(command=command, **classify(
            detail, operator_stopped=operator_stopped,
            log_path=log[1] if log else None).as_dict())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('terminal_log', type=Path)
    args = parser.parse_args()
    print(json.dumps(list(replay(args.terminal_log.read_text(errors='replace'))),
                     ensure_ascii=False, indent=2))
