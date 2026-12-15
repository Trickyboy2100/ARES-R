(() => {
  const manual = document.getElementById('manual');
  if (!manual) return;
  const panel = document.createElement('section');
  panel.className = 'card';
  panel.id = 'baseMotionControl';
  panel.innerHTML = `
    <h3>底盘驻车与移动授权</h3>
    <p class="muted">锁定后，ARES-R 不再发出新的底盘移动或任务启动请求。刷新或服务重启后保持锁定。</p>
    <p id="baseLockState" role="status">正在读取移动授权…</p>
    <p id="baseControllerState" class="muted">底盘控制器：待读取</p>
    <div class="row">
      <button type="button" id="baseMotionLock">锁定移动并停止</button>
      <button type="button" id="baseMotionStop" class="stop">仅停止底盘</button>
      <button type="button" id="baseMotionRead">刷新状态</button>
    </div>
    <label class="cw-inline-check"><input id="baseUnlockConfirm" type="checkbox">
      已在现场确认任务结束，允许重新接收底盘移动命令
    </label>
    <button type="button" id="baseMotionUnlock" disabled>解除移动锁定</button>
    <p id="baseMotionResult" role="status"></p>
    <p class="muted">物理驻车／驱动禁用：未接入回读。厂商界面、手柄和其他客户端由现场单独管控。</p>`;
  const power = document.getElementById('cwPower')?.closest('details');
  if (power) power.after(panel);
  else manual.prepend(panel);

  const get = id => panel.querySelector('#' + id);
  const api = '/api/operations/base-motion-control';
  const confirmation = get('baseUnlockConfirm');
  let current = null;
  let busy = false;

  function adjustButtons() {
    get('baseMotionLock').disabled = busy;
    get('baseMotionStop').disabled = busy;
    get('baseMotionRead').disabled = busy;
    confirmation.disabled = busy || !current?.lock?.locked || !current.lock.revision;
    get('baseMotionUnlock').disabled = confirmation.disabled || !confirmation.checked ||
      current.controller.state !== 'IDLE';
  }

  function show(value) {
    const changed = current?.lock?.revision !== value.lock.revision;
    current = value;
    if (changed) confirmation.checked = false;
    const lock = value.lock;
    get('baseLockState').textContent = lock.error
      ? '锁定文件无法读取，移动请求已阻止'
      : lock.locked ? 'ARES-R 底盘移动已锁定' : 'ARES-R 底盘移动未锁定';
    get('baseControllerState').textContent = '底盘控制器 · ' +
      (value.controller.description || value.controller.state);
    adjustButtons();
  }

  async function act(operation) {
    if (busy) return;
    if (operation === 'unlock' && get('baseMotionUnlock').disabled) return;
    busy = true;
    adjustButtons();
    const result = get('baseMotionResult');
    result.textContent = '正在读取或更新…';
    try {
      const reading = operation === 'status';
      const body = {operation};
      if (operation === 'lock') body.authorization = 'LOCK BASE MOTION';
      if (operation === 'unlock') Object.assign(body, {
        authorization: 'UNLOCK BASE MOTION',
        onsite_confirmed: confirmation.checked,
        expected_revision: current.lock.revision
      });
      const response = await fetch(api, reading ? {cache:'no-store'} : {
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
      });
      const value = await response.json();
      if (!response.ok) throw Error(value.error || '读取或更新失败');
      show(value);
      const stop = value.stop_result || (operation !== 'unlock' ? value.lock.stop_result : null);
      const stopError = value.stop_error || value.lock.stop_error;
      if (stop === 'UNCONFIRMED') result.textContent = '停止结果未确认 · ' + (stopError || '请复核现场');
      else if (stop === 'CONTROLLER_REPLIED') result.textContent = '底盘已回复停止请求。请核对上方控制器状态。';
      else if (stop === 'IN_PROGRESS') result.textContent = '已锁定；上一条停止请求结果未知。';
      else if (operation === 'unlock') result.textContent = '锁定已解除，等待新的人工下发指令。';
      else result.textContent = '';
    } catch (error) {
      current = null;
      get('baseLockState').textContent = '状态未确认 · 请刷新核对';
      get('baseControllerState').textContent = '底盘控制器 · 未确认';
      result.textContent = error.message;
    } finally {
      confirmation.checked = false;
      busy = false;
      adjustButtons();
    }
  }

  confirmation.onchange = adjustButtons;
  get('baseMotionRead').onclick = () => act('status');
  get('baseMotionLock').onclick = () => act('lock');
  get('baseMotionStop').onclick = () => act('stop');
  get('baseMotionUnlock').onclick = () => act('unlock');
  act('status');
})();
