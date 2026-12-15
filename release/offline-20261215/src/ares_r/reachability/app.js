"use strict";
const $ = (id) => document.getElementById(id);
const labels = ["受限", "临界", "可达"];
const colors = ["#593340", "#ab762f", "#167967"];
const controls = [
  ["x", "底盘 X · 前后", "mm", 1],
  ["y", "底盘 Y · 左右", "mm", 1],
  ["yaw", "偏航角", "°", 0.5],
  ["height", "上层高度变化", "mm", 1],
];
let catalog,
  custom = null,
  selected = "RB2F5",
  last = null,
  pinned = null,
  grid = null,
  geometry;
let params = { x: 0, y: 0, yaw: 0, height: 0 };
let generation = 0,
  mapKey = "",
  timer,
  importId = 0;
const group = new Set();
const node = (tag, txt, cls = "") => {
  let e = document.createElement(tag);
  e.className = cls;
  e.textContent = txt;
  return e;
};
const fmt = (v) => (v > 0 ? "+" + v : String(v));
const imported = () => $("station").value === "custom";
const payload = () => ({
  ...params,
  block: selected,
  ...(imported()
    ? { station: custom }
    : { reference: $("sample").value, layout: $("layout").value }),
});
const cacheKey = () =>
  JSON.stringify([
    imported() ? importId : 0,
    $("layout").value,
    $("sample").value,
    selected,
    params.yaw,
    params.height,
    ...group,
  ]);
