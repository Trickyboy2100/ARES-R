"""The parent stage names match R14. Substeps are operator records, never ROS proofs."""

def step(key, label, stage, frame='D', arm='right', check='', grip=None):
    return dict(key=key, label=label, stage=stage, frame=frame, arm=arm,
                check=check, gripper=grip)


def brush(n):
    k = str(n)
    push = 'W_BRUSH_PUSH_' + k
    park = 'W_BRUSH_RETURN_' + k
    return [
        step('brush_pre'+k, '刷子预抓取', push),
        step('brush_pick'+k, '夹持刷子', push, check='已确认刷子夹稳', grip='close'),
        step('brush_lift'+k, '取出刷子', push),
        step('push_start'+k, '刷端接触位置', push),
        step('push_end'+k, '推入第'+k+'块', push, check='已确认试块送入'),
        step('brush_clear'+k, '刷子退出', park),
        step('brush_park'+k, '刷子归位', park, check='刷子已归位且右爪已松开', grip='open')]


def scan(station, target):
    return step('scan', '绑定视觉基准', station+'_SCAN_ID'+str(target), 'SCAN', None)


V_PLACE = [
    scan('V', 16),
    step('pre', '后上方预放置', 'V_ALIGN_INSERT'),
    step('align', '对高', 'V_ALIGN_INSERT'),
    step('seat', '放置到位', 'V_ALIGN_INSERT', check='已核对试块水平、落座和承托'),
    step('release', '松开试块', 'V_RELEASE_AND_RETREAT', 'CHECK', check='已确认松爪，试块仍由夹具承托', grip='open'),
    step('clear', '夹指退出', 'V_RELEASE_AND_RETREAT', check='夹指已完全脱离'),
    step('turn', '转腕并全开', 'V_ROTATE_OPEN_PUSHER', check='转腕方向已核对，夹爪全开', grip='open'),
    step('push_start', '推入起点', 'V_PUSH'),
    step('push_end', '推入终点', 'V_PUSH', check='已确认试块送入'),
    step('retreat', '退出设备', 'V_RETREAT_AND_CENTER_BOTH', check='已退出设备工作区'),
    step('right_home', '右臂回位', 'V_RETREAT_AND_CENTER_BOTH', 'BODY'),
    step('left_home', '左臂回位', 'V_RETREAT_AND_CENTER_BOTH', 'BODY', 'left', '双臂回位已核对')]

V_PICK = [scan('V', 18)]
for phase, title, stage, check in (
        ('pre', '预抓取', 'V_DUAL_PREPARE', ''),
        ('grasp', '夹持半块', 'V_DUAL_GRASP', '确认本侧夹持状态'),
        ('carry', '持物收臂', 'V_DUAL_RETRACT_HOLD', '已核对持物及净空')):
    for side, label in [('right','右臂'), ('left','左臂')]:
        V_PICK.append(step(side+'_'+phase, label+title, stage,
                           'BODY' if phase=='carry' else 'D', side, check,
                           'close' if phase=='grasp' else None))

W = [
    scan('W', 17),
    step('pre1','第一块预放置','W_RIGHT_SEAT_1'),
    step('seat1','第一块放置','W_RIGHT_SEAT_1',check='第一块已承托并松爪',grip='open'),
    *brush(1),
    step('give','左臂交接位','W_HANDOVER_RECEIVE','BODY','left'),
    step('receive','右臂接收位','W_HANDOVER_RECEIVE','BODY',check='已确认两侧共同夹持',grip='close'),
    step('separate','左臂松爪并分离','W_HANDOVER_RELEASE_AND_SEPARATE','BODY','left','右爪持物、左爪已松开，两臂已分离','open'),
    step('ready','核对第二块工位','W_CHECK_SECOND_POSITION','CHECK',check='设备就绪，基准和第二块目标均已复核'),
    step('pre2','第二块预放置','W_RIGHT_SEAT_2_LEFT_STOW'),
    step('seat2','第二块放置','W_RIGHT_SEAT_2_LEFT_STOW',check='第二块已承托并松爪',grip='open'),
    step('left_home','左臂回位','W_RIGHT_SEAT_2_LEFT_STOW','BODY','left'),
    *brush(2),
    step('home','双臂净空复核','W_STOW_BOTH','BODY',check='已核对设备净空与双臂回位')]

FLOWS = {
    'RV0P0': dict(name='V · 整块放置与推入', epic=16, steps=V_PLACE),
    'RV0F0': dict(name='V · 双臂取半块', epic=18, steps=V_PICK),
    'RW0P0': dict(name='W · 两块放置与刷子推入', epic=17, steps=W),
}


# Keep the original three flows and their hashes for existing V/W sessions.
U12 = [
    step('scan','检测单块与斜取方向','U0_SCAN_ID12','SCAN',None,'已核对右臂起点、center 和目标方向'),
    step('open','预开夹爪','U0_OPEN_GRIPPER','CHECK',check='已核对开度和夹指净空',grip='open'),
    step('u_pre','斜取预抓点','U0_FREE_TRANSFER_TO_PREGRASP'),
    step('u_grasp','接近试块中点','U0_ADVANCE_LOCAL_Z'),
    step('u_close','夹持整块','U0_CLOSE_GRIPPER','CHECK',check='已确认夹持，试块未滑移',grip='close'),
    step('u_lift','垂直抬升 5 mm','U0_LIFT_BODY_Z',check='已测量离台高度和姿态'),
    step('u_carry','持物回 center','U0_RETURN_CENTER_HOLD_ROLL','BODY'),
    step('u_hold','复核持稳','U0_VERIFY_CENTER_HOLD','CHECK',check='右臂持稳整块，左臂空手，已核对转场净空')]
U14 = [
    step('scan','核对数量与槽位','U_SCAN_ID14','SCAN',None,'已核对每块对应独立目标，选中目标与槽位一致'),
    step('u_pre','顶向预抓点','U_PICK_MIDPOINT'),
    step('u_grasp','对准试块中点','U_PICK_MIDPOINT'),
    step('u_close','夹持选中试块','U_PICK_MIDPOINT','CHECK',check='已确认夹稳且未带动邻块',grip='close'),
    step('u_lift','垂直抬升 15 mm','U_LIFT_BODY_Z_15MM',check='试块已脱离台面，邻块与阶梯净空'),
    step('u_clear','退出阶梯区域','U_RETRACT_HOLD'),
    step('u_carry','记录持物收臂点','U_RETRACT_HOLD','BODY'),
    step('u_hold','复核持稳与余量','U_RETRACT_HOLD','CHECK',check='右臂持稳整块，左臂空手，已核对余量和净空')]
ALL = dict(FLOWS, **{
    'RU0F0':dict(name='U · 单块斜取',epic=12,steps=U12),
    'RU0F0-02':dict(name='U · 定量取一块',epic=14,steps=U14)})
