(() => {
  const $ = (id) => document.getElementById(id);
  const socket = io();

  const ROWS = "ABCDEFGHIJKLMNOP";
  const SETTINGS_KEY = "indenter.settings.v2";

  const state = {
    status: null,
    layout: null,
    defaults: null,
    selected: new Set(),
    wellState: {},
    chart: null,
    jogStep: 1,
    jogBusy: false,
    calCheckIndex: null,
  };

  // ---------------------------------------------------------------- helpers
  function api(path, opts) {
    return fetch(path, opts).then(async (res) => {
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const err = new Error(data.error || res.statusText);
        err.data = data;
        throw err;
      }
      return data;
    });
  }

  function post(path, body) {
    return api(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
  }

  function fmt(v, d = 2) {
    return v == null || Number.isNaN(Number(v)) ? "—" : Number(v).toFixed(d);
  }

  function wellLabel(index) {
    const nx = (state.layout && state.layout.num_x) || 6;
    return `${ROWS[index % nx]}${Math.floor(index / nx) + 1}`;
  }

  function showTab(name) {
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === "tab-" + name));
    if (name === "results") loadFiles();
  }

  document.querySelectorAll(".tab-btn").forEach((btn) => btn.addEventListener("click", () => showTab(btn.dataset.tab)));
  document.addEventListener("click", (e) => {
    const t = e.target.closest("[data-goto-tab]");
    if (t) showTab(t.dataset.gotoTab);
  });

  function pillClass(el, kind) {
    el.classList.remove("connected", "disconnected", "busy", "error");
    el.classList.add(kind || "disconnected");
  }

  // ---------------------------------------------------------------- status
  function applyStatus(s) {
    if (!s || !s.cnc) return;
    state.status = s;
    const run = s.run || "IDLE";
    const running = run === "RUNNING" || run === "STOPPING";
    $("run-pill").textContent = run;
    $("run-pill").className = "run-pill " + (run === "RUNNING" ? "running" : run === "STOPPING" ? "stopping" : "idle");
    $("link-dot").className = "connection-dot " + (s.cnc.connected || s.force.connected ? "connected" : "disconnected");

    pillClass($("cnc-pill"), s.cnc.state === "connected" ? "connected" : s.cnc.state === "busy" ? "busy" : s.cnc.state === "error" ? "error" : "disconnected");
    $("cnc-state").textContent = s.cnc.status || s.cnc.state;
    pillClass($("force-pill"), s.force.connected ? "connected" : "disconnected");
    $("force-state").textContent = s.force.connected
      ? (s.force.name || "connected") + (s.force.force_n != null ? ` · ${Number(s.force.force_n).toFixed(3)} N` : "")
      : "not connected";
    pillClass($("ot-pill"), s.ot_protocol_ready ? "connected" : "disconnected");
    $("ot-state").textContent = s.ot_protocol_ready ? "protocol ready" : "no protocol yet";
    $("live-force").textContent = s.force.force_n == null ? "—" : Number(s.force.force_n).toFixed(3);

    const pos = s.cnc.position || {};
    $("pos-readout").textContent = `X ${fmt(pos.x)}   Y ${fmt(pos.y)}   Z ${fmt(pos.z)}`;
    $("virtual-toggle").checked = !!s.virtual;

    $("btnStart").disabled = !s.ready || state.selected.size === 0;
    $("btnStart").title = s.ready
      ? state.selected.size === 0 ? "Select at least one well" : "Start the experiment"
      : s.lock_reason || (running ? "A run is in progress" : "Connect the CNC and force sensor (or turn on Virtual)");
    const alarm = s.cnc.state === "error" && /alarm/i.test(s.cnc.status || "");
    $("alarm-box").classList.toggle("hidden", !alarm);
    $("btnStop").disabled = !(running || s.cnc.connected || s.virtual);
    const canMove = (s.cnc.connected || s.virtual) && !running;
    ["btnHome", "btnHomeCard", "btnHomeJog", "btnSetOrigin", "btnGotoA1", "btnSaveA1", "btnConfirmA1", "btnResetA1"].forEach((id) => {
      if ($(id)) $(id).disabled = !canMove;
    });
    document.querySelectorAll(".jog").forEach((b) => (b.disabled = !canMove));
    $("connect-summary").textContent = s.ready
      ? "Ready to start."
      : s.lock_reason
      ? "Connected, but calibration is needed (Calibrate tab)."
      : "Start stays locked until CNC and Force are green, or Virtual is on.";

    applyCalibration(s);
    $("btnDownloadLive").disabled = !s.csv_name;
    $("btnDownloadLive").textContent = running ? "Download partial CSV" : "Download CSV";
    if (s.csv_name) $("results-hint").textContent = `${s.csv_name} · ${s.rows} rows${running ? " (still running)" : ""}`;

    if (s.well_states) {
      Object.entries(s.well_states).forEach(([k, v]) => {
        if (state.wellState[k] !== v) setWellState(Number(k), v);
      });
    }
    document.querySelectorAll("#well-grid").forEach((g) => g.classList.toggle("locked", running));
    markHere();
  }

  function applyCalibration(s) {
    const cal = s.calibration || {};
    const loc = (state.layout && state.layout.name) || "main_rack_A";
    const saved = (cal.calibration || {})[loc];

    // header pill
    let pill = "connected";
    let text = "A1 confirmed";
    if (s.virtual) {
      pill = "busy";
      text = "virtual (lock bypassed)";
    } else if (cal.dirty) {
      pill = "error";
      text = "re-zero needed";
    } else if (!cal.position) {
      pill = "disconnected";
      text = "origin not set";
    } else if (!cal.calibrated) {
      pill = "busy";
      text = "confirm A1";
    }
    pillClass($("cal-pill"), pill);
    $("cal-state").textContent = text;

    // step badges
    const ob = $("cal-origin-badge");
    ob.className = "cal-badge " + (cal.dirty || !cal.position ? "warn" : "ok");
    ob.textContent = cal.dirty ? "RE-ZERO NEEDED" : !cal.position ? "NOT SET" : cal.origin_set_at ? `SET ${cal.origin_set_at.replace("T", " ")}` : "REMEMBERED";
    const ab = $("cal-a1-badge");
    ab.className = "cal-badge " + (cal.calibrated ? "ok" : "warn");
    ab.textContent = cal.calibrated ? "CONFIRMED" : "NEEDS CONFIRMING";
    const a1 = state.layout && state.layout.a1;
    $("cal-a1-readout").value = saved
      ? `X ${fmt(saved.x_origin)}  Y ${fmt(saved.y_origin)} (saved)`
      : a1
      ? `X ${fmt(a1.x)}  Y ${fmt(a1.y)} (YAML)`
      : "—";

    // banners
    const reason = s.lock_reason;
    ["cal-banner", "run-banner"].forEach((id) => {
      const el = $(id);
      if (reason) {
        el.className = "lock-banner";
        el.innerHTML =
          `<span>🔒 Runs locked: ${reason}</span>` +
          (/alarm/i.test((s.cnc && s.cnc.status) || "") ? `<button type="button" class="btn btn-stop" data-clear-alarm>Clear alarm</button>` : "") +
          (id === "run-banner" ? `<button type="button" class="btn subtle" data-goto-tab="calibrate">Calibrate</button>` : "");
      } else if (s.virtual && id === "run-banner") {
        el.className = "lock-banner ok";
        el.innerHTML = "<span>Virtual mode: simulated CNC and force, calibration lock bypassed.</span>";
      } else {
        el.className = "lock-banner hidden";
      }
    });
  }

  // ---------------------------------------------------------------- ports / devices
  function renderPorts(ports, selected) {
    const sel = $("cnc-port");
    sel.innerHTML = "";
    (ports || []).forEach((p) => {
      const opt = document.createElement("option");
      opt.value = p.device;
      opt.textContent = `${p.device}  ${p.description || ""}`.trim();
      sel.appendChild(opt);
    });
    if (!ports || !ports.length) {
      const opt = document.createElement("option");
      opt.value = selected || "";
      opt.textContent = selected || "No ports found";
      sel.appendChild(opt);
    }
    if (selected) sel.value = selected;
  }

  function renderDevices(devices) {
    const list = $("gdx-list");
    list.innerHTML = "";
    (devices || []).forEach((d) => {
      const opt = document.createElement("option");
      opt.value = d.name;
      opt.textContent = d.name + (d.rssi == null ? "" : `  rssi ${d.rssi}`);
      list.appendChild(opt);
    });
  }

  // ---------------------------------------------------------------- plate
  // Display like a physical 48-well plate: rows A–F (index % 6, the X direction),
  // columns 1–8 (index // 6, the Y direction). Index 0 = A1 = calibrated origin.
  function renderPlate(container, layout, opts) {
    const nx = layout.num_x;
    const ny = layout.num_y;
    container.innerHTML = "";
    container.style.gridTemplateColumns = `28px repeat(${ny}, minmax(30px, 1fr))`;

    const corner = document.createElement("span");
    corner.className = "plate-head plate-corner";
    container.appendChild(corner);
    for (let c = 0; c < ny; c += 1) {
      const h = document.createElement("button");
      h.type = "button";
      h.className = "plate-head";
      h.textContent = String(c + 1);
      if (opts.onLine) h.addEventListener("click", () => opts.onLine(Array.from({ length: nx }, (_, r) => c * nx + r)));
      else h.disabled = true;
      container.appendChild(h);
    }
    for (let r = 0; r < nx; r += 1) {
      const h = document.createElement("button");
      h.type = "button";
      h.className = "plate-head";
      h.textContent = ROWS[r];
      if (opts.onLine) h.addEventListener("click", () => opts.onLine(Array.from({ length: ny }, (_, c) => c * nx + r)));
      else h.disabled = true;
      container.appendChild(h);
      for (let c = 0; c < ny; c += 1) {
        const index = c * nx + r;
        const b = document.createElement("button");
        b.type = "button";
        b.className = "well" + (index === 0 ? " a1" : "");
        b.dataset.index = String(index);
        b.title = `${ROWS[r]}${c + 1} (index ${index})`;
        b.innerHTML = `<span class="lbl">${ROWS[r]}${c + 1}</span>`;
        if (opts.onClick) b.addEventListener("click", () => opts.onClick(index));
        container.appendChild(b);
      }
    }
  }

  function renderSelectionPlate() {
    const grid = $("well-grid");
    renderPlate(grid, state.layout, { onLine: toggleLine });
    refreshSelection();
    Object.entries(state.wellState).forEach(([k, v]) => setWellState(Number(k), v));

    // drag-to-paint selection (mouse + touch)
    let painting = null;
    grid.addEventListener("pointerdown", (e) => {
      const w = e.target.closest(".well");
      if (!w || isRunning()) return;
      e.preventDefault();
      const idx = Number(w.dataset.index);
      painting = !state.selected.has(idx);
      paint(idx, painting);
    });
    document.addEventListener("pointermove", (e) => {
      if (painting === null) return;
      const el = document.elementFromPoint(e.clientX, e.clientY);
      const w = el && el.closest && el.closest("#well-grid .well");
      if (w) paint(Number(w.dataset.index), painting);
    });
    const end = () => {
      if (painting !== null) {
        painting = null;
        saveSelection();
      }
    };
    document.addEventListener("pointerup", end);
    document.addEventListener("pointercancel", end);
  }

  function isRunning() {
    const s = state.status;
    return !!(s && (s.run === "RUNNING" || s.run === "STOPPING"));
  }

  function paint(idx, on) {
    const had = state.selected.has(idx);
    if (on === had) return;
    if (on) state.selected.add(idx);
    else state.selected.delete(idx);
    refreshSelection();
  }

  function toggleLine(indices) {
    if (isRunning()) return;
    const allOn = indices.every((i) => state.selected.has(i));
    indices.forEach((i) => (allOn ? state.selected.delete(i) : state.selected.add(i)));
    refreshSelection();
    saveSelection();
  }

  function orderedWells() {
    // Same order as main's script: increasing index (along X first, then Y).
    return Array.from(state.selected).sort((a, b) => a - b);
  }

  function refreshSelection() {
    const order = orderedWells();
    const pos = new Map(order.map((w, i) => [w, i + 1]));
    document.querySelectorAll("#well-grid .well").forEach((el) => {
      const idx = Number(el.dataset.index);
      const sel = pos.has(idx);
      el.classList.toggle("selected", sel);
      let badge = el.querySelector(".order");
      if (sel) {
        if (!badge) {
          badge = document.createElement("span");
          badge.className = "order";
          el.appendChild(badge);
        }
        badge.textContent = String(pos.get(idx));
      } else if (badge) badge.remove();
    });
    const n = order.length;
    $("selection-summary").textContent =
      n === 0 ? "No wells selected" : `${n} well${n === 1 ? "" : "s"}: ${order.slice(0, 8).map(wellLabel).join(", ")}${n > 8 ? " …" : ""}`;
    if (state.status) $("btnStart").disabled = !state.status.ready || n === 0;
  }

  function saveSelection() {
    try {
      localStorage.setItem("indenter.wells", JSON.stringify(orderedWells()));
    } catch (_e) {
      /* ignore */
    }
  }

  function setWellState(index, kind) {
    state.wellState[index] = kind;
    const el = document.querySelector(`#well-grid .well[data-index="${index}"]`);
    if (!el) return;
    el.classList.remove("active", "done", "skipped", "stopped", "pending");
    if (kind && kind !== "pending") el.classList.add(kind);
  }

  function renderCalPlate() {
    renderPlate($("cal-plate"), state.layout, {
      onClick: async (index) => {
        state.calCheckIndex = index;
        await gotoWell(index);
      },
    });
    markHere();
  }

  function markHere() {
    if (!state.layout || !state.status) return;
    const pos = state.status.cnc.position || {};
    let here = null;
    if (pos.x != null) {
      state.layout.wells.forEach((w) => {
        if (Math.abs(w.x - pos.x) < 0.05 && Math.abs(w.y - pos.y) < 0.05) here = w.index;
      });
    }
    document.querySelectorAll("#cal-plate .well").forEach((el) => {
      el.classList.toggle("here", Number(el.dataset.index) === here);
    });
  }

  $("btnSelectAll").addEventListener("click", () => {
    if (!state.layout || isRunning()) return;
    state.layout.wells.forEach((w) => state.selected.add(w.index));
    refreshSelection();
    saveSelection();
  });
  $("btnSelectNone").addEventListener("click", () => {
    if (isRunning()) return;
    state.selected.clear();
    refreshSelection();
    saveSelection();
  });

  // ---------------------------------------------------------------- settings
  // Every RunSettings field. Values come from /api/settings/defaults (= main's script).
  const SETTING_GROUPS = [
    {
      title: "Sample height (main: height = (z − 0.05·r) + 22)",
      fields: [
        ["height_offset", "Height offset (mm)", 0.1],
        ["height_step", "Step in height formula (mm)", 0.01],
      ],
    },
    {
      title: "Stopping",
      fields: [
        ["stop_on_crack", "Stop on crack"],
        ["crack_drop_frac", "Crack: force drops below (fraction of previous)", 0.05],
        ["crack_min_points", "Crack: only after this many points", 1],
        ["crack_min_force_n", "Crack: ignore below (N)", 0.01],
      ],
    },
    {
      title: "Force sign and pacing",
      fields: [
        ["invert_force", "Invert force sign (off = main: pressing reads positive)"],
        ["wrong_sign_abort_n", "Stop if force goes below −this while pressing (N)", 0.05],
        ["step_dwell_s", "Pause after each step (s). main paused ~1 s per move", 0.1],
      ],
    },
    {
      title: "Blank",
      fields: [
        ["home_at_start", "Home before starting"],
        ["blank_at_a1", "Blank above A1"],
        ["blank_average", "Average the blank (off = main: keep last read)"],
        ["blank_reads", "Blank reads", 1],
        ["read_samples", "Reads per step (keep last)", 1],
      ],
    },
    {
      title: "Coarse approach",
      fields: [
        ["coarse_approach", "Coarse approach"],
        ["coarse_step", "Step (mm)", 0.05],
        ["coarse_force", "Contact force (N)", 0.01],
        ["coarse_backoff", "Back off after contact (mm)", 0.05],
        ["coarse_max_steps", "Max steps", 1],
      ],
    },
    {
      title: "Fine approach",
      fields: [
        ["fine_approach", "Fine approach"],
        ["fine_step", "Step (mm)", 0.01],
        ["fine_force", "Contact force (N)", 0.01],
        ["fine_backoff", "Back off after contact (mm)", 0.01],
        ["fine_max_steps", "Max steps", 1],
      ],
    },
    {
      title: "Indent",
      fields: [
        ["do_indent", "Indent"],
        ["indent_step", "Step (mm)", 0.01],
        ["indent_max_steps", "Max steps", 1],
        ["speed", "Feed rate (mm/min)", 100],
      ],
    },
    {
      title: "Relaxation mode only",
      fields: [
        ["relaxation_hold_frac", "Hold compression (fraction of height)", 0.01],
        ["relaxation_samples", "Samples while holding", 1],
      ],
    },
    { title: "Finish", fields: [["home_at_end", "Home at end"]] },
  ];

  function buildAdvanced() {
    const body = $("advanced-body");
    body.innerHTML = "";
    SETTING_GROUPS.forEach((g) => {
      const wrap = document.createElement("div");
      wrap.className = "adv-group";
      wrap.innerHTML = `<h3>${g.title}</h3>`;
      const grid = document.createElement("div");
      grid.className = "adv-fields";
      g.fields.forEach(([key, label, step]) => {
        const def = state.defaults[key];
        if (typeof def === "boolean") {
          const l = document.createElement("label");
          l.className = "ui-switch-row";
          l.innerHTML = `<span class="ui-switch"><input type="checkbox" data-setting="${key}"><span class="ui-switch-track"></span></span><span class="ui-switch-label">${label}</span>`;
          grid.appendChild(l);
        } else {
          const l = document.createElement("label");
          l.innerHTML = `${label} <span class="def">main: ${def}</span><input type="number" step="${step || "any"}" data-setting="${key}">`;
          grid.appendChild(l);
        }
      });
      wrap.appendChild(grid);
      body.appendChild(wrap);
    });
  }

  function settingInputs() {
    return Array.from(document.querySelectorAll("[data-setting]"));
  }

  function setSettingValues(values) {
    settingInputs().forEach((el) => {
      const key = el.dataset.setting;
      if (!(key in values)) return;
      if (el.type === "checkbox") el.checked = !!values[key];
      else el.value = values[key];
    });
    markChanged();
  }

  function readSettings() {
    const out = {};
    settingInputs().forEach((el) => {
      const key = el.dataset.setting;
      if (el.type === "checkbox") out[key] = el.checked;
      else if (el.type === "number") out[key] = el.value === "" ? state.defaults[key] : Number(el.value);
      else out[key] = el.value;
    });
    return out;
  }

  function markChanged() {
    if (!state.defaults) return;
    let n = 0;
    settingInputs().forEach((el) => {
      const key = el.dataset.setting;
      const def = state.defaults[key];
      const val = el.type === "checkbox" ? el.checked : el.type === "number" ? Number(el.value) : el.value;
      const changed = val !== def;
      const label = el.closest("label");
      if (label && el.closest(".adv-fields")) label.classList.toggle("changed", changed);
      if (changed) n += 1;
    });
    $("adv-changed").textContent = n ? `· ${n} changed from main` : "";
  }

  function persistSettings() {
    try {
      localStorage.setItem(SETTINGS_KEY, JSON.stringify(readSettings()));
    } catch (_e) {
      /* ignore */
    }
  }

  document.addEventListener("input", (e) => {
    if (e.target.matches && e.target.matches("[data-setting]")) {
      markChanged();
      persistSettings();
    }
  });
  document.addEventListener("change", (e) => {
    if (e.target.matches && e.target.matches("[data-setting]")) {
      markChanged();
      persistSettings();
    }
  });

  $("btnResetDefaults").addEventListener("click", () => {
    setSettingValues(state.defaults);
    persistSettings();
  });

  function collectRunSettings() {
    return {
      ...readSettings(),
      experiment_name: $("experiment-name").value,
      wells: orderedWells(),
      location_name: (state.layout && state.layout.name) || "main_rack_A",
    };
  }

  // ---------------------------------------------------------------- chart
  const PALETTE = ["rgb(15,166,155)", "rgb(40,90,160)", "rgb(200,120,20)", "rgb(150,60,150)", "rgb(60,140,60)", "rgb(190,60,60)"];

  function initChart() {
    state.chart = new Chart($("force-plot").getContext("2d"), {
      type: "line",
      data: { datasets: [] },
      options: {
        animation: false,
        responsive: true,
        maintainAspectRatio: false,
        parsing: false,
        plugins: { legend: { position: "right", labels: { boxWidth: 10, font: { family: "DM Mono", size: 11 } } } },
        scales: {
          x: { type: "linear", title: { display: true, text: "Distance (mm)" } },
          y: { title: { display: true, text: "Force (N)" } },
        },
      },
    });
  }

  function resetChart() {
    state.chart.data.datasets = [];
    state.chart.update();
  }

  function datasetFor(label) {
    let ds = state.chart.data.datasets.find((d) => d.label === label);
    if (!ds) {
      const color = PALETTE[state.chart.data.datasets.length % PALETTE.length];
      ds = { label, data: [], borderColor: color, backgroundColor: color, pointRadius: 1.5, borderWidth: 1.5, tension: 0.1 };
      state.chart.data.datasets.push(ds);
    }
    return ds;
  }

  let chartPending = false;
  function addPoint(pt) {
    const relax = pt.mode === "relaxation";
    state.chart.options.scales.x.title.text = relax ? "Time (s)" : "Distance (mm)";
    datasetFor(pt.well_id).data.push({ x: Number(relax ? pt.time_s : pt.distance_mm), y: Number(pt.force_N) });
    if (!chartPending) {
      chartPending = true;
      requestAnimationFrame(() => {
        chartPending = false;
        state.chart.update();
      });
    }
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${pt.well_id}</td><td>${pt.point_index}</td><td>${pt.distance_mm}</td><td>${pt.force_N}</td><td>${pt.strain_percent}</td><td>${pt.stress_kPa}</td>`;
    const body = $("results-body");
    body.prepend(tr);
    while (body.children.length > 300) body.removeChild(body.lastChild);
  }

  // ---------------------------------------------------------------- connect tab
  $("btnFindPorts").addEventListener("click", async () => {
    $("cnc-msg").textContent = "Looking for USB ports…";
    try {
      const data = await api("/api/ports");
      renderPorts(data.ports, data.remembered && data.remembered.cnc_port);
      $("cnc-msg").textContent = data.ports.length ? `Found ${data.ports.length} port(s).` : "No serial ports. Plug in the CNC USB cable.";
    } catch (err) {
      $("cnc-msg").textContent = err.message;
    }
  });

  $("btnCncConnect").addEventListener("click", async () => {
    $("cnc-msg").textContent = "Connecting…";
    try {
      const data = await post("/api/cnc/connect", { port: $("cnc-port").value });
      applyStatus(data);
      $("cnc-msg").textContent = data.lock_reason ? `${data.cnc.status}. ${data.lock_reason}` : `${data.cnc.status}. Position restored.`;
    } catch (err) {
      $("cnc-msg").textContent = err.message;
    }
  });

  $("btnCncDisconnect").addEventListener("click", async () => {
    $("cnc-msg").textContent = "Parking at home, then disconnecting…";
    try {
      const data = await post("/api/cnc/disconnect");
      applyStatus(data);
      $("cnc-msg").textContent = `Disconnected. ${data.message || ""}`;
    } catch (err) {
      $("cnc-msg").textContent = err.message;
    }
  });

  $("btnForceScan").addEventListener("click", async () => {
    $("force-msg").textContent = "Scanning Bluetooth… this can take a few seconds.";
    try {
      const data = await post("/api/force/scan");
      renderDevices(data.devices);
      $("force-msg").textContent = data.error || (data.devices.length ? "Select a device, then Connect." : "No devices.");
    } catch (err) {
      $("force-msg").textContent = err.message;
    }
  });

  $("btnForceConnect").addEventListener("click", async () => {
    const name = $("gdx-list").value;
    $("force-msg").textContent = "Connecting…";
    try {
      const data = await post("/api/force/connect", { name });
      applyStatus(data);
      $("force-msg").textContent = data.message || "Connected.";
    } catch (err) {
      $("force-msg").textContent = err.message;
    }
  });

  $("btnForceZero").addEventListener("click", async () => {
    try {
      const data = await post("/api/force/zero");
      applyStatus(data);
      $("force-msg").textContent = `Blank = ${Number(data.blank).toFixed(4)} N`;
    } catch (err) {
      $("force-msg").textContent = err.message;
    }
  });

  $("virtual-toggle").addEventListener("change", async (ev) => {
    try {
      applyStatus(await post("/api/virtual", { virtual: ev.target.checked }));
      $("connect-summary").textContent = ev.target.checked ? "Virtual mode on. Start is unlocked." : "Virtual mode off.";
    } catch (err) {
      $("connect-summary").textContent = err.message;
    }
  });

  // ---------------------------------------------------------------- calibrate tab
  function calMsg(text) {
    $("cal-msg").textContent = text || "";
  }

  async function calCall(path, body, busyText) {
    if (busyText) calMsg(busyText);
    try {
      const data = await post(path, body);
      applyStatus(data);
      if (data.layout) {
        state.layout = data.layout;
        applyStatus(data);
      }
      calMsg(data.message || "Done.");
      return data;
    } catch (err) {
      calMsg(err.message);
      return null;
    }
  }

  async function home() {
    calMsg("Homing (Z up first)…");
    $("cnc-msg").textContent = "Homing (Z up first)…";
    try {
      applyStatus(await post("/api/cnc/home"));
      calMsg("At home.");
      $("cnc-msg").textContent = "At home.";
    } catch (err) {
      calMsg(err.message);
      $("cnc-msg").textContent = err.message;
    }
  }
  $("btnHome").addEventListener("click", home);
  $("btnHomeCard").addEventListener("click", home);
  $("btnHomeJog").addEventListener("click", home);

  document.querySelectorAll("#jog-steps .chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      document.querySelectorAll("#jog-steps .chip").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      state.jogStep = Number(chip.dataset.step);
    });
  });

  async function jog(dir) {
    if (state.jogBusy) return;
    const step = state.jogStep;
    const map = { "x+": { dx: step }, "x-": { dx: -step }, "y+": { dy: step }, "y-": { dy: -step }, "z+": { dz: step }, "z-": { dz: -step } };
    state.jogBusy = true;
    try {
      applyStatus(await post("/api/cnc/jog", { ...map[dir], ignore_limits: $("jog-nolimits").checked }));
      calMsg("");
    } catch (err) {
      calMsg(err.message);
    } finally {
      state.jogBusy = false;
    }
  }

  document.querySelectorAll(".jog").forEach((btn) => btn.addEventListener("click", () => jog(btn.dataset.jog)));

  document.addEventListener("keydown", (e) => {
    if (!$("tab-calibrate").classList.contains("active")) return;
    if (e.target.closest && e.target.closest("input, select, textarea")) return;
    const keys = { ArrowRight: "x+", ArrowLeft: "x-", ArrowUp: "y+", ArrowDown: "y-", PageUp: "z+", PageDown: "z-" };
    const dir = keys[e.key];
    if (!dir) return;
    e.preventDefault();
    if (!e.repeat) jog(dir);
  });

  async function clearAlarm() {
    if (!confirm("Clear the CNC alarm? GRBL will soft-reset and unlock. You'll then need to re-zero the origin and confirm A1.")) return;
    await calCall("/api/cnc/clear_alarm", {}, "Clearing alarm (soft reset + unlock)…");
    showTab("calibrate");
  }
  $("btnClearAlarm").addEventListener("click", clearAlarm);
  document.addEventListener("click", (e) => {
    if (e.target.closest && e.target.closest("[data-clear-alarm]")) clearAlarm();
  });

  $("btnSetOrigin").addEventListener("click", () => {
    if (!confirm("Is the probe at your origin (Z fully up, start corner)? This spot becomes X0 Y0 Z0.")) return;
    calCall("/api/calibrate/set_origin", {}, "Setting origin…");
  });

  function checkZ() {
    const z = Number($("cal-check-z").value);
    return Number.isFinite(z) ? Math.min(0, Math.max(-40, z)) : 0;
  }

  async function gotoWell(index) {
    return calCall("/api/calibrate/goto_well", { index, z: checkZ(), location: state.layout.name }, `Moving to ${wellLabel(index)}…`);
  }

  $("btnGotoA1").addEventListener("click", () => gotoWell(0));
  $("btnSaveA1").addEventListener("click", () => calCall("/api/calibrate/save_a1", { location: state.layout.name }, "Saving A1…"));
  $("btnConfirmA1").addEventListener("click", () => calCall("/api/calibrate/confirm_a1", { location: state.layout.name }, "Confirming…"));
  $("btnResetA1").addEventListener("click", async () => {
    if (!confirm("Forget the saved A1 and use the value in location_status.yaml?")) return;
    await calCall("/api/calibrate/reset_a1", { location: state.layout.name });
    await reloadLayout();
  });

  async function reloadLayout() {
    state.layout = await api("/api/layout?location=" + encodeURIComponent((state.layout && state.layout.name) || "main_rack_A"));
    if (state.status) applyStatus(state.status);
  }

  // ---------------------------------------------------------------- run
  $("btnStart").addEventListener("click", async () => {
    const settings = collectRunSettings();
    if (!settings.wells.length) {
      $("protocol-line").textContent = "Select at least one well.";
      return;
    }
    resetChart();
    $("results-body").innerHTML = "";
    state.wellState = {};
    document.querySelectorAll("#well-grid .well").forEach((el) => el.classList.remove("active", "done", "skipped", "stopped"));
    try {
      applyStatus(await post("/api/run/start", settings));
      $("protocol-line").textContent = "Starting…";
      showTab("run");
    } catch (err) {
      $("protocol-line").textContent = err.message;
    }
  });

  $("btnStop").addEventListener("click", async () => {
    const running = isRunning();
    if (running && !confirm("Terminate the experiment? The probe lifts and goes home. Data measured so far stays in the CSV.")) return;
    try {
      applyStatus(await post("/api/run/stop"));
      $("protocol-line").textContent = running ? "Terminating: lift, then home…" : "Lifted and homed.";
    } catch (err) {
      $("protocol-line").textContent = err.message;
    }
  });

  $("btnDownloadLive").addEventListener("click", () => {
    window.location = "/api/results/csv";
  });
  $("btnDownloadCsv").addEventListener("click", () => {
    window.location = "/api/results/csv";
  });

  socket.on("status", applyStatus);
  socket.on("step", (p) => {
    $("protocol-line").textContent = p.step || "";
    $("live-well").textContent = p.well_id || "—";
  });
  socket.on("well", (p) => setWellState(p.index, p.state));
  socket.on("point", addPoint);
  socket.on("run_started", () => {
    $("live-well").textContent = "—";
  });
  socket.on("run_complete", (p) => {
    const msg =
      p.status === "complete"
        ? `Run complete: ${p.rows} rows saved.`
        : p.status === "stopped"
        ? `Terminated: ${p.rows} rows saved (partial CSV ready).`
        : `Error: ${p.error || "see terminal"}. ${p.rows} rows saved.`;
    $("protocol-line").textContent = msg;
    $("results-hint").textContent = p.csv_name ? `${p.csv_name} · ${p.rows} rows` : "No CSV.";
    $("live-well").textContent = "—";
    loadFiles();
  });
  socket.on("log", (p) => {
    if (p && p.message) $("protocol-line").textContent = p.message;
  });

  // ---------------------------------------------------------------- results
  async function loadFiles() {
    try {
      const data = await api("/api/results/files");
      const body = $("files-body");
      body.innerHTML = "";
      if (!data.files.length) {
        body.innerHTML = `<tr><td colspan="4">No runs yet.</td></tr>`;
        return;
      }
      data.files.forEach((f) => {
        const tr = document.createElement("tr");
        const href = "/api/results/file/" + encodeURIComponent(f.name);
        tr.innerHTML =
          `<td class="mono">${f.name}${f.live ? '<span class="badge-live">LIVE</span>' : ""}</td>` +
          `<td>${f.rows ?? "—"}</td><td>${(f.modified || "").replace("T", " ")}</td>` +
          `<td><a href="${href}" download>Download</a></td>`;
        body.appendChild(tr);
      });
    } catch (_err) {
      /* ignore */
    }
  }
  $("btnRefreshFiles").addEventListener("click", loadFiles);

  // ---------------------------------------------------------------- prep (Opentrons), unchanged
  function collectOtSettings() {
    const rows = [];
    for (let i = 0; i < 4; i += 1) {
      rows.push({
        dmam: Number($(`vol-dmam-${i}`).value),
        amps: Number($(`vol-amps-${i}`).value),
        pbs: Number($(`vol-pbs-${i}`).value),
        xl: Number($(`vol-xl-${i}`).value),
        pi: Number($(`vol-pi-${i}`).value),
      });
    }
    return {
      replicates: Number($("ot-replicates").value),
      DMAm_volumes: rows.map((r) => r.dmam),
      AMPS_volumes: rows.map((r) => r.amps),
      PBS_volumes: rows.map((r) => r.pbs),
      crosslinker_volumes: rows.map((r) => r.xl),
      photoinitiator_volumes: rows.map((r) => r.pi),
      dispense_DMAm: $("ot-d-dmam").checked,
      dispense_AMPS: $("ot-d-amps").checked,
      dispense_crosslinker: $("ot-d-xl").checked,
      dispense_photoinitiator: $("ot-d-pi").checked,
      dispense_PBS: $("ot-d-pbs").checked,
      pipette_mix: $("ot-mix").checked,
      stir_plate_wait: $("ot-stir").checked,
      transfer_to_testplate: $("ot-transfer").checked,
      uv_stand_move: $("ot-uv").checked,
    };
  }

  function fillVolumeTable(defaults) {
    const body = $("vol-body");
    body.innerHTML = "";
    for (let i = 0; i < 4; i += 1) {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${i + 1}</td>
        <td><input id="vol-dmam-${i}" type="number" step="0.01" value="${(defaults.DMAm_volumes || [])[i] ?? 0}"></td>
        <td><input id="vol-amps-${i}" type="number" step="0.01" value="${(defaults.AMPS_volumes || [])[i] ?? 0}"></td>
        <td><input id="vol-pbs-${i}" type="number" step="0.01" value="${(defaults.PBS_volumes || [])[i] ?? 0}"></td>
        <td><input id="vol-xl-${i}" type="number" step="0.01" value="${(defaults.crosslinker_volumes || [])[i] ?? 0}"></td>
        <td><input id="vol-pi-${i}" type="number" step="0.01" value="${(defaults.photoinitiator_volumes || [])[i] ?? 0}"></td>`;
      body.appendChild(tr);
    }
  }

  $("btnOtGenerate").addEventListener("click", async () => {
    $("ot-msg").textContent = "Generating…";
    try {
      await post("/api/ot/generate", collectOtSettings());
      $("btnOtDownload").disabled = false;
      $("ot-msg").textContent = "Protocol ready. Download it, then import in the Opentrons App.";
      applyStatus(await api("/api/status"));
    } catch (err) {
      $("ot-msg").textContent = err.message;
    }
  });

  $("btnOtDownload").addEventListener("click", () => {
    window.location = "/api/ot/download";
  });

  // ---------------------------------------------------------------- boot
  async function boot() {
    initChart();
    fillVolumeTable({
      DMAm_volumes: [9.36, 1.83, 50, 50],
      AMPS_volumes: [62.72, 0, 50, 50],
      PBS_volumes: [185.92, 152.17, 50, 50],
      crosslinker_volumes: [12, 96, 50, 50],
      photoinitiator_volumes: [30, 30, 50, 50],
    });

    try {
      state.defaults = await api("/api/settings/defaults");
      buildAdvanced();
      let saved = {};
      try {
        saved = JSON.parse(localStorage.getItem(SETTINGS_KEY) || "{}");
      } catch (_e) {
        saved = {};
      }
      setSettingValues({ ...state.defaults, ...saved });
    } catch (err) {
      $("protocol-line").textContent = "Could not load settings: " + err.message;
    }

    try {
      state.layout = await api("/api/layout");
      try {
        JSON.parse(localStorage.getItem("indenter.wells") || "[]").forEach((w) => state.selected.add(Number(w)));
      } catch (_e) {
        /* ignore */
      }
      renderSelectionPlate();
      renderCalPlate();
    } catch (err) {
      $("connect-summary").textContent = "Could not load well map: " + err.message;
    }

    try {
      const ports = await api("/api/ports");
      renderPorts(ports.ports, ports.remembered && ports.remembered.cnc_port);
      if (ports.remembered && ports.remembered.gdx_name) {
        renderDevices([{ name: ports.remembered.gdx_name, rssi: null }]);
        $("gdx-list").value = ports.remembered.gdx_name;
        $("force-msg").textContent = `Last sensor: ${ports.remembered.gdx_name}. Scan if you need a new one.`;
      }
    } catch (_err) {
      /* ignore */
    }
    try {
      applyStatus(await api("/api/status"));
    } catch (_err) {
      /* ignore */
    }
    try {
      const res = await api("/api/results");
      (res.current || []).forEach(addPoint);
    } catch (_err) {
      /* ignore */
    }
    loadFiles();
  }

  // ---------------------------------------------------------------- display mode (unchanged)
  const UI_MODE_KEY = "indenter.uiMode";

  function getUIMode() {
    return localStorage.getItem(UI_MODE_KEY) === "high" ? "high" : "low";
  }

  function setUIMode(mode) {
    localStorage.setItem(UI_MODE_KEY, mode === "high" ? "high" : "low");
    location.reload();
  }

  function ensureUIMode() {
    if (localStorage.getItem(UI_MODE_KEY)) return;
    const overlay = document.createElement("div");
    overlay.className = "mode-modal-overlay";
    overlay.innerHTML = `
      <div class="mode-dialog" role="dialog" aria-modal="true" aria-labelledby="modeDialogTitle">
        <h2 id="modeDialogTitle">Choose display mode for this device</h2>
        <p>This choice is saved on this device only. Low Object is recommended for the lab Raspberry Pi.</p>
        <div class="mode-dialog-options">
          <button type="button" class="mode-option-btn recommended" data-mode="low">
            <span class="mode-option-badge">Recommended</span>
            Low Object
            <span class="mode-option-sub">Lightweight: no blur or animations. Best for the Raspberry Pi.</span>
          </button>
          <button type="button" class="mode-option-btn" data-mode="high">
            High Object
            <span class="mode-option-sub">Rich glass effects. Best for a laptop.</span>
          </button>
        </div>
      </div>`;
    document.body.appendChild(overlay);
    document.body.style.overflow = "hidden";
    document.addEventListener(
      "keydown",
      (e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          e.stopPropagation();
        }
      },
      true
    );
    overlay.querySelectorAll(".mode-option-btn").forEach((btn) => {
      btn.addEventListener("click", () => setUIMode(btn.dataset.mode));
    });
  }

  function setupObjectModeSwitch() {
    const toggle = $("objectModeToggle");
    const wrap = document.querySelector(".object-mode-switch");
    if (!toggle) return;
    const mode = getUIMode();
    toggle.checked = mode === "high";
    if (wrap) wrap.setAttribute("data-active", mode);
    toggle.addEventListener("change", () => setUIMode(toggle.checked ? "high" : "low"));
  }

  ensureUIMode();
  setupObjectModeSwitch();
  boot();
})();
