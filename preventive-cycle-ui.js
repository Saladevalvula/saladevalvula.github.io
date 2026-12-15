/* Sala de Válvulas - estado do ciclo preventivo
 * Mostra onde cada enchedora parou, a programação mensal confirmada e
 * conta no Painel Geral as válvulas concluídas pelas ordens preventivas SAP.
 */
(() => {
  'use strict';
  if (typeof renderOrdersView !== 'function' || typeof renderRegisterFlow !== 'function' || typeof db === 'undefined') return;

  const cycleState = {};
  const currentPlans = {};
  const baseRenderOrdersView = renderOrdersView;
  const baseRenderRegisterFlow = renderRegisterFlow;

  function esc(v) {
    return String(v ?? '')
      .replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
      .replaceAll('"', '&quot;').replaceAll("'", '&#039;');
  }

  function currentMonthKey() {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
  }

  function formatDate(value) {
    if (!value) return '';
    const parts = String(value).slice(0, 10).split('-');
    if (parts.length !== 3) return String(value);
    return `${parts[2]}/${parts[1]}/${parts[0]}`;
  }

  function cycleThrough(line) {
    const s = cycleState[line];
    if (!s) return null;
    const max = Number(LINE_CONFIGS?.[line]?.valveCount || 0);
    const raw = Number(s.lastCompletedValve ?? s.completedThrough ?? 0);
    if (!Number.isFinite(raw) || raw < 0) return 0;
    return max ? Math.min(max, raw) : raw;
  }

  function cycleCount(line) {
    const s = cycleState[line];
    if (!s) return null;
    const max = Number(LINE_CONFIGS?.[line]?.valveCount || 0);
    const fallback = cycleThrough(line) ?? 0;
    const raw = Number(s.completedCount ?? fallback);
    if (!Number.isFinite(raw) || raw < 0) return fallback;
    return max ? Math.min(max, raw) : raw;
  }

  function setCardStat(card, label, value) {
    const wanted = String(label).trim().toLowerCase();
    const labelEl = [...card.querySelectorAll('span')]
      .find(el => String(el.textContent || '').trim().toLowerCase() === wanted);
    const valueEl = labelEl?.nextElementSibling;
    if (valueEl) valueEl.textContent = String(value);
  }

  function applyCycleCountsToPanel(container) {
    if (state.mode !== 'register' || state.step !== 'line') return;
    ['512', '513', '514'].forEach(line => {
      const completed = cycleCount(line);
      if (completed == null) return;
      const clickTarget = [...container.querySelectorAll('[onclick]')]
        .find(el => el.getAttribute('onclick') === `selectLine('${line}')`);
      const card = clickTarget?.closest('.card-industrial');
      if (!card) return;
      const total = Number(LINE_CONFIGS?.[line]?.valveCount || 0);
      setCardStat(card, 'Preventivas', completed);
      if (total) setCardStat(card, 'Pendentes', Math.max(0, total - completed));
    });
  }

  function plannedHtml(line) {
    const plans = currentPlans[line] || [];
    const p = Array.isArray(plans) ? (plans.find(x => ['em_andamento','planejado','programado'].includes(x.status)) || plans[0]) : plans;
    const valves = Array.isArray(p?.valves) ? p.valves.map(Number).filter(Number.isFinite) : [];
    if (!p || !valves.length) return '';
    const date = formatDate(p.plannedDate);
    const range = valves.map(v => `V${v}`).join(' · ');
    const linkedSapOrderIds = Array.isArray(p.linkedSapOrderIds)
      ? p.linkedSapOrderIds.map(v => String(v || '').trim()).filter(Boolean)
      : (p.sapOrderId ? [String(p.sapOrderId)] : []);
    const sapLabel = linkedSapOrderIds.length === 1 ? 'Ordem SAP' : 'Ordens SAP';
    const sapHtml = linkedSapOrderIds.length
      ? `<div class="mt-2 flex flex-wrap items-center gap-2"><span class="text-[10px] uppercase tracking-wider text-gray-500 font-bold">${sapLabel}</span>${linkedSapOrderIds.map(id => `<span class="cmms-badge warn font-mono">${esc(id)}</span>`).join('')}</div>`
      : `<div class="mt-2 text-[10px] uppercase tracking-wider text-gray-600 font-bold">Ordem SAP não vinculada</div>`;
    const done = Array.isArray(p.completedValves) ? p.completedValves.length : 0;
    return `<div class="mt-3 rounded-lg border border-primary/30 bg-primary/10 p-3"><div class="text-[10px] uppercase tracking-wider text-primary font-bold">Programado${date ? ` · ${date}` : ''} · ${valves.length} válvulas</div>${sapHtml}<div class="font-mono text-sm text-foreground mt-2">${range}</div>${done ? `<div class="text-[10px] text-green-400 font-bold mt-2">${done}/${valves.length} preventivas concluídas</div>` : ''}</div>`;
  }

  function injectCycleState(container) {
    const old = document.getElementById('preventive-cycle-state-card');
    if (old) old.remove();
    const rows = ['512', '513', '514'].map(line => {
      const s = cycleState[line];
      if (!s) return `<div class="cmms-order-card"><strong>L${line}</strong><div class="text-xs text-gray-500 mt-2">Sequência ainda não informada.</div>${plannedHtml(line)}</div>`;
      const last = cycleThrough(line) || 0;
      const count = cycleCount(line) || 0;
      const next = Number(s.nextValve || (last + 1));
      const countInfo = count !== last ? `<div class="text-[10px] text-green-400 font-bold mt-1">${count} válvulas preventivas concluídas no ciclo</div>` : '';
      return `<div class="cmms-order-card"><div class="flex justify-between items-start gap-2"><div><strong>L${line}</strong><div class="text-xs text-gray-500 mt-1">Ciclo preventivo</div></div><span class="cmms-badge ok">até V${last}</span></div><div class="font-mono text-sm text-primary mt-3">Próxima no ciclo: V${next}</div>${countInfo}${plannedHtml(line)}${s.note?`<div class="text-[10px] text-gray-600 mt-2">${esc(s.note)}</div>`:''}</div>`;
    }).join('');

    const block = document.createElement('div');
    block.id = 'preventive-cycle-state-card';
    block.className = 'card-industrial p-4';
    block.innerHTML = `<div class="cmms-section-title">Posição atual do ciclo</div><div class="grid grid-cols-1 md:grid-cols-3 gap-3">${rows}</div>`;

    const root = container.querySelector('.space-y-4') || container.firstElementChild || container;
    const firstCard = root.querySelector('.cmms-grid-auto, .card-industrial');
    if (firstCard) firstCard.insertAdjacentElement('afterend', block);
    else root.appendChild(block);
    if (window.lucide) lucide.createIcons();
  }

  renderRegisterFlow = function(container) {
    baseRenderRegisterFlow(container);
    applyCycleCountsToPanel(container);
  };

  renderOrdersView = function(container) {
    baseRenderOrdersView(container);
    injectCycleState(container);
  };

  db.collection('maintenance_cycle_state').onSnapshot(snap => {
    Object.keys(cycleState).forEach(k => delete cycleState[k]);
    snap.forEach(doc => { cycleState[doc.id] = { id: doc.id, ...doc.data() }; });
    if (state.mode === 'orders' || (state.mode === 'register' && state.step === 'line')) render(false);
  }, err => console.warn('maintenance_cycle_state listener', err));

  db.collection('maintenance_plans').onSnapshot(snap => {
    Object.keys(currentPlans).forEach(k => delete currentPlans[k]);
    const month = currentMonthKey();
    snap.forEach(doc => {
      const d = { id: doc.id, ...doc.data() };
      const line = String(d.line || '');
      if (!['512', '513', '514'].includes(line)) return;
      if (d.month !== month && ['concluido', 'cancelado'].includes(d.status)) return;
      (currentPlans[line] ||= []).push(d);
    });
    Object.keys(currentPlans).forEach(line => currentPlans[line].sort((a,b) => {
      const rank = s => ({em_andamento:0,planejado:1,programado:1,concluido:9})[s] ?? 5;
      return rank(a.status)-rank(b.status) || String(a.plannedDate||'').localeCompare(String(b.plannedDate||''));
    }));
    if (state.mode === 'orders') render(false);
  }, err => console.warn('maintenance_plans listener', err));
})();
