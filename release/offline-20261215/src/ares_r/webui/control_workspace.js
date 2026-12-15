(() => {
  const $=id=>document.getElementById(id), isOperations=document.documentElement.dataset.aresPage==='operations';
  const header=document.querySelector('body>header'), stop=header.querySelector('.stop'), identity=$('identity');
  const theme=header.querySelector('.ares-theme-control');
  const brand=document.createElement('div');brand.className='cw-brand';brand.innerHTML='<b>ARES<span style="color:var(--cw-accent)"> / R</span></b><small>ROBOT WORKSPACE</small>';
  const nav=document.createElement('nav');nav.className='cw-nav';nav.setAttribute('aria-label','主导航');
  nav.innerHTML=`<a href="/" ${!isOperations?'aria-current="page"':''}>场景监控</a><a href="/operations#manualSixDof" ${isOperations?'aria-current="page"':''}>手动操作</a><a href="/demo-console">机器人功能</a><a href="/demo-handbook">功能手册</a>`;
  header.replaceChildren(brand,nav);if(theme)header.append(theme);if(stop)header.append(stop);if(identity)header.append(identity);
  if(!isOperations){
    const legend=$('legend');if(legend)$('view').append(legend);
    const settings=$('slamYaw')?.closest('section');if(settings){const d=document.createElement('details');d.className='card cw-home-settings';d.innerHTML='<summary>场景设置 · SLAM 容差</summary>';settings.before(d);d.append(settings);}
    const arrange=()=>{const right=document.querySelector('aside.right');const mirror=right?.querySelector('.card');if(mirror){const d=document.createElement('details');d.innerHTML='<summary>双臂镜像控制</summary>';mirror.before(d);d.append(mirror);}
      const entry=document.createElement('section');entry.innerHTML='<h3>操作入口</h3><p class="small">手动控制与功能执行各自集中，场景在此监看。</p><p><a href="/operations#manualSixDof">夹爪 · 常用点位 · 点动 · 上下电 →</a></p><p><a href="/demo-console">机器人功能控制台 →</a></p>';right?.prepend(entry);};
    if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',arrange);else arrange();return;
  }
  const manual=$('manual'), saved=$('savedArmPoses'), pose=$('manualSixDof');
  const gripper=manual.querySelector('[data-range]')?.closest('.card');
  if(!manual||!saved||!pose||!gripper)return;
  gripper.id='cwGripper';
  const hero=document.createElement('div');hero.className='cw-hero';hero.innerHTML='<div class="cw-eyebrow">MANUAL CONTROL</div><h1>手动操作</h1><p>常用点位 · 夹爪与 TCP · 坐标点动 · 故障恢复</p>';
  const primary=document.createElement('div');primary.className='cw-grid cp-workbench';primary.append(saved);
  for(const [card,text] of [[gripper,'02 / TOOL CONTROL'],[saved,'01 / COMMON POSITIONS']]){const k=document.createElement('div');k.className='cw-kicker';k.textContent=text;card.prepend(k);}
  const force=document.createElement('details');const fs=document.createElement('summary');fs.textContent='夹持力设定';force.append(fs);
  const h4=gripper.querySelector('h4');if(h4){let node=h4.nextSibling;while(node){const next=node.nextSibling;force.append(node);node=next;}h4.remove();gripper.append(force);}
  const presets=document.createElement('div');presets.className='cw-preset';
  for(const value of [0,40,100]){const b=document.createElement('button');b.type='button';b.textContent=value===0?'填入闭合 0%':value===100?'填入全开 100%':'填入 40%';b.onclick=()=>{const n=gripper.querySelector('[data-value]');if(n.disabled)return;n.value=value;n.dispatchEvent(new Event('input'));};presets.append(b);}
  gripper.querySelector('[data-status]').before(presets);
  const advanced=document.createElement('details');advanced.className='card cw-advanced';advanced.innerHTML='<summary>高级调试 · 旧版规划、关节调整、底盘与镜像</summary>';
  const poseDetails=document.createElement('details');poseDetails.className='card';poseDetails.innerHTML='<summary>六维目标输入 · JAKA / cuRobo</summary>';poseDetails.append(pose);pose.classList.remove('card');
  const secondary=document.createElement('div');secondary.className='cw-grid';
  const jog=document.createElement('section');jog.className='card';jog.id='cwJog';
  jog.innerHTML=`<div class="cw-kicker">03 / CARTESIAN JOG</div><h3>坐标点动 · 双臂</h3><div class="row"><label>执行臂<select id="cwJogArm"><option value="right">右臂</option><option value="left">左臂</option></select></label><label>参考坐标<select id="cwJogFrame"><option>BODY</option><option>TCP</option></select></label><label>控制方式<select id="cwJogMode"><option value="JAKA_MOVEL">JAKA MoveL</option><option value="CUROBO_SERVOJ">cuRobo → ServoJ</option></select></label></div><p class="muted" id="cwJogNote"></p><div class="row"><label>平移步长 mm<input id="cwJogMM" type="number" value="5" min="0.1" max="50" step="0.1"></label><label>旋转步长 °<input id="cwJogDeg" type="number" value="1" min="0.1" max="10" step="0.1"></label><label>MoveL 速度 mm/s<input id="cwJogSpeed" type="number" value="10" min="1" max="20" step="1"></label></div><div class="cw-jog-axes">${['X','Y','Z','RX','RY','RZ'].map(axis=>`<div class="cw-axis"><strong>${axis}</strong><button data-jog-axis="${axis}" data-sign="-1" aria-label="${axis} 负方向">−</button><button data-jog-axis="${axis}" data-sign="1" aria-label="${axis} 正方向">＋</button></div>`).join('')}</div><p class="muted">方向按钮只准备一个步进。旋转围绕当前 TCP 原点；MoveL 不做点云避障。改变输入后需重新准备。</p><div id="cwJogResult" class="cw-message" role="status">选择坐标系与方向，准备本次步进。</div><label class="cw-inline-check"><input id="cwJogConfirm" type="checkbox">已核对所选臂与路径净空，现场监看且急停可用</label><div class="row"><button id="cwJogExecute" class="cw-primary" disabled>执行本次步进</button><button id="cwJogStop">停止</button><a href="/" target="_blank" rel="noopener">查看场景</a></div>`;
  const power=document.createElement('section');power.className='card';power.id='cwPower';
  power.innerHTML=`<div class="cw-kicker">04 / ARM POWER</div><h3>机械臂上下电</h3><p class="muted">控制机械臂本体电源与使能，工控机保持运行。</p><div class="row"><label>操作对象<select id="cwPowerArm"><option value="right">右臂</option><option value="left">左臂</option><option value="both" selected>双臂 · 依次执行</option></select></label><button id="cwPowerRead">读取电源状态</button></div><div id="cwPowerResult" class="cw-message" role="status">尚未读取。页面打开不会上电、使能或断电。</div><label class="cw-inline-check"><input id="cwPowerConfirm" type="checkbox">已停止任务并确认机械臂静止；人员远离，负载已妥善支撑，允许使能或断电</label><p id="cwPowerLease" class="muted">现场确认有效期 5 分钟</p><div class="cw-power-actions"><button id="cwPowerOn" disabled>上电并使能</button><button id="cwPowerOff" disabled>下使能并断电</button></div><p class="muted">上电：电源回读确认 → 使能。断电：下使能回读确认 → 断电。任何一步不确认即停止；故障不自动清除。</p><details><summary>ART 命令</summary><pre>arm power status both\narm power on right --confirmed --request-id 唯一请求ID\narm power off right --confirmed --request-id 唯一请求ID</pre></details>`;
  const powerDetails=document.createElement('details');powerDetails.className='card cp-power';
  powerDetails.innerHTML='<summary>机械臂上下电与使能</summary>';powerDetails.append(power);
  power.classList.remove('card');
  const jogDetails=document.createElement('details');jogDetails.className='card';jogDetails.innerHTML='<summary>坐标点动 · 小步调试</summary>';jogDetails.append(jog);
  for(const child of [...manual.children])advanced.append(child);
  secondary.className='cp-side';secondary.append(gripper,jogDetails,powerDetails);
  primary.append(secondary);manual.replaceChildren(hero,primary,poseDetails,advanced);
  // Keep the historical deep link as the landing point for the entire workspace.
  pose.id='cwSixDofEditor';hero.id='manualSixDof';
  const manualTab=document.querySelector('[data-page=manual]');manualTab.textContent='手动操作';manualTab.parentElement.prepend(manualTab);manualTab.click();
  document.querySelector('[data-page=berths]').textContent='偏置设置';
  const id=()=>globalThis.crypto?.randomUUID?.()||Date.now()+'-'+Math.random().toString(16).slice(2);
  const post=async(path,body)=>{const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const v=await r.json();if(!r.ok)throw Error(v.error||r.status);return v;};
  let prepared=null,jogBusy=false,epoch=0,jogRun=null,powerBusy=false,powerRun=null,powerUntil=0;
  const invalid=()=>{epoch++;prepared=null;$('cwJogConfirm').checked=false;$('cwJogExecute').disabled=true;};
  document.addEventListener('ares-manual-authorization-reset',invalid);
  const note=()=>{$('cwJogNote').textContent=$('cwJogFrame').value==='BODY'?'BODY：+X 前、+Y 左、+Z 上。左右臂共用同一组车体轴。':'TCP：沿所选臂当前工具的局部 X/Y/Z 轴；不是另一臂的 TCP，也不做镜像。';};note();
  jog.querySelectorAll('input:not([type=checkbox]),select').forEach(c=>c.addEventListener('input',()=>{invalid();note();$('cwJogResult').textContent='输入已变化，请重新选择方向准备。';}));
  const lockJog=busy=>{jogBusy=busy;jog.querySelectorAll('[data-jog-axis],input:not([type=checkbox]),select').forEach(c=>c.disabled=busy);$('cwJogExecute').disabled=busy||!prepared||!$('cwJogConfirm').checked;};
  jog.querySelectorAll('[data-jog-axis]').forEach(button=>button.onclick=async()=>{
    if(jogBusy)return;invalid();const generation=epoch,axis=button.dataset.jogAxis;lockJog(true);$('cwJogResult').textContent='正在读取当前 TCP 并准备单次步进；尚未运动…';
    try{const step=Number($(axis.startsWith('R')?'cwJogDeg':'cwJogMM').value)*Number(button.dataset.sign);const v=await post('/api/operations/manual-jog/prepare',{arm:$('cwJogArm').value,control_mode:$('cwJogMode').value,linear_speed_mm_s:Number($('cwJogSpeed').value),jog:{frame:$('cwJogFrame').value,axis,step}});if(generation!==epoch)return;prepared=v;const p=v.target_body_m_rad;$('cwJogResult').textContent=`${v.arm==='right'?'右臂':'左臂'} · ${$('cwJogFrame').value} ${axis} ${step>0?'+':''}${step}${axis.startsWith('R')?'°':' mm'} · 已准备（30秒有效）。BODY目标 ${p.slice(0,3).map(x=>(x*1000).toFixed(1)).join(' / ')} mm。`;}catch(e){if(generation===epoch)$('cwJogResult').textContent='准备失败：'+e.message;}finally{lockJog(false);}
  });
  $('cwJogConfirm').onchange=()=>lockJog(jogBusy);
  $('cwJogExecute').onclick=async()=>{if(!prepared||jogBusy||!$('cwJogConfirm').checked)return;const p=prepared;invalid();lockJog(true);try{const v=await post('/api/operations/manual-pose/execute',{plan_id:p.plan_id,manifest_hash:p.manifest_hash,authorization:'EXECUTE MANUAL POSE',onsite_observer_confirmed:true,command_id:id()});jogRun=v.plan_id;$('cwJogResult').textContent='步进已提交，等待实际到位回读…';}catch(e){$('cwJogResult').textContent='执行未确认：'+e.message;lockJog(false);}};
  const cancel=()=>{invalid();};$('stop')?.addEventListener('click',cancel);
  $('cwJogStop').onclick=async()=>{invalid();try{await post('/api/operations/stop',{});$('cwJogResult').textContent='已请求停止，等待执行器退出。';}catch(e){$('cwJogResult').textContent=e.message;}};
  const lockPower=busy=>{powerBusy=busy;const confirmed=$('cwPowerConfirm').checked && Date.now()<powerUntil;$('cwPowerArm').disabled=busy;$('cwPowerRead').disabled=busy;$('cwPowerOn').disabled=busy||!confirmed;$('cwPowerOff').disabled=busy||!confirmed;};
  $('cwPowerConfirm').onchange=()=>{powerUntil=$('cwPowerConfirm').checked?Date.now()+300000:0;lockPower(powerBusy);};$('cwPowerArm').onchange=()=>{$('cwPowerResult').textContent='操作对象已切换，请重新读取。';lockPower(false);};
  const renderPower=v=>Object.entries(v.arms||{}).map(([a,s])=>`${a==='right'?'右臂':'左臂'}：${s.error?'未知 · '+s.error: `电源${s.power?'开':'关'} / ${s.enable?'已使能':'未使能'} / 故障码 ${s.errcode}`}`).join('\n');
  async function powerCommand(operation){if(powerBusy)return;if(operation!=='status'&&(!$('cwPowerConfirm').checked||Date.now()>=powerUntil))return;const arm=$('cwPowerArm').value;lockPower(true);$('cwPowerResult').textContent=operation==='status'?'正在只读查询…':'正在执行电源顺序，请勿重复操作…';try{if(operation!=='status'){invalid();document.dispatchEvent(new Event('ares-manual-authorization-reset'));}const v=await post('/api/operations/arm-power',{arm,operation,authorization:'SET ARM POWER',onsite_observer_confirmed:true,command_id:operation==='status'?undefined:id()});if(operation==='status'){$('cwPowerResult').textContent=renderPower(v);lockPower(false);}else{powerRun=v.command_id;}}catch(e){powerUntil=0;$('cwPowerConfirm').checked=false;$('cwPowerResult').textContent='操作未确认：'+e.message;lockPower(false);}}
  setInterval(()=>{const seconds=Math.max(0,Math.ceil((powerUntil-Date.now())/1000));if(!seconds)$('cwPowerConfirm').checked=false;$('cwPowerLease').textContent=seconds?'现场确认有效 · '+Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0'):'现场确认有效期 5 分钟';lockPower(powerBusy);},1000);
  $('stop')?.addEventListener('click',()=>{powerUntil=0;$('cwPowerConfirm').checked=false;lockPower(powerBusy);});
  $('cwPowerRead').onclick=()=>powerCommand('status');$('cwPowerOn').onclick=()=>powerCommand('on');$('cwPowerOff').onclick=()=>powerCommand('off');
  setInterval(async()=>{if(!jogRun&&!powerRun)return;try{const r=await fetch('/api/operations/run-status');const s=await r.json();if(!r.ok)throw Error(s.error||r.status);if(jogRun&&s.plan_id===jogRun&&s.state!=='RUNNING'){$('cwJogResult').textContent=s.state==='SUCCEEDED'?'本次步进已到位。下次点动将重新读取实际 TCP。':'步进停止或失败，请核对：'+JSON.stringify(s.manual_result||s.state);jogRun=null;lockJog(false);}if(powerRun&&s.command_id===powerRun&&s.state!=='RUNNING'){const result=s.manual_result||{};if(s.state!=='SUCCEEDED'){powerUntil=0;$('cwPowerConfirm').checked=false;}$('cwPowerResult').textContent=(s.state==='SUCCEEDED'?'电源操作已回读确认':'电源操作未完成，请只读核对')+'\n'+JSON.stringify(result,null,2);powerRun=null;lockPower(false);}}catch(e){if(powerRun)$('cwPowerResult').textContent='状态连接失败；不要重发电源命令。'+e.message;if(jogRun)$('cwJogResult').textContent='状态连接失败；不要重复执行。'+e.message;}},1500);
})();

// Manual tool selection shares the gripper's arm selector, never its command.
(() => {
  const panel = document.getElementById('cwGripper');
  if (!panel) return;
  const arm = panel.querySelector('[data-arm]');
  const section = document.createElement('section');
  section.dataset.tcp = '';
  section.innerHTML = `
    <div class="tcp-head"><strong>手动切换 TCP</strong><span id="tcpDefault">读取默认定义中…</span></div>
    <div class="tcp-arm" id="tcpProfile"></div>
    <div class="tcp-line">
      <button type="button" id="tcpRead" disabled>读取工具</button>
      <select id="tcpTarget" aria-label="目标 TCP" disabled></select>
      <button type="button" id="tcpSelect" disabled>切换 TCP</button>
    </div>
    <div id="tcpPreview"></div>
    <div role="status" id="tcpStatus"></div>`;
  panel.append(section);
  const el = id => section.querySelector('#tcp'+id);
  const read = el('Read'), target = el('Target'), apply = el('Select');
  let defaults, snapshot, timer, pending = false;
  const name = () => arm.value === 'left' ? '左臂' : '右臂';
  const describe = row => {
    const v = row.mm_deg.map(x => Number(x.toFixed(3)));
    return 'XYZ  '+v.slice(0,3).join(' / ')+' mm　RPY  '+v.slice(3).join(' / ')+'°';
  };
  async function request(body) {
    const response = await fetch('/api/operations/tcp', {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
    });
    const data = await response.json();
    if (!response.ok) throw Error(data.error || response.status);
    return data;
  }
  function reset(note) {
    clearTimeout(timer);
    snapshot = null;
    target.replaceChildren(new Option('选择目标 TCP',''));
    target.disabled = apply.disabled = true;
    el('Preview').textContent = '';
    el('Status').textContent = note || name()+' · 当前启用槽位未读取';
  }
  function profile() {
    reset();
    if (!defaults) return;
    const {left, right} = defaults.arms;
    el('Default').textContent = left.slot===right.slot ? '双臂默认 TCP'+left.slot :
      '默认 左 TCP'+left.slot+' · 右 TCP'+right.slot;
    el('Profile').textContent = name()+'默认 · '+describe(defaults.arms[arm.value]);
  }
  function busy(value) {
    pending = value;
    read.disabled = value;
    panel.querySelectorAll('button,input,select').forEach(c => {
      if (!c.closest('[data-tcp]')) c.disabled = value;
    });
  }
  const chosen = () => snapshot?.tools.find(t => String(t.slot)===target.value);
  target.onchange = () => {
    const t = chosen();
    apply.disabled = !t || !!t.blocked || t.slot===snapshot.active || !snapshot.token;
    el('Preview').textContent = t ? '目标 · '+describe(t)+
      (t.slot!==defaults.arms[arm.value].slot ? '。使用非默认工具时，要求默认 TCP 的功能将被拦截。' : '') : '';
  };
  arm.addEventListener('change', profile);
  async function loadDefaults() {
    defaults = await request({operation:'defaults'});
    profile();
  }
  read.onclick = async () => {
    if (pending || arm.disabled) return;
    busy(true);
    reset(name()+' · 正在读取控制器…');
    try {
      if (!defaults) await loadDefaults();
      const data = await request({operation:'read',arm:arm.value});
      if (data.arm!==arm.value || data.revision!==defaults.revision) {
        await loadDefaults();
        throw Error('默认定义已更新，请重新读取');
      }
      snapshot = data;
      const slot = defaults.arms[arm.value].slot;
      const current = data.tools.find(t=>t.slot===data.active);
      const standard = data.tools.find(t=>t.slot===slot);
      const stamp = new Date(data.captured_at*1000).toLocaleTimeString('zh-CN',{hour12:false});
      const note = name()+' · '+stamp+' 回读 TCP'+data.active+
        (data.active===0?'（法兰中心）':data.active===slot && !current.blocked?'（默认）':'')+
        ' · '+describe(current);
      const warning = !standard ? '默认槽位未读到' : standard.blocked;
      el('Status').textContent = [note, warning, data.reason].filter(Boolean).join(' · ');
      for (const t of [...data.tools].sort((a,b)=>Number(b.slot===slot)-Number(a.slot===slot))) {
        const label = t.slot===slot ? '默认' : t.slot===0 ? '法兰中心' : '已有工具';
        const option = new Option('TCP'+t.slot+' · '+label+
          (t.blocked?' · '+t.blocked:t.slot===data.active?' · 当前':''),String(t.slot));
        option.disabled = !!t.blocked || t.slot===data.active;
        target.add(option);
      }
      target.disabled = !data.token;
      if (data.token && standard && !standard.blocked && slot!==data.active) target.value=String(slot);
      target.onchange();
      timer=setTimeout(()=>reset(name()+' · 回读已过期，请重新读取工具'),data.ttl*1000);
    } catch (e) { reset('读取失败 · '+e.message); }
    finally { busy(false); }
  };
  apply.onclick = async () => {
    if (pending || arm.disabled || apply.disabled) return;
    const t = chosen(), side = arm.value, {token,active} = snapshot;
    const label = name()+'  TCP'+active+' → TCP'+t.slot;
    if (!confirm(label+'\n'+describe(t)+'\n请确认机械臂停稳、未持物，工具与实物相符。切换会影响后续点动和规划，已有手动规划需重做。')) return;
    busy(true);
    reset('正在切换并回读…');
    document.dispatchEvent(new Event('ares-manual-authorization-reset'));
    try {
      const result = await request({
        operation:'select', arm:side, slot:t.slot, token,
        command_id:'tcp-'+Date.now()+'-'+Math.random().toString(16).slice(2),
        authorization:'SELECT '+side.toUpperCase()+' TCP'+t.slot, onsite_observer_confirmed:true
      });
      if (!result.verified || result.arm!==side || result.active!==t.slot) throw Error('回读未确认');
      reset(label+' · 回读已确认 · '+describe(result.tool));
    } catch(e) { reset('切换未确认，请重新读取工具 · '+e.message); }
    finally { busy(false); }
  };
  reset();
  loadDefaults().catch(()=>{el('Default').textContent='默认定义暂不可用，请重读';})
    .finally(()=>{read.disabled=false;});
})();
