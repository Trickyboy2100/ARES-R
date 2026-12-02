(() => {
  const host = document.querySelector('#manual');
  if (!host) return;
  const panel = document.createElement('section'); panel.className = 'card';
  panel.innerHTML = `<h3>夹爪手动开度 Override</h3>
    <p class="muted">0% = 闭合，100% = 全开；这是开度指令，并非已标定的角度。仅本次手动指令，不改 Demo 参数。</p>
    <div class="row"><label>夹爪 <select data-arm><option value="right">右夹爪</option><option value="left">左夹爪</option></select></label>
    <label>目标开度 % <input data-value type="number" min="0" max="100" step="0.1" value="40"></label>
    <input data-range aria-label="夹爪目标开度" type="range" min="0" max="100" step="0.1" value="40" style="width:260px">
    <span data-raw>原始值 400 / 1000</span></div>
    <div class="row"><button data-read>读取实际开度</button><button data-set>执行开度</button></div>
    <p class="muted">拖动不会运动，点击执行才发送。任务运行中不可插入手动指令；夹持物体时打开会释放物体。</p>
    <p data-status role="status">尚未读取；输入40%为待发送目标，不代表实际状态。</p>`;
  host.prepend(panel);
  const get = s => panel.querySelector(s), number = get('[data-value]'), range = get('[data-range]');
  let pending = false;
  function sync(source, destination) {
    destination.value = source.value;
    get('[data-raw]').textContent = `原始值 ${Math.round(Number(source.value)*10)} / 1000`;
  }
  number.oninput = () => sync(number, range); range.oninput = () => sync(range, number);
  get('[data-arm]').onchange = () => { get('[data-status]').textContent = '夹爪已切换，请读取实际开度。'; };
  async function send(operation) {
    if (pending) return;
    const value = Number(number.value), arm = get('[data-arm]').value;
    if (operation === 'set' && (number.value.trim() === '' || !Number.isFinite(value) || value < 0 || value > 100)) {
      get('[data-status]').textContent = '请输入0–100%的开度'; return;
    }
    pending = true; panel.querySelectorAll('button,input,select').forEach(x => x.disabled = true);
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
    finally { pending = false; panel.querySelectorAll('button,input,select').forEach(x => x.disabled = false); }
  }
  get('[data-read]').onclick = () => send('read'); get('[data-set]').onclick = () => send('set');
})();
