/* Sala de Válvulas - importação IW38 e fila de preventivas mandatórias
 * Regra operacional: 1 ordem SAP = 1 preventiva.
 * O IW38 informa a ordem e o estado SAP. Quando uma ordem já PROGRAMADA
 * reaparece confirmada com Fim real, o app conclui automaticamente a preventiva,
 * grava o histórico e promove a próxima ordem da linha.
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

  function addDaysIso(dateValue, days) {
    const m = String(dateValue || '').slice(0, 10).match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (!m) return '';
    const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    d.setDate(d.getDate() + Number(days || 0));
    return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
  }

  function nextValveAfter(line, valve) {
    const n = Number(valve) + 1;
    return n > MAX_VALVES[line] ? 1 : n;
  }

  async function completeProgrammedFromIw38(imported, programmedBeforeImport) {
    if (!programmedBeforeImport || !['programada', 'em_execucao'].includes(programmedBeforeImport.status)) return null;
    if (!imported.sapConfirmed || !imported.sapActualEndDate) return null;

    const orderRef = db.collection('sap_orders').doc(imported.id);
    const freshSnap = await orderRef.get();
    if (!freshSnap.exists) throw new Error(`Ordem SAP ${imported.sapOrderNumber} não encontrada após importação.`);
    const order = { id: freshSnap.id, ...freshSnap.data() };
    if (!['programada', 'em_execucao'].includes(order.status)) return null;

    const valves = Array.isArray(programmedBeforeImport.assignedValves)
      ? programmedBeforeImport.assignedValves.map(Number).filter(Number.isFinite)
      : [];
    if (!valves.length) throw new Error(`Ordem SAP ${imported.sapOrderNumber} estava programada sem faixa de válvulas.`);

    const executedAt = imported.sapActualEndDate;
    const nextValve = nextValveAfter(imported.line, valves[valves.length - 1]);
    const nextSuggestedDate = addDaysIso(executedAt, 15);
    const now = new Date().toISOString();
    const description = normalize(imported.description || order.description || 'Preventiva mandatória de válvulas');

    const cycleRef = db.collection('maintenance_cycle_state').doc(imported.line);
    const cycleSnap = await cycleRef.get();
    const cycle = cycleSnap.exists ? cycleSnap.data() : {};

    const batch = db.batch();

    valves.forEach(valve => {
      const rid = `sap-${imported.id}-v${valve}`;
      const historyRef = db.collection('lines').doc(imported.line).collection('valves').doc(String(valve)).collection('history').doc(rid);
      const parentRef = db.collection('lines').doc(imported.line).collection('valves').doc(String(valve));
      batch.set(parentRef, { valveNumber: valve }, { merge: true });
      batch.set(historyRef, {
        id: rid,
        timestamp: executedAt,
        subset: 'Geral',
        type: 'preventiva',
        description: `[${imported.sapOrderNumber}] Preventiva mandatória concluída conforme confirmação do IW38. ${description}`,
        executante: '',
        turno: '',
        status: 'ok',
        isCritical: false,
        source: 'iw38_sap_confirmation',
        sapOrderId: imported.sapOrderNumber,
        sapConfirmed: true,
        sapActualEndDate: executedAt,
        notionPageId: '',
        notionSyncPending: true,
        line: imported.line,
        valve: String(valve),
        createdAt: now,
        updatedAt: now
      }, { merge: true });
    });

    batch.set(orderRef, {
      status: 'concluida',
      appExecutionStatus: 'concluida',
      executedAt,
      executedValves: valves,
      completionSource: 'iw38_confirmation',
      notionSyncPending: true,
      sapConfirmed: true,
      sapActualEndDate: executedAt,
      sapSystemStatus: imported.sapSystemStatus || order.sapSystemStatus || '',
      updatedAt: now
    }, { merge: true });

    const planRef = db.collection('maintenance_plans').doc(imported.id);
    batch.set(planRef, {
      id: imported.id,
      month: order.month || imported.month || monthFromDate(executedAt),
      line: imported.line,
      targetCount: valves.length,
      startValve: valves[0],
      endValve: valves[valves.length - 1],
      valves,
      completedValves: valves,
      linkedSapOrderIds: [imported.sapOrderNumber],
      sapOrderId: imported.sapOrderNumber,
      status: 'concluido',
      plannedDate: programmedBeforeImport.scheduledDate || order.scheduledDate || '',
      executedAt,
      sapBaseDate: imported.sapBaseDate || order.sapBaseDate || '',
      completionSource: 'iw38_confirmation',
      notionSyncPending: true,
      source: 'iw38_queue',
      updatedAt: now
    }, { merge: true });

    batch.set(cycleRef, {
      line: imported.line,
      lastCompletedValve: valves[valves.length - 1],
      completedThrough: valves[valves.length - 1],
      completedCount: valves[valves.length - 1],
      baselineCompletedCount: valves[valves.length - 1],
      nextValve,
      cycleMax: MAX_VALVES[imported.line],
      lastPreventiveExecutedAt: executedAt,
      nextSuggestedDate,
      lastSapOrderId: imported.sapOrderNumber,
      source: 'iw38_sap_confirmation',
      baselineOnly: false,
      note: `Ordem SAP ${imported.sapOrderNumber} confirmada no IW38 em ${executedAt}; faixa V${valves[0]}–V${valves[valves.length - 1]} concluída. Próxima V${nextValve}.`,
      updatedAt: now
    }, { merge: true });

    const queueRef = db.collection('preventive_notion_sync_queue').doc(imported.id);
    batch.set(queueRef, {
      status: 'pendente',
      sapOrderNumber: imported.sapOrderNumber,
      line: imported.line,
      valves,
      executedAt,
      description,
      sapSystemStatus: imported.sapSystemStatus || '',
      sapActualEndDate: executedAt,
      source: 'iw38_sap_confirmation',
      createdAt: now,
      updatedAt: now
    }, { merge: true });

    await batch.commit();

    const [orderCheck, cycleCheck, planCheck] = await Promise.all([
      orderRef.get(), cycleRef.get(), planRef.get()
    ]);
    const oc = orderCheck.data() || {};
    const cc = cycleCheck.data() || {};
    const pc = planCheck.data() || {};
    if (oc.status !== 'concluida' || String(oc.executedAt || '').slice(0,10) !== executedAt) {
      throw new Error(`Releitura não confirmou conclusão da ordem ${imported.sapOrderNumber}.`);
    }
    if (Number(cc.nextValve) !== nextValve || String(cc.nextSuggestedDate || '') !== nextSuggestedDate) {
      throw new Error(`Releitura não confirmou avanço do ciclo da L${imported.line}.`);
    }
    if (pc.status !== 'concluido' || (pc.completedValves || []).length !== valves.length) {
      throw new Error(`Releitura não confirmou conclusão do plano ${imported.sapOrderNumber}.`);
    }

    await ensureActiveOrder(imported.line);
    return { order: imported.sapOrderNumber, line: imported.line, valves, executedAt, nextSuggestedDate };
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
    const imported = pendingImport.map(o => ({ ...o }));
    const before = Object.fromEntries(imported.map(o => [o.id, iw38Orders[o.id] ? { ...iw38Orders[o.id] } : null]));
    try {
      const batch = db.batch();
      imported.forEach(o => {
        const ref = db.collection('sap_orders').doc(o.id);
        batch.set(ref, {
          ...o,
          status: before[o.id]?.status || 'recebida',
          source: 'iw38_import',
          importedAt: before[o.id]?.importedAt || now,
          updatedAt: now
        }, { merge: true });
      });
      await batch.commit();

      const completed = [];
      for (const o of imported) {
        const prior = before[o.id];
        if (prior && ['programada', 'em_execucao'].includes(prior.status) && o.sapConfirmed && o.sapActualEndDate) {
          const result = await completeProgrammedFromIw38(o, prior);
          if (result) completed.push(result);
        }
      }

      for (const line of ['512', '513', '514']) {
        if (imported.some(o => o.line === line) && !completed.some(x => x.line === line)) {
          await ensureActiveOrder(line);
        }
      }

      const count = imported.length;
      pendingImport = [];
      closeModal();
      if (completed.length) {
        showToast(`${count} ordens importadas · ${completed.length} preventiva(s) concluída(s) pelo IW38.`, 'success');
      } else {
        showToast(`${count} ordens IW38 registradas.`, 'success');
      }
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
    panel.innerHTML = `<div class="flex justify-between items-center gap-3"><div><div class="cmms-section-title mb-1">IW38 · ordens mandatórias</div><div class="text-sm text-gray-400">1 ordem SAP = 1 preventiva. Se uma ordem já programada voltar no IW38 com CONF + Fim real, o app conclui a preventiva e programa a próxima automaticamente.</div></div><button onclick="openIW38Import()" class="btn-industrial bg-primary text-black px-4 py-3 text-xs whitespace-nowrap">IMPORTAR IW38</button><input id="iw38-file-input" type="file" accept=".xlsx,.xls" class="hidden" onchange="handleIW38Import(event)"></div><div class="grid grid-cols-1 md:grid-cols-3 gap-3 mt-4">${groups}</div>`;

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