function error(message = "") {
  $("error").hidden = !message;
  $("error").textContent = message;
}
async function request(data) {
  const r = await fetch(
    data ? "/api/reachability/analyze" : "/api/reachability/catalog",
    data
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(data),
        }
      : {},
  );
  const result = await r.json();
  if (!r.ok) throw Error(result.error || "请求失败");
  return result;
}
function download(name, value) {
  const a = node("a", "");
  a.href = URL.createObjectURL(
    new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }),
  );
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
function inputFields() {
  for (const [key, title, unit, step] of controls) {
    const [min, max] = catalog.limits[key],
      wrap = node("div", "", "control"),
      row = node("div", "", "ctrl");
    const label = node("label", title);
    label.htmlFor = key;
    label.id = key + "Label";
    row.append(label);
    const number = node("input", ""),
      slider = node("input", "");
    for (const [el, type] of [
      [number, "number"],
      [slider, "range"],
    ]) {
      Object.assign(el, {
        type,
        min,
        max,
        step,
        value: 0,
        id: key + (el === slider ? "Range" : ""),
      });
      el.setAttribute("aria-labelledby", key + "Label");
      el.oninput = () => {
        if (el.value === "" || !el.validity.valid) return;
        params[key] = +el.value;
        (el === slider ? number : slider).value = el.value;
        schedule();
      };
      el.onchange = () => {
        if (!el.validity.valid || el.value === "") el.value = params[key];
      };
    }
    const group = node("div", "", "num");
    group.append(number, node("span", unit));
    row.append(group);
    const ticks = node("div", "", "ticks");
    ticks.append(node("span", min), node("span", "0"), node("span", fmt(max)));
    wrap.append(row, slider, ticks);
    $("controls").append(wrap);
  }
}
function adjust(values) {
  Object.assign(params, values);
  for (const k in values) $(k).value = $(k + "Range").value = params[k];
  schedule();
}
function reset() {
  adjust({ x: 0, y: 0, yaw: 0, height: 0 });
}
function selectBlock(id) {
  selected = id;
  if (last && !document.body.classList.contains("pending")) render();
  schedule(0);
}
function render() {
  const b = last.blocks.find((r) => r.id === selected);
  $("groupMode").textContent = group.size ? "返回单项" : "共用点位";
  $("groupInfo").hidden = !group.size;
  $("groupInfo").textContent =
    "取交集 · " + [...group].join(" / ") + "　详细诊断仍显示单项";
  const groups = new Map();
  for (const r of last.blocks) {
    const key = imported() ? r.id : r.name;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(r);
  }
  const ok = last.blocks.filter((r) => r.status === 2).length;
  const near = last.blocks.filter((r) => r.status === 1).length;
  $("score").textContent =
    ok +
    " 可达 · " +
    near +
    " 临界 · " +
    (last.blocks.length - ok - near) +
    " 受限";
  $("blockList").replaceChildren();
  for (const [key, items] of groups) {
    const row = node("div", "", "blockRow");
    if (!imported()) {
      const slot = node("div", "", "slot");
      slot.append(node("b", key[0]), node("span", key.split(" · ")[1]));
      row.append(slot);
    }
    for (const v of items) {
      const el = node("button", "", "tile" + (v === b ? " active" : ""));
      el.dataset.block = v.id;
      el.setAttribute("aria-pressed", String(v === b));
      el.onclick = () => selectBlock(v.id);
      el.append(
        node("small", { F: "取", P: "放", U: "辅助" }[v.kind]),
        node("strong", v.id),
      );
      if (imported()) el.append(node("div", v.name));
      const t = node("div", "", "s" + v.status),
        old = pinned?.result.blocks.find((x) => x.id === v.id);
      if (old && old.status !== v.status) el.classList.add("changed");
      t.append(
        node(
          "span",
          (old && old.status !== v.status ? labels[old.status] + "→" : "") +
            labels[v.status],
        ),
        node("span", v.reach < 0 ? "超界" : v.joint.toFixed(1) + "°"),
      );
      el.append(t);
      el.title = v.reason || "最小关节余量 " + v.joint.toFixed(2) + "°";
      if (group.size) {
        const box = node("div", "", "pick"),
          toggle = node("input", "");
        toggle.type = "checkbox";
        toggle.checked = group.has(v.id);
        toggle.setAttribute("aria-label", "共享 " + v.id);
        toggle.disabled = toggle.checked ? group.size === 1 : group.size >= 12;
        toggle.onchange = () => {
          if (toggle.checked) group.add(v.id);
          else group.delete(v.id);
          render();
          schedule();
        };
        box.append(toggle, el);
        row.append(box);
      } else row.append(el);
    }
    $("blockList").append(row);
  }
  const pose = last.pose;
  $("xyz").replaceChildren(
    node(
      "div",
      pose
        .slice(0, 3)
        .map((v) => v.toFixed(1))
        .join(" / ") + " mm",
    ),
    node("div", "Yaw " + pose[5].toFixed(2) + "°"),
  );
  $("anchorTitle").textContent =
    (imported() ? custom.reference : "ID3 参考角") + " · BODY";
  $("refNote").textContent = imported()
    ? "自定义工位 · 仅在本页生效"
    : last.layout === "aligned"
      ? "对齐假设 · 横向 160 mm，原层距 176.33 mm"
      : "冻结偏置 · 上层联动 1、2、3 号位";
  if (!imported() && b.id === "RB3F3")
    $("refNote").textContent += "。3 号取料缺独立历史样本。";
  $("selected").textContent = selected + " · " + b.name;
  $("state").textContent = labels[b.status];
  $("state").className = "s" + b.status;
  $("reason").textContent = b.reason
    ? "首先受限于 " + b.reason
    : b.status === 1
      ? "通过运动学初筛，至少一项余量接近提示线。"
      : "当前姿态通过运动学筛查，现场净空与相机视野仍待核实。";
  $("stages").replaceChildren();
  for (const stage of b.stages) {
    const tr = node("tr", "");
    const invalid = stage.reach < 0;
    let desc = node("td", stage.name, stage.reasons.length ? "s0" : "");
    if (stage.reasons.length)
      desc.append(node("div", stage.reasons.join("、"), "hint s0"));
    tr.append(
      desc,
      node("td", stage.xyz.map((v) => v.toFixed(1)).join(" / ")),
      node(
        "td",
        invalid ? "—" : "J" + stage.axis + " · " + stage.joint.toFixed(1) + "°",
      ),
      node("td", invalid ? "—" : stage.center.toFixed(1)),
      node("td", stage.reach.toFixed(1)),
    );
    tr.title =
      "采样 " + stage.samples + " 步 · " + stage.branch + " · " + stage.mode;
    $("stages").append(tr);
  }
  $("compareNote").hidden = !pinned;
  $("pin").textContent = pinned ? "取消对照" : "固定对照";
  if (pinned) {
    const old = pinned.result.blocks.find((v) => v.id === selected);
    const s = pinned.result.params;
    $("compareNote").textContent =
      "对照 " +
      pinned.label +
      " · XY " +
      s.x +
      "/" +
      s.y +
      " · " +
      s.yaw +
      "° · 高 " +
      fmt(s.height) +
      " mm" +
      (old
        ? " ｜ " +
          selected +
          " " +
          labels[old.status] +
          " → " +
          labels[b.status]
        : "");
  }
}
function strips(sweeps) {
  $("sweeps").replaceChildren();
  for (const k of ["yaw", "height"]) {
    const head = node("div", "", "stripHead");
    head.append(
      node("span", $(k + "Label").textContent),
      node("span", fmt(params[k]) + (k === "yaw" ? "°" : " mm")),
    );
    const strip = node("div", "", "strip");
    for (const v of sweeps[k]) {
      const btn = node(
        "button",
        v.value,
        "c" + v.status + (v.value === params[k] ? " active" : ""),
      );
      btn.title =
        labels[v.status] +
        " · " +
        (v.reason || "最小关节余量 " + v.joint.toFixed(1) + "°");
      btn.setAttribute("aria-label", v.value + " " + btn.title);
      btn.onclick = () => adjust({ [k]: v.value });
      strip.append(btn);
    }
    $("sweeps").append(head, strip);
  }
}
function schedule(wait = 140) {
  const gen = ++generation;
  clearTimeout(timer);
  error();
  document.body.classList.add("pending");
  $("save").disabled = $("pin").disabled = true;
  $("progress").textContent = "计算中…";
  $("mapBlock").textContent = group.size ? group.size + " 项交集" : selected;
  $("sweeps").classList.add("waiting");
  $("sweepStatus").textContent = "计算中";
  const key = cacheKey();
  if (key !== mapKey) {
    grid = null;
    $("mapStatus").textContent = "计算中";
    $("holder").classList.add("waiting");
  }
  draw();
  const data = payload();
  timer = setTimeout(async () => {
    const t = performance.now();
    const applyError = (e) => {
      if (gen === generation) {
        error(e.message);
        $("progress").textContent = "计算未完成";
        $("sweepStatus").textContent = "无结果";
        if (!grid) $("mapStatus").textContent = "无结果";
      }
    };
    const mapJob = grid
      ? Promise.resolve()
      : request({
          ...data,
          task: "map",
          group: group.size ? [...group] : [selected],
        }).then((g) => {
          if (gen !== generation) return;
          grid = g;
          mapKey = key;
          $("holder").classList.remove("waiting");
          $("mapStatus").textContent = g.values.some(Boolean)
            ? "10 mm / 格"
            : "无候选区域";
          draw();
        });
    const detail = request(data).then((r) => {
      if (gen !== generation) return;
      last = r;
      render();
      $("pin").disabled = false;
      document.body.classList.remove("pending");
      $("progress").textContent =
        "已复算 · " + Math.round(performance.now() - t) + " ms";
    });
    const sweep = request({ ...data, task: "sweep" }).then((r) => {
      if (gen !== generation) return;
      $("sweeps").classList.remove("waiting");
      $("sweepStatus").textContent = selected;
      strips(r);
    });
    try {
      await Promise.all([detail, mapJob, sweep]);
      if (gen === generation) $("save").disabled = false;
    } catch (e) {
      applyError(e);
    }
  }, wait);
}
function draw() {
  const canvas = $("grid"),
    ctx = canvas.getContext("2d"),
    box = canvas.getBoundingClientRect();
  const d = devicePixelRatio || 1,
    W = box.width,
    H = box.height;
  canvas.width = W * d;
  canvas.height = H * d;
  ctx.scale(d, d);
  const N = 41,
    u = Math.min((H - 59) / N, (W - 52) / N),
    w = u * N;
  const l = (W - w) / 2 + 9,
    t = (H - w) / 2 - 1;
  const X = (x) => l + w / 2 + (x * u) / 10,
    Y = (y) => t + w / 2 - (y * u) / 10;
  geometry = { l, t, w, u, X, Y };
  ctx.fillStyle = "#0c1520";
  ctx.fillRect(l, t, w, w);
  const values = grid?.values;
  if (values)
    for (let y = 0; y < N; y++)
      for (let x = 0; x < N; x++) {
        ctx.fillStyle = colors[values[y * N + x]];
        ctx.fillRect(l + x * u, t + (40 - y) * u, u - 0.35, u - 0.35);
      }
  ctx.font = "11px ui-monospace, monospace";
  ctx.fillStyle = "#99b1cc";
  for (let i = -200; i <= 200; i += 100) {
    ctx.strokeStyle = i === 0 ? "#dcecff66" : "#e0ecff20";
    ctx.beginPath();
    ctx.moveTo(X(i), t);
    ctx.lineTo(X(i), t + w);
    ctx.moveTo(l, Y(i));
    ctx.lineTo(l + w, Y(i));
    ctx.stroke();
    ctx.textAlign = "center";
    ctx.fillText(fmt(i), X(i), t + w + 16);
    ctx.textAlign = "right";
    ctx.fillText(fmt(i), l - 7, Y(i) + 4);
  }
  ctx.textAlign = "left";
  ctx.fillText("Y 左移 ↑  mm", l, t - 10);
  ctx.textAlign = "right";
  ctx.fillText("X 前移 →  mm", l + w, t - 10);
  const x = X(params.x),
    y = Y(params.y);
  if (pinned && pinned.reference === payload().reference) {
    const a = pinned.result.params;
    ctx.strokeStyle = "#ffdc7f";
    ctx.lineWidth = 2;
    ctx.strokeRect(X(a.x) - 6, Y(a.y) - 6, 12, 12);
  }
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate((-params.yaw * Math.PI) / 180);
  ctx.shadowColor = "#030610";
  ctx.shadowBlur = 5;
  ctx.fillStyle = "#0b1626";
  ctx.strokeStyle = "#fff";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.arc(0, 0, 9, 0, Math.PI * 2);
  ctx.fill();
  ctx.stroke();
  ctx.fillStyle = "#fff";
  ctx.beginPath();
  ctx.moveTo(6, 0);
  ctx.lineTo(-4, -5);
  ctx.lineTo(-2, 0);
  ctx.lineTo(-4, 5);
  ctx.fill();
  ctx.restore();
}
function gridPoint(e) {
  const b = $("grid").getBoundingClientRect(),
    { l, t, w, u } = geometry;
  let i = Math.floor((e.clientX - b.left - l) / u),
    j = 40 - Math.floor((e.clientY - b.top - t) / u);
  if (i < 0 || j < 0 || i > 40 || j > 40) return;
  return { x: (i - 20) * 10, y: (j - 20) * 10, index: j * 41 + i };
}
function move(e) {
  const p = gridPoint(e),
    tip = $("tooltip");
  tip.hidden = !p || !grid;
  if (!p) return;
  if (grid) {
    tip.textContent =
      "X " +
      fmt(p.x) +
      "  Y " +
      fmt(p.y) +
      " · " +
      labels[grid.values[p.index]];
    tip.style.left =
      Math.max(0, Math.min(geometry.X(p.x) + 12, $("grid").clientWidth - 167)) +
      "px";
    tip.style.top = Math.max(0, geometry.Y(p.y) - 39) + "px";
  }
  if (e.type === "pointerdown" || $("grid").hasPointerCapture(e.pointerId)) {
    if (e.type === "pointerdown") $("grid").setPointerCapture(e.pointerId);
    if (p.x !== params.x || p.y !== params.y) adjust({ x: p.x, y: p.y });
  }
}
function updateSource() {
  const r = catalog.station;
  const opt = r.samples.find((s) => s.id === $("sample").value);
  const preset = r.presets.find((s) => s.id === $("sample").value);
  $("source").textContent = imported()
    ? custom.id + " · " + custom.name + " · 自定义几何"
    : (opt
        ? "历史 " +
          opt.block +
          " · " +
          opt.id.slice(0, 12) +
          " · " +
          (opt.offset_match ? "同偏置" : "旧偏置样本")
        : "候选停靠 · " + preset.label) +
      "　/　" +
      ($("layout").value === "aligned" ? "5 号对齐假设" : "R48 重算") +
      "　/　" +
      catalog.model;
}
function switchStation() {
  const isCustom = imported();
  $("layoutRow").hidden = $("sampleRow").hidden = isCustom;
  $("heightLabel").textContent = isCustom ? "工装高度变化" : "上层高度变化";
  pinned = null;
  group.clear();
  selected = isCustom ? custom.blocks[0].id : "RB2F5";
  if (!isCustom) {
    $("sample").value = "M";
    $("layout").value = "R48";
  }
  updateSource();
  reset();
}
async function start() {
  catalog = await request();
  inputFields();
  const samples = $("sample");
  const presets = node("optgroup", "");
  presets.label = "模拟停靠点";
  for (const c of catalog.station.presets)
    presets.append(new Option(c.label, c.id));
  samples.append(presets);
  const refs = node("optgroup", "");
  refs.label = "32 条历史参考位姿";
  for (const s of [...catalog.station.samples].sort((a, b) =>
    a.block.localeCompare(b.block),
  ))
    refs.append(new Option(s.block + " · " + s.id.slice(0, 12), s.id));
  samples.append(refs);
  samples.onchange = () => {
    const opt = [...catalog.station.presets, ...catalog.station.samples].find(
      (x) => x.id === samples.value,
    );
    selected = opt.block;
    updateSource();
    reset();
  };
  $("station").onchange = switchStation;
  $("layout").onchange = () => {
    updateSource();
    schedule(0);
  };
  $("reset").onclick = reset;
  $("groupMode").onclick = () => {
    if (!last || document.body.classList.contains("pending")) return;
    if (group.size) group.clear();
    else {
      const current = last.blocks.find((b) => b.id === selected);
      for (const v of last.blocks)
        if (v === current || (!imported() && v.name === current.name))
          group.add(v.id);
    }
    render();
    schedule(0);
  };
  $("pin").onclick = () => {
    pinned = pinned
      ? null
      : {
          result: last,
          label: imported()
            ? custom.name
            : $("sample").value.slice(0, 8) + " " + last.layout,
          reference: payload().reference,
        };
    render();
    draw();
  };
  $("save").onclick = () =>
    download("reachability-" + selected + ".json", {
      ...payload(),
      result: last,
      comparison: pinned,
      screen: grid,
      model: catalog.model,
    });
  $("example").onclick = () =>
    download("station-template.json", catalog.example);
  $("import").onclick = () => $("file").click();
  $("file").onchange = async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    try {
      if (f.size > 120000) throw Error("工位模板超过 120 KB");
      const station = JSON.parse(await f.text());
      await request({ station });
      custom = station;
      importId++;
      if ($("station").options.length === 1)
        $("station").add(new Option("", "custom"));
      $("station").options[1].textContent = station.name;
      $("station").value = "custom";
      switchStation();
    } catch (e) {
      error("导入失败 · " + e.message);
    } finally {
      $("file").value = "";
    }
  };
  $("grid").onpointerdown = move;
  $("grid").onpointermove = move;
  $("grid").onpointerleave = () => ($("tooltip").hidden = true);
  $("grid").onkeydown = (e) => {
    const delta = {
      ArrowRight: [10, 0],
      ArrowLeft: [-10, 0],
      ArrowUp: [0, 10],
      ArrowDown: [0, -10],
    }[e.key];
    if (!delta) return;
    e.preventDefault();
    const clip = (v) => Math.min(200, Math.max(-200, v));
    adjust({ x: clip(params.x + delta[0]), y: clip(params.y + delta[1]) });
  };
  new ResizeObserver(draw).observe($("holder"));
  updateSource();
  schedule(0);
}
$("help").onclick = () => $("guide").showModal();
$("close").onclick = () => $("guide").close();
start().catch((e) => {
  error(e.message);
  $("progress").textContent = "加载失败";
});
