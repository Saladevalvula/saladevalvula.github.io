/* Sala de Válvulas - importação IW38 e fila de preventivas mandatórias
 * Regra operacional: 1 ordem SAP = 1 preventiva.
 * O IW38 informa a ordem e o estado SAP; a execução física só é concluída
 * quando registrada pelo fluxo preventivo do projeto.
 */
(() => {
  'use strict';
  if (typeof db === 'undefined' || typeof XLSX === 'undefined' || typeof renderOrdersView !== 'function') return;

  const ORDER_TARGETS = { '512': 7, '513': 7, '514': 5 };
  const MAX_VALVES = { '512': 175, '513': 175, '514': 72 };
  const INITIAL_SCHEDULE = { '512': '2026-12-27', '513': '2026-12-16', '514': '2026-12-25' };
  const KNOWN_PLANS = {
    'JCOAY027-003': '512',
    'JCOAY048-003': '512',
    'JCOAY048-004': '513',
    'JCOAR040-002': '514',
    'JCOAR016-005': '514',
    'JCERU002-041': '514'
  };

  let iw38Orders = {};
  let pendingImport = [];
  const baseRenderOrdersView = renderOrdersView;

  function esc(v) {
    return String(v ?? '')
      .replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
      .replaceAll('"', '&quot;').replaceAll("'", '&#039;');
  }

  function normalize(v) {
    return String(v ?? '').trim().replace(/\s+/g, ' ');
  }

  function parseSapDate(value) {
    const raw = normalize(value);
    if (!raw || raw === '0') return '';
    const m = raw.match(/^(\d{2})\.(\d{2})\.(\d{4})$/);
    if (m) return `${m[3]}-${m[2]}-${m[1]}`;
    const iso = raw.match(/^(\d{4})-(\d{2})-(\d{2})/);
    return iso ? `${iso[1]}-${iso[2]}-${iso[3]}` : '';
  }

  function lineFromLocation(value) {
    const t = normalize(value).toUpperCase();
    if (t.includes('ECH512001')) return '512';
    if (t.includes('ECH513001')) return '513';
    if (t.includes('ECH514001')) return '514';
    return '';
  }

  function makeSequence(line, start, count) {
    const max = MAX_VALVES[line];
    const out = [];
    let n = Number(start) || 1;
    for (let i = 0; i < count; i++) {
      out.push(n);
      n += 1;
      if (n > max) n = 1;
    }
    return out;
  }

  function monthFromDate(value) {
    return /^\d{4}-\d{2}-\d{2}$/.test(String(value || '')) ? String(value).slice(0, 7) : '';
  }

  function statusPriority(s) {
    return ({ em_execucao: 0, programada: 1, aguardando: 2, recebida: 3, concluida: 9, cancelada: 10 })[s] ?? 5;
  }

  function fmtDate(v) {
    const s = String(v || '').slice(0, 10);
    const m = s.match(/^(\d{4})-(\d{2})-(\d{2})$/);
    return m ? `${m[3]}/${m[2]}/${m[1]}` : (v || '-');
  }

  function orderRows() {
    return Object.values(iw38Orders)
      .filter(o => o.isValveMandatory === true)
      .sort((a, b) => statusPriority(a.status) - statusPriority(b.status)
        || String(a.scheduledDate || a.sapBaseDate || '').localeCompare(String(b.scheduledDate || b.sapBaseDate || ''))
        || String(a.sapOrderNumber || a.id).localeCompare(String(b.sapOrderNumber || b.id)));
  }

  async function ensureActiveOrder(line) {
    const snap = await db.collection('sap_orders').get();
    const orders = [];
    snap.forEach(doc => {
      const d = { id: doc.id, ...doc.data() };
      if (d.isValveMandatory === true && String(d.line) === line && !['concluida', 'cancelada'].includes(d.status)) orders.push(d);
    });
    if (!orders.length) return null;

    orders.sort((a, b) => statusPriority(a.status) - statusPriority(b.status)
      || String(a.sapBaseDate || '').localeCompare(String(b.sapBaseDate || ''))
      || String(a.sapOrderNumber || a.id).localeCompare(String(b.sapOrderNumber || b.id)));

    const active = orders.find(o => ['programada', 'em_execucao'].includes(o.status));
    if (active) {
      const batch = db.batch();
      orders.filter(o => o.id !== active.id && !['programada', 'em_execucao'].includes(o.status)).forEach(o => {
        batch.set(db.collection('sap_orders').doc(o.id), { status: 'aguardando', updatedAt: new Date().toISOString() }, { merge: true });
      });
      await batch.commit();
      return active;
    }

    const nextOrder = orders[0];
    const cycleRef = db.collection('maintenance_cycle_state').doc(line);
    const cycleSnap = await cycleRef.get();
    const cycle = cycleSnap.exists ? cycleSnap.data() : {};
    const nextValve = Number(cycle.nextValve || 1);
    const valves = makeSequence(line, nextValve, ORDER_TARGETS[line]);
    const scheduledDate = String(cycle.nextSuggestedDate || INITIAL_SCHEDULE[line] || nextOrder.sapBaseDate || '');
    const now = new Date().toISOString();

    const orderRef = db.collection('sap_orders').doc(nextOrder.id);
    const planRef = db.collection('maintenance_plans').doc(nextOrder.id);
    const batch = db.batch();
    batch.set(orderRef, {
      status: 'programada',
      assignedValves: valves,
      scheduledDate,
      updatedAt: now
    }, { merge: true });
    batch.set(planRef, {
      id: nextOrder.id,
      month: nextOrder.month || monthFromDate(nextOrder.sapBaseDate) || monthFromDate(scheduledDate),
      line,
      targetCount: valves.length,
      startValve: valves[0],
      endValve: valves[valves.length - 1],
      valves,
      completedValves: [],
      linkedSapOrderIds: [String(nextOrder.sapOrderNumber || nextOrder.id)],
      sapOrderId: String(nextOrder.sapOrderNumber || nextOrder.id),
      status: 'planejado',
      plannedDate: scheduledDate,
      sapBaseDate: nextOrder.sapBaseDate || '',
      source: 'iw38_queue',
      createdAt: now,
      updatedAt: now
    }, { merge: true });
    orders.slice(1).forEach(o => {
      batch.set(db.collection('sap_orders').doc(o.id), { status: 'aguardando', updatedAt: now }, { merge: true });
    });
    await batch.commit();
    return { ...nextOrder, status: 'programada', assignedValves: valves, scheduledDate };
  }

  function findHeaderRow(matrix) {
    for (let i = 0; i < Math.min(matrix.length, 30); i++) {
      const cells = matrix[i].map(normalize);
      if (cells.includes('Ordem') && cells.includes('Plano manut.') && cells.includes('InícioBase')) return i;
    }
    return -1;
  }

  function detectReportMonth(matrix) {
    for (let i = 0; i < Math.min(matrix.length, 10); i++) {
      for (const cell of (matrix[i] || [])) {
        const m = normalize(cell).match(/(\d{2}\.\d{2}\.\d{4})/);
        if (m) return parseSapDate(m[1]).slice(0, 7);
      }
    }
    return '';
  }

  function extractMandatoryOrders(matrix) {
    const reportMonth = detectReportMonth(matrix);
    const headerRow = findHeaderRow(matrix);
    if (headerRow < 0) throw new Error('Cabeçalho do IW38 não encontrado.');
    const headers = matrix[headerRow].map(normalize);
    const idx = name => headers.indexOf(name);
    const required = ['Ordem', 'Local de instalação', 'Texto breve', 'Tp.', 'Plano manut.', 'Status do sistema', 'InícioBase', 'Fim real'];
    required.forEach(name => { if (idx(name) < 0) throw new Error(`Coluna ausente no IW38: ${name}`); });

    const out = [];
    for (let r = headerRow + 1; r < matrix.length; r++) {
      const row = matrix[r] || [];
      const order = normalize(row[idx('Ordem')]);
      if (!/^\d+$/.test(order)) continue;
      const plan = normalize(row[idx('Plano manut.')]);
      const line = lineFromLocation(row[idx('Local de instalação')]);
      const expectedLine = KNOWN_PLANS[plan];
      if (!line || !expectedLine || line !== expectedLine) continue;
      const type = normalize(row[idx('Tp.')]);
      if (type !== 'ZM03') continue;

      const systemStatus = normalize(row[idx('Status do sistema')]);
      const sapBaseDate = parseSapDate(row[idx('InícioBase')]);
      const sapActualEndDate = parseSapDate(row[idx('Fim real')]);
      const hasConf = /(^|\s)CONF(\s|$)/i.test(systemStatus);
      out.push({
        id: order,
        sapOrderNumber: order,
        line,
        description: normalize(row[idx('Texto breve')]),
        maintenancePlan: plan,
        maintenanceType: type,
        installationLocation: normalize(row[idx('Local de instalação')]),
        sapSystemStatus: systemStatus,
        sapBaseDate,
        sapActualEndDate,
        sapConfirmed: Boolean(hasConf || sapActualEndDate),
        month: monthFromDate(sapBaseDate),
        isValveMandatory: true
      });
    }
    return reportMonth ? out.filter(o => o.month === reportMonth) : out;
  }

  window.openIW38Import = function() {
    document.getElementById('iw38-file-input')?.click();
  };

  window.handleIW38Import = async function(event) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    try {
      const buf = await file.arrayBuffer();
      const workbook = XLSX.read(buf, { type: 'array' });
      const ws = workbook.Sheets[workbook.SheetNames[0]];
      const matrix = XLSX.utils.sheet_to_json(ws, { header: 1, defval: '', raw: false });
      pendingImport = extractMandatoryOrders(matrix);
      if (!pendingImport.length) return showToast('Nenhuma ordem mandatória de válvulas reconhecida neste IW38.', 'error');

      const byLine = ['512', '513', '514'].map(line => {
        const items = pendingImport.filter(x => x.line === line);
        if (!items.length) return '';
        return `<div class="cmms-order-card"><div class="flex justify-between"><strong>L${line}</strong><span class="cmms-badge">${items.length} ordem(ns)</span></div>${items.map(o => `<div class="mt-3 border-t border-gray-800 pt-2"><div class="font-mono text-sm text-primary">${esc(o.sapOrderNumber)}</div><div class="text-xs text-gray-300 mt-1">${esc(o.description)}</div><div class="text-[10px] text-gray-500 mt-1">Plano ${esc(o.maintenancePlan)} · base ${esc(fmtDate(o.sapBaseDate))}${o.sapConfirmed ? ` · <span class="text-green-400">CONF SAP${o.sapActualEndDate ? ' ' + esc(fmtDate(o.sapActualEndDate)) : ''}</span>` : ''}</div></div>`).join('')}</div>`;
      }).join('');

      openModal('Importar IW38', `<div class="space-y-3"><div class="text-sm text-gray-300">Foram reconhecidas <strong>${pendingImport.length}</strong> ordens mandatórias de válvulas. O número da ordem é a chave: reimportar o mesmo arquivo atualiza, não duplica.</div>${byLine}<button onclick="confirmIW38Import()" class="btn-industrial bg-primary text-black w-full py-3">CONFIRMAR IMPORTAÇÃO</button></div>`);
    } catch (err) {
      console.error(err);
      showToast(`Falha ao ler IW38: ${err.message || err}`, 'error');
    }
  };

  window.confirmIW38Import = async function() {
    if (!pendingImport.length) return;
    const now = new Date().toISOString();
    try {
      const batch = db.batch();
      pendingImport.forEach(o => {
        const ref = db.collection('sap_orders').doc(o.id);
        batch.set(ref, {
          ...o,
          status: iw38Orders[o.id]?.status || 'recebida',
          source: 'iw38_import',
          importedAt: iw38Orders[o.id]?.importedAt || now,
          updatedAt: now
        }, { merge: true });
      });
      await batch.commit();
      for (const line of ['512', '513', '514']) {
        if (pendingImport.some(o => o.line === line)) await ensureActiveOrder(line);
      }
      const count = pendingImport.length;
      pendingImport = [];
      closeModal();
      showToast(`${count} ordens IW38 registradas.`, 'success');
    } catch (err) {
      console.error(err);
      showToast(`Falha ao registrar IW38: ${err.message || err}`, 'error');
    }
  };

  function injectIw38Section(container) {
    const old = document.getElementById('iw38-preventive-panel');
    if (old) old.remove();
    const orders = orderRows();
    const groups = ['512', '513', '514'].map(line => {
      const list = orders.filter(o => String(o.line) === line);
      const active = list.find(o => ['programada', 'em_execucao'].includes(o.status));
      const waiting = list.filter(o => ['aguardando', 'recebida'].includes(o.status));
      const done = list.filter(o => o.status === 'concluida');
      const activeHtml = active ? `<div class="mt-3 rounded-lg border border-primary/30 bg-primary/10 p-3"><div class="flex justify-between gap-2"><div><div class="text-[10px] uppercase tracking-wider text-primary font-bold">Próxima preventiva</div><div class="font-mono font-bold mt-1">SAP ${esc(active.sapOrderNumber || active.id)}</div></div><span class="cmms-badge warn">PROGRAMADA</span></div><div class="text-sm text-gray-300 mt-2">${esc(active.description || '')}</div><div class="font-mono text-sm text-foreground mt-2">${Array.isArray(active.assignedValves) && active.assignedValves.length ? `V${active.assignedValves[0]} → V${active.assignedValves[active.assignedValves.length - 1]}` : 'Faixa ainda não atribuída'}</div><div class="text-[10px] text-gray-500 mt-2">Programada: ${esc(fmtDate(active.scheduledDate))} · Base SAP: ${esc(fmtDate(active.sapBaseDate))}${active.sapConfirmed ? ` · <span class="text-green-400">CONF no IW38${active.sapActualEndDate ? ' em ' + esc(fmtDate(active.sapActualEndDate)) : ''}</span>` : ''}</div></div>` : '<div class="text-xs text-gray-500 mt-3">Nenhuma ordem programada.</div>';
      return `<div class="cmms-order-card"><div class="flex justify-between items-start"><div><strong>L${line}</strong><div class="text-xs text-gray-500 mt-1">${ORDER_TARGETS[line]} válvulas por ordem</div></div><div class="text-right"><span class="cmms-badge">${waiting.length} aguardando</span><div class="text-[10px] text-gray-600 mt-1">${done.length} concluída(s)</div></div></div>${activeHtml}</div>`;
    }).join('');

    const panel = document.createElement('div');
    panel.id = 'iw38-preventive-panel';
    panel.className = 'card-industrial p-4';
    panel.innerHTML = `<div class="flex justify-between items-center gap-3"><div><div class="cmms-section-title mb-1">IW38 · ordens mandatórias</div><div class="text-sm text-gray-400">1 ordem SAP = 1 preventiva. A confirmação do SAP é exibida separadamente da execução registrada no app.</div></div><button onclick="openIW38Import()" class="btn-industrial bg-primary text-black px-4 py-3 text-xs whitespace-nowrap">IMPORTAR IW38</button><input id="iw38-file-input" type="file" accept=".xlsx,.xls" class="hidden" onchange="handleIW38Import(event)"></div><div class="grid grid-cols-1 md:grid-cols-3 gap-3 mt-4">${groups}</div>`;

    const root = container.querySelector('.space-y-4') || container.firstElementChild || container;
    root.insertAdjacentElement('afterbegin', panel);
  }

  renderOrdersView = function(container) {
    baseRenderOrdersView(container);
    injectIw38Section(container);
  };

  db.collection('sap_orders').onSnapshot(snap => {
    iw38Orders = {};
    snap.forEach(doc => { iw38Orders[doc.id] = { id: doc.id, ...doc.data() }; });
    if (state.mode === 'orders') render(false);
  }, err => console.warn('IW38 sap_orders listener', err));
})();
