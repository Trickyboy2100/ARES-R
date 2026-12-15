"""One transactional journal shared by ART, rosrun and the Web UI."""
import json
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path

from ares_r.offset_version_store import digest, save_file, vector6
from . import geometry as geo
from . import workcell, collection, line
from .replay import simulate
from .workflows import ALL as FLOWS


def require(value, message):
    if not value:
        raise ValueError(message)


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',',':'))


def geometry(reference, offsets):
    return dict(schema=1, reference=reference, offsets=offsets, units='mm,deg XYZ fixed',
                execution_bound=False)


def workflow(s):
    return FLOWS[s['code']]['steps']


def current(s):
    steps = workflow(s)
    return steps[s['cursor']] if s['cursor'] < len(steps) else None


def targets(s, anchor, *, preview=False):
    result={}
    for key,row in s['points'].items():
        basis=anchor
        if not preview and s.get('first_scan') and key.endswith('1'):
            basis=s['first_scan']['anchor']
        if basis is not None:
            result[key]=geo.project(basis,row['pose']) if row['frame']=='D' else row['pose']
    # A calculated vertical lift stays vertical in BODY after a tilted re-detection.
    # A taught point continues to use its original measured offset.
    if (s['code'] in line.U and 'u_grasp' in result and 'u_lift' in result and
            s['points']['u_lift']['source']=='U_GEOMETRY'):
        result['u_lift']=list(result['u_grasp'])
        result['u_lift'][2]+=line.LIFT_MM[s['code']]
    return result


def recovery_hint(s):
    """Keep operator observations distinct from confirmed equipment state."""
    if current(s) and s['code'] in line.U:
        return line.recovery(current(s)['key'])
    events = s['confirmed']
    keys = [v['key'] for v in events]
    if not keys:
        return '尚未确认基准。重新检测或录入后再继续。'
    if s['code']=='RV0F0':
        return '分别核对两臂实际夹持及两半试块位置。两次单臂采点不能证明同步抓取。'
    if 'receive' in keys and 'separate' not in keys:
        return '交接尚未确认分离。先核对两侧夹持，勿直接松爪或倒放。'
    if keys[-1].startswith('push_end'):
        return '已记录推入终点。先核对试块和设备行程，避免重复推入。'
    last = next((v['key'] for v in reversed(events) if v.get('gripper')), None)
    if last and last.startswith('brush_pick'):
        return '上次登记为夹持刷子。核对工具、试块及刷架位置，避免重复取刷。'
    if last and (last.startswith('seat') or last in ('release','turn')):
        return '已有松爪记录。请核对试块承托和夹指净空，不能靠倒放恢复。'
    return '核对实际持物状态、夹具和当前姿态。若底盘或基准变化，请从检测步骤重教。'


def model(s):
    ref = dict(code=s['code'], epic=FLOWS[s['code']]['epic'], source=s['mode'],
               calibration=s['calibration'], axis=s['axis'], flow=digest(workflow(s)),
               session=s['id'], revision=s['revision'], complete=s['state']=='COMPLETE',
               detection=s.get('detection'), anchor_body=s['anchor'],
               first_anchor=(s.get('first_scan') or {}).get('anchor'),
               batch=s.get('batch'),slot=s.get('slot'),expected_count=s.get('expected_count'))
    return geometry(ref,dict(points=s['points'], confirmations=s['confirmed'],
                             brush_tcp=s.get('brush_tcp'),guide=s.get('guide'),
                             evidence=collection.evidence(s, workflow(s))))


