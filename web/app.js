(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (m) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[m]));

  const TOKEN = (document.querySelector('meta[name="sr-token"]') || {}).content || '';
  const COUNT_KEYS = ['拟造花萼（金）', '拟造花萼（赤）', '凝滞虚影', '侵蚀隧洞', '饰品提取', '历战余响'];
  const STAMINA_EACH = {
    '拟造花萼（金）': 10,
    '拟造花萼（赤）': 10,
    '凝滞虚影': 30,
    '侵蚀隧洞': 40,
    '饰品提取': 40,
    '历战余响': 30,
  };

  const state = {
    characters: [],
    cones: [],
    instances: {},
    farmPlanMeta: null,
    rows: [],
    m7a: { exe_exists: false, busy: false },
    coreReady: false,
    dataRoot: '',
    suggestedRoot: '',
  };

  // ---------------- 独立无边框窗口控制（仅 ?desktop=1，内嵌态绝不依赖 pywebview） ----------------
  const isDesktop = new URLSearchParams(location.search).get('desktop') === '1';
  if (isDesktop && !document.documentElement.classList.contains('sr-embedded')) {
    document.body.classList.add('desktop-frameless');
    const ctrls = $('#winControls');
    if (ctrls) ctrls.hidden = false;
    const toggleMax = async () => {
      if (!window.pywebview || !window.pywebview.api) return;
      const isMax = await window.pywebview.api.toggle_maximize();
      const bMax = $('#winMax');
      if (bMax) bMax.innerHTML = isMax ? '&#x2750;' : '&#x25A1;';
    };
    $('#winMin').onclick = () => window.pywebview?.api?.minimize();
    $('#winMax').onclick = toggleMax;
    $('#winClose').onclick = () => window.pywebview?.api?.close();
    $('.topbar-drag').ondblclick = toggleMax;
  }

  // ---------------- HTTP 封装（§4.2 JSON + X-SR-Token） ----------------
  async function apiGet(url) {
    const res = await fetch(url, { cache: 'no-store' });
    const data = await res.json();
    if (!res.ok || data.ok === false) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  async function apiPost(url, payload = {}) {
    const res = await fetch(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-SR-Token': TOKEN,
      },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok || data.ok === false) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  let toastTimer = null;
  function showToast(msg) {
    const el = $('#toast');
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('show'), 2600);
  }

  function showBanner(msg, isError = false) {
    const el = $('#banner');
    if (!msg) { el.hidden = true; return; }
    el.textContent = msg;
    el.className = isError ? 'banner error' : 'banner';
    el.hidden = false;
  }

  // ---------------- 状态栏更新 ----------------
  function renderStatus(m7a) {
    state.m7a = m7a || {};
    let dotCls = 'dot';
    let text = '未配置小助手';
    if (!state.m7a.exe_exists) {
      dotCls = 'dot warn';
      text = '未找到 m7a.exe';
    } else if (state.m7a.busy) {
      dotCls = 'dot danger';
      text = state.m7a.busy_why || '小助手忙碌中';
    } else {
      dotCls = 'dot ok';
      text = `小助手空闲${state.m7a.version ? ' · ' + state.m7a.version : ''}`;
    }

    for (const [dotId, txtId] of [['#topStatusDot', '#topStatusText'], ['#embStatusDot', '#embStatusText']]) {
      const d = $(dotId), t = $(txtId);
      if (d) d.className = dotCls;
      if (t) t.textContent = text;
    }

    const active = Boolean(state.m7a.active_run);
    $('#btnStopTask').disabled = !state.m7a.exe_exists || !active;
    updateSummary();
  }

  let lastStaminaInfo = null;
  let staminaPinned = false;

  function formatScanTime(raw) {
    if (!raw) return '未记录扫描时间';
    const d = new Date(raw);
    if (Number.isNaN(d.getTime())) return String(raw);
    const pad = (n) => String(n).padStart(2, '0');
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function renderStamina(inv) {
    const s = inv && inv.stamina;
    const power = Number(s && s.power) || 0;
    const powerMax = Number(s && s.powerMax) || 300;
    const reserved = Number(s && s.reservedPower) || 0;
    const fuel = Number(s && s.fuel) || 0;
    const hasVal = Boolean(s && (power > 0 || reserved > 0 || fuel > 0));
    lastStaminaInfo = hasVal
      ? {
          power,
          powerMax,
          reserved,
          fuel,
          total: power + reserved + fuel * 60,
          updatedAt: (s && s.updatedAt) || (inv && inv.updatedAt) || '',
        }
      : null;

    const POWER_ICON_HTML =
      '<span class="sr-icon-slot">' +
      '<img class="sr-res-icon" src="/assets/icon/item/11.png" width="16" height="16" alt="" onerror="this.hidden=true;this.nextElementSibling.hidden=false">' +
      '<svg class="sr-res-svg" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" hidden aria-hidden="true"><path d="M8 1.5L9.7 6.3L14.5 8L9.7 9.7L8 14.5L6.3 9.7L1.5 8L6.3 6.3Z"/></svg>' +
      '</span>';

    for (const id of ['#topStaminaPill', '#embStaminaPill']) {
      const el = $(id);
      if (!el) continue;
      if (!hasVal) { el.hidden = true; continue; }
      // §8.6 StarRailRunner 执行端：一体式毛玻璃微胶囊，优先底库原版图标 + 16x16 单色线性 SVG 备选，不展示星琼
      el.innerHTML = `${POWER_ICON_HTML}<span class="num">${power}/${powerMax}</span>`;
      el.hidden = false;
    }

    if (lastStaminaInfo) {
      $('#spPower').textContent = `${lastStaminaInfo.power} / ${lastStaminaInfo.powerMax}`;
      $('#spReserved').textContent = `${lastStaminaInfo.reserved}`;
      $('#spFuel').textContent = `${lastStaminaInfo.fuel} 瓶（+${lastStaminaInfo.fuel * 60}）`;
      $('#spTotal').textContent = `${lastStaminaInfo.total.toLocaleString('en-US')}`;
      $('#spRuns').textContent = `≈ ${Math.floor(lastStaminaInfo.total / 40)} 次（40/次）`;
      $('#spUpdatedAt').textContent = formatScanTime(lastStaminaInfo.updatedAt);
    }
  }

  function showStaminaPopover(anchor) {
    if (!lastStaminaInfo || !anchor) return;
    const pop = $('#staminaPopover');
    const rect = anchor.getBoundingClientRect();
    pop.hidden = false;
    const pw = pop.offsetWidth || 260;
    const left = Math.max(10, Math.min(window.innerWidth - pw - 10, rect.right - pw));
    pop.style.top = `${Math.round(rect.bottom + 8)}px`;
    pop.style.left = `${Math.round(left)}px`;
  }

  function hideStaminaPopover(force = false) {
    if (!force && staminaPinned) return;
    staminaPinned = false;
    $('#staminaPopover').hidden = true;
  }

  for (const id of ['#topStaminaPill', '#embStaminaPill']) {
    const el = $(id);
    if (!el) continue;
    el.addEventListener('mouseenter', () => showStaminaPopover(el));
    el.addEventListener('mouseleave', () => hideStaminaPopover(false));
    el.addEventListener('click', (e) => {
      e.stopPropagation();
      const pop = $('#staminaPopover');
      if (!pop.hidden && staminaPinned) {
        hideStaminaPopover(true);
      } else {
        staminaPinned = true;
        showStaminaPopover(el);
      }
    });
  }
  document.addEventListener('click', (e) => {
    const pop = $('#staminaPopover');
    if (pop && !pop.hidden && !pop.contains(e.target)) {
      hideStaminaPopover(true);
    }
  });

  function renderSettings(settings) {
    if (!settings || settings.error) return;
    $('#setPlanKeep').checked = Boolean(settings.power_plan_keep);
    $('#setContinue').checked = Boolean(settings.power_plan_continue);
    $('#setTp').checked = Boolean(settings.tp_before_instance);
    if (settings.calyx_golden_preference) {
      $('#setCalyxPref').value = settings.calyx_golden_preference;
    }
    const counts = settings.challenge_count || {};
    $('#countsGrid').innerHTML = COUNT_KEYS.map((k) => {
      const val = counts[k] || '';
      return `<div class="count-item"><span>${esc(k)}</span><input type="number" min="1" max="99" data-count-key="${esc(k)}" value="${esc(val)}"></div>`;
    }).join('');
  }

  function collectM7aSettings() {
    const challenge_count = {};
    document.querySelectorAll('#countsGrid input[data-count-key]').forEach((inp) => {
      const v = parseInt(inp.value, 10);
      if (!Number.isNaN(v) && v >= 1 && v <= 99) {
        challenge_count[inp.dataset.countKey] = v;
      }
    });
    return {
      power_plan_keep: $('#setPlanKeep').checked,
      power_plan_continue: $('#setContinue').checked,
      tp_before_instance: $('#setTp').checked,
      calyx_golden_preference: $('#setCalyxPref').value,
      challenge_count,
    };
  }

  // ---------------- 角色 / 光锥 & 手动副本目录渲染 ----------------
  function renderCatalog() {
    $('#characterList').innerHTML = state.characters
      .map((c) => `<option value="${esc(c.name)}">${'★'.repeat(c.rarity || 4)} ${esc(c.element)} · ${esc(c.path)}</option>`)
      .join('');
    $('#coneSelect').innerHTML = '<option value="">不使用光锥</option>' + state.cones
      .map((c) => `<option value="${esc(c.name)}">${'★'.repeat(c.rarity || 4)} ${esc(c.name)}</option>`)
      .join('');
  }

  function renderInstanceSelector() {
    const typeSel = $('#addTypeSelect');
    if (!typeSel) return;
    const prevType = typeSel.value;
    const availableTypes = COUNT_KEYS.filter((k) => (state.instances[k] || []).length > 0);
    const list = availableTypes.length ? availableTypes : COUNT_KEYS;
    typeSel.innerHTML = list.map((k) => `<option value="${esc(k)}">${esc(k)}</option>`).join('');
    if (prevType && list.includes(prevType)) {
      typeSel.value = prevType;
    }
    syncInstanceNameOptions();
  }

  function syncInstanceNameOptions() {
    const typeSel = $('#addTypeSelect');
    const nameSel = $('#addNameSelect');
    if (!typeSel || !nameSel) return;
    const kind = typeSel.value;
    const items = state.instances[kind] || [];
    if (!items.length) {
      nameSel.innerHTML = '<option value="">暂无可选副本（请先配置小助手或底库）</option>';
      return;
    }
    nameSel.innerHTML = items.map((it) => {
      const label = it.desc ? `${it.name} · ${it.desc}` : it.name;
      return `<option value="${esc(it.name)}">${esc(label)}</option>`;
    }).join('');
  }

  function syncCharacterPreview() {
    const name = $('#characterInput').value.trim();
    const ch = state.characters.find((c) => c.name === name);
    const img = $('#charAvatar');
    if (ch && ch.icon) {
      img.src = ch.icon;
      img.classList.remove('empty');
    } else {
      img.removeAttribute('src');
      img.classList.add('empty');
    }
    $('#charMeta').innerHTML = ch
      ? `<span class="chip">${'★'.repeat(ch.rarity || 4)}</span><span class="chip">${esc(ch.element)}</span><span class="chip">${esc(ch.path)}</span>`
      : '';
  }

  function syncConePreview() {
    const name = $('#coneSelect').value;
    const lc = state.cones.find((c) => c.name === name);
    const img = $('#coneAvatar');
    if (lc && lc.icon) {
      img.src = lc.icon;
      img.classList.remove('empty');
    } else {
      img.removeAttribute('src');
      img.classList.add('empty');
    }
  }

  // ---------------- 秘境清单渲染 ----------------
  function renderPlanRows() {
    const tbody = $('#planBody');
    if (!state.rows.length) {
      tbody.innerHTML = '<tr class="empty-row"><td colspan="8">点击左侧「同步计算器计划」读取 <code>StarRailCalc</code> 队列，或手动添加需要刷取的副本。</td></tr>';
      updateSummary();
      return;
    }

    let html = '';
    let lastGroup = '';
    state.rows.forEach((r, idx) => {
      if (r.group && r.group !== lastGroup) {
        lastGroup = r.group;
        html += `<tr class="group-row"><td colspan="8">${esc(r.group)}</td></tr>`;
      }
      const matsHtml = (r.mats || []).map((m) => {
        const icon = m.icon ? `<img src="${esc(m.icon)}" alt="" loading="lazy" onerror="this.style.display='none'">` : '';
        const cnt = m.count > 0 ? `×${m.count.toLocaleString('en-US')}` : '';
        return `<span class="mat-chip">${icon}<span>${esc(m.name)}</span>${cnt ? `<b>${cnt}</b>` : ''}</span>`;
      }).join('');
      const st = (r.times || 0) * (r.each || 40);
      html += `<tr class="${r.pick ? '' : 'dimmed'}" data-idx="${idx}">
        <td><input type="checkbox" class="row-pick" data-idx="${idx}" ${r.pick ? 'checked' : ''}></td>
        <td>${esc(r.type)}</td>
        <td><strong>${esc(r.name)}</strong></td>
        <td><input type="number" class="times-input" min="0" max="999" data-idx="${idx}" value="${r.times}"></td>
        <td class="num">${st}</td>
        <td><div class="mat-list">${matsHtml}</div></td>
        <td class="muted">${esc(r.note || '')}</td>
        <td class="col-act"><button type="button" class="row-del-btn" data-del-idx="${idx}" title="移除该条" aria-label="移除该条">&times;</button></td>
      </tr>`;
    });
    tbody.innerHTML = html;

    tbody.querySelectorAll('.row-pick').forEach((cb) => {
      cb.onchange = () => {
        const i = Number(cb.dataset.idx);
        state.rows[i].pick = cb.checked;
        cb.closest('tr').classList.toggle('dimmed', !cb.checked);
        updateSummary();
      };
    });

    tbody.querySelectorAll('.times-input').forEach((inp) => {
      inp.oninput = () => {
        const i = Number(inp.dataset.idx);
        const v = Math.max(0, Math.min(999, parseInt(inp.value, 10) || 0));
        state.rows[i].times = v;
        const stCell = inp.closest('tr').children[4];
        stCell.textContent = String(v * (state.rows[i].each || 40));
        updateSummary();
      };
    });

    tbody.querySelectorAll('.row-del-btn').forEach((btn) => {
      btn.onclick = () => {
        const i = Number(btn.dataset.delIdx);
        state.rows.splice(i, 1);
        renderPlanRows();
      };
    });

    updateSummary();
  }

  function renderYamlText() {
    const picked = state.rows.filter((r) => r.pick && r.times > 0);
    if (!picked.length) return 'power_plan:\n  []';
    return 'power_plan:\n' + picked.map((r) => `  - ["${r.type}", "${r.name}", ${r.times}]`).join('\n');
  }

  function updateSummary() {
    const picked = state.rows.filter((r) => r.pick && r.times > 0);
    const total = picked.reduce((acc, r) => acc + r.times * (r.each || 40), 0);
    const days = (total / 240).toFixed(1);
    $('#totalStamina').textContent = `合计 ${total.toLocaleString('en-US')} 开拓力`;
    $('#totalMeta').textContent = `≈ ${days} 天 · 已选 ${picked.length} 个副本`;
    $('#btnStartTask').disabled = !picked.length || !state.m7a.exe_exists || state.m7a.busy;
    if (!$('#yamlBox').hidden) {
      $('#yamlBox').textContent = renderYamlText();
    }
  }

  function applyPlanPayload(res) {
    state.rows = res.rows || [];
    const suffix = res.deductedInventory ? '（已扣减背包库存）' : '';
    $('#planSubtitle').textContent = `${res.character || ''}${suffix}`;
    if (res.skipped && res.skipped.length) {
      $('#skippedBox').textContent = '无需刷本 / 未映射：' + res.skipped.join('；');
      $('#skippedBox').hidden = false;
    } else {
      $('#skippedBox').hidden = true;
    }
    renderPlanRows();
  }

  function renderSharedPlanMeta(fp) {
    state.farmPlanMeta = fp || null;
    const statusEl = $('#sharedPlanStatus');
    const timeEl = $('#sharedPlanTime');
    const btn = $('#btnImportFarmPlan');
    if (!statusEl || !btn) return;
    if (fp && fp.rowCount > 0) {
      const src = fp.source === 'calc' ? 'StarRailCalc' : (fp.source || '共享计划');
      statusEl.textContent = `${src} · ${fp.rowCount} 项待刷`;
      if (timeEl) timeEl.textContent = fp.updatedAt ? formatScanTime(fp.updatedAt) : '已就绪';
      btn.textContent = `同步计算器计划 (${fp.rowCount})`;
      btn.disabled = false;
    } else {
      statusEl.textContent = '暂无共享刷取计划';
      if (timeEl) timeEl.textContent = '可在计算器中同步';
      btn.textContent = '同步计算器计划';
      btn.disabled = false;
    }
  }

  async function importFarmPlan(silent = false) {
    try {
      const res = await apiGet('/api/farm-plan');
      if (res.empty) {
        if (!silent) showToast('共享计划文件为空，可先在 StarRailCalc 中点击「同步刷本计划」');
        return false;
      }
      applyPlanPayload(res);
      if (res.shared) {
        renderSharedPlanMeta({
          ...res.shared,
          rowCount: (res.rows || []).length,
        });
      }
      if (!silent) showToast(`已同步共享刷取计划（${(res.rows || []).length} 项）`);
      return true;
    } catch (err) {
      if (!silent) showToast(`同步失败：${err.message}`);
      return false;
    }
  }

  // ---------------- 初始化（首屏非阻塞） ----------------
  async function loadOptions() {
    try {
      const opt = await apiGet('/api/options');
      state.dataRoot = opt.dataRoot || '';
      state.suggestedRoot = opt.suggestedRoot || '';
      state.coreReady = Boolean(opt.core && opt.core.ready);
      state.characters = opt.characters || [];
      state.cones = opt.cones || [];
      state.instances = opt.instances || {};

      renderCatalog();
      renderInstanceSelector();
      renderStatus(opt.m7a);
      renderSettings(opt.settings);
      renderStamina(opt.inventory);
      renderSharedPlanMeta(opt.farmPlan);

      if (!state.coreReady) {
        $('#guideCard').hidden = false;
        $('#guideDataRoot').value = state.dataRoot || state.suggestedRoot;
        $('#guideHint').textContent = opt.coreError || `当前底库目录：${(opt.core && opt.core.dataDir) || '未配置'}`;
      } else {
        $('#guideCard').hidden = true;
      }

      if (state.coreReady && !opt.auxAvailable) {
        showBanner('未检测到三月七小助手副本掉落表（instance_drops.json），可在右上角「设置」指定小助手目录以启用完整副本映射与自动执行。');
      } else {
        showBanner('');
      }
    } catch (err) {
      showBanner(`初始化加载失败：${err.message}`, true);
    }
  }

  // ---------------- 设置弹窗 ----------------
  async function openSettingsModal() {
    $('#settingsModal').hidden = false;
    $('#hubRootInput').value = state.dataRoot || state.suggestedRoot;
    $('#m7aDirInput').value = state.m7a.dir || '';
    await Promise.all([refreshM7aDetect(), refreshHubPacks()]);
  }

  async function refreshM7aDetect() {
    const box = $('#m7aCandList');
    box.innerHTML = '<span class="muted">正在扫描…</span>';
    try {
      const res = await apiGet('/api/m7a/detect');
      if (!res.candidates || !res.candidates.length) {
        box.innerHTML = '<span class="muted">未扫描到候选目录，可点击「浏览…」手动选择。</span>';
        return;
      }
      box.innerHTML = res.candidates.map((c) => `
        <div class="cand-item">
          <div>
            <div class="mono">${esc(c.dir)}</div>
            <div class="muted">${esc(c.source)} · ${c.exe ? '含 m7a.exe' : '缺 m7a.exe'} · ${c.config ? '含 config.yaml' : '缺 config.yaml'}</div>
          </div>
          <button type="button" class="btn-secondary btn-compact" data-use-dir="${esc(c.dir)}">使用</button>
        </div>
      `).join('');
      box.querySelectorAll('button[data-use-dir]').forEach((btn) => {
        btn.onclick = () => saveM7aDir(btn.dataset.useDir);
      });
    } catch (err) {
      box.innerHTML = `<span class="muted">扫描失败：${esc(err.message)}</span>`;
    }
  }

  async function refreshHubPacks() {
    try {
      const res = await apiGet('/api/hub/status');
      const packs = (res.core && res.core.packs) || {};
      $('#corePackGrid').innerHTML = ['core-meta', 'icons-common', 'art-hd'].map((id) => {
        const p = packs[id] || {};
        const cls = p.installed ? 'badge-ok' : 'badge-warn';
        const label = p.installed ? '已就绪' : '未安装';
        return `<div class="pack-item">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px">
            <strong>${id}</strong>
            <span class="badge ${cls}">${label}</span>
          </div>
          <div class="muted num">${p.version || '—'}</div>
        </div>`;
      }).join('');
    } catch (_) {}
  }

  async function saveM7aDir(dir) {
    try {
      await apiPost('/api/m7a/dir', { dir });
      $('#m7aDirInput').value = dir;
      showToast('已保存三月七小助手目录');
      await loadOptions();
    } catch (err) {
      showToast(`保存失败：${err.message}`);
    }
  }

  async function saveHubRoot(root) {
    try {
      await apiPost('/api/hub/data-root', { dataRoot: root });
      showToast('已更新 StarRailHub 共享总目录');
      await loadOptions();
      await refreshHubPacks();
    } catch (err) {
      showToast(`切换目录失败：${err.message}`);
    }
  }

  async function pickDirViaBackend(title, initialDir) {
    try {
      const res = await apiPost('/api/hub/pick-dir', { title, initialDir });
      return res.path || '';
    } catch (err) {
      showToast(`打开目录选择失败：${err.message}`);
      return '';
    }
  }

  // ---------------- 事件绑定 ----------------
  $('#characterInput').addEventListener('input', syncCharacterPreview);
  $('#coneSelect').addEventListener('change', syncConePreview);
  $('#addTypeSelect').addEventListener('change', syncInstanceNameOptions);

  $('#btnOpenQuickPlan').onclick = () => { $('#quickPlanModal').hidden = false; };
  $('#btnCloseQuickPlan').onclick = () => { $('#quickPlanModal').hidden = true; };
  $('#quickPlanModal').onclick = (e) => { if (e.target === $('#quickPlanModal')) $('#quickPlanModal').hidden = true; };

  $('#btnAddInstance').onclick = () => {
    const type = $('#addTypeSelect').value;
    const name = $('#addNameSelect').value;
    const times = Math.max(1, Math.min(999, parseInt($('#addTimesInput').value, 10) || 0));
    if (!type || !name) { showToast('请选择有效的副本类型与名称'); return; }
    const existing = state.rows.find((r) => r.type === type && r.name === name);
    if (existing) {
      existing.times = Math.min(999, (existing.times || 0) + times);
      existing.pick = true;
    } else {
      state.rows.push({
        id: Date.now(),
        type,
        name,
        times,
        each: STAMINA_EACH[type] || 40,
        note: '手动添加',
        group: '手动添加',
        pick: true,
        mats: [],
      });
    }
    if (!$('#planSubtitle').textContent) {
      $('#planSubtitle').textContent = '自定义执行清单';
    }
    renderPlanRows();
    showToast(`已添加 ${type} · ${name} ×${times}`);
  };

  $('#btnBuildPlan').onclick = async () => {
    const character = $('#characterInput').value.trim();
    if (!character) { showToast('请先选择角色'); return; }
    try {
      const res = await apiPost('/api/plan', {
        character,
        cone: $('#coneSelect').value || null,
        level: parseInt($('#levelInput').value, 10) || 80,
        cone_level: parseInt($('#coneLevelInput').value, 10) || 80,
        relic_times: parseInt($('#relicTimesInput').value, 10) || 0,
        traces: $('#tracesToggle').checked,
        use_inventory: $('#useInvToggle').checked,
      });
      applyPlanPayload(res);
      $('#quickPlanModal').hidden = true;
      showToast(`已生成 ${res.character} 的刷取计划`);
    } catch (err) {
      showToast(`生成计划失败：${err.message}`);
    }
  };

  $('#btnImportFarmPlan').onclick = () => importFarmPlan(false);

  $('#btnSaveShared').onclick = async () => {
    const picked = state.rows.filter((r) => r.pick && r.times > 0);
    if (!picked.length) { showToast('请先勾选至少一个副本'); return; }
    try {
      const rows = picked.map((r, i) => ({
        type: r.type,
        name: r.name,
        runs: r.times,
        priority: i + 1,
        note: r.note || '',
      }));
      await apiPost('/api/farm-plan', { rows });
      renderSharedPlanMeta({ source: 'runner', rowCount: rows.length, updatedAt: new Date().toISOString() });
      showToast('已保存到 <dataRoot>/user/farm_plan.json');
    } catch (err) {
      showToast(`保存失败：${err.message}`);
    }
  };

  $('#btnPickAll').onclick = () => { state.rows.forEach((r) => { r.pick = true; }); renderPlanRows(); };
  $('#btnPickNone').onclick = () => { state.rows.forEach((r) => { r.pick = false; }); renderPlanRows(); };
  $('#btnClearRows').onclick = () => {
    state.rows = [];
    $('#planSubtitle').textContent = '';
    $('#skippedBox').hidden = true;
    renderPlanRows();
  };
  $('#btnToggleYaml').onclick = () => {
    const box = $('#yamlBox');
    box.hidden = !box.hidden;
    if (!box.hidden) box.textContent = renderYamlText();
  };

  $('#btnSaveM7aSettings').onclick = async () => {
    try {
      await apiPost('/api/m7a/settings', { settings: collectM7aSettings() });
      showToast('小助手选项已安全写入 config.yaml');
    } catch (err) {
      showToast(`保存选项失败：${err.message}`);
    }
  };

  $('#btnRefreshStatus').onclick = async () => {
    try {
      const st = await apiGet('/api/m7a/status');
      renderStatus({ ...state.m7a, ...st, busy_why: st.busyWhy });
      showToast('已刷新小助手状态');
    } catch (err) {
      showToast(`刷新失败：${err.message}`);
    }
  };

  $('#btnStartTask').onclick = async () => {
    const picked = state.rows
      .filter((r) => r.pick && r.times > 0)
      .map((r) => ({ type: r.type, name: r.name, times: r.times }));
    if (!picked.length) return;
    $('#btnStartTask').disabled = true;
    try {
      const res = await apiPost('/api/run/start', {
        rows: picked,
        settings: collectM7aSettings(),
      });
      showToast(`已写入 ${res.count} 个副本并启动小助手（PID ${res.pid || '—'}）`);
      setTimeout(() => $('#btnRefreshStatus').click(), 1000);
    } catch (err) {
      showToast(`启动失败：${err.message}`);
      updateSummary();
    }
  };

  $('#btnStopTask').onclick = async () => {
    try {
      await apiPost('/api/run/control', { action: 'stop' });
      showToast('已发送停止指令');
      setTimeout(() => $('#btnRefreshStatus').click(), 800);
    } catch (err) {
      showToast(`停止失败：${err.message}`);
    }
  };

  $('#btnTopSettings').onclick = openSettingsModal;
  $('#btnEmbSettings').onclick = openSettingsModal;
  $('#btnCloseSettings').onclick = () => { $('#settingsModal').hidden = true; };
  $('#settingsModal').onclick = (e) => { if (e.target === $('#settingsModal')) $('#settingsModal').hidden = true; };

  $('#btnRedetect').onclick = refreshM7aDetect;
  $('#btnSaveM7a').onclick = () => saveM7aDir($('#m7aDirInput').value.trim());
  $('#btnPickM7a').onclick = async () => {
    const p = await pickDirViaBackend('选择三月七小助手目录（m7a.exe 所在）', $('#m7aDirInput').value.trim());
    if (p) $('#m7aDirInput').value = p;
  };

  $('#btnSaveHubRoot').onclick = () => saveHubRoot($('#hubRootInput').value.trim());
  $('#btnPickHubRoot').onclick = async () => {
    const p = await pickDirViaBackend('选择 StarRailHub 共享总目录', $('#hubRootInput').value.trim());
    if (p) $('#hubRootInput').value = p;
  };

  $('#btnGuidePick').onclick = async () => {
    const p = await pickDirViaBackend('选择 StarRailHub 共享总目录', $('#guideDataRoot').value.trim());
    if (p) $('#guideDataRoot').value = p;
  };
  $('#btnGuideSave').onclick = () => saveHubRoot($('#guideDataRoot').value.trim());

  // ---------------- §5.4 可视化底库下载进度与静默更新检测 ----------------
  let syncPollTimer = null;

  function fmtBytes(n) {
    const v = Number(n) || 0;
    if (v <= 0) return '0 B';
    if (v < 1024) return `${v} B`;
    if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KB`;
    return `${(v / (1024 * 1024)).toFixed(2)} MB`;
  }

  function renderSyncProgress(p) {
    const box = $('#syncProgressBox');
    const fill = $('#syncProgressFill');
    const errEl = $('#syncError');
    box.hidden = false;
    $('#syncStageLabel').textContent = p.stageLabel || p.stage || '准备中...';
    const pct = Number(p.percent) || 0;
    const unknownTotal = (p.stage === 'connecting' || p.stage === 'verifying' || p.stage === 'extracting' || (p.stage === 'downloading' && !(p.totalBytes > 0)));
    fill.classList.toggle('indeterminate', unknownTotal && !p.done);
    fill.style.width = `${Math.max(0, Math.min(100, pct))}%`;
    $('#syncPercent').textContent = unknownTotal && !p.done ? '…' : `${pct.toFixed(1)}%`;
    $('#syncBytes').textContent = p.totalBytes > 0
      ? `${fmtBytes(p.downloadedBytes)} / ${fmtBytes(p.totalBytes)}`
      : (p.downloadedBytes > 0 ? `${fmtBytes(p.downloadedBytes)} / 未知` : '—');
    $('#syncSpeed').textContent = p.speedBps > 0 ? `${fmtBytes(p.speedBps)}/s` : '—';
    $('#syncMirror').textContent = `镜像：${p.mirror || '自动测速'}`;

    const running = !p.done;
    $('#btnGuideSync').disabled = running;
    $('#btnGuideCancel').hidden = !running;
    $('#btnGuideRetry').hidden = !(p.stage === 'error');
    if (p.error) {
      errEl.hidden = false;
      errEl.textContent = `下载异常：${p.error}`;
    } else {
      errEl.hidden = true;
      errEl.textContent = '';
    }
  }

  async function pollSyncProgress() {
    try {
      const p = await apiGet('/api/hub/sync/progress');
      renderSyncProgress(p);
      if (p.done) {
        clearInterval(syncPollTimer);
        syncPollTimer = null;
        if (p.stage === 'done') {
          showToast('StarRailCore 底库初始化完成');
          setTimeout(() => loadOptions(), 350);
        }
      }
    } catch (err) {
      clearInterval(syncPollTimer);
      syncPollTimer = null;
      showToast(`进度查询失败：${err.message}`);
    }
  }

  async function startCoreSync(rotateMirror) {
    const dataRoot = $('#guideDataRoot').value.trim();
    try {
      const p = await apiPost('/api/hub/sync', { dataRoot, rotateMirror: !!rotateMirror });
      renderSyncProgress(p);
      if (syncPollTimer) clearInterval(syncPollTimer);
      syncPollTimer = setInterval(pollSyncProgress, 250);
    } catch (err) {
      showToast(`启动初始化失败：${err.message}`);
    }
  }

  $('#btnGuideSync').onclick = () => startCoreSync(false);
  $('#btnGuideRetry').onclick = () => startCoreSync(true);
  $('#btnGuideCancel').onclick = async () => {
    try {
      const p = await apiPost('/api/hub/sync/cancel', {});
      renderSyncProgress(p);
    } catch (err) {
      showToast(`取消失败：${err.message}`);
    }
  };

  let latestUpdateInfo = null;
  let updatePollTimer = null;
  let updCorePollTimer = null;

  function renderUpdateProgress(p) {
    const box = $('#updateProgressBox');
    const fill = $('#updProgressFill');
    const errEl = $('#updError');
    box.hidden = false;
    $('#updStageLabel').textContent = p.stageLabel || p.stage || '准备更新...';
    const pct = Number(p.percent) || 0;
    const unknownTotal = (p.stage === 'connecting' || p.stage === 'verifying' || p.stage === 'extracting' || (p.stage === 'downloading' && !(p.totalBytes > 0)));
    fill.classList.toggle('indeterminate', unknownTotal && !p.done);
    fill.style.width = `${Math.max(0, Math.min(100, pct))}%`;
    $('#updPercent').textContent = unknownTotal && !p.done ? '…' : `${pct.toFixed(1)}%`;
    $('#updBytes').textContent = p.totalBytes > 0
      ? `${fmtBytes(p.downloadedBytes)} / ${fmtBytes(p.totalBytes)}`
      : (p.downloadedBytes > 0 ? `${fmtBytes(p.downloadedBytes)} / 未知` : '—');
    $('#updSpeed').textContent = p.speedBps > 0 ? `${fmtBytes(p.speedBps)}/s` : '—';
    $('#updMirror').textContent = `镜像：${p.mirror || '自动测速'}`;

    const running = !p.done;
    $('#btnApplyUpdate').disabled = running;
    $('#btnCancelUpdate').hidden = !running;
    $('#btnRetryUpdate').hidden = !(p.stage === 'error');
    if (p.error) {
      errEl.hidden = false;
      errEl.textContent = `更新失败：${p.error}`;
    } else {
      errEl.hidden = true;
      errEl.textContent = '';
    }
  }

  function renderUpdCoreProgress(p) {
    const box = $('#updCoreProgressBox');
    const fill = $('#updCoreProgressFill');
    const errEl = $('#updCoreError');
    box.hidden = false;
    $('#updCoreStageLabel').textContent = p.stageLabel || p.stage || '准备同步...';
    const pct = Number(p.percent) || 0;
    const unknownTotal = (p.stage === 'connecting' || p.stage === 'verifying' || p.stage === 'extracting' || (p.stage === 'downloading' && !(p.totalBytes > 0)));
    fill.classList.toggle('indeterminate', unknownTotal && !p.done);
    fill.style.width = `${Math.max(0, Math.min(100, pct))}%`;
    $('#updCorePercent').textContent = unknownTotal && !p.done ? '…' : `${pct.toFixed(1)}%`;
    $('#updCoreBytes').textContent = p.totalBytes > 0
      ? `${fmtBytes(p.downloadedBytes)} / ${fmtBytes(p.totalBytes)}`
      : (p.downloadedBytes > 0 ? `${fmtBytes(p.downloadedBytes)} / 未知` : '—');
    $('#updCoreSpeed').textContent = p.speedBps > 0 ? `${fmtBytes(p.speedBps)}/s` : '—';
    $('#updCoreMirror').textContent = `镜像：${p.mirror || '自动测速'}`;

    const running = !p.done;
    $('#btnUpdSyncCore').disabled = running;
    $('#btnUpdCancelCore').hidden = !running;
    $('#btnUpdRetryCore').hidden = !(p.stage === 'error');
    if (p.error) {
      errEl.hidden = false;
      errEl.textContent = `同步失败：${p.error}`;
    } else {
      errEl.hidden = true;
      errEl.textContent = '';
    }
  }

  async function pollUpdateProgress() {
    try {
      const p = await apiGet('/api/hub/update/progress');
      renderUpdateProgress(p);
      if (p.done) {
        clearInterval(updatePollTimer);
        updatePollTimer = null;
        if (p.stage === 'done') {
          showToast(p.restarting ? '增量更新完成，正在重启应用...' : '增量更新完成');
        }
      }
    } catch (_err) {
      clearInterval(updatePollTimer);
      updatePollTimer = null;
    }
  }

  async function pollUpdCoreProgress() {
    try {
      const p = await apiGet('/api/hub/sync/progress');
      renderUpdCoreProgress(p);
      if (p.done) {
        clearInterval(updCorePollTimer);
        updCorePollTimer = null;
        if (p.stage === 'done') {
          showToast('StarRailCore 底库已同步');
          refreshUpdatePanelCoreInfo();
          loadOptions();
        }
      }
    } catch (err) {
      clearInterval(updCorePollTimer);
      updCorePollTimer = null;
      showToast(`进度查询失败：${err.message}`);
    }
  }

  async function startAppPatchUpdate(rotateMirror) {
    if (!latestUpdateInfo || !latestUpdateInfo.patchUrl) {
      await openReleaseViaBackend();
      return;
    }
    try {
      const p = await apiPost('/api/hub/update/apply', {
        patchUrl: latestUpdateInfo.patchUrl,
        patchSha256Url: latestUpdateInfo.patchSha256Url || '',
        rotateMirror: !!rotateMirror,
      });
      renderUpdateProgress(p);
      if (updatePollTimer) clearInterval(updatePollTimer);
      updatePollTimer = setInterval(pollUpdateProgress, 250);
    } catch (err) {
      showToast(`启动更新失败：${err.message}`);
    }
  }

  async function startCoreSyncFromPanel(rotateMirror) {
    try {
      const p = await apiPost('/api/hub/sync', { rotateMirror: !!rotateMirror });
      renderUpdCoreProgress(p);
      if (updCorePollTimer) clearInterval(updCorePollTimer);
      updCorePollTimer = setInterval(pollUpdCoreProgress, 250);
    } catch (err) {
      showToast(`启动底库同步失败：${err.message}`);
    }
  }

  async function openReleaseViaBackend() {
    const url = (latestUpdateInfo && latestUpdateInfo.releaseUrl) || 'https://github.com/MingShengZouZu/StarRailRunner/releases';
    try {
      await apiPost('/api/hub/open-url', { url });
      showToast('已在系统浏览器打开 Release 页面');
    } catch (err) {
      showToast(`打开 Release 页面失败：${err.message}`);
    }
  }

  async function refreshUpdatePanelCoreInfo() {
    try {
      const h = await apiGet('/api/hub/status');
      const core = (h && h.core) || {};
      const manifest = core.manifest || {};
      $('#updCoreVerBadge').textContent = manifest.version ? `v${manifest.version}` : '未同步';
      $('#updDataRootText').textContent = h.dataRoot ? `<dataRoot>: ${h.dataRoot}` : '<dataRoot> 尚未配置';
      const installed = new Set(core.installed || []);
      const packs = [
        { id: 'core-meta', required: true },
        { id: 'icons-common', required: true },
        { id: 'art-hd', required: false },
      ];
      $('#updCorePacks').innerHTML = packs.map((pk) => {
        const ok = installed.has(pk.id);
        const cls = ok ? 'chip ok' : (pk.required ? 'chip warn' : 'chip');
        const label = ok ? '已就绪' : (pk.required ? '缺失（必需）' : '未安装（本模块不需）');
        return `<span class="${cls}"><code>${esc(pk.id)}</code> · ${label}</span>`;
      }).join('');
    } catch (_e) {}
  }

  function renderAppUpdateCard(info) {
    const embedded = document.documentElement.classList.contains('sr-embedded');
    const cur = (info && info.currentVersion) || '—';
    $('#updAppVerBadge').textContent = `v${cur}`;
    if (!info) {
      $('#updVerInfo').textContent = '点击「检查更新」查询最新 Release。';
      $('#updDesc').textContent = '';
      $('#btnApplyUpdate').hidden = true;
      return;
    }
    if (!info.ok) {
      $('#updVerInfo').textContent = `当前版本 v${cur}（暂无法连接 GitHub 检查更新）`;
      $('#updDesc').textContent = info.error || '';
      $('#btnApplyUpdate').hidden = true;
      return;
    }
    if (!info.hasUpdate) {
      $('#updVerInfo').innerHTML = `当前 <code>v${esc(cur)}</code> 已是最新版本。`;
      $('#updDesc').textContent = embedded
        ? '当前处于 StarRailToolbox 内嵌模式，由 Toolbox 统一管理模块更新。'
        : '如需重新下载完整绿色包，可点击「打开 Release 页」。';
      $('#btnApplyUpdate').hidden = true;
      return;
    }
    $('#updVerInfo').innerHTML = `发现新版本：<code>v${esc(cur)}</code> → <code>v${esc(info.latestVersion)}</code>`;
    if (embedded) {
      $('#btnApplyUpdate').hidden = true;
      $('#updDesc').textContent = '当前由 StarRailToolbox 托管，请在 Toolbox 中统一更新，避免内嵌标签页断连。';
      return;
    }
    const hasPatch = Boolean(info.patchUrl);
    $('#btnApplyUpdate').hidden = !hasPatch;
    $('#btnOpenRelease').className = hasPatch ? 'btn-secondary' : 'btn-primary';
    $('#updDesc').textContent = hasPatch
      ? '将下载轻量增量补丁包（app-patch.zip），完成 SHA256 校验后原子覆盖并自动重启（失败自动回滚）。'
      : '此版本未提供轻量增量补丁包，请点击「打开 Release 页」下载最新完整绿色包。';
  }

  async function openDualUpdateModal() {
    $('#updateProgressBox').hidden = true;
    $('#updCoreProgressBox').hidden = true;
    $('#btnCancelUpdate').hidden = true;
    $('#btnRetryUpdate').hidden = true;
    $('#btnApplyUpdate').disabled = false;
    $('#updateModal').hidden = false;
    renderAppUpdateCard(latestUpdateInfo);
    refreshUpdatePanelCoreInfo();
    if (!latestUpdateInfo) {
      const res = await checkAppUpdateAsync();
      renderAppUpdateCard(res);
    }
  }

  function handleUpdatePillClick() {
    const embedded = document.documentElement.classList.contains('sr-embedded');
    if (embedded) {
      showToast('当前由 StarRailToolbox 托管，请在 Toolbox 中统一更新');
      return;
    }
    openDualUpdateModal();
  }

  $('#topUpdatePill').onclick = handleUpdatePillClick;
  $('#embUpdatePill').onclick = handleUpdatePillClick;
  $('#btnOpenUpdateFromSettings').onclick = () => {
    $('#settingsModal').hidden = true;
    openDualUpdateModal();
  };
  $('#btnCloseUpdate').onclick = () => { $('#updateModal').hidden = true; };
  $('#updateModal').onclick = (e) => { if (e.target === $('#updateModal')) $('#updateModal').hidden = true; };
  $('#btnRecheckUpdate').onclick = async () => {
    $('#updVerInfo').textContent = '正在检查最新版本...';
    const res = await checkAppUpdateAsync();
    renderAppUpdateCard(res);
  };
  $('#btnApplyUpdate').onclick = () => startAppPatchUpdate(false);
  $('#btnRetryUpdate').onclick = () => startAppPatchUpdate(true);
  $('#btnOpenRelease').onclick = openReleaseViaBackend;
  $('#btnCancelUpdate').onclick = async () => {
    try {
      const p = await apiPost('/api/hub/update/cancel', {});
      renderUpdateProgress(p);
    } catch (err) {
      showToast(`取消更新失败：${err.message}`);
    }
  };
  $('#btnUpdSyncCore').onclick = () => startCoreSyncFromPanel(false);
  $('#btnUpdRetryCore').onclick = () => startCoreSyncFromPanel(true);
  $('#btnUpdCancelCore').onclick = async () => {
    try {
      const p = await apiPost('/api/hub/sync/cancel', {});
      renderUpdCoreProgress(p);
    } catch (err) {
      showToast(`取消同步失败：${err.message}`);
    }
  };
  $('#btnUpdSwitchRoot').onclick = () => {
    $('#updateModal').hidden = true;
    openSettingsModal();
  };

  function checkAppUpdateAsync() {
    const embedded = document.documentElement.classList.contains('sr-embedded');
    const topPill = $('#topUpdatePill');
    const embPill = $('#embUpdatePill');
    return apiGet('/api/hub/check-update').then((res) => {
      if (res) latestUpdateInfo = res;
      if (!res || !res.ok || !res.hasUpdate) {
        if (topPill) topPill.hidden = true;
        if (embPill) embPill.hidden = true;
        return res;
      }
      if (embedded) {
        if (topPill) topPill.hidden = true;
        if (embPill) {
          embPill.hidden = false;
          $('#embUpdateText').textContent = `v${res.latestVersion} · Toolbox 统一更新`;
        }
      } else {
        if (embPill) embPill.hidden = true;
        if (topPill) {
          topPill.hidden = false;
          $('#topUpdateText').textContent = `发现新版 v${res.latestVersion}`;
        }
      }
      return res;
    }).catch(() => {
      if (topPill) topPill.hidden = true;
      if (embPill) embPill.hidden = true;
      return null;
    });
  }

  // 首屏立即异步加载，不阻塞渲染 (§4.3)；支持 ?char=&cone=&auto=1 跨模块直达，否则自动同步 Calc 共享计划
  loadOptions().then(async () => {
    setTimeout(checkAppUpdateAsync, 1200);
    const qs = new URLSearchParams(location.search);
    const qChar = qs.get('char');
    const qCone = qs.get('cone');
    if (qChar && state.characters.some((c) => c.name === qChar)) {
      $('#characterInput').value = qChar;
      syncCharacterPreview();
      if (qCone && state.cones.some((c) => c.name === qCone)) {
        $('#coneSelect').value = qCone;
        syncConePreview();
      }
      if (qs.get('auto') === '1') {
        $('#btnBuildPlan').click();
      } else {
        $('#quickPlanModal').hidden = false;
      }
    } else if (state.coreReady && state.farmPlanMeta && state.farmPlanMeta.rowCount > 0 && !state.rows.length) {
      await importFarmPlan(true);
    }
  });
})();
