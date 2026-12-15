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
      <div class="cp-confirm"><label><input id="cpConfirmed" type="checkbox">已确认全路径净空、现场持续监看且急停可用</label><span id="cpLease"></span></div>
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
  function association(row) {
    const inferred = row.name.startsWith('a0_') ? 'A0 · 料盘天平' :
      row.name.includes('transfer') ? '转场 · RAWU0-08 / RAWU0-09' : '通用 · Utility';
    try {return localStorage.getItem('ares-r.pose-association.'+row.pose_id) || inferred;} catch {return inferred;}
  }
  const rows = () => scope()==='both' ? [selected.right,selected.left] : [selected[scope()]];
  let recovering=false;
  const arms = () => scope()==='both' ? ['right','left'] : [scope()];
  const title = () => scope()==='both' ? '双臂' : names[scope()];
  const label = row => ({
    center:'中心位 · center', low_center:'低位 · low_center',
    lower_center:row.arm==='left'?'更低位（镜像）· lower_center':'更低位 · lower_center'
  }[row.name] || row.label.replace(/^[左右]臂\s*/, ''));
  const family = row => row.name.startsWith('a0_') ? 'A0 · 料盘天平' :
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
    $('cpOrder').textContent=scope()==='both'?'先右臂，再左臂':'仅操作'+title();
  }
  function invalidateConfirmation() {deadline=0;$('cpConfirmed').checked=false;tick();}
  function tick() {
    const remaining=Math.max(0,Math.ceil((deadline-Date.now())/1000));
    if(!remaining) $('cpConfirmed').checked=false;
    $('cpLease').textContent=remaining?'剩余 '+Math.floor(remaining/60)+':'+String(remaining%60).padStart(2,'0'):'有效期 5 分钟';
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
    for(const [key,text] of [['center','中心位'],['lower_center','更低位'],['front_high','前高位'],['joint_zero',scope()==='both'?'双臂关节归零':'关节归零']]) {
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
    recovering=recover;
    $('cpMove').hidden=recover;$('cpRecover').hidden=!recover;
    $('cpMoveTab').setAttribute('aria-pressed',String(!recover));
    $('cpRecoverTab').setAttribute('aria-pressed',String(recover));
    $('cpTrouble').hidden=true;
    if(recover)health(null);
    invalidateConfirmation();
    if(!recover)notify('请核对所选点位，重新确认现场后再移动。');
    else if($('cpResult').dataset.kind!=='error')notify('先读取状态，确认需要处理的机械臂。');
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
  async function run(execute) {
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
    finally{busy=false;controls();}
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
    invalidateConfirmation();renderSpeed(true);render();health(null);
    notify(recovering?'操作对象已切换，请重新读取状态。':'已选择'+title()+'，请核对目标。');
  };
  $('cpSpeed').oninput=()=>{invalidateConfirmation();notify('速度已更改，请重新核对。');};
  $('cpMode').onchange=()=>{renderSpeed(true);invalidateConfirmation();notify('运动方式已切换，请核对速度。');};
  $('cpRun').onclick=()=>run(true);
  $('cpCheck').onclick=()=>run(false);
  document.getElementById('stop')?.addEventListener('click',()=>{generation++;invalidateConfirmation();});
  document.addEventListener('ares-manual-authorization-reset',()=>{generation++;invalidateConfirmation();});
  controls();setInterval(tick,1000);
  refresh().catch(e=>$('cpResult').textContent=e.message);
})();
