(function () {
  'use strict';

  const API = '/api/book-keeper';
  let state = {
    vault: { initialized: false, unlocked: false },
    mandanten: [],
    mandantId: '',
    queue: [],
    docs: [],
    txs: [],
    batches: [],
    entries: [],
    rules: [],
    accounts: [],
    selectedEntry: null,
    imapAccounts: [],
    imapAvailable: false,
    imapMessage: '',
    cfgWatchFolders: [],
    browserPath: '.',
  };

  function requireMandant() {
    if (!state.mandantId) {
      toast('Bitte zuerst Tresor entsperren und einen Mandanten anlegen oder auswählen.', true);
      return false;
    }
    return true;
  }

  function currentMandant() {
    return state.mandanten.find((m) => m.mandant_id === state.mandantId) || null;
  }

  function renderSourcesSummary() {
    const bar = document.getElementById('sources-summary-bar');
    if (!bar) return;
    const m = currentMandant();
    if (!m) {
      bar.innerHTML = '<span class="muted">Wählen Sie einen Mandanten, um IMAP-Postfach und Watch-Ordner zu konfigurieren.</span>';
      return;
    }
    const acct = state.imapAccounts.find((a) => a.id === m.imap_account_id);
    const imapLabel = acct
      ? `${acct.label} (${acct.sender_email || acct.imap_hostname}) / ${m.imap_folder || 'INBOX'}`
      : (m.imap_account_id ? `${m.imap_account_id} / ${m.imap_folder || 'INBOX'}` : 'Nicht konfiguriert');
    const wf = (m.watch_folders && m.watch_folders.length) ? m.watch_folders : (m.watch_folder ? [m.watch_folder] : []);
    bar.innerHTML = `
      <span><strong>IMAP:</strong> <span class="badge ${m.imap_account_id ? 'badge-success' : 'badge-warning'}">${esc(imapLabel)}</span></span>
      <span><strong>Watch-Ordner (${wf.length}):</strong> <span class="mono muted">${esc(wf.join(', ') || 'Keine')}</span></span>
    `;
  }

  async function loadImapAccounts() {
    try {
      const res = await api('/integrations/imap-accounts');
      state.imapAvailable = !!res.available;
      state.imapAccounts = res.accounts || [];
      state.imapMessage = res.message || '';
    } catch (err) {
      state.imapAvailable = false;
      state.imapAccounts = [];
      state.imapMessage = err.message;
    }
    populateImapSelect(document.getElementById('m-imap-account'), '');
    renderSourcesSummary();
  }

  function populateImapSelect(selectEl, selectedId) {
    if (!selectEl) return;
    const options = ['<option value="">Kein IMAP-Konto verknüpft</option>'];
    state.imapAccounts.forEach((a) => {
      const hostInfo = a.imap_configured ? `${a.imap_hostname}:${a.imap_port}` : 'IMAP nicht konfiguriert';
      const label = `${a.label} — ${a.sender_email || hostInfo} (${hostInfo})`;
      options.push(`<option value="${esc(a.id)}">${esc(label)}</option>`);
    });
    selectEl.innerHTML = options.join('');
    if (selectedId && state.imapAccounts.some((a) => a.id === selectedId)) {
      selectEl.value = selectedId;
    } else if (selectedId) {
      selectEl.innerHTML += `<option value="${esc(selectedId)}" selected>${esc(selectedId)} (gespeichert)</option>`;
    }
  }

  function renderSelectedWatchChips() {
    const wrap = document.getElementById('cfg-selected-folders');
    if (!wrap) return;
    if (!state.cfgWatchFolders.length) {
      wrap.innerHTML = '<span class="muted">Keine Watch-Ordner ausgewählt. Klicken Sie unten auf „+ Überwachen“.</span>';
      return;
    }
    wrap.innerHTML = state.cfgWatchFolders.map((p, idx) =>
      `<span class="chip"><span class="mono">${esc(p)}</span><button type="button" data-remove-wf="${idx}" title="Entfernen">×</button></span>`
    ).join('');
    wrap.querySelectorAll('[data-remove-wf]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const i = Number(btn.getAttribute('data-remove-wf'));
        state.cfgWatchFolders.splice(i, 1);
        renderSelectedWatchChips();
      });
    });
  }

  async function browseFolders(path) {
    state.browserPath = path || '.';
    const listEl = document.getElementById('cfg-folder-list');
    const bcEl = document.getElementById('cfg-folder-breadcrumbs');
    const srcBadge = document.getElementById('cfg-folders-source');
    try {
      const res = await api(`/integrations/folders?path=${encodeURIComponent(state.browserPath)}`);
      if (srcBadge) srcBadge.textContent = res.source === 'file_manager' ? 'File Manager' : 'Box Watch-Root';
      const crumbs = res.breadcrumbs || [{ label: 'Root', path: '.' }];
      bcEl.innerHTML = crumbs.map((c, idx) =>
        `${idx > 0 ? '<span class="muted">/</span>' : ''}<button type="button" data-nav-path="${esc(c.path)}">${esc(c.label)}</button>`
      ).join('');
      bcEl.querySelectorAll('[data-nav-path]').forEach((b) => {
        b.addEventListener('click', () => browseFolders(b.getAttribute('data-nav-path')));
      });
      const folders = res.folders || [];
      if (!folders.length) {
        listEl.innerHTML = '<div class="empty-state">Keine Unterordner vorhanden.</div>';
        return;
      }
      listEl.innerHTML = folders.map((f) => {
        const added = state.cfgWatchFolders.includes(f.path);
        return `
          <div class="folder-row">
            <button type="button" class="folder-row-name" data-open-folder="${esc(f.path)}">📁 ${esc(f.name)}</button>
            <button type="button" class="btn btn-sm ${added ? 'btn-secondary' : 'btn-primary'}" data-add-wf="${esc(f.path)}" ${added ? 'disabled' : ''}>
              ${added ? '✓ Überwacht' : '+ Überwachen'}
            </button>
          </div>
        `;
      }).join('');
      listEl.querySelectorAll('[data-open-folder]').forEach((b) => {
        b.addEventListener('click', () => browseFolders(b.getAttribute('data-open-folder')));
      });
      listEl.querySelectorAll('[data-add-wf]').forEach((b) => {
        b.addEventListener('click', () => {
          const p = b.getAttribute('data-add-wf');
          if (p && !state.cfgWatchFolders.includes(p)) {
            state.cfgWatchFolders.push(p);
            renderSelectedWatchChips();
            browseFolders(state.browserPath);
          }
        });
      });
    } catch (err) {
      listEl.innerHTML = `<div class="empty-state">${esc(err.message)}</div>`;
    }
  }

  function toast(msg, isError) {
    const el = document.getElementById('toast');
    el.textContent = msg;
    el.style.borderColor = isError ? '#ef4444' : '#38bdf8';
    el.style.display = 'block';
    setTimeout(() => { el.style.display = 'none'; }, 3500);
  }

  function eur(cents) {
    const val = (Number(cents || 0) / 100).toFixed(2).replace('.', ',');
    return `${val} €`;
  }

  function esc(str) {
    return String(str || '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    })[c]);
  }

  async function api(path, opts) {
    const options = Object.assign({ credentials: 'same-origin' }, opts || {});
    const res = await fetch(`${API}${path}`, options);
    const ctype = res.headers.get('content-type') || '';
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const j = await res.json();
        detail = j.detail || JSON.stringify(j);
      } catch (_) {}
      throw new Error(detail);
    }
    if (ctype.includes('application/json')) return res.json();
    return res;
  }

  async function loadStatusAndMandanten() {
    const st = await api('/status');
    state.vault = st.vault;
    const vb = document.getElementById('vault-badge');
    const va = document.getElementById('btn-vault-action');
    if (state.vault.unlocked) {
      vb.className = 'badge badge-success';
      vb.textContent = 'Vault Unlocked';
      va.textContent = '🔒 Sperren';
    } else if (state.vault.initialized) {
      vb.className = 'badge badge-warning';
      vb.textContent = 'Vault Locked';
      va.textContent = '🔓 Entsperren';
    } else {
      vb.className = 'badge badge-danger';
      vb.textContent = 'Vault Uninit';
      va.textContent = '🔐 Initialisieren';
    }

    const mRes = await api('/mandanten');
    state.mandanten = mRes.mandanten || [];
    const sel = document.getElementById('mandant-select');
    const prev = state.mandantId;
    sel.innerHTML = '<option value="">Mandant wählen...</option>' +
      state.mandanten.map((m) => `<option value="${esc(m.mandant_id)}">${esc(m.name)} (${esc(m.chart_of_accounts)})</option>`).join('');
    if (prev && state.mandanten.some((m) => m.mandant_id === prev)) {
      sel.value = prev;
    } else if (state.mandanten.length && !prev) {
      state.mandantId = state.mandanten[0].mandant_id;
      sel.value = state.mandantId;
    }
    if (state.mandantId) await refreshMandant();
    await loadImapAccounts();
  }

  async function refreshMandant() {
    const mid = state.mandantId;
    if (!mid) return;
    const mandant = state.mandanten.find((m) => m.mandant_id === mid);
    const [qRes, dRes, tRes, bRes, eRes, rRes, aRes, gRes, cRes] = await Promise.all([
      api(`/mandanten/${mid}/queue`),
      api(`/mandanten/${mid}/documents`),
      api(`/mandanten/${mid}/bank/transactions`),
      api(`/mandanten/${mid}/batches`),
      api(`/mandanten/${mid}/entries`),
      api(`/mandanten/${mid}/rules?include_inactive=true`),
      api(`/mandanten/${mid}/audit?limit=100`),
      api(`/mandanten/${mid}/gobd/verify`),
      api(`/accounts/${mandant ? mandant.chart_of_accounts : 'SKR03'}`),
    ]);

    state.queue = qRes.queue || [];
    state.docs = dRes.documents || [];
    state.txs = tRes.transactions || [];
    state.batches = bRes.batches || [];
    state.entries = eRes.entries || [];
    state.rules = rRes.rules || [];
    state.accounts = cRes.accounts || [];

    document.getElementById('count-queue').textContent = state.queue.length;
    document.getElementById('count-docs').textContent = state.docs.length;
    document.getElementById('count-tx').textContent = state.txs.length;

    const gb = document.getElementById('gobd-badge');
    gb.className = `badge ${gRes.valid ? 'badge-success' : 'badge-danger'}`;
    gb.textContent = gRes.valid ? `GoBD OK (${gRes.audit_events_checked})` : 'GoBD FEHLER';

    renderQueue();
    renderDocs();
    renderBank();
    renderBatches();
    renderEntries();
    renderRules();
    renderCoa('');
    renderAudit(aRes.events || []);
  }

  function renderQueue() {
    const el = document.getElementById('queue-list');
    if (!state.queue.length) {
      el.innerHTML = '<div class="empty-state">Keine offenen Entwürfe in der Freigabewarteschlange.</div>';
      return;
    }
    el.innerHTML = state.queue.map((e) => {
      const sel = state.selectedEntry && state.selectedEntry.entry_id === e.entry_id ? 'selected' : '';
      const mismatch = e.requires_mismatch_review ? '<span class="badge badge-danger">MISMATCH</span>' : '';
      return `
        <div class="queue-item ${sel}" data-entry-id="${esc(e.entry_id)}">
          <div class="queue-item-top">
            <span>${esc(e.booking_text)}</span>
            <span>${eur(e.gross_amount_cents)}</span>
          </div>
          <div class="queue-item-sub">
            <span>${esc(e.entry_date)} · S ${esc(e.debit_account)} / H ${esc(e.credit_account)} · BU ${esc(e.datev_tax_key)}</span>
            <span>${mismatch} ${Math.round(e.confidence * 100)}%</span>
          </div>
        </div>
      `;
    }).join('');
    el.querySelectorAll('.queue-item').forEach((item) => {
      item.addEventListener('click', () => {
        const eid = item.getAttribute('data-entry-id');
        selectEntry(state.queue.find((x) => x.entry_id === eid));
      });
    });
  }

  function selectEntry(entry) {
    state.selectedEntry = entry || null;
    renderQueue();
    const empty = document.getElementById('review-empty');
    const panel = document.getElementById('review-panel');
    if (!entry) {
      empty.style.display = 'block';
      panel.style.display = 'none';
      return;
    }
    empty.style.display = 'none';
    panel.style.display = 'block';
    document.getElementById('rev-entry-id').value = entry.entry_id;
    document.getElementById('rev-debit').value = entry.debit_account;
    document.getElementById('rev-credit').value = entry.credit_account;
    document.getElementById('rev-tax-key').value = entry.datev_tax_key;
    document.getElementById('rev-text').value = entry.booking_text;
    document.getElementById('review-source-badge').textContent = entry.proposal_source;

    const pct = Math.round((entry.confidence || 0) * 100);
    const fill = document.getElementById('conf-bar-fill');
    fill.style.width = `${pct}%`;
    fill.style.background = pct >= 80 ? '#10b981' : (pct >= 55 ? '#f59e0b' : '#ef4444');
    document.getElementById('conf-value').textContent = `${pct}%`;

    const mm = document.getElementById('mismatch-alert');
    const ackRow = document.getElementById('mismatch-ack-row');
    if (entry.requires_mismatch_review) {
      mm.style.display = 'block';
      mm.textContent = 'WARNUNG: Abweichung zwischen sichtbarem PDF-Bruttobetrag und eingebetteter E-Rechnungs-XML erkannt!';
      ackRow.style.display = 'flex';
    } else {
      mm.style.display = 'none';
      ackRow.style.display = 'none';
    }

    const preview = document.getElementById('doc-preview-box');
    if (entry.document_id) {
      const url = `${API}/mandanten/${encodeURIComponent(state.mandantId)}/documents/${encodeURIComponent(entry.document_id)}/preview`;
      preview.innerHTML = `<iframe src="${url}" title="Belegvorschau"></iframe>`;
    } else {
      preview.textContent = `Bankumsatz: ${entry.bank_tx_id || 'manuell'} | ${entry.booking_text}`;
    }
  }

  function renderDocs() {
    const el = document.getElementById('docs-table-wrap');
    if (!state.docs.length) { el.innerHTML = '<div class="empty-state">Noch keine Belege vorhanden.</div>'; return; }
    el.innerHTML = `<table><thead><tr><th>Datei</th><th>Format</th><th>OCR</th><th>EN 16931 / BR-DE</th><th>PDF/XML</th><th>Brutto</th><th>SHA-256</th><th>Aktion</th></tr></thead><tbody>` +
      state.docs.map((d) => `
        <tr>
          <td>${esc(d.original_filename)}</td>
          <td>${esc(d.doc_format)}</td>
          <td>${d.ocr_skipped ? '<span class="badge badge-success">Skipped</span>' : 'OCR'}</td>
          <td>${d.en16931_valid === true ? '✅' : (d.en16931_valid === false ? '❌' : '—')} / ${d.br_de_valid === true ? '✅' : (d.br_de_valid === false ? '❌' : '—')}</td>
          <td>${d.pdf_xml_mismatch ? '<span class="badge badge-danger">MISMATCH</span>' : 'OK'}</td>
          <td>${eur(d.extracted_fields?.gross_amount_cents || 0)}</td>
          <td class="mono">${esc(d.raw_sha256.slice(0, 12))}…</td>
          <td><button class="btn btn-sm btn-secondary" data-prebook-doc="${esc(d.doc_id)}">Vorkontieren</button></td>
        </tr>`).join('') + '</tbody></table>';
    el.querySelectorAll('[data-prebook-doc]').forEach((b) => {
      b.addEventListener('click', async () => {
        await api(`/mandanten/${state.mandantId}/prebook/document/${b.getAttribute('data-prebook-doc')}`, { method: 'POST' });
        toast('Vorkontierung in Freigabewarteschlange erstellt.');
        await refreshMandant();
      });
    });
  }

  function renderBank() {
    const el = document.getElementById('bank-table-wrap');
    if (!state.txs.length) { el.innerHTML = '<div class="empty-state">Noch keine Bankumsätze vorhanden.</div>'; return; }
    el.innerHTML = `<table><thead><tr><th>Datum</th><th>Gegenpartei</th><th>Verwendungszweck</th><th>Rückgabe</th><th>MCC</th><th>Betrag</th><th>Aktion</th></tr></thead><tbody>` +
      state.txs.map((t) => `
        <tr>
          <td>${esc(t.booking_date)}</td>
          <td>${esc(t.counterparty_name)}<div class="mono muted">${esc(t.counterparty_iban)}</div></td>
          <td>${esc(t.remittance_unstructured)}</td>
          <td>${t.return_reason_code ? `<span class="badge badge-danger">${esc(t.return_reason_code)}</span>` : '—'}</td>
          <td>${esc(t.mcc || '—')}</td>
          <td style="color:${t.credit_debit === 'CRDT' ? '#34d399' : '#f87171'}">${t.credit_debit === 'CRDT' ? '+' : '-'}${eur(t.amount_cents)}</td>
          <td><button class="btn btn-sm btn-secondary" data-prebook-tx="${esc(t.tx_id)}">Vorkontieren</button></td>
        </tr>`).join('') + '</tbody></table>';
    el.querySelectorAll('[data-prebook-tx]').forEach((b) => {
      b.addEventListener('click', async () => {
        await api(`/mandanten/${state.mandantId}/prebook/transaction/${b.getAttribute('data-prebook-tx')}`, { method: 'POST' });
        toast('Bankumsatz in Warteschlange überführt.');
        await refreshMandant();
      });
    });
  }

  function renderBatches() {
    const el = document.getElementById('batches-table-wrap');
    if (!state.batches.length) { el.innerHTML = '<div class="empty-state">Noch keine Buchungsstapel vorhanden.</div>'; return; }
    el.innerHTML = `<table><thead><tr><th>Stapel</th><th>Zeitraum</th><th>UStVA-Frist</th><th>Status</th><th>Hash</th><th>Aktionen</th></tr></thead><tbody>` +
      state.batches.map((b) => `
        <tr>
          <td>${esc(b.description)}</td>
          <td>${esc(b.period_start)} – ${esc(b.period_end)}</td>
          <td>${esc(b.ustva_deadline)}</td>
          <td><span class="badge ${b.status === 'locked' ? 'badge-success' : 'badge-warning'}">${b.status === 'locked' ? 'Festgeschrieben' : 'Offen'}</span></td>
          <td class="mono">${b.batch_hash ? esc(b.batch_hash.slice(0, 12)) + '…' : '—'}</td>
          <td class="btn-row" style="margin:0;">
            ${b.status === 'open' ? `<button class="btn btn-sm btn-success" data-lock-batch="${esc(b.batch_id)}">🔒 Festschreiben</button>` : ''}
            <a class="btn btn-sm btn-primary" href="${API}/mandanten/${encodeURIComponent(state.mandantId)}/batches/${encodeURIComponent(b.batch_id)}/export/datev-csv">CSV</a>
            <a class="btn btn-sm btn-secondary" href="${API}/mandanten/${encodeURIComponent(state.mandantId)}/batches/${encodeURIComponent(b.batch_id)}/export/datev-zip">ZIP</a>
          </td>
        </tr>`).join('') + '</tbody></table>';
    el.querySelectorAll('[data-lock-batch]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          await api(`/mandanten/${state.mandantId}/batches/${btn.getAttribute('data-lock-batch')}/lock`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ actor_role: 'steuerberater' }),
          });
          toast('Stapel GoBD-konform festgeschrieben.');
          await refreshMandant();
        } catch (err) { toast(err.message, true); }
      });
    });
  }

  function renderEntries() {
    const el = document.getElementById('entries-table-wrap');
    if (!state.entries.length) { el.innerHTML = '<div class="empty-state">Keine Buchungen vorhanden.</div>'; return; }
    el.innerHTML = `<table><thead><tr><th>Nr.</th><th>Datum</th><th>Text</th><th>S / H</th><th>BU</th><th>Betrag</th><th>Status</th><th>Aktion</th></tr></thead><tbody>` +
      state.entries.map((e) => `
        <tr>
          <td>${e.posting_number || '—'}</td>
          <td>${esc(e.entry_date)}</td>
          <td>${e.is_reversal ? '<span class="badge badge-danger">STORNO</span> ' : ''}${esc(e.booking_text)}</td>
          <td>${esc(e.debit_account)} / ${esc(e.credit_account)}</td>
          <td>${esc(e.datev_tax_key)}</td>
          <td>${eur(e.gross_amount_cents)}</td>
          <td><span class="badge ${e.is_locked ? 'badge-success' : (e.status === 'approved' ? 'badge-info' : 'badge-warning')}">${esc(e.status)}</span></td>
          <td>${(e.status === 'approved' || e.is_locked) && !e.is_reversal ? `<button class="btn btn-sm btn-danger" data-reverse="${esc(e.entry_id)}">Storno</button>` : '—'}</td>
        </tr>`).join('') + '</tbody></table>';
    el.querySelectorAll('[data-reverse]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const reason = window.prompt('Pflichtangabe: Grund für Generalumkehrbuchung (Storno):');
        if (!reason) return;
        try {
          await api(`/mandanten/${state.mandantId}/entries/${btn.getAttribute('data-reverse')}/reverse`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ reason, actor_role: 'steuerberater' }),
          });
          toast('Generalumkehrbuchung angelegt.');
          await refreshMandant();
        } catch (err) { toast(err.message, true); }
      });
    });
  }

  function renderRules() {
    const el = document.getElementById('rules-table-wrap');
    if (!state.rules.length) { el.innerHTML = '<div class="empty-state">Noch keine Mandanten-Regeln gespeichert.</div>'; return; }
    el.innerHTML = `<table><thead><tr><th>Version</th><th>Match</th><th>S / H</th><th>BU</th><th>Status</th></tr></thead><tbody>` +
      state.rules.map((r) => `
        <tr>
          <td>v${r.version}</td>
          <td>${esc(r.match_vendor || r.match_iban || r.match_mcc || r.match_return_code || r.match_pattern || '')}</td>
          <td>${esc(r.debit_account)} / ${esc(r.credit_account)}</td>
          <td>${esc(r.datev_tax_key)}</td>
          <td>${r.is_active ? '<span class="badge badge-success">Aktiv</span>' : '<span class="badge badge-warning">Ersetzt</span>'}</td>
        </tr>`).join('') + '</tbody></table>';
  }

  function renderCoa(filter) {
    const q = (filter || '').toLowerCase();
    const list = state.accounts.filter((a) => !q || a.account.includes(q) || a.name.toLowerCase().includes(q));
    document.getElementById('coa-table-wrap').innerHTML =
      `<table><thead><tr><th>Konto</th><th>Bezeichnung</th><th>BU</th></tr></thead><tbody>` +
      list.map((a) => `<tr><td class="mono">${esc(a.account)}</td><td>${esc(a.name)}</td><td>${esc(a.default_tax_key)}</td></tr>`).join('') +
      '</tbody></table>';
  }

  function renderAudit(events) {
    const el = document.getElementById('audit-table-wrap');
    if (!events.length) { el.innerHTML = '<div class="empty-state">Keine Audit-Events.</div>'; return; }
    el.innerHTML = `<table><thead><tr><th>#</th><th>Zeit</th><th>Akteur</th><th>Aktion</th><th>Objekt</th><th>Event-Hash</th></tr></thead><tbody>` +
      events.map((ev) => `
        <tr>
          <td>${ev.seq_no}</td>
          <td class="mono">${esc(ev.occurred_at.slice(0, 19))}</td>
          <td>${esc(ev.actor)} (${esc(ev.actor_role)})</td>
          <td>${esc(ev.action)}</td>
          <td class="mono">${esc(ev.entity_id)}</td>
          <td class="mono">${esc(ev.event_hash.slice(0, 14))}…</td>
        </tr>`).join('') + '</tbody></table>';
  }

  // Event bindings
  document.querySelectorAll('.tab-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.tab-btn').forEach((b) => b.classList.remove('active'));
      document.querySelectorAll('.tab-pane').forEach((p) => p.classList.remove('active'));
      btn.classList.add('active');
      document.getElementById(btn.getAttribute('data-tab')).classList.add('active');
    });
  });

  document.getElementById('mandant-select').addEventListener('change', (e) => {
    state.mandantId = e.target.value;
    selectEntry(null);
    renderSourcesSummary();
    if (state.mandantId) refreshMandant().catch((err) => toast(err.message, true));
  });

  document.getElementById('btn-refresh').addEventListener('click', () => loadStatusAndMandanten().catch((e) => toast(e.message, true)));
  document.getElementById('coa-search').addEventListener('input', (e) => renderCoa(e.target.value));

  document.getElementById('btn-vault-action').addEventListener('click', async () => {
    if (state.vault.unlocked) {
      await api('/vault/lock', { method: 'POST' });
      toast('Tresor gesperrt.');
      await loadStatusAndMandanten();
      return;
    }
    document.getElementById('vault-modal-title').textContent = state.vault.initialized ? 'GoBD Tresor entsperren' : 'GoBD Tresor initialisieren';
    document.getElementById('vault-submit-btn').textContent = state.vault.initialized ? 'Entsperren' : 'Initialisieren';
    document.getElementById('vault-modal').showModal();
  });

  document.getElementById('vault-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      const pw = document.getElementById('vault-passphrase').value;
      const ep = state.vault.initialized ? '/vault/unlock' : '/vault/initialize';
      await api(ep, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ passphrase: pw }) });
      document.getElementById('vault-passphrase').value = '';
      document.getElementById('vault-modal').close();
      toast('Tresor entsperrt.');
      await loadStatusAndMandanten();
    } catch (err) { toast(err.message, true); }
  });

  document.getElementById('btn-new-mandant').addEventListener('click', async () => {
    await loadImapAccounts();
    document.getElementById('mandant-modal').showModal();
  });
  document.getElementById('mandant-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      const m = await api('/mandanten', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          slug: document.getElementById('m-slug').value,
          name: document.getElementById('m-name').value,
          beraternummer: document.getElementById('m-berater').value,
          mandantennummer: document.getElementById('m-mandantnr').value,
          chart_of_accounts: document.getElementById('m-chart').value,
          accounting_method: document.getElementById('m-method').value,
          imap_account_id: document.getElementById('m-imap-account').value || null,
        }),
      });
      state.mandantId = m.mandant_id;
      document.getElementById('mandant-modal').close();
      toast(`Mandant ${m.name} angelegt.`);
      await loadStatusAndMandanten();
    } catch (err) { toast(err.message, true); }
  });

  document.getElementById('btn-config-sources').addEventListener('click', async () => {
    if (!requireMandant()) return;
    await loadImapAccounts();
    const m = currentMandant();
    populateImapSelect(document.getElementById('cfg-imap-account'), m ? m.imap_account_id : '');
    document.getElementById('cfg-imap-folder').value = (m && m.imap_folder) ? m.imap_folder : 'INBOX';
    const hintEl = document.getElementById('cfg-imap-hint');
    if (hintEl) {
      hintEl.textContent = state.imapAvailable
        ? (state.imapAccounts.length ? `${state.imapAccounts.length} Konto/Konten aus Communication Hub verfügbar.` : 'Noch keine E-Mail-Konten im Communication Hub angelegt.')
        : (state.imapMessage || 'Communication Hub nicht verfügbar.');
    }
    state.cfgWatchFolders = m && m.watch_folders && m.watch_folders.length
      ? m.watch_folders.slice()
      : (m && m.watch_folder ? [m.watch_folder] : []);
    renderSelectedWatchChips();
    await browseFolders('.');
    document.getElementById('sources-modal').showModal();
  });

  document.getElementById('sources-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!requireMandant()) return;
    try {
      const updated = await api(`/mandanten/${encodeURIComponent(state.mandantId)}/ingestion-config`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          imap_account_id: document.getElementById('cfg-imap-account').value || null,
          imap_folder: document.getElementById('cfg-imap-folder').value.trim() || 'INBOX',
          watch_folders: state.cfgWatchFolders,
        }),
      });
      const idx = state.mandanten.findIndex((x) => x.mandant_id === updated.mandant_id);
      if (idx >= 0) state.mandanten[idx] = updated;
      renderSourcesSummary();
      document.getElementById('sources-modal').close();
      toast('Belegquellen gespeichert.');
    } catch (err) { toast(err.message, true); }
  });

  document.getElementById('doc-upload-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!requireMandant()) return;
    try {
      const file = document.getElementById('doc-file-input').files[0];
      if (!file) return;
      const fd = new FormData();
      fd.append('file', file);
      fd.append('auto_prebook', 'true');
      await api(`/mandanten/${state.mandantId}/documents/upload`, { method: 'POST', body: fd });
      toast('Beleg archiviert, geprüft & vorkontiert.');
      await refreshMandant();
    } catch (err) { toast(err.message, true); }
  });

  document.getElementById('bank-upload-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!requireMandant()) return;
    try {
      const file = document.getElementById('bank-file-input').files[0];
      if (!file) return;
      const fd = new FormData();
      fd.append('file', file);
      await api(`/mandanten/${state.mandantId}/bank/upload`, { method: 'POST', body: fd });
      toast('Kontoauszug archiviert & nach CAMT v08 normalisiert.');
      await refreshMandant();
    } catch (err) { toast(err.message, true); }
  });

  document.getElementById('approve-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      const eid = document.getElementById('rev-entry-id').value;
      const res = await api(`/mandanten/${state.mandantId}/queue/${eid}/approve`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          debit_account: document.getElementById('rev-debit').value,
          credit_account: document.getElementById('rev-credit').value,
          datev_tax_key: document.getElementById('rev-tax-key').value,
          booking_text: document.getElementById('rev-text').value,
          save_override_rule: document.getElementById('rev-save-rule').checked,
          acknowledge_mismatch: document.getElementById('rev-ack-mismatch').checked,
          actor_role: 'steuerberater',
        }),
      });
      toast(res.learned_rule ? `Freigegeben & Regel v${res.learned_rule.version} gespeichert.` : 'Buchung freigegeben.');
      selectEntry(null);
      await refreshMandant();
    } catch (err) { toast(err.message, true); }
  });

  document.getElementById('btn-reject-entry').addEventListener('click', async () => {
    const eid = document.getElementById('rev-entry-id').value;
    if (!eid) return;
    await api(`/mandanten/${state.mandantId}/queue/${eid}/reject`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reason: 'Manuell abgelehnt' }),
    });
    toast('Vorschlag abgelehnt.');
    selectEntry(null);
    await refreshMandant();
  });

  document.getElementById('btn-scan-watch').addEventListener('click', async () => {
    if (!requireMandant()) return;
    try {
      const res = await api(`/mandanten/${encodeURIComponent(state.mandantId)}/documents/scan-watch-folder`, { method: 'POST' });
      const dupMsg = res.skipped_duplicates ? ` (${res.skipped_duplicates} Duplikat(e) übersprungen)` : '';
      toast(`${res.ingested.length} Beleg(e) aus ${res.folders_scanned ? res.folders_scanned.length : 1} Ordner(n) übernommen${dupMsg}.`);
      await refreshMandant();
    } catch (err) { toast(err.message, true); }
  });

  document.getElementById('btn-sync-imap').addEventListener('click', async () => {
    if (!requireMandant()) return;
    try {
      const m = currentMandant();
      const body = { limit: 20 };
      if (m && m.imap_account_id) body.account_id = m.imap_account_id;
      if (m && m.imap_folder) body.folder = m.imap_folder;
      const res = await api(`/mandanten/${encodeURIComponent(state.mandantId)}/documents/sync-imap`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      toast(`${res.ingested_count} E-Mail-Beleg(e) importiert.`);
      await refreshMandant();
    } catch (err) { toast(err.message, true); }
  });

  document.getElementById('btn-match-receipts').addEventListener('click', async () => {
    if (!requireMandant()) return;
    try {
      const res = await api(`/mandanten/${encodeURIComponent(state.mandantId)}/bank/match`, { method: 'POST' });
      toast(`${res.matches.length} Beleg-Zuordnung(en) gefunden.`);
      await refreshMandant();
    } catch (err) { toast(err.message, true); }
  });

  document.getElementById('btn-verify-gobd').addEventListener('click', async () => {
    if (!requireMandant()) return;
    try {
      const res = await api(`/mandanten/${encodeURIComponent(state.mandantId)}/gobd/verify`);
      toast(res.valid ? `GoBD-Kette intakt (${res.audit_events_checked} Audit, ${res.locked_entries_checked} Buchungen).` : 'GoBD-Integritätsfehler!', !res.valid);
    } catch (err) { toast(err.message, true); }
  });

  loadStatusAndMandanten().catch((err) => toast(err.message, true));
})();
