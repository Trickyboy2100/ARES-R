(() => {
  const host = document.querySelector('#manual');
  if (!host) return;
  const panel = document.createElement('section'); panel.className = 'card';
  panel.innerHTML = `<h3>手动工具头控制</h3>
    <p class="muted">0% = 闭合，100% = 全开；这是开度指令，并非已标定的角度。仅本次手动指令，不改 Demo 参数。</p>
    <div class="row"><label>操作臂 <select data-arm><option value="right">右臂</option><option value="left">左臂</option></select></label>
    <label>夹爪开度 % <input data-value type="number" min="0" max="100" step="0.1" value="40"></label>
    <input data-range aria-label="夹爪目标开度" type="range" min="0" max="100" step="0.1" value="40" style="width:260px">
    <span data-raw>原始值 400 / 1000</span></div>
    <div class="row"><button data-read>读取实际开度</button><button data-set>执行开度</button></div>
    <p class="muted">拖动不会运动，点击执行才发送。任务运行中不可插入手动指令；夹持物体时打开会释放物体。</p>
    <p data-status role="status">尚未读取；输入40%为待发送目标，不代表实际状态。</p>
    <h4>夹持力设定</h4>
    <div class="row">
      <label>力控阈值（原始值）
        <input data-force type="number" min="100" max="1000" step="1" placeholder="100–1000">
      </label>
      <button type="button" data-force-read>读取力设定</button>
      <button type="button" data-force-set>应用力设定</button>
    </div>
    <p class="muted">1000 是控制器设定上限。这里设置的是闭合时的力控阈值，实际受力需另行测量。应用会修改所选夹爪的设备设定。</p>
    <p data-force-status role="status">尚未读取力设定。</p>`;
  host.prepend(panel);
  const get = s => panel.querySelector(s), number = get('[data-value]'), range = get('[data-range]');
  let pending = false;
  function sync(source, destination) {
    destination.value = source.value;
    get('[data-raw]').textContent = `原始值 ${Math.round(Number(source.value)*10)} / 1000`;
  }
  number.oninput = () => sync(number, range); range.oninput = () => sync(range, number);
  const forceInput = get('[data-force]');
  const forceStatus = get('[data-force-status]');
  function setPending(value) {
    pending = value;
    panel.querySelectorAll('button,input,select').forEach(control => { if (!control.closest('[data-tcp]')) control.disabled = value; });
  }
  get('[data-arm]').onchange = () => {
    get('[data-status]').textContent = '夹爪已切换，请读取实际开度。';
    forceInput.value = '';
    forceStatus.textContent = '夹爪已切换，请读取力设定。';
  };
  async function send(operation) {
    if (pending) return;
    const value = Number(number.value), arm = get('[data-arm]').value;
    if (operation === 'set' && (number.value.trim() === '' || !Number.isFinite(value) || value < 0 || value > 100)) {
      get('[data-status]').textContent = '请输入0–100%的开度'; return;
    }
    setPending(true);
    get('[data-status]').textContent = operation === 'set' ? '正在发送并回读，请勿重复点击…' : '正在读取…';
    try {
      const response = await fetch('/api/operations/gripper', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({arm, operation, position_raw:Math.round(value*10), authorization:'SET MANUAL GRIPPER',
          command_id: operation === 'set' ? `gripper-${Date.now()}-${Math.random().toString(16).slice(2)}` : undefined})});
      const result = await response.json(); if (!response.ok) throw Error(result.error || response.status);
      const actual = result.actual_raw;
      get('[data-status]').textContent = `${arm === 'right' ? '右' : '左'}夹爪 · ` +
        (actual === undefined ? `回读失败：${result.error || result.state}；请先读取状态，不自动重发` :
          `实际 ${(actual/10).toFixed(1)}%（${actual}/1000）` + (operation === 'set' ?
          ` · 目标 ${value.toFixed(1)}%` + (result.target_reached ? ' · 已到目标范围' : ' · 尚未到目标范围，可能受夹持物体限制') : ''));
    } catch (error) { get('[data-status]').textContent = `请求失败：${error.message}；不会自动重发`; }
    finally { setPending(false); }
  }
  async function sendForce(operation) {
    if (pending) return;
    const setting = operation === 'set_force';
    const force = forceInput.valueAsNumber;
    const arm = get('[data-arm]').value;
    if (setting && (!Number.isInteger(force) || force < 100 || force > 1000)) {
      forceStatus.textContent = '请输入 100–1000 的整数。';
      return;
    }

    setPending(true);
    forceStatus.textContent = setting ? '正在应用并回读…' : '正在读取力设定…';
    try {
      const body = { arm, operation };
      if (setting) Object.assign(body, { force_raw: force, authorization: 'SET MANUAL GRIPPER FORCE' });
      const response = await fetch('/api/operations/gripper', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const result = await response.json();
      if (!response.ok) throw Error(result.error || response.status);
      const name = arm === 'right' ? '右夹爪' : '左夹爪';
      const actual = result.force_setting_raw;
      if (result.state === 'FORCE_READBACK_MISMATCH') {
        forceStatus.textContent = `${name} · 目标 ${force}，设备回读 ${actual} / 1000，请核对`;
      } else if (result.state === 'SUCCEEDED' && Number.isInteger(actual)) {
        forceInput.value = actual;
        forceStatus.textContent = `${name} · 当前力设定 ${actual} / 1000` +
          (setting ? ' · 已应用并确认' : '');
      } else {
        throw Error(result.error || result.state || '设备未返回力设定');
      }
    } catch (error) {
      forceStatus.textContent = setting
        ? `设定未确认：${error.message}。请先读取当前设定。`
        : `读取失败：${error.message}`;
    } finally {
      setPending(false);
    }
  }

  get('[data-force-read]').onclick = () => sendForce('read_force');
  get('[data-force-set]').onclick = () => sendForce('set_force');
  get('[data-read]').onclick = () => send('read'); get('[data-set]').onclick = () => send('set');
})();