class Sessions:
    def __init__(self, root, observer=None, workspace=None):
        self.root = Path(root)
        self.store = Path(workspace) if workspace else self.root/'worklog/runtime/teaching'
        self.store.mkdir(parents=True,exist_ok=True)
        self.observer = observer
        self.world = json.loads((self.root/'config/robot_world.json').read_text())
        profile = self.root/'config/jaka_tcp.site.json'
        self.calibration = dict(arms=digest(self.world['arms']),
                                tool=digest(json.loads(profile.read_text())) if profile.exists() else 'UNBOUND')
        self.versions = self.store/'versions'
        self.db = self.store/'sessions.sqlite3'
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS sessions(
                id TEXT PRIMARY KEY, updated REAL NOT NULL, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(
                request TEXT PRIMARY KEY, hash TEXT NOT NULL, session TEXT NOT NULL,
                rev INTEGER NOT NULL, data TEXT NOT NULL, UNIQUE(session,rev));
            """)

    def call(self, body):
        require(isinstance(body,dict), '需要 JSON 对象')
        action = body.get('action','list')
        key = body.get('id')
        with closing(sqlite3.connect(self.db,timeout=20)) as db, db:
            if action=='list':
                items = [json.loads(row[0]) for row in db.execute(
                    'SELECT data FROM sessions ORDER BY updated DESC')]
                return dict(flows=FLOWS, onsite=bool(self.observer), tools_release='0.4',
                            sessions=[{k:v.get(k) for k in ('id','code','updated','state','cursor','mode','name','revision','batch','child')}
                                      for v in items])
            if action not in ('get','archive','preview','line_archive','line_review'):
                db.execute('BEGIN IMMEDIATE')
                request = body.get('request_id')
                require(isinstance(request,str) and 1<=len(request)<=128,'操作缺少 request_id')
                previous = db.execute('SELECT hash,session FROM events WHERE request=?',(request,)).fetchone()
                if previous:
                    require(previous[0]==digest(body),'请求编号已用于其他操作')
                    return self.view(self.read(db,previous[1]))
            now = time.time()
            event = dict(action=action,at=now,note=str(body.get('note',''))[:500])
            if action=='create':
                code = body.get('code')
                require(code in FLOWS,'未知工具')
                mode = body.get('mode','offline')
                require(mode in ('offline','site') and (mode=='offline' or self.observer),'现场接口未接入')
                axis = body.get('axis','unknown')
                require(axis in ('unknown','X','Y','Z'),'请选择试块长轴')
                key = uuid.uuid4().hex
                s = dict(id=key,code=code,mode=mode,axis=axis,batch=str(body.get('batch') or key[:8])[:48],name=str(body.get('name') or FLOWS[code]['name'])[:64],
                         cursor=0,revision=0,calibration=self.calibration,flow=digest(FLOWS[code]['steps']),
                         anchor=None,state='ACTIVE',points={},samples={},confirmed=[],versions=[],plans={})
            else:
                s = self.read(db,key)
                if action=='get':
                    return self.view(s)
                if action in ('line_archive','line_review'):
                    db.execute('BEGIN')
                    return self.line_archive(db,self.read(db,key),action=='line_review')
                if action=='archive':
                    return dict(session=s,workflow=workflow(s),quality=collection.evidence(s,workflow(s)),recovery_hint=recovery_hint(s),
                                report=workcell.report(s),diagnostics=workcell.diagnostics(s,targets(s,s['anchor'])),
                                motion_sent=False,events=[json.loads(r[0]) for r in db.execute(
                        'SELECT data FROM events WHERE session=? ORDER BY rev',(key,))])
                if action=='preview':
                    anchor = vector6(body['pose'])
                    version = body.get('version')
                    if version:
                        saved = next((v for v in s['versions'] if v['id']==version),None)
                        require(saved,'找不到该会话的版本')
                        s['points'] = saved['offsets']['points']
                        s['brush_tcp'] = saved['offsets'].get('brush_tcp')
                    points = targets(s,anchor,preview=True)
                    return dict(anchor=anchor,targets=points,review=geo.review(s['code'],points,s['axis']),
                                diagnostics=workcell.diagnostics(dict(s,measured={}),points),
                                motion_sent=False,ik_checked=False)
                require(body.get('revision')==s['revision'],'记录已更新，请刷新后核对')
                require(s['flow']==digest(workflow(s)),'步骤定义已变化，请归档并新建会话')
                step = current(s)
                event.update(step=step['key'] if step else None,stage=step['stage'] if step else None)
                if action=='handoff':
                    require(s['state']=='COMPLETE' and s['code'] in line.NEXT and not s.get('trial'),
                            '请先完成本站示教')
                    require(not s.get('child'),'下一站已建立，请打开已有记录')
                    require(body.get('confirmed') is True,'请核对交接状态')
                    require(s['calibration']==self.calibration,'工具或基座已更改，请重新核对')
                    parent=s
                    key=uuid.uuid4().hex
                    code=line.NEXT[parent['code']]
                    parent.update(child=key,revision=parent['revision']+1,updated=now)
                    receipt=dict(action='handoff',at=now,rev=parent['revision'],child=key,
                                 expected=line.expected(parent),check=line.HANDOFF[parent['code']],
                                 note=event['note'],state='OPERATOR_RECORDED')
                    db.execute('UPDATE sessions SET data=?, updated=? WHERE id=?',(encode(parent),now,parent['id']))
                    db.execute('INSERT INTO events VALUES (?,?,?,?,?)',(uuid.uuid4().hex,digest(receipt),
                               parent['id'],parent['revision'],encode(receipt)))
                    s=dict(id=key,code=code,mode=parent['mode'],axis=parent['axis'] if code=='RV0P0' else 'unknown',
                           parent=parent['id'],batch=parent.get('batch',parent['id'][:8]),name=FLOWS[code]['name'],
                           cursor=0,revision=0,calibration=self.calibration,flow=digest(FLOWS[code]['steps']),
                           anchor=None,state='ACTIVE',points={},samples={},confirmed=[],versions=[],plans={})
                    event.update(action='receive_handoff',step='scan',stage=workflow(s)[0]['stage'],
                                 parent=parent['id'],handoff=receipt)
                elif action=='simulate':
                    require(s.get('trial') and s.get('anchor'),'请先在复验中绑定检测基准')
                    s['simulation']=event['simulation']=simulate(s,targets(s,s['anchor']),
                        body.get('stop'),body.get('failure','before'))
                elif action=='trial':
                    require(s['calibration']==self.calibration,'基座或工具版本已变化，请先核对原示教版本')
                    key=uuid.uuid4().hex
                    s=workcell.repeat_session(s,body.get('version'),now,key)
                    event.update(step='scan',stage=workflow(s)[0]['stage'],trial=s['trial'])
                elif action=='save':
                    require(not s.get('trial'),'复验记录请用导出，不可覆盖示教版本')
                    package = model(s)
                    row = save_file(self.versions,package,str(body.get('name') or s['name']),s['revision'],
                                    s['versions'][-1]['id'] if s['versions'] else None,geometry)
                    s['versions'].append(row)
                    event['version'] = row['id']
                elif action in ('pause','incident'):
                    require(s['state']=='ACTIVE','会话未运行')
                    if action=='incident':
                        s['incident']=event['incident']=line.incident(s,step,body)
                    s['state']='PAUSED'
                    if step:
                        event['discarded_plan']=s['plans'].pop(step['key'],None)
                        event['prior_pair']=s.pop('pair',None)
                        event['prior_opening']=s.pop('readback',None)
                        event['prior_measurement']=s.get('measured',{}).pop(step['key'],None)
                    if action=='incident' and s.get('path_buffer'):
                        event['archived_path']=s.pop('path_buffer')
                    s['interruption'] = dict(note=event['note'],at=now,hint=recovery_hint(s))
                    event['interruption']=s['interruption']
                elif action=='resume':
                    require(s['state']=='PAUSED','会话未暂停')
                    if s.get('incident'):
                        require(body.get('checked') is True,'请复核现场，再继续记录')
                        event['resolved_incident']=s.pop('incident')
                    s['state']='ACTIVE'
                elif action=='revise':
                    require(not s.get('child'),'本站已关联后续记录，请新建示教或使用复验，原记录保留')
                    index = body.get('index')
                    require(type(index) is int and 0<=index<=s['cursor'] and index<len(workflow(s)),
                            '重教步骤无效')
                    event['old_points'] = s['points']
                    event['old_samples'] = s['samples']
                    for field in ('path_buffer','issue','readback','capture_failed','incident','plan_failure','pair'):
                        if field in s:event['old_'+field]=s.pop(field)
                    event['old_confirmed'] = s['confirmed']
                    event['old_plans'] = s['plans']
                    event['old_measured'] = s.get('measured',{})
                    keep = {v['key'] for v in workflow(s)[:index]}
                    fields=('measured','plans') if s.get('trial') else ('points','samples','plans')
                    for field in fields:
                        s[field] = {k:v for k,v in s[field].items() if k in keep}
                    s['confirmed'] = s['confirmed'][:index]
                    s['state'],s['cursor'] = 'ACTIVE',index
                    if s.get('first_scan') and index<=next(i for i,v in enumerate(workflow(s)) if v['key']=='ready'):
                        s.pop('previous_anchor',None)
                        s.update(s.pop('first_scan'))
                    if not index:
                        s['anchor']=None
                        for field in ('anchor_revision','shot','previous_anchor','guide'):
                            s.pop(field,None)
                        s.pop('simulation',None)
                        s.pop('detection',None)
                    event['restart_index']=index
                else:
                    require(s['state']=='ACTIVE' and step,'请先继续会话或选择重教')
                    if s.get('trial'):
                        require(action in ('bind','scan','choose','opening','pair','measure','confirm','plan'),
                                '复验使用冻结的示教点。请回原会话修改。')
                    self.edit(s,step,action,body,event)
            s['revision'] += 1
            s['updated'] = time.time()
            event.update(rev=s['revision'],request_id=request,state=s['state'])
            db.execute('INSERT OR REPLACE INTO sessions VALUES (?,?,?)',(key,s['updated'],encode(s)))
            db.execute('INSERT INTO events VALUES (?,?,?,?,?)',(request,digest(body),key,s['revision'],encode(event)))
            return self.view(s)

    @staticmethod
    def read(db,key):
        row = db.execute('SELECT data FROM sessions WHERE id=?',(key,)).fetchone()
        require(row,'找不到会话')
        return json.loads(row[0])

    def line_archive(self,db,s,summary_only=False):
        while s.get('parent'):
            s=self.read(db,s['parent'])
        stations=[]
        while True:
            events=[json.loads(r[0]) for r in db.execute(
                    'SELECT data FROM events WHERE session=? ORDER BY rev',(s['id'],))]
            stations.append(dict(session=self.view(s),events=events,workflow=workflow(s)))
            if not s.get('child'):break
            s=self.read(db,s['child'])
        codes=[v['session']['code'] for v in stations]
        complete=(codes[0] in line.U and codes[1:]==['RV0P0','RV0F0','RW0P0']
                  and all(v['session']['state']=='COMPLETE' for v in stations))
        out=dict(batch=s.get('batch'),review=[line.review(v['session'],v['events']) for v in stations],
                 recording_complete=complete,motion_sent=False,physical_success=None)
        if not summary_only:out['stations']=stations
        return out

    def view(self,s):
        points = targets(s,s['anchor'])
        return dict(s,line=line.details(s,points),quality=collection.evidence(s,workflow(s)),targets=points,review=geo.review(s['code'],points,s['axis']),
                    diagnostics=workcell.diagnostics(s,points),report=workcell.report(s),
                    recovery_hint=recovery_hint(s),motion_sent=False)

    def edit(self,s,step,action,b,event):
        key,frame = step['key'],step['frame']
        if s['mode']=='site':
            require(s['calibration']==self.calibration,'基座或工具版本已变化，请归档后新建会话')
        if action in ('scan','capture','plan','opening','pair') or (action in ('measure','waypoint') and s['mode']=='site'):
            require(self.observer and s['mode']=='site','当前是离线会话')
            require(s['calibration']==self.calibration,'基座或工具版本已变化，请重新采集')
            require(b.get('onsite') is True,'请在现场确认本次读取或预规划')
        event.update(arm=step['arm'],frame=frame,anchor_revision=s.get('anchor_revision'))
        if action in ('bind','scan','choose'):
            second=s['code']=='RW0P0' and key=='ready'
            require(frame=='SCAN' or second,'需先回到视觉步骤重教')
            if second and 'first_scan' not in s:
                require(action!='choose','请先重新检测第二块目标')
                s['first_scan']={f:s[f] for f in ('shot','anchor','anchor_revision','detection') if f in s}
                s.pop('shot',None)
            if action=='choose':
                require(s.get('shot') and b.get('shot_rev')==s['shot']['rev'],'请在最新一帧中选点')
                collection.bind(s,event,b.get('index'))
            else:
                collection.scan(s,event,b,self.observer,FLOWS[s['code']]['epic'],self.world)
        elif action=='pair':
            collection.paired_grips(s,step,event,self.observer)
        elif action=='opening':
            collection.grip(s,step,event,self.observer)
        elif action=='waypoint':
            collection.waypoint(s,step,event,b,self.observer)
        elif action=='abandon':
            require(s.get('path_buffer'),'没有待记录的轨迹')
            event['archived_path']=s.pop('path_buffer')
            s.pop('issue',None)
        elif action=='measure':
            require(s.get('trial') and frame in ('D','BODY') and s.get('anchor'),
                    '需要绑定新基准的复验步骤')
            point=targets(s,s['anchor'])[key]
            s['measured'].pop(key,None)
            if s['mode']=='site':
                try:
                    reading=self.observer.capture(step['arm'])
                except Exception as error:
                    s['issue']=event['issue']='读取失败，旧回读已失效。'+str(error)
                    return
                event['capture']=reading
                actual=vector6(reading['pose'])
                source='STATIONARY_READBACK'
            else:
                actual=vector6(b['pose'])
                source='OFFLINE_INPUT'
            s.pop('issue',None)
            s['measured'][key]=event['measurement']=workcell.compare(s,step,point,actual,source)
        elif action=='brush':
            require(s['code']=='RW0P0','仅 W 工位使用刷端')
            s['brush_tcp']=event['brush_tcp']=vector6(b['pose'])
        elif action in ('sample','capture','select','omit','offset','straighten','suggest','tip'):
            require(frame in ('D','BODY'),'当前步骤不接收示教点')
            samples=s['samples'].setdefault(key,[])
            fitted=None
            if action=='suggest':
                if s['code'] in line.U:
                    reference=line.reference(s,key)
                    require(reference,'此步需示教实测点')
                    selected,source=geo.relative(s['anchor'],reference),'U_GEOMETRY'
                else:
                    selected,source=workcell.suggest(s,key,b)
                event['guide']=s.get('guide')
            elif action=='tip':
                require(s['code']=='RW0P0' and key.startswith('push_') and s.get('brush_tcp'),
                        '请先记录刷端相对 TCP 的位姿')
                tip=event['tip_body']=vector6(b['pose'])
                tcp=geo.remove_tool(tip,s['brush_tcp'])
                selected=geo.relative(s['anchor'],tcp)
                source='BRUSH_TIP'
            elif action=='straighten':
                start = key.replace('push_end','push_start')
                require(start!=key and key in s['points'] and start in s['points'],'请先记录同一推入段的起终点')
                p=s['points'][start]['pose']
                delta=geo.relative(p,s['points'][key]['pose'])
                require(delta[2]>0,'终点不在起点的局部 +Z 前方，保留原始结果')
                selected=geo.project(p,[0,0,delta[2],0,0,0])
                event['before']=s['points'][key]
                source='LOCAL_Z'
            elif action=='offset':
                selected = vector6(b['pose'])
                source='MANUAL_OFFSET'
            else:
                selection=collection.selections(s,step,b,event,self.observer)
                if selection is None:return
                selected,source,fitted=selection
            s.pop('capture_failed',None)
            s.pop('plan_failure',None)
            s.pop('issue',None)
            s['plans'].pop(key,None)
            s['points'][key] = event['choice'] = dict(frame=frame,pose=selected,arm=step['arm'],source=source,
                fit=fitted or (collection.fit(samples) if samples else None))
        elif action=='plan':
            require(key in s['points'] and not s.get('capture_failed') and not s.get('path_buffer'),'请先完成采样')
            require(b.get('anchor_revision')==s.get('anchor_revision'),'请重新确认基准批次')
            s['plans'].pop(key,None)
            try:
                s['plans'][key]=event['plan']=self.observer.plan(step['arm'],targets(s,s['anchor'])[key])
                s.pop('issue',None)
                s.pop('plan_failure',None)
            except Exception as error:
                s['plan_failure']=key
                s['issue']=event['issue']='预规划未通过。'+str(error)
        elif action=='confirm':
            require(not s.get('capture_failed'),'上次采点失败，请重新采点或明确选择保留的样本')
            require(not s.get('path_buffer'),'有未结束的轨迹，请先记录终点或归档本段')
            require(b.get('confirmed') is True, '请确认当前步骤')
            require(s['anchor'] is not None, '尚无有效检测')
            require(frame in ('SCAN','CHECK') or key in s['points'], '请先记录该点')
            if s.get('trial') and frame in ('BODY','D'):
                require(key in s['measured'],'请先记录当前步的对照读数')
            opening=b.get('opening_pct')
            require(opening is None or (type(opening) in (float,int) and 0<=opening<=100),'开度范围 0 至 100%')
            row=dict(key=key,stage=step['stage'],state='OPERATOR_RECORDED',check=step['check'],
                     note=event['note'],opening_pct=opening,gripper=step['gripper'],at=event['at'])
            expected=b.get('requested_opening_pct')
            require(expected is None or (type(expected) in (float,int) and 0<=expected<=100),'目标开度范围 0 至 100%')
            row['review']=line.details(s,targets(s,s['anchor']))['alerts']
            if s.get('issue'):row['issue']=s['issue']
            row['pair']=s.pop('pair',None)
            row.update(arm=step['arm'],frame=frame,requested_opening_pct=expected,
                       anchor_revision=s.get('anchor_revision'),reading=s.pop('readback',None),
                       point_source=s['points'].get(key,{}).get('source'),plan=s['plans'].get(key))
            row['recording_only']=True
            if 'plan_failure' in s:row['plan_failed']=True
            s.pop('plan_failure',None)
            event['confirmation']=row
            s.pop('issue',None)
            s['confirmed'].append(row)
            s['cursor']+=1
            if current(s) is None:
                s['state']='COMPLETE'
        else:
            raise ValueError('不支持的示教操作')

