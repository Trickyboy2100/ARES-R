(() => {
  const anchor = document.getElementById('manualSixDof');
  if (!anchor) return;
  const card = document.createElement('section');
  card.id = 'savedArmPoses';
  card.className = 'card';
  card.innerHTML = `
    <div class="cp-heading">
      <h3>常用点位</h3>
      <a href="/" target="_blank" rel="noopener">查看场景 ↗</a>
      <button id="cpStop" class="stop">■ 停止运动</button>
    </div>
    <div class="cp-switch" role="group" aria-label="操作类型">
      <button id="cpMoveTab" aria-pressed="true" aria-controls="cpMove">点位移动</button>
      <button id="cpRecoverTab" aria-pressed="false" aria-controls="cpRecover">故障恢复</button>
    </div>
    <section id="taskBox" aria-labelledby="taskHeading" hidden>
      <div class="cp-heading">
        <b id="taskHeading">任务占用</b>
        <button id="taskRefresh" type="button">刷新</button>
      </div>
      <div id="taskState" role="status">正在读取任务状态…</div>
      <div id="taskDetail" class="cp-meta"></div>
      <p>只释放失败任务的占用。不会松爪、清除报警或继续运动。</p>
      <button id="taskRelease" type="button" disabled>释放任务占用</button>
      <div id="taskFeedback" role="status" hidden></div>
    </section>
    <div class="cp-line">
      <span id="cpScopeLabel">操作对象</span>
      <div class="cp-segment" id="cpScope" role="radiogroup" aria-labelledby="cpScopeLabel">
        <label><input type="radio" name="cpScope" value="both" checked>双臂</label>
        <label><input type="radio" name="cpScope" value="right">右臂</label>
        <label><input type="radio" name="cpScope" value="left">左臂</label>
      </div>
      <span class="cp-meta" id="cpOrder">先右臂，再左臂</span>
    </div>
    <div id="cpMove">
      <section id="uReadout" data-state="UNKNOWN">
        <div class="cp-heading"><strong>U 工位 · 右臂起点</strong><small id="uTime"></small><button type="button" class="cp-link" id="uRead">刷新</button></div>
        <div class="uMain"><b id="uTitle" role="status">正在读取位置…</b><button id="cpU" type="button" hidden aria-controls="cpUInfo">准备回位</button></div>
        <div id="uMetrics"></div>
        <details id="uAngles" hidden><summary>关节角对照 °</summary><div id="uAngleRows"></div></details>
        <div id="uHistory" hidden></div>
      </section>
      <style>
        #uReadout{margin:12px 0;padding:12px 14px;border-radius:12px;border:1px solid var(--cw-line);border-left:4px solid var(--cw-muted);background:var(--cw-bg);font-size:13px;line-height:1.5;font-variant-numeric:tabular-nums}
        #uReadout[data-state=AT_START]{border-left-color:#11865b;background:color-mix(in srgb,#12a377 8%,var(--cw-panel))}
        #uReadout[data-state=BRANCH],#uReadout[data-state=AWAY]{border-left-color:#c68422}
        #uReadout .uMain{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin:5px 0}
        #uTitle{font-size:16px} #uMetrics,#uTime{color:var(--cw-muted);font-size:12px}
        #uReadout #cpU{font-size:13px;padding:6px 12px!important;min-height:32px;color:var(--cw-accent)!important;border-color:var(--cw-accent)!important}
        #uReadout #uAngles{margin-top:6px}#uReadout #uAngles summary{font-size:12px;cursor:pointer}
        #uAngleRows{display:grid;grid-template-columns:auto repeat(3,1fr);text-align:right;gap:4px 8px;padding:6px 0}
        #uHistory{border-top:1px solid var(--cw-line);padding-top:7px;margin-top:8px;font-size:12px}
      </style>
      <div id="cpUInfo" hidden style="padding:12px 14px;border-radius:10px;background:var(--cw-soft);line-height:1.65;font-size:13px">
        <div class="cp-heading"><b>右臂 · TCP15 · 固定关节角</b><button id="cpUBack" type="button" class="cp-link">返回通用点位</button></div>
        <div>MoveJ　0.15 rad/s　·　适用 RU0F0～F3</div>
        <div style="font-variant-numeric:tabular-nums">J4　43.21°　 J5　91.89°　 J6　−158.00°</div>
        <div>即使 TCP 已到中心，手腕仍可能大幅翻转。请先卸载，检查整条路径和线缆余量，保持左臂和底盘静止。</div>
        <small id="cpUPrompt">先检查目标，不会运动。检查不包含环境障碍物。</small>
      </div>
      <div id="cpGeneral">
      <div class="cp-block">
        <div class="cp-heading cp-subhead"><b>目标点位</b><button id="cpFind" class="cp-link" aria-expanded="false" aria-controls="cpFindBox">搜索</button><button id="cpRefresh" class="cp-link">刷新</button></div>
        <div id="cpFindBox" hidden><input id="cpSearch" type="search" aria-label="搜索点位" placeholder="搜索名称、工位或功能编号"><div id="cpMatches"></div></div>
        <div id="cpQuick" class="cp-quick" aria-label="快捷选点"></div>
        <div id="cpRightRow" class="cp-target"><label for="cpRight">右臂</label><select id="cpRight"></select><small id="cpRightTool"></small></div>
        <div id="cpLeftRow" class="cp-target"><label for="cpLeft">左臂</label><select id="cpLeft"></select><small id="cpLeftTool"></small></div>
        <div id="cpCaution" hidden></div>
        <details id="cpManage"><summary>坐标与点位管理</summary><div id="cpRightDetail"></div><div id="cpLeftDetail"></div></details>
      </div>
      <div class="cp-motion">
        <div class="cp-segment" id="cpMode" role="radiogroup" aria-label="运动方式">
          <label><input type="radio" name="cpMode" value="JAKA_MOVEJ" checked>MoveJ · 关节</label>
          <label><input type="radio" name="cpMode" value="JAKA_MOVEL">MoveL · 直线</label>
        </div>
        <span id="cpJointZeroMode" hidden>关节规划 · cuRobo → ServoJ</span>
        <label class="cp-speed">速度 <input id="cpSpeed" type="number" step=".001" min=".001" max=".4" value=".2"><span id="cpUnit">rad/s</span></label>
      </div>
      <div class="cp-defaults"><small id="cpDefault"></small><button id="cpSaveDefault" class="cp-link">设为默认速度</button></div>
      </div>
      <div class="cp-confirm"><label><input id="cpConfirmed" type="checkbox"><span id="cpUEmpty" hidden>右爪空、线缆有余量，</span>已确认全路径净空、现场持续监看且急停可用</label><span id="cpLease"></span></div>
      <div class="cp-actions"><button id="cpCheck">检查目标</button><button id="cpRun" class="cw-primary" disabled>双臂到位</button></div>
    </div>
    <div id="cpRecover" hidden>
      <div class="cp-block">
        <div class="cp-heading cp-subhead"><b>控制器状态</b><button id="cpRead">读取状态</button></div>
        <div id="cpHealth" aria-live="polite"></div>
        <p class="cp-meta" id="cpReadTime">读取所选臂的电源、使能和故障码。</p>
      </div>
      <div class="cp-recovery-step"><b>处理报警</b>
        <p>确认机械臂静止并排除报警原因后，再清除故障。清除后会回读故障码，不会继续上次运动。</p>
        <button id="cpClear">清除双臂故障</button>
      </div>
      <div class="cp-recovery-step"><b>恢复操作</b><p>需要调整姿态时先使用点动。返回点位移动后，重新核对目标与路径。</p>
        <div class="cp-links"><button id="cpToPower">上下电与使能</button><button id="cpToJog">坐标点动</button><button id="cpBack">返回点位移动</button></div>
      </div>
    </div>
    <div class="cp-footer">
      <div id="cpResult" class="cw-message" role="status">选择目标后可先检查，检查不会运动。</div>
      <button id="cpTrouble" class="cp-link" hidden>查看故障恢复 →</button>
      <details><summary>技术详情</summary><pre id="cpTechnical"></pre></details>
    </div>
`;
  anchor.prepend(card);
  const $ = id => document.getElementById(id);
  const names = {left:'左臂',right:'右臂'};
  const selected = {left:null,right:null};
  let catalog = null, busy = false, deadline = 0, generation = 0;
  let uReturn=false, uPreview=null;
  let uState='UNKNOWN', reading=false, lastRead=0, inView=false;
  const uClock=t=>new Date(t*1000).toLocaleTimeString('zh-CN',{hour12:false});
  function displayU(data) {
    const {state,actual_deg:q,target_deg:target}=data;
    uState=state;
    $('uReadout').dataset.state=state;
    $('uTime').textContent=data.at?'回读 '+uClock(data.at):'未连接';
    const names={
      AT_START:'已在 U 起点，无需回位',
      AWAY:'右臂未在 U 起点',
      BRANCH:'TCP 已到位，关节角不匹配',
      MOVING:'右臂未停稳，等待回读',
      TOOL:'当前为 TCP'+data.tool+'，U 工位使用 TCP15',
      FRAME:'请核对右臂基座坐标系',
      TOOL_MISMATCH:'关节已到位，请核对 TCP15 标定',
      UNKNOWN:'暂时无法确认位置'
    };
    $('uTitle').textContent=names[state]||names.UNKNOWN;
    $('uAngles').hidden=!q;
    if(q){
      const largest=data.axis-1;
      $('uMetrics').textContent='TCP15 · 位置差 '+data.distance_mm.toFixed(3)+' mm · 姿态差 '+data.rotation_deg.toFixed(3)+'° · '+
        (state==='AT_START'?'最大关节差 '+data.joint_max_deg.toFixed(3)+'°':'J'+data.axis+' 需转 '+(target[largest]-q[largest]).toFixed(1)+'°');
      const area=$('uAngleRows');area.replaceChildren();
      const cell=(v,bold=false)=>{const el=document.createElement(bold?'b':'span');el.textContent=v;area.append(el);};
      ['关节','当前','起点','需转'].forEach(v=>cell(v,true));
      q.forEach((v,i)=>['J'+(i+1),v.toFixed(2),target[i].toFixed(2),(target[i]-v).toFixed(2)].forEach(c=>cell(c,i===largest&&state!=='AT_START')));
    }else{
      $('uMetrics').textContent=state==='UNKNOWN'?'请核对右臂连接、使能和报警状态。':'位置判定只针对右臂 TCP15。';
      $('uAngleRows').replaceChildren();
    }
    const err=data.last_grip_error;
    $('uHistory').hidden=!err;
    if(err)$('uHistory').textContent='上次 '+err.code+' · '+uClock(err.at)+'　右爪开度回读 '+err.raw+'，超出 1000 上限。请确认空爪后在工具面板预开 70%，再核对回读。';
    if(uReturn && state==='AT_START' && !busy){
      selectU(false);notify('右臂已在 U 起点。抓取前仍需核对夹爪和现场。');
    }else if(uReturn && uPreview && !['BRANCH','AWAY'].includes(state)){
      invalidateConfirmation();notify('右臂状态发生变化，请重新检查。');
    }
    controls();
  }
  async function readU(force=false) {
    if(reading||busy||document.hidden||(!force&&!inView))return;
    reading=true;const ticket=generation;
    const request=new AbortController(),timer=setTimeout(()=>request.abort(),2800);
    try{
      const res=await fetch('/api/operations/u-start',{cache:'no-store',signal:request.signal});
      if(!res.ok)throw Error();
      const data=await res.json();
      if(ticket!==generation || busy || document.hidden)return;
      lastRead=Date.now();displayU(data);
    }catch(e){if(ticket===generation&&!busy)displayU({state:'UNKNOWN'});}
    finally{clearTimeout(timer);reading=false;}
  }
  const uGoal=[-1.3159243327797165,0.5693770567380959,0.709243931839387,0.7541040189626737,1.6037530790396615,-2.757630482084204];
  const scope = () => card.querySelector('[name=cpScope]:checked').value;
  const zeroSelected = () => rows().some(row=>row?.target_kind==='JOINTS');
  const mixedTargets = () => zeroSelected() && rows().some(row=>row?.target_kind!=='JOINTS');
  const mode = () => zeroSelected()?'CUROBO_SERVOJ':card.querySelector('[name=cpMode]:checked').value;
  const speedLimits = () => zeroSelected()?catalog?.joint_zero_speed_rad_s:catalog?.[setting().key];
  const uuid = () => globalThis.crypto?.randomUUID?.() || Date.now()+'-'+Math.random().toString(16).slice(2);
  const sleep = ms => new Promise(resolve => setTimeout(resolve,ms));
  async function api(path,body) {
    const response = await fetch(path,body === undefined ? {} : {
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const data = await response.json();
    if (!response.ok) throw Error(data.error || response.status);
    return data;
  }
  function setting() {
    const linear = mode() === 'JAKA_MOVEL';
    return {key:linear?'linear_speed_mm_s':'joint_speed_rad_s',unit:linear?'mm/s':'rad/s',
      step:linear?1:.001,storage:'ares-r.saved-pose.default-speed.v1.'+mode()};
  }
  function speed() {
    const s = setting(), limits = speedLimits(), value = Number($('cpSpeed').value);
    if (!limits || !$('cpSpeed').value || !Number.isFinite(value) || value < limits.min ||
        value > limits.max || Math.abs(value/s.step-Math.round(value/s.step))>1e-8) throw Error('速度超出有效范围');
    return value;
  }
  function renderSpeed(reset) {
    const s=setting(), limits=speedLimits();
    if (!limits) return;
    let stored=limits.default;
    try {
      const v=Number(localStorage.getItem(s.storage));
      if (Number.isFinite(v) && v>=limits.min && v<=limits.max &&
          Math.abs(v/s.step-Math.round(v/s.step))<1e-8) stored=v;
    } catch {}
    const input=$('cpSpeed'), value=Number(input.value);
    Object.assign(input,{min:limits.min,max:limits.max,step:s.step});
    if(reset || value<limits.min || value>limits.max) input.value=stored;
    $('cpUnit').textContent=s.unit;
    $('cpDefault').textContent='默认 '+stored+' '+s.unit;
  }
  const uHold = row => row.pose_id==='right/u0_hold_20261217';
  const d2Body = row => row.arm==='right' && ['d2_body_far','d2_body_near'].includes(row.name);
  function association(row) {
    const inferred = uHold(row) ? 'U 抓取结束位 · RU0F1 / RU0F2 / RU0F3 · 持物位' :
      d2Body(row) ? 'D2 · 右列筛网 · BODY 固定点' :
      row.name.startsWith('a0_') ? 'A0 · 料盘天平' :
      row.name.includes('transfer') ? '转场 · RAWU0-08 / RAWU0-09' : '通用 · Utility';
    try {return localStorage.getItem('ares-r.pose-association.'+row.pose_id) || inferred;} catch {return inferred;}
  }
  const rows = () => scope()==='both' ? [selected.right,selected.left] : [selected[scope()]];
  let recovering=false;
  const taskUrl='/api/operations/task-release';
  let task=null, taskPending=false, taskReading=false, taskFeedbackFor='';
  function releaseControls(){
    $('taskRelease').disabled=busy || !recovering || taskPending || taskReading ||
      task?.state!=='RECOVERY_REQUIRED' || !task.run_id;
    $('taskRefresh').disabled=busy || taskPending || taskReading;
  }
  function taskMessage(text,kind='',id=''){
    taskFeedbackFor=id;
    $('taskFeedback').textContent=text;
    $('taskFeedback').dataset.kind=kind;
    $('taskFeedback').hidden=!text;
  }
  function showTask(row){
    task=row;
    const held=row?.state==='RECOVERY_REQUIRED';
    $('cpRecoverTab').dataset.pending=String(held);
    $('taskBox').dataset.state=row?.state||'UNKNOWN';
    if(row && taskFeedbackFor && row.run_id && row.run_id!==taskFeedbackFor)taskMessage('');
    const prefix=row?.block_id ? row.block_id+' · ' : '';
    $('taskState').textContent=held ? prefix+'等待释放' :
      row?.state==='BUSY' ? prefix+'正在执行或停止中，暂不能释放' :
      row?.state==='IDLE' ? '任务入口空闲' : '未能读取任务，请刷新';
    const reason={OPERATOR_STOPPED:'任务已停止',EXECUTOR_EXITED_WITHOUT_RESULT:'执行器已退出'}[row?.code]||row?.code;
    const phase={V_SCAN_ID16:'扫描放置点',V_FULL_PREFLIGHT:'全路径预检',V_LIFT70_AND_ABOVE:'抬升至预放置点',
      V_MOVE_SEAT:'下降放置',V_SEAT:'放置到位',RELEASE:'松爪',V_MOVE_WITHDRAW_ALIGN_TURN:'后撤与转腕',
      V_PUSHER_OPEN:'转腕后开爪',V_MOVE_BEHIND_CONTACT:'接近推料点',V_MOVE_PUSH:'推料',V_MOVE_EXIT:'后撤退出',
      PREFLIGHT:'路径预检',PREPARING:'准备任务',EXECUTOR_EXITED_WITHOUT_RESULT:'执行器已退出'}[row?.stage]||row?.stage;
    $('taskDetail').textContent=row && row.state!=='IDLE' ?
      [reason,phase,row.run_id?.slice(0,8)].filter(Boolean).join(' · ') : '';
    $('taskDetail').title=row?.run_id||'';
    releaseControls();
  }
  async function readTask(){
    if(taskPending || taskReading || document.hidden)return;
    taskReading=true;releaseControls();
    const request=new AbortController();
    const timer=setTimeout(()=>request.abort(),6000);
    try{
      const response=await fetch(taskUrl,{cache:'no-store',signal:request.signal});
      const data=await response.json();
      if(!response.ok || !['IDLE','BUSY','RECOVERY_REQUIRED'].includes(data.state))throw Error();
      showTask(data);
    }catch(_){showTask(null);}
    finally{clearTimeout(timer);taskReading=false;releaseControls();}
  }
  function releaseError(error){
    const s=String(error);
    if(s.includes('TASK_CHANGED') || s.includes('NOT_WAITING'))return '任务已变化，请按当前状态重新核对。';
    if(s.includes('RELEASE_IN_PROGRESS'))return '另一处正在释放，请稍后刷新。';
    if(s.includes('ACTIVE') || s.includes('OWNER') || s.includes('BUSY'))return '执行进程或控制锁仍在占用。请等待停止完成，再刷新。';
    if(s.includes('STOP_UNCONFIRMED')){
      const side=s.includes('left')&&s.includes('right')?'双臂':s.includes('left')?'左臂':s.includes('right')?'右臂':'双臂';
      return side+'停稳未确认。请检查连接、使能和控制器报警。';
    }
    if(s.includes('MIRROR_') || s.includes('CONTROLLER_'))return '控制器回读未通过，请先读取下方控制器状态。';
    return '未取得释放确认，请刷新核对。'+s.slice(0,120);
  }
  $('taskRefresh').onclick=()=>{taskMessage('');readTask();};
  $('taskRelease').onclick=async()=>{
    if($('taskRelease').disabled || !task?.run_id)return;
    const {run_id:id,block_id:code}=task;
    if(!confirm('确认现场已停止操作，释放 '+(code||'当前任务')+'（'+id.slice(0,8)+'）的占用？\n夹爪保持原状，不会继续运动。'))return;
    taskPending=true;busy=true;invalidateConfirmation();controls();
    $('taskRelease').textContent='正在核验并释放…';
    taskMessage('正在检查执行进程、双臂停稳和控制锁。','',id);
    try{
      const r=await fetch(taskUrl,{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({expected_run_id:id,confirmation:'RELEASE_TASK_ONLY'})});
      const o=await r.json();
      if(!r.ok || o.ok!==true || o.run_id!==id || o.state!=='RESET_READY' || o.auto_resume!==false)
        throw Error(o.error||'RELEASE_UNCONFIRMED');
      taskMessage((code||'任务')+' 占用已释放。未重跑任务，持物登记不变。','',id);
    }catch(e){taskMessage(releaseError(e.message),'error',id);}
    finally{
      taskPending=false;busy=false;showTask(null);
      $('taskRelease').textContent='释放任务占用';
      controls();readTask();
    }
  };
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)readTask();});
  setInterval(()=>{if(!busy && card.getClientRects().length)readTask();},5000);
  readTask();

  const arms = () => scope()==='both' ? ['right','left'] : [scope()];
  const title = () => scope()==='both' ? '双臂' : names[scope()];
  const label = row => ({
    center:'中心位 · center', high_center:'高中心位 · high_center', low_center:'低位 · low_center',
    lower_center:row.arm==='left'?'更低位（镜像）· lower_center':'更低位 · lower_center'
  }[row.name] || row.label.replace(/^[左右]臂\s*/, ''));
  const family = row => uHold(row) ? 'U · 水泥试块' : d2Body(row) ? 'D2 · 右列筛网' :
    row.name.startsWith('a0_') ? 'A0 · 料盘天平' :
    row.name.includes('transfer') ? '转场恢复' : '常用位置';
  const field = arm => arm==='right'?'cpRight':'cpLeft';
  function controls() {
    card.querySelectorAll('button,input,select').forEach(node=>node.disabled=busy && node.id!=='cpStop');
    const available=catalog && rows().every(row=>row?.available) && !mixedTargets();
    $('cpMode').hidden=zeroSelected();
    $('cpJointZeroMode').hidden=!zeroSelected();
    $('cpRun').disabled=busy || recovering || !available || deadline<=Date.now();
    $('cpCheck').disabled=busy || recovering || !available;
    $('cpRun').textContent=scope()==='both'?'执行双臂移动':'移动'+title()+'到目标';
    $('cpClear').textContent='清除'+title()+'故障';
    $('cpClear').disabled=busy || !recovering;
    releaseControls();
    $('cpGeneral').hidden=uReturn;
    $('cpUInfo').hidden=$('cpUEmpty').hidden=!uReturn;
    $('cpU').hidden=uReturn || !['BRANCH','AWAY'].includes(uState);
    $('cpU').textContent=uState==='BRANCH'?'调整关节姿态':'准备右臂回位';
    $('uRead').disabled=busy;
    $('cpU').setAttribute('aria-pressed',String(uReturn));
    $('cpCheck').textContent=uReturn?'检查回位':'检查目标';
    if(uReturn){
      const ready=uPreview && uPreview.until>Date.now();
      $('cpCheck').disabled=busy || recovering || !['BRANCH','AWAY'].includes(uState);
      $('cpConfirmed').disabled=busy || !ready;
      $('cpRun').disabled=busy || recovering || !ready || deadline<=Date.now() || scope()!=='right';
      $('cpRun').textContent='右臂回 U 起点';
      $('cpUPrompt').textContent=ready?'关节目标已核对，请确认现场净空。未检查环境障碍物。':'先检查回位，不会运动。检查不包含环境障碍物。';
    }
    $('cpOrder').textContent=recovering?'下方控制器操作适用':scope()==='both'?'先右臂，再左臂':'仅操作'+title();
  }
  function invalidateConfirmation() {uPreview=null;deadline=0;$('cpConfirmed').checked=false;tick();}
  function tick() {
    if(!busy && uState!=='UNKNOWN' && Date.now()-lastRead>6500)displayU({state:'UNKNOWN'});
    if(uReturn && uPreview && uPreview.until<=Date.now()){uPreview=null;deadline=0;}
    const remaining=Math.max(0,Math.ceil((deadline-Date.now())/1000));
    if(!remaining) $('cpConfirmed').checked=false;
    $('cpLease').textContent=remaining?'剩余 '+Math.floor(remaining/60)+':'+String(remaining%60).padStart(2,'0'):'有效期 5 分钟';
    if(uReturn)$('cpLease').textContent=uPreview?'检查有效期 '+Math.max(0,Math.ceil((uPreview.until-Date.now())/1000))+' 秒':'等待检查';
    controls();
  }
  function notify(message,kind='') {
    $('cpResult').textContent=message;
    $('cpResult').dataset.kind=kind;
    $('cpTrouble').hidden=kind!=='error'||recovering;
  }
  function choose(changes) {
    if(busy || recovering)return;
    const previousMode=mode();
    for(const row of changes)selected[row.arm]=row;
    if(mode()!==previousMode)renderSpeed(true);
    invalidateConfirmation();
    render();
    notify(mixedTargets()?'双臂归零请选择两侧关节零位，或切换单臂。':'已选 '+rows().filter(Boolean).map(r=>r.label).join(' → ')+'。尚未运动。');
  }
  function matches() {
    const query=$('cpSearch').value.trim().toLowerCase(), area=$('cpMatches');
    area.replaceChildren();
    if(!query || !catalog)return;
    for(const row of catalog.poses.filter(r=>arms().includes(r.arm))) {
      if(!(row.label+' '+row.pose_id+' '+association(row)).toLowerCase().includes(query))continue;
      const b=document.createElement('button');b.textContent=row.label+(row.available?'':' · 待保存');
      b.onclick=()=>{choose([row]);$('cpFind').click();$(field(row.arm)).focus();};
      area.append(b);
    }
    if(!area.childElementCount)area.textContent='所选臂没有匹配点位';
  }
  function render() {
    const current=arms();
    for(const arm of ['right','left']) {
      const id=field(arm), select=$(id), row=selected[arm];
      $(id+'Row').hidden=$(id+'Detail').hidden=!current.includes(arm);
      select.replaceChildren();
      const groups=new Map();
      for(const option of catalog?.poses || []) {
        if(option.arm!==arm)continue;
        const group=family(option);
        if(!groups.has(group)){
          const node=document.createElement('optgroup');node.label=group;
          groups.set(group,node);select.append(node);
        }
        groups.get(group).append(new Option(label(option)+(option.available?'':' · 待保存'),option.pose_id));
      }
      select.value=row?.pose_id || '';
      select.onchange=()=>{const item=catalog.poses.find(r=>r.arm===arm && r.pose_id===select.value);if(item)choose([item]);};
      $(id+'Tool').textContent=row?.available?(row.target_kind==='JOINTS'?'J1–J6 · 0°':row.tool_id==null?'未绑定':'保存时 TCP '+row.tool_id):'待保存';
      $(id+'Tool').title='点位保存时的工具编号';
      detail(arm);
    }
    const quick=$('cpQuick');quick.replaceChildren();
    for(const [key,text] of [['center','中心位'],['high_center','高中心位'],['lower_center','更低位'],['front_high','前高位'],
        ...(scope()==='right' ? [['u0_hold_20261217','U 抓取结束位'],['d2_body_far','D2 水平远点'],['d2_body_near','D2 水平近点']] : []),
        ['joint_zero',scope()==='both'?'双臂关节归零':'关节归零']]) {
      const pair=current.map(arm=>catalog?.poses.find(r=>r.arm===arm && r.name===key));
      if(!pair.every(r=>r?.available))continue;
      const btn=document.createElement('button');btn.textContent=text;
      btn.setAttribute('aria-pressed',String(pair.every(r=>selected[r.arm]?.pose_id===r.pose_id)));
      btn.title='仅选点 · '+pair.map(r=>r.label).join('、');
      btn.onclick=()=>choose(pair);quick.append(btn);
    }
    const caution=rows().filter(r=>r && /待实机|尚未.*实机|未经实机/.test(r.note || '')).map(r=>names[r.arm]);
    $('cpCaution').hidden=!caution.length;
    $('cpCaution').textContent=caution.join('、')+'点位标记为待实机验证，详见坐标与点位管理。';
    if(current.includes('right')&&selected.right?.name==='lower_center'){
      $('cpCaution').hidden=false;
      $('cpCaution').textContent='通用 lower_center 按当前姿态选解。U 工位请以上方右臂起点状态为准。';
    }
    matches();controls();
  }
  function health(data) {
    const host=$('cpHealth');host.replaceChildren();
    for(const arm of arms()) {
      const state=data?.arms?.[arm], row=document.createElement('div');
      const name=document.createElement('b');name.textContent=names[arm];row.append(name);
      const value=document.createElement('span');
      const flag=v=>v===true||v===1?'开':v===false||v===0?'关':'未知';
      value.textContent=!state?'尚未读取':state.error?'读取失败 · '+state.error:
        '电源 '+flag(state.power)+'　使能 '+flag(state.enable)+'　故障码 '+(state.errcode??'未知');
      if(state && (state.error || state.errcode!==0))row.className='cp-fault';
      row.append(value);host.append(row);
    }
    $('cpReadTime').textContent=data?'上次回读 '+new Date().toLocaleTimeString()+' · 仅显示本次快照':'读取所选臂的电源、使能和故障码。';
  }
  function switchView(recover) {
    if(busy)return;
    uReturn=false;recovering=recover;
    $('cpMove').hidden=recover;$('cpRecover').hidden=!recover;
    $('cpMoveTab').setAttribute('aria-pressed',String(!recover));
    $('cpRecoverTab').setAttribute('aria-pressed',String(recover));
    $('cpTrouble').hidden=true;
    $('taskBox').hidden=!recover;
    if(recover){health(null);readTask();}
    invalidateConfirmation();
    if(!recover)notify('请核对所选点位，重新确认现场后再移动。');
    else if($('cpResult').dataset.kind!=='error')notify('任务占用和控制器报警可分别处理。');
  }
  $('cpMoveTab').onclick=$('cpBack').onclick=()=>switchView(false);
  $('cpRecoverTab').onclick=$('cpTrouble').onclick=()=>switchView(true);
  $('cpFind').onclick=()=>{
    const box=$('cpFindBox');box.hidden=!box.hidden;
    $('cpFind').setAttribute('aria-expanded',String(!box.hidden));
    if(!box.hidden)$('cpSearch').focus();
    else {$('cpSearch').value='';matches();}
  };
  $('cpRead').onclick=async()=>{
    if(busy||!recovering)return;
    const ticket=++generation;busy=true;controls();health(null);notify('正在读取'+title()+'状态…');
    try {
      const result=await api('/api/operations/arm-power',{arm:scope(),operation:'status'});
      if(ticket!==generation)return;
      health(result);$('cpTechnical').textContent=JSON.stringify(result,null,2);
      const complete=arms().every(a=>result.arms?.[a] && !result.arms[a].error && result.arms[a].errcode!=null);
      notify(complete?'已读取'+title()+'状态。':'部分状态未能确认，请查看回读详情。',complete?'':'error');
    } catch(e){if(ticket===generation)notify('状态读取失败 · '+e.message,'error');}
    finally{busy=false;controls();}
  };
  for(const [button,id] of [['cpToPower','cwPower'],['cpToJog','cwJog']]) {
    $(button).onclick=()=>{
      const panel=$(id),wrap=panel.closest('details');
      if(wrap)wrap.open=true;
      panel.scrollIntoView({block:'center'});
      const select=$(id+'Arm');
      if(select && !select.disabled && (scope()!=='both'||id==='cwPower')){
        if(id==='cwPower'){
          $('cwPowerConfirm').checked=false;
          $('cwPowerConfirm').dispatchEvent(new Event('change'));
        }
        select.value=scope();
        select.dispatchEvent(new Event('input'));
        select.dispatchEvent(new Event('change'));
      }
      select?.focus({preventScroll:true});
      notify('请在'+(id==='cwJog'?'点动':'电源')+'面板核对操作对象。');
    };
  }
  function detail(arm) {
    const area=$(arm==='left'?'cpLeftDetail':'cpRightDetail'),row=selected[arm];
    area.replaceChildren();
    if(!row) return;
    if(row.target_kind==='JOINTS'){
      const heading=document.createElement('b');heading.textContent=row.label;
      const text=document.createElement('p');text.textContent='关节目标 J1–J6 · '+row.target_joints_rad.map(v=>v*180/Math.PI+'°').join(' / ');
      const note=document.createElement('small');note.textContent=row.note;
      area.append(heading,text,note);return;
    }
    const heading=document.createElement('b');heading.textContent=row.label;
    const text=document.createElement('p');
    const xyz=row.available?'BODY XYZ '+row.target_body_m_rad.slice(0,3).map(v=>(v*1000).toFixed(1)).join(' / ')+' mm · ':'';
    text.textContent=row.available?xyz+'RPY '+row.target_body_m_rad.slice(3).map(v=>(v*180/Math.PI).toFixed(2)).join(' / ')+'° · TCP '+row.tool_id:'该点位尚未保存';
    const actions=document.createElement('div');actions.className='row';
    function button(label,fn) {const b=document.createElement('button');b.type='button';b.textContent=label;b.onclick=fn;actions.append(b);}
    button('调整六维目标',()=> {
      if(!row.available)return;
      const panel=$('cwSixDofEditor') || $('manualSixDof');
      $('mpArm').value=arm;$('mpMode').value=mode();$('mpFrame').value='BODY';$('mpUnit').value='mm';
      row.target_body_m_rad.forEach((value,i)=>$('mp'+i).value=(i<3?value*1000:value*180/Math.PI).toFixed(4));
      $('mpArm').dispatchEvent(new Event('change'));
      $('mpMode').dispatchEvent(new Event('change'));
      const wrapper=panel.closest('details');if(wrapper)wrapper.open=true;
      panel.scrollIntoView({behavior:'smooth',block:'start'});
      $('mpPreview').textContent='已载入 '+row.label+'，可编辑六维目标并重新检查。';
    });
    button('记录当前姿态',async()=> {
      if(busy || !confirm('用'+names[arm]+'当前实际姿态更新“'+row.label+'”？'))return;
      busy=true;controls();
      try {
        const result=await api('/api/operations/saved-poses/capture',{arm,name:row.name,confirm_save:true});
        $('cpResult').textContent='已保存 '+row.label+' 的当前姿态';
        $('cpTechnical').textContent=JSON.stringify(result,null,2);
        await refresh();
      } catch(e){$('cpResult').textContent=e.message;}
      finally {busy=false;invalidateConfirmation();}
    });
    button('关联工位／功能',()=> {
      const value=prompt('输入关联工位或功能编号（保存在本浏览器）',association(row));
      if(value===null)return;
      try {localStorage.setItem('ares-r.pose-association.'+row.pose_id,value.trim());render();}
      catch(e){$('cpResult').textContent='关联保存失败 · '+e.message;}
    });
    const hint=document.createElement('small');hint.textContent=row.note || row.pose_id;
    const link=document.createElement('small');link.textContent=association(row);
    area.append(heading,text,link,actions,hint);
  }
  async function refresh() {
    const first=!catalog;
    catalog=await api('/api/operations/saved-poses');
    for(const arm of ['left','right']) {
      const id=selected[arm]?.pose_id || arm+'/lower_center';
      selected[arm]=catalog.poses.find(row=>row.pose_id===id) ||
        catalog.poses.find(row=>row.arm===arm && row.available);
    }
    renderSpeed(first);render();
  }
  async function waitFor(key,value,ticket,timeout) {
    const expires=Date.now()+timeout;
    while(Date.now()<expires) {
      await sleep(400);
      if(ticket!==generation)throw Error('操作已停止');
      const status=await api('/api/operations/run-status');
      if(ticket!==generation)throw Error('操作已停止');
      if(status[key]!==value)throw Error('执行状态已变更，请核对现场当前任务');
      $('cpTechnical').textContent=JSON.stringify(status,null,2);
      if(status.state==='RUNNING')continue;
      if(status.state!=='SUCCEEDED')throw Error(status.manual_result?.error || status.failure_reason || '执行失败，请展开技术详情');
      return status;
    }
    throw Error('等待执行结果超时，请核对运行状态');
  }
  function selectU(on) {
    if(busy || recovering)return;
    if(on)card.querySelector('[name=cpScope][value=right]').checked=true;
    uReturn=on;
    invalidateConfirmation();render();health(null);
    notify(on?'已选 U 工位右臂回位。先检查，再确认移动。':'已返回通用点位，请重新核对目标。');
  }
  $('cpU').onclick=()=>selectU(!uReturn);
  $('cpUBack').onclick=()=>selectU(false);
  async function runU(execute) {
    if(scope()!=='right' || busy || recovering || !uReturn)return;
    const ticket=++generation, plan=uPreview;
    busy=true;controls();
    try {
      if(!execute) {
        invalidateConfirmation();notify('正在检查 TCP15、关节角和双臂模型…');
        const data=await api('/api/operations/manual-pose/prepare',{
          arm:'right',control_mode:'JAKA_MOVEJ',frame:'BODY',translation_unit:'m',rotation_unit:'rad',
          pose:[.36024603265810795,-.10841377586541506,.8964205315404928,-Math.PI/2,0,0],
          u_return_preset:'u_lower_center_tcp15_v1',joint_speed_rad_s:.15});
        if(ticket!==generation)return;
        $('cpTechnical').textContent=JSON.stringify(data,null,2);
        if(data.preview_kind!=='U_LOWER_CENTER_FIXED_MOVEJ_V1'||data.arm!=='right'||data.control_mode!=='JAKA_MOVEJ'||
            !data.execution_package_ready||!data.plan_id||!data.manifest_hash||!Array.isArray(data.goal_joints_rad)||
            data.goal_joints_rad.length!==6||!uGoal.every((q,i)=>Number.isFinite(data.goal_joints_rad[i])&&Math.abs(q-data.goal_joints_rad[i])<1e-7))
          throw Error('回位关节目标不一致，请刷新后重新检查');
        uPreview={id:data.plan_id,hash:data.manifest_hash,until:Date.now()+45000};
        notify('检查通过 · 未运动。确认工作区无人，特别留意手腕扫掠范围。');
      } else {
        if(!plan || plan.until<=Date.now() || deadline<=Date.now() || !$('cpConfirmed').checked)return;
        invalidateConfirmation();
        displayU({state:'MOVING'});
        notify('正在按已检查的关节目标回位…');
        const ack=await api('/api/operations/manual-pose/execute',{plan_id:plan.id,manifest_hash:plan.hash,
            authorization:'EXECUTE MANUAL POSE',onsite_observer_confirmed:true,command_id:uuid()});
        if(ticket!==generation)return;
        if(ack.plan_id!==plan.id || ack.started!==true)throw Error('启动回执不确定，请核对状态，不要重复执行');
        await waitFor('plan_id',plan.id,ticket,210000);
        notify('右臂已到 U 起点 · TCP15 和关节角回读通过');
      }
    } catch(e) {
      if(ticket===generation){invalidateConfirmation();notify('U 回位未完成 · '+e.message,'error');}
    } finally {busy=false;tick();readU(true);}
  }
  async function run(execute) {
    if(uReturn)return runU(execute);
    if(busy || recovering)return;
    const targets=rows().slice();
    if(!targets.every(row=>row?.available) || mixedTargets())return;
    let requested;
    try {requested=speed();}catch(e){$('cpResult').textContent=e.message;return;}
    const controlMode=mode(),ticket=++generation;
    const completed=[];
    let pending;
    notify('正在准备目标…');
    busy=true;controls();
    try {
      for(const row of targets) {
        pending=row;
        if(ticket!==generation)throw Error('操作已停止');
        if(execute && deadline<=Date.now())throw Error('五分钟现场确认已到期，请重新确认后继续');
        $('cpResult').textContent='正在检查 '+row.label;
        const prepared=await api('/api/operations/saved-poses/prepare',{
          pose_id:row.pose_id,control_mode:controlMode,joint_speed_rad_s:requested,linear_speed_mm_s:requested});
        $('cpTechnical').textContent=JSON.stringify(prepared,null,2);
        if(ticket!==generation)throw Error('操作已停止');
        if(!execute)continue;
        if(deadline<=Date.now())throw Error('现场确认已到期，目标已准备，请重新确认');
        if(row.arm==='right')displayU({state:'MOVING'});
        const started=await api('/api/operations/manual-pose/execute',{
          plan_id:prepared.plan_id,manifest_hash:prepared.manifest_hash,
          authorization:'EXECUTE MANUAL POSE',onsite_observer_confirmed:true,command_id:uuid()});
        $('cpResult').textContent='正在运动 · '+row.label;
        await waitFor('plan_id',prepared.plan_id,ticket,210000);
        completed.push(names[row.arm]);
      }
      $('cpResult').textContent=targets.map(row=>row.label).join('、')+(execute?' · 已到位':' · 检查通过');
    } catch(e){
      if(ticket===generation)notify((completed.length?completed.join('、')+'已到位。':'')+
        (pending?names[pending.arm]+'未完成 · ':'')+e.message,'error');
      invalidateConfirmation();
    }
    finally{busy=false;controls();readU(true);}
  }
  $('cpClear').onclick=async()=>{
    if(busy || !recovering)return;
    const arms=scope()==='both'?['right','left']:[scope()];
    if(!confirm('确认'+title()+'已静止，报警原因已处理，清除'+title()+'故障码？'))return;
    const ticket=++generation;busy=true;invalidateConfirmation();
    const readings={arms:{}};health(null);
    try {
      for(const arm of arms) {
        if(ticket!==generation)throw Error('操作已停止');
        const result=await api('/api/operations/arm-power',{
          arm,operation:'clear_fault',authorization:'SET ARM POWER',onsite_observer_confirmed:true,command_id:uuid()});
        $('cpResult').textContent='正在清除'+names[arm]+'故障';
        const final=await waitFor('command_id',result.command_id,ticket,30000);
        readings.arms[arm]=final.manual_result?.arms?.[arm]?.after;health(readings);
        if(readings.arms[arm]?.errcode!==0)throw Error('故障码回读未确认，请展开技术详情');
      }
      notify(arms.map(arm=>names[arm]).join('、')+'故障码已回读为 0。未恢复运动。');
    }catch(e){if(ticket===generation)notify(e.message,'error');}
    finally{busy=false;controls();}
  };
  $('cpStop').onclick=async()=>{
    generation++;invalidateConfirmation();
    try{await api('/api/operations/stop',{});notify('已请求停止，请核对机械臂状态。');}
    catch(e){$('cpResult').textContent=e.message;}
  };
  $('cpSaveDefault').onclick=()=>{
    try{const value=speed();localStorage.setItem(setting().storage,String(value));renderSpeed(false);$('cpDefault').textContent+=' · 已保存';}
    catch(e){$('cpDefault').textContent=e.message;}
  };
  $('cpConfirmed').onchange=()=>{deadline=$('cpConfirmed').checked?Date.now()+300000:0;tick();};
  $('cpSearch').oninput=matches;
  $('cpRefresh').onclick=async()=>{
    if(busy)return;
    busy=true;invalidateConfirmation();
    try{await refresh();notify('点位已刷新，请核对目标。');}
    catch(e){notify(e.message,'error');}
    finally{busy=false;controls();}
  };
  $('cpScope').onchange=()=>{
    uReturn=false;
    invalidateConfirmation();renderSpeed(true);render();health(null);
    notify(recovering?'操作对象已切换，请重新读取状态。':'已选择'+title()+'，请核对目标。');
  };
  $('cpSpeed').oninput=()=>{invalidateConfirmation();notify('速度已更改，请重新核对。');};
  $('cpMode').onchange=()=>{renderSpeed(true);invalidateConfirmation();notify('运动方式已切换，请核对速度。');};
  $('cpRun').onclick=()=>run(true);
  $('cpCheck').onclick=()=>run(false);
  document.getElementById('stop')?.addEventListener('click',()=>{generation++;invalidateConfirmation();});
  document.addEventListener('ares-manual-authorization-reset',()=>{generation++;invalidateConfirmation();});
  $('uRead').onclick=()=>readU(true);
  new IntersectionObserver(([view])=>{inView=view.isIntersecting;if(inView)readU();}).observe($('uReadout'));
  document.addEventListener('visibilitychange',()=>{if(document.hidden){lastRead=0;displayU({state:'UNKNOWN'});}else readU();});
  setInterval(()=>readU(),2500);
  controls();setInterval(tick,1000);
  refresh().catch(e=>$('cpResult').textContent=e.message);
})();
