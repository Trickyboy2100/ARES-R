(() => {
  const anchor = document.getElementById('manualSixDof');
  if (!anchor) return;
  const card = document.createElement('section');
  card.className = 'card';
  card.id = 'savedArmPoses';
  card.innerHTML = `
    <h3>保存位置 · JAKA 直达</h3>
    <p>选择执行臂和保存位置。MoveJ 为关节运动，MoveL 为 TCP 直线运动。直达模式由 JAKA 控制器执行，沿途需要现场确认净空。</p>
    <div class="row">
      <label>执行臂 <select id="spArm"><option value="right">右臂</option><option value="left">左臂</option></select></label>
      <label>目标位置 <select id="spName" aria-label="已保存的目标位置"></select></label>
      <label>JAKA 运动方式 <select id="spMode"><option value="JAKA_MOVEJ">MoveJ</option><option value="JAKA_MOVEL">MoveL</option></select></label>
    </div>
    <label>请求速度 <input id="spSpeed" type="number" value="0.2" min="0.001" max="0.2" step="0.001"><span id="spUnit">rad/s</span>
      <input id="spSlider" type="range" value="0.2" min="0.001" max="0.2" step="0.001" aria-label="运动速度"></label>
    <p id="spTarget">读取保存位置…</p>
    <label><input type="checkbox" id="spConfirmed">已确认所选臂全路径净空、现场持续监控且急停可用</label>
    <div class="row">
      <button id="spPrepare">检查目标（不运动）</button>
      <button id="spRun" disabled>到所选保存位置</button>
      <button id="spStop">停止运动</button>
      <button id="spSave">保存当前臂姿态到所选位置</button>
      <button id="spRefresh">刷新保存位置</button>
    </div>
    <pre id="spStatus">尚未启动</pre>`;
  anchor.prepend(card);
  const el = id => document.getElementById(id);
  let poses = [], busy = false, activePlan = null, generation = 0;
  const request = async (path, body) => {
    const response = await fetch(path, body === undefined ? {} : {
      method: 'POST', headers: {'Content-Type':'application/json'}, body:JSON.stringify(body)
    });
    const value = await response.json();
    if (!response.ok) throw Error(value.error || response.status);
    return value;
  };
  const selected = () => poses.find(p => p.pose_id === el('spArm').value + '/' + el('spName').value);
  function renderOptions() {
    const select = el('spName'), previous = select.value;
    const rows = poses.filter(p => p.arm === el('spArm').value);
    select.replaceChildren(...rows.map(row => {
      const option = document.createElement('option');
      option.value = row.name;
      option.textContent = row.label + (row.available ? '' : ' · 未保存');
      return option;
    }));
    if (rows.some(row => row.name === previous)) select.value = previous;
  }
  function controls() {
    const row = selected();
    card.querySelectorAll('input,select,button').forEach(node => {
      node.disabled = busy && node.id !== 'spStop';
    });
    el('spPrepare').disabled = busy || !row?.available;
    el('spRun').disabled = busy || !row?.available || !el('spConfirmed').checked;
    el('spSave').disabled = busy || !row;
  }
  function renderTarget() {
    const row = selected();
    el('spTarget').textContent = row?.available
      ? row.label + ' · BODY XYZ ' + row.target_body_m_rad.slice(0,3).map(v => (v*1000).toFixed(1)).join(' / ') +
        ' mm · RPY ' + row.target_body_m_rad.slice(3).map(v => (v*180/Math.PI).toFixed(2)).join(' / ') +
        '° · 版本 ' + row.revision + (row.tool_id != null ? ' · 工具 ' + row.tool_id : '') +
        (row.note ? '\n' + row.note : '')
      : row?.note || '暂无保存记录';
    controls();
  }
  async function refresh() {
    poses = (await request('/api/operations/saved-poses')).poses;
    renderOptions();
    changed();
  }
  function changed() {
    el('spConfirmed').checked = false;
    activePlan = null;
    generation++;
    renderTarget();
  }
  el('spArm').onchange = () => {renderOptions(); changed();};
  el('spName').onchange = changed;
  el('spMode').onchange = () => {
    const linear = el('spMode').value === 'JAKA_MOVEL';
    for (const id of ['spSpeed','spSlider']) {
      Object.assign(el(id), {min:linear?'1':'0.001',max:linear?'100':'0.2',
        step:linear?'1':'0.001',value:linear?'20':'0.2'});
    }
    el('spUnit').textContent = linear ? 'mm/s' : 'rad/s';
    changed();
  };
  for (const id of ['spSpeed','spSlider']) el(id).oninput = () => {
    el(id === 'spSpeed' ? 'spSlider' : 'spSpeed').value = el(id).value;
    changed();
  };
  el('spConfirmed').onchange = controls;
  async function prepare(run) {
    if (busy || (run && !el('spConfirmed').checked)) return;
    busy = true; controls();
    const ticket = ++generation;
    try {
      const speed = Number(el('spSpeed').value);
      if (!el('spSpeed').value || !Number.isFinite(speed) || !el('spSpeed').checkValidity()) throw Error('速度超出有效范围');
      el('spStatus').textContent = '正在读取当前关节与工具，检查目标…';
      const result = await request('/api/operations/saved-poses/prepare', {
        pose_id: selected().pose_id, control_mode:el('spMode').value,
        joint_speed_rad_s:speed, linear_speed_mm_s:speed
      });
      if (ticket !== generation) return;
      el('spStatus').textContent = JSON.stringify(result,null,2);
      if (run) {
        const started = await request('/api/operations/manual-pose/execute', {
          plan_id:result.plan_id, manifest_hash:result.manifest_hash,
          authorization:'EXECUTE MANUAL POSE', onsite_observer_confirmed:true,
          command_id:globalThis.crypto?.randomUUID?.() || ('saved-'+Date.now()+'-'+Math.random().toString(16).slice(2))
        });
        activePlan = result.plan_id;
        el('spStatus').textContent = JSON.stringify(started,null,2);
      }
    } catch (error) {el('spStatus').textContent = error.message;}
    finally {busy = false;el('spConfirmed').checked=false;controls();}
  }
  el('spPrepare').onclick = () => prepare(false);
  el('spRun').onclick = () => prepare(true);
  el('spStop').onclick = async () => {
    generation++;
    try {el('spStatus').textContent = JSON.stringify(await request('/api/operations/stop',{}),null,2);}
    catch(error) {el('spStatus').textContent=error.message;}
  };
  el('spSave').onclick = async () => {
    if (busy || !confirm('用当前真实回读更新'+el('spArm').selectedOptions[0].text+'的'+el('spName').selectedOptions[0].text+'？旧记录将保存在证据目录。')) return;
    busy=true; controls();
    try {
      const result = await request('/api/operations/saved-poses/capture',{
        arm:el('spArm').value,name:el('spName').value,confirm_save:true
      });
      el('spStatus').textContent=JSON.stringify(result,null,2);
      await refresh();
    } catch(error) {el('spStatus').textContent=error.message;}
    finally {busy=false;changed();}
  };
  el('spRefresh').onclick = () => refresh().catch(error => el('spStatus').textContent=error.message);
  setInterval(async () => {
    if (!activePlan) return;
    try {
      const status = await request('/api/operations/run-status');
      if (status.plan_id === activePlan) el('spStatus').textContent=JSON.stringify(status,null,2);
    } catch(error) {el('spStatus').textContent='状态读取失败，可重连查询。'+error.message;}
  },1500);
  refresh().catch(error => el('spStatus').textContent=error.message);
})();
