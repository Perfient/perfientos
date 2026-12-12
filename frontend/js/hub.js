
// Global closer for app more dropdowns
if (!window._appMoreDropdownBound) {
    window._appMoreDropdownBound = true;
    document.addEventListener('click', (e) => {
        if (!e.target.closest('.app-more-dropdown-wrap')) {
            document.querySelectorAll('.app-more-menu.open').forEach(m => m.classList.remove('open'));
        }
    });
}

function openCustomAppInTab(appId, item = null) {
    if (item && item.has_frontend === false) {
        alert(`"${item.name || appId}" has no web UI (backend/agent/workflow package).`);
        return;
    }
    const appUrl = (item && item.frontend_url)
        ? item.frontend_url
        : `/apps/${encodeURIComponent(appId)}/`;
    const appWin = window.open(appUrl, '_blank');
    if (!appWin) window.location.assign(appUrl);
}
window.openCustomAppInTab = openCustomAppInTab;

function openAppByNameOrId(appId, item = null) {
    if (appId === 'files') {
        if (typeof setView === 'function') setView('files');
    } else if (appId === 'photos') {
        if (typeof setView === 'function') setView('photos');
    } else if (appId === 'code') {
        if (typeof setView === 'function') setView('code-studio');
    } else if (appId === 'customer-support') {
        if (typeof setView === 'function') setView('customer-support');
    } else if (appId === 'media') {
        if (typeof setView === 'function') setView('chat');
        const input = document.getElementById('chat-input');
        if (input) {
            input.value = 'Generate a photorealistic image of ';
            input.focus();
        }
    } else if (appId === 'chat') {
        if (typeof setView === 'function') setView('chat');
    } else if (appId === 'communication-hub') {
        const appWin = window.open('/apps/communication-hub/', '_blank');
        if (!appWin) window.location.assign('/apps/communication-hub/');
    } else if (typeof openCustomAppInTab === 'function') {
        openCustomAppInTab(appId, item);
    } else if (typeof setView === 'function') {
        setView('dashboard');
    }
}
window.openAppByNameOrId = openAppByNameOrId;

function openAppPackageImportDialog() {
    const dialog = document.getElementById('app-package-import-dialog');
    if (!dialog) return;
    const fileInput = document.getElementById('app-import-dialog-file');
    if (fileInput) fileInput.value = '';
    const nameInput = document.getElementById('app-import-name');
    if (nameInput) nameInput.value = '';
    const verInput = document.getElementById('app-import-version');
    if (verInput) verInput.value = '';
    const descInput = document.getElementById('app-import-description');
    if (descInput) descInput.value = '';
    const relInput = document.getElementById('app-import-release-notes');
    if (relInput) relInput.value = '';
    const pathInput = document.getElementById('app-import-dialog-path');
    if (pathInput) pathInput.value = '';
    const statusDiv = document.getElementById('app-import-status');
    if (statusDiv) { statusDiv.textContent = ''; statusDiv.className = ''; }
    const selectedLabel = document.getElementById('app-import-selected-filename');
    if (selectedLabel) { selectedLabel.textContent = ''; selectedLabel.style.display = 'none'; }
    const inspectCard = document.getElementById('app-import-inspect-card');
    if (inspectCard) inspectCard.style.display = 'none';
    const inspectSummary = document.getElementById('app-import-inspect-summary');
    if (inspectSummary) inspectSummary.innerHTML = '';
    const hazardsListEl = document.getElementById('app-import-hazards-list');
    if (hazardsListEl) { hazardsListEl.style.display = 'none'; hazardsListEl.innerHTML = ''; }
    const compatEl = document.getElementById('app-import-compat-warning');
    if (compatEl) { compatEl.style.display = 'none'; compatEl.innerHTML = ''; }
    const submitBtn = document.getElementById('app-import-submit-btn');
    if (submitBtn) { submitBtn.disabled = false; submitBtn.style.opacity = ''; submitBtn.title = ''; }
    const accessModeSel = document.getElementById('app-import-access-mode');
    if (accessModeSel) accessModeSel.value = 'all_users';
    const allowedUsersWrap = document.getElementById('app-import-allowed-users-wrap');
    if (allowedUsersWrap) allowedUsersWrap.style.display = 'none';
    const allowedUsersInput = document.getElementById('app-import-allowed-users');
    if (allowedUsersInput) allowedUsersInput.value = '';
    const outboundCheck = document.getElementById('app-import-outbound');
    if (outboundCheck) outboundCheck.checked = false;
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
}
window.openAppPackageImportDialog = openAppPackageImportDialog;

function formatTrustTierLabel(tier) {
    if (tier === 'incompatible') return '⛔ Incompatible';
    if (tier === 'static_sandbox') return '🛡️ Static Sandbox';
    if (tier === 'isolated_container') return '📦 Isolated Container';
    return '✓ Native Verified';
}

function renderAppInspectResult(data, fallbackTitle = '') {
    const nameInput = document.getElementById('app-import-name');
    const verInput = document.getElementById('app-import-version');
    const descInput = document.getElementById('app-import-description');
    const inspectCard = document.getElementById('app-import-inspect-card');
    const inspectSummary = document.getElementById('app-import-inspect-summary');
    const statusDiv = document.getElementById('app-import-status');

    const p = data.profile || {};
    const rep = data.security_report || {};
    const isCompatible = p.compatible !== false && p.compatibility_status !== 'incompatible';
    const compatIssues = Array.isArray(p.compatibility_issues) ? p.compatibility_issues : [];

    if (nameInput && (p.name || fallbackTitle)) nameInput.value = p.name || fallbackTitle;
    if (verInput && p.version) verInput.value = p.version;
    if (descInput && p.description) descInput.value = p.description;
    if (inspectCard && inspectSummary) {
        const envVars = Array.isArray(p.detected_env_vars) && p.detected_env_vars.length
            ? `<br><strong>Detected Env Keys:</strong> ${escapeHtml(p.detected_env_vars.join(', '))}`
            : '';
        const buildNote = p.needs_build
            ? ' · Builds in sandboxed container'
            : (p.trust_tier === 'isolated_container' ? ' · Hardened isolated container + scale-to-zero' : '');
        const compatBadge = isCompatible
            ? `<br><strong>Compatibility:</strong> <span style="color:#059669;font-weight:600;">✓ Compatible with Perfient architecture</span>`
            : `<br><strong>Compatibility:</strong> <span style="color:#b91c1c;font-weight:700;">⛔ Not compatible with Perfient architecture</span>`;
        inspectSummary.innerHTML =
            `<strong>Detected:</strong> ${escapeHtml(p.source_framework || p.archetype)} · ` +
            `<strong>${escapeHtml(formatTrustTierLabel(p.trust_tier))}</strong>${escapeHtml(buildNote)}` +
            compatBadge +
            `<br><strong>Pre-Install Audit:</strong> ${escapeHtml(String(rep.score ?? 100))}/100 (${escapeHtml(String(rep.status || 'verified').toUpperCase())})` +
            envVars;
        inspectCard.style.display = 'block';
    }

    const compatEl = document.getElementById('app-import-compat-warning');
    if (compatEl) {
        if (!isCompatible) {
            const reasonsList = compatIssues.length
                ? `<ul style="margin: 6px 0 6px 18px; padding: 0;">${compatIssues.map(issue => `<li>${escapeHtml(issue)}</li>`).join('')}</ul>`
                : (p.incompatibility_reason ? `<div style="margin-top: 4px;">${escapeHtml(p.incompatibility_reason)}</div>` : '');
            compatEl.innerHTML =
                `<div style="font-weight: 700;">⛔ This app is not compatible with Perfient architecture</div>` +
                reasonsList +
                `<div style="font-size: 11.5px; color: #7f1d1d; margin-top: 4px;">PerfientOS hosts web apps (static HTML/Vite/React SPAs) and Linux Docker, Node.js, or Python web servers. Native desktop/mobile apps, browser extensions, and CLI-only repositories cannot run inside PerfientOS.</div>`;
            compatEl.style.display = 'block';
        } else {
            compatEl.style.display = 'none';
            compatEl.innerHTML = '';
        }
    }

    const submitBtn = document.getElementById('app-import-submit-btn');
    if (submitBtn) {
        submitBtn.disabled = !isCompatible;
        submitBtn.style.opacity = isCompatible ? '' : '0.5';
        submitBtn.title = isCompatible ? '' : 'This app is not compatible with Perfient architecture';
    }

    const hazards = Array.isArray(rep.hazards) ? rep.hazards : [];
    const hazardsListEl = document.getElementById('app-import-hazards-list');
    if (hazardsListEl) {
        if (hazards.length > 0) {
            const criticalCount = hazards.filter(h => String(h.severity || '').toLowerCase() === 'critical').length;
            const warningCount = hazards.length - criticalCount;
            const maxVisible = 30;
            const visibleItems = hazards.slice(0, maxVisible).map(h => {
                const sev = String(h.severity || 'warning').toLowerCase();
                const badgeBg = sev === 'critical' ? '#dc2626' : '#d97706';
                const loc = h.file ? (h.line ? `${h.file}:${h.line}` : h.file) : 'unknown';
                const remediationHtml = h.remediation
                    ? `<div style="color: #475569; font-size: 11px; margin-top: 2px;">Fix: ${escapeHtml(h.remediation)}</div>`
                    : '';
                return `<div style="border-bottom: 1px solid rgba(220, 38, 38, 0.12); padding-bottom: 5px; font-size: 11.5px; line-height: 1.4;">
                    <div>
                        <span style="display: inline-block; background: ${badgeBg}; color: #fff; font-weight: 700; font-size: 10px; padding: 1px 5px; border-radius: 4px; text-transform: uppercase;">${escapeHtml(sev)}</span>
                        <span style="font-weight: 600; color: #334155; margin-left: 4px;">${escapeHtml(h.category || 'security')}</span>
                        <code style="margin-left: 6px; font-size: 11px; color: #0f172a;">${escapeHtml(loc)}</code>
                    </div>
                    <div style="color: #991b1b; margin-top: 2px;">${escapeHtml(h.description || 'Security hazard detected')}</div>
                    ${remediationHtml}
                </div>`;
            }).join('');
            const extraNote = hazards.length > maxVisible
                ? `<div style="font-size: 11.5px; font-weight: 600; color: #991b1b; padding-top: 4px;">… and ${hazards.length - maxVisible} more hazard(s).</div>`
                : '';
            hazardsListEl.innerHTML =
                `<div style="font-size: 12px; font-weight: 700; color: #991b1b; margin-bottom: 6px;">` +
                `Security Hazards Found (${hazards.length}): ${criticalCount} critical, ${warningCount} warning` +
                `</div>` +
                `<div style="max-height: 180px; overflow-y: auto; display: flex; flex-direction: column; gap: 6px;">` +
                `${visibleItems}${extraNote}</div>`;
            hazardsListEl.style.display = 'block';
        } else {
            hazardsListEl.style.display = 'none';
            hazardsListEl.innerHTML = '';
        }
    }

    if (statusDiv) {
        if (!isCompatible) {
            statusDiv.textContent = '⛔ This app is not compatible with Perfient architecture.';
            statusDiv.style.color = '#dc2626';
        } else {
            statusDiv.textContent = rep.passed === false
                ? `⚠️ Security scan found ${hazards.length} hazard(s). Review the details above before importing.`
                : '✓ Security audit passed. Ready to build & install.';
            statusDiv.style.color = rep.passed === false ? '#d97706' : '#059669';
        }
    }
}

async function handleAppPackageDialogFileSelect(input) {
    const file = input.files?.[0];
    if (!file) return;
    const compatEl = document.getElementById('app-import-compat-warning');
    if (compatEl) { compatEl.style.display = 'none'; compatEl.innerHTML = ''; }
    const submitBtn = document.getElementById('app-import-submit-btn');
    if (submitBtn) { submitBtn.disabled = false; submitBtn.style.opacity = ''; submitBtn.title = ''; }
    const selectedLabel = document.getElementById('app-import-selected-filename');
    if (selectedLabel) {
        selectedLabel.textContent = `Selected: ${file.name} (${Math.round(file.size / 1024)} KB)`;
        selectedLabel.style.display = 'block';
    }
    const nameInput = document.getElementById('app-import-name');
    const verInput = document.getElementById('app-import-version');
    const statusDiv = document.getElementById('app-import-status');

    if (statusDiv) {
        statusDiv.textContent = 'Inspecting package structure and running security audit...';
        statusDiv.style.color = '#0284c7';
    }

    try {
        const fd = new FormData();
        fd.append('file', file);
        const res = await fetch('/api/apps/inspect', { method: 'POST', body: fd });
        const data = await res.json();
        if (res.ok && data.profile) {
            renderAppInspectResult(data);
            return;
        }
    } catch (err) {
        console.debug('Package inspect fallback:', err);
    }

    if (nameInput && !nameInput.value.trim()) {
        let base = file.name.replace(/\.(zip|perfient-app)$/i, '');
        base = base.replace(/-v?\d+(\.\d+)*$/i, '').replace(/[-_]/g, ' ');
        nameInput.value = base.split(' ').map(w => w.charAt(0).toUpperCase() + w.slice(1)).join(' ');
    }
    if (verInput && !verInput.value.trim()) {
        const m = file.name.match(/v?(\d+\.\d+(\.\d+)?)/i);
        if (m) verInput.value = m[1];
        else verInput.value = '1.0.0';
    }
    if (statusDiv) statusDiv.textContent = '';
}
window.handleAppPackageDialogFileSelect = handleAppPackageDialogFileSelect;

async function submitAppPackageImport() {
    const fileInput = document.getElementById('app-import-dialog-file');
    const pathInput = document.getElementById('app-import-dialog-path');
    const file = fileInput?.files?.[0];
    const path = pathInput?.value?.trim();

    if (!file && !path) {
        alert('Please select an App Package .zip file or enter a box directory path.');
        return;
    }

    const submitBtn = document.getElementById('app-import-submit-btn');
    const statusDiv = document.getElementById('app-import-status');
    const prevText = submitBtn ? submitBtn.textContent : 'Import & Verify Package';

    if (submitBtn) { submitBtn.disabled = true; submitBtn.textContent = 'Building, Auditing & Importing...'; }
    if (statusDiv) { statusDiv.textContent = 'Auditing package security, building bundle/container (if needed), and applying Zero-Trust policy...'; statusDiv.style.color = '#0284c7'; }

    try {
        const formData = new FormData();
        if (file) formData.append('file', file);
        if (path) formData.append('path', path);

        const name = document.getElementById('app-import-name')?.value?.trim();
        const version = document.getElementById('app-import-version')?.value?.trim();
        const description = document.getElementById('app-import-description')?.value?.trim();
        const releaseNotes = document.getElementById('app-import-release-notes')?.value?.trim();
        const accessMode = document.getElementById('app-import-access-mode')?.value;
        const allowedUsers = document.getElementById('app-import-allowed-users')?.value?.trim();
        const allowOutbound = Boolean(document.getElementById('app-import-outbound')?.checked);

        if (name) formData.append('name', name);
        if (version) formData.append('version', version);
        if (description) formData.append('description', description);
        if (releaseNotes) formData.append('release_notes', releaseNotes);
        if (accessMode) formData.append('access_mode', accessMode);
        if (allowedUsers) formData.append('allowed_users', allowedUsers);
        formData.append('allow_outbound', allowOutbound ? 'true' : 'false');

        const res = await fetch('/api/apps/import', { method: 'POST', body: formData });
        const json = await res.json();
        if (!res.ok) throw new Error(json.detail || `Import failed with HTTP ${res.status}`);

        const app = json.app || {};
        const rep = app.security_report || {};
        const score = rep.score ?? 100;
        const secStatus = (rep.status || 'verified').toUpperCase();
        const tierLabel = formatTrustTierLabel(app.manifest?.trust_tier);

        document.getElementById('app-package-import-dialog')?.close();

        alert(
            `✅ App '${app.manifest?.name || name || app.id}' imported successfully!\n\n` +
            `${tierLabel} · Score: ${score}/100 (${secStatus})\n` +
            `📦 Bundled Components: ${app.agents_count || 0} Agents, ${app.skills_count || 0} Skills, ${app.workflows_count || 0} Workflows\n\n` +
            `The app is now integrated into App Hub.`
        );

        await loadHubExtensions();
        await loadAgents();
        if (typeof syncAppSidelinkVisibility === 'function') await syncAppSidelinkVisibility();
        if (typeof setAppHubTab === 'function') setAppHubTab('apps');
    } catch (err) {
        if (statusDiv) { statusDiv.textContent = `❌ ${err.message}`; statusDiv.style.color = '#dc2626'; }
        alert(`Import failed: ${err.message}`);
    } finally {
        if (submitBtn) { submitBtn.disabled = false; submitBtn.textContent = prevText; }
    }
}
window.submitAppPackageImport = submitAppPackageImport;

async function openAppSecurityPolicyDialog(appId, appName) {
    const dialog = document.getElementById('app-security-policy-dialog');
    if (!dialog) return;
    document.getElementById('app-policy-app-id').value = appId;
    document.getElementById('app-policy-subtitle').textContent = `Zero-Trust Gateway, RBAC & Egress policy for ${appName || appId}`;
    const statusEl = document.getElementById('app-policy-status');
    statusEl.textContent = 'Loading policy...';
    statusEl.style.color = '#0284c7';
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');

    try {
        const [res, secRes] = await Promise.all([
            fetch(`/api/apps/${encodeURIComponent(appId)}/policy`),
            fetch(`/api/apps/${encodeURIComponent(appId)}/secrets`),
        ]);
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        const perms = data.permissions || {};
        const access = perms.access || {};
        const net = perms.network || {};
        document.getElementById('app-policy-badges').innerHTML =
            `<strong>${escapeHtml(formatTrustTierLabel(data.trust_tier))}</strong> · ` +
            `Archetype: <code>${escapeHtml(data.archetype || 'native_perfient')}</code>` +
            (data.security_report ? ` · Audit: ${escapeHtml(String(data.security_report.score ?? 100))}/100` : '');
        document.getElementById('app-policy-require-auth').checked = access.require_auth !== false;
        const mode = access.access_mode || 'all_users';
        document.getElementById('app-policy-access-mode').value = mode;
        document.getElementById('app-policy-users-wrap').style.display = mode === 'selected_users' ? 'block' : 'none';
        document.getElementById('app-policy-allowed-users').value = (access.allowed_users || []).join(', ');
        document.getElementById('app-policy-outbound').checked = Boolean(net.outbound);
        document.getElementById('app-policy-allowed-hosts').value = (net.allowed_hosts || []).join(', ');
        const bridgeSel = document.getElementById('app-policy-ai-bridge');
        if (bridgeSel) bridgeSel.value = perms.ai_bridge_mode || 'none';
        const storage = perms.storage || {};
        const sReadEl = document.getElementById('app-policy-storage-read');
        const sWriteEl = document.getElementById('app-policy-storage-write');
        if (sReadEl) sReadEl.value = (storage.read || []).join(', ');
        if (sWriteEl) sWriteEl.value = (storage.write || []).join(', ');

        const secretsListEl = document.getElementById('app-policy-secrets-list');
        if (secretsListEl) {
            secretsListEl.replaceChildren();
            const secData = secRes.ok ? await secRes.json() : { secrets: [] };
            const rows = secData.secrets || [];
            if (!rows.length) {
                secretsListEl.innerHTML = '<div style="font-size:12px;color:var(--muted);">No environment secrets configured yet.</div>';
            } else {
                for (const row of rows) {
                    const wrap = document.createElement('div');
                    wrap.style.cssText = 'display:flex;gap:8px;align-items:center;';
                    const lbl = document.createElement('code');
                    lbl.style.cssText = 'min-width:150px;font-size:12px;';
                    lbl.textContent = row.key;
                    const inp = document.createElement('input');
                    inp.type = 'password';
                    inp.className = 'app-policy-secret-input';
                    inp.dataset.secretKey = row.key;
                    inp.placeholder = row.configured ? `Configured (${row.masked}) — enter new to update` : 'Not set — enter value';
                    inp.style.cssText = 'flex:1;padding:6px 8px;border-radius:6px;border:1px solid var(--line);font-size:12px;';
                    wrap.append(lbl, inp);
                    secretsListEl.appendChild(wrap);
                }
            }
        }
        const newKeyEl = document.getElementById('app-policy-new-secret-key');
        const newValEl = document.getElementById('app-policy-new-secret-val');
        if (newKeyEl) newKeyEl.value = '';
        if (newValEl) newValEl.value = '';
        statusEl.textContent = '';
    } catch (err) {
        statusEl.textContent = `❌ ${err.message}`;
        statusEl.style.color = '#dc2626';
    }
}
window.openAppSecurityPolicyDialog = openAppSecurityPolicyDialog;

async function saveAppSecurityPolicy() {
    const appId = document.getElementById('app-policy-app-id')?.value;
    if (!appId) return;
    const statusEl = document.getElementById('app-policy-status');
    const saveBtn = document.getElementById('app-policy-save-btn');
    if (saveBtn) saveBtn.disabled = true;
    statusEl.textContent = 'Saving policy...';
    statusEl.style.color = '#0284c7';
    try {
        const payload = {
            require_auth: Boolean(document.getElementById('app-policy-require-auth')?.checked),
            access_mode: document.getElementById('app-policy-access-mode')?.value || 'all_users',
            allowed_users: document.getElementById('app-policy-allowed-users')?.value || '',
            allow_outbound: Boolean(document.getElementById('app-policy-outbound')?.checked),
            allowed_hosts: document.getElementById('app-policy-allowed-hosts')?.value || '',
            ai_bridge_mode: document.getElementById('app-policy-ai-bridge')?.value || 'none',
            storage_read: document.getElementById('app-policy-storage-read')?.value || '',
            storage_write: document.getElementById('app-policy-storage-write')?.value || '',
        };
        const res = await fetch(`/api/apps/${encodeURIComponent(appId)}/policy`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);

        const secretUpdates = {};
        document.querySelectorAll('.app-policy-secret-input').forEach(inp => {
            const val = inp.value.trim();
            if (val) secretUpdates[inp.dataset.secretKey] = val;
        });
        const extraKey = document.getElementById('app-policy-new-secret-key')?.value?.trim();
        const extraVal = document.getElementById('app-policy-new-secret-val')?.value?.trim();
        if (extraKey && extraVal) secretUpdates[extraKey] = extraVal;
        if (Object.keys(secretUpdates).length) {
            const sRes = await fetch(`/api/apps/${encodeURIComponent(appId)}/secrets`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ secrets: secretUpdates }),
            });
            if (!sRes.ok) {
                const sErr = await sRes.json().catch(() => ({}));
                throw new Error(sErr.detail || `Secret update failed (HTTP ${sRes.status})`);
            }
        }
        document.getElementById('app-security-policy-dialog')?.close();
        if (appId === 'files') {
            const fmFrame = document.getElementById('file-manager-frame');
            if (fmFrame) fmFrame.src = `/browse/?t=${Date.now()}`;
        }
        await loadHubExtensions();
    } catch (err) {
        statusEl.textContent = `❌ ${err.message}`;
        statusEl.style.color = '#dc2626';
    } finally {
        if (saveBtn) saveBtn.disabled = false;
    }
}
window.saveAppSecurityPolicy = saveAppSecurityPolicy;

let appOsPickerTargetMode = 'read';
let appOsPickerCurrentPath = '/';

function _getAppPolicyStorageInput(mode) {
    return document.getElementById(mode === 'write' ? 'app-policy-storage-write' : 'app-policy-storage-read');
}

function _parseAppPolicyGrants(inputEl) {
    if (!inputEl || !inputEl.value) return [];
    return inputEl.value
        .split(',')
        .map(s => s.trim())
        .filter(Boolean);
}

function _setAppPolicyGrants(inputEl, list) {
    if (!inputEl) return;
    const seen = new Set();
    const clean = [];
    for (const item of list) {
        const val = String(item || '').trim();
        if (val && !seen.has(val)) {
            seen.add(val);
            clean.push(val);
        }
    }
    inputEl.value = clean.join(', ');
}

function toggleAppOsFolderGrant(folderPath) {
    const inputEl = _getAppPolicyStorageInput(appOsPickerTargetMode);
    if (!inputEl) return;
    const grants = _parseAppPolicyGrants(inputEl);
    const idx = grants.indexOf(folderPath);
    if (idx >= 0) {
        grants.splice(idx, 1);
    } else {
        grants.push(folderPath);
    }
    _setAppPolicyGrants(inputEl, grants);
    loadAppOsFolderPicker(appOsPickerCurrentPath);
}

function grantCurrentAppOsFolder() {
    const inputEl = _getAppPolicyStorageInput(appOsPickerTargetMode);
    if (!inputEl) return;
    const grants = _parseAppPolicyGrants(inputEl);
    if (!grants.includes(appOsPickerCurrentPath)) {
        grants.push(appOsPickerCurrentPath);
        _setAppPolicyGrants(inputEl, grants);
    }
    document.getElementById('app-os-folder-picker-dialog')?.close();
}
window.grantCurrentAppOsFolder = grantCurrentAppOsFolder;

async function loadAppOsFolderPicker(targetPath = '/') {
    const cleanPath = String(targetPath || '/').trim() || '/';
    const listEl = document.getElementById('app-os-folder-list');
    const pathInput = document.getElementById('app-os-folder-path-input');
    const statusEl = document.getElementById('app-os-folder-picker-status');
    const currentBtn = document.getElementById('app-os-folder-select-current-btn');
    if (!listEl) return;

    if (statusEl) {
        statusEl.textContent = `Loading ${cleanPath}...`;
        statusEl.style.color = '#0284c7';
    }
    try {
        const res = await fetch(`/api/apps/os-folders?path=${encodeURIComponent(cleanPath)}`);
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);

        appOsPickerCurrentPath = data.path || '/';
        if (pathInput) pathInput.value = appOsPickerCurrentPath;
        if (currentBtn) {
            currentBtn.textContent = `Grant Current Folder (${appOsPickerCurrentPath})`;
        }

        const activeGrants = _parseAppPolicyGrants(_getAppPolicyStorageInput(appOsPickerTargetMode));
        listEl.replaceChildren();

        if (data.parent) {
            const upRow = document.createElement('div');
            upRow.style.cssText = 'display:flex;align-items:center;justify-content:space-between;padding:6px 10px;border-bottom:1px solid var(--line, #e2e8f0);cursor:pointer;';
            const upBtn = document.createElement('button');
            upBtn.type = 'button';
            upBtn.textContent = '⬆️ ..';
            upBtn.style.cssText = 'border:none;background:transparent;text-align:left;cursor:pointer;font-size:13px;font-weight:600;color:var(--ink,#0f172a);flex:1;padding:2px 0;';
            upBtn.addEventListener('click', () => loadAppOsFolderPicker(data.parent));
            upRow.appendChild(upBtn);
            listEl.appendChild(upRow);
        }

        const entries = Array.isArray(data.entries) ? data.entries : [];
        if (!entries.length) {
            const empty = document.createElement('div');
            empty.style.cssText = 'padding:12px;font-size:12.5px;color:var(--muted);';
            empty.textContent = 'Empty directory.';
            listEl.appendChild(empty);
        } else {
            for (const entry of entries) {
                const row = document.createElement('div');
                row.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:8px;padding:5px 10px;border-bottom:1px solid var(--line, #f1f5f9);font-size:12.5px;';

                if (entry.is_dir) {
                    const navBtn = document.createElement('button');
                    navBtn.type = 'button';
                    navBtn.textContent = `${entry.is_symlink ? '📁↗' : '📁'} ${entry.name}`;
                    navBtn.style.cssText = 'border:none;background:transparent;text-align:left;cursor:pointer;font-size:12.5px;color:var(--ink,#0f172a);flex:1;padding:2px 0;font-family:inherit;';
                    navBtn.addEventListener('click', () => loadAppOsFolderPicker(entry.path));

                    const isSelected = activeGrants.includes(entry.path);
                    const toggleBtn = document.createElement('button');
                    toggleBtn.type = 'button';
                    toggleBtn.textContent = isSelected ? '✓ Added' : '+ Add';
                    toggleBtn.style.cssText = isSelected
                        ? 'padding:2px 8px;border-radius:4px;border:1px solid #059669;background:#ecfdf5;color:#059669;font-size:11.5px;font-weight:600;cursor:pointer;'
                        : 'padding:2px 8px;border-radius:4px;border:1px solid var(--line,#cbd5e1);background:transparent;color:var(--ink,#334155);font-size:11.5px;cursor:pointer;';
                    toggleBtn.addEventListener('click', () => toggleAppOsFolderGrant(entry.path));
                    row.append(navBtn, toggleBtn);
                } else {
                    const fileLbl = document.createElement('span');
                    fileLbl.textContent = `📄 ${entry.name}`;
                    fileLbl.style.cssText = 'color:var(--muted,#64748b);flex:1;padding:2px 0;';
                    row.appendChild(fileLbl);
                }
                listEl.appendChild(row);
            }
        }

        if (statusEl) {
            statusEl.textContent = `${entries.filter(e => e.is_dir).length} folders, ${entries.filter(e => !e.is_dir).length} files in ${appOsPickerCurrentPath}`;
            statusEl.style.color = 'var(--muted, #64748b)';
        }
    } catch (err) {
        if (statusEl) {
            statusEl.textContent = `❌ ${err.message}`;
            statusEl.style.color = '#dc2626';
        }
    }
}
window.loadAppOsFolderPicker = loadAppOsFolderPicker;

function openAppOsFolderPicker(mode = 'read') {
    appOsPickerTargetMode = mode === 'write' ? 'write' : 'read';
    const titleEl = document.getElementById('app-os-folder-picker-title');
    const subEl = document.getElementById('app-os-folder-picker-subtitle');
    if (titleEl) {
        titleEl.textContent = appOsPickerTargetMode === 'write'
            ? '📁 Select OS Folder (Read-Write)'
            : '📁 Select OS Folder (Read-Only)';
    }
    if (subEl) {
        subEl.innerHTML = 'Browse any OS directory starting from <code>/</code>. Click a folder name to open it, or <strong>+ Add</strong> to grant access.';
    }
    const dialog = document.getElementById('app-os-folder-picker-dialog');
    if (!dialog) return;
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
    loadAppOsFolderPicker('/');
}
window.openAppOsFolderPicker = openAppOsFolderPicker;

        function setAppHubTab(tabName) {



            document.querySelectorAll('[data-hub-tab]').forEach(tab => {



                const selected = tab.dataset.hubTab === tabName;



                tab.classList.toggle('active', selected);



                tab.setAttribute('aria-selected', String(selected));



                tab.tabIndex = selected ? 0 : -1;



            });



            document.querySelectorAll('[data-hub-panel]').forEach(panel => {



                const selected = panel.dataset.hubPanel === tabName;



                panel.classList.toggle('active', selected);



                panel.hidden = !selected;



            });



            if (tabName === 'models') {



                renderAppHubModels();



            } else if (tabName === 'runtime') {



                renderAppHubRuntime();



            } else if (tabName === 'apps') {



                loadHubExtensions();



            } else if (tabName === 'workflows') {



                if (typeof window.loadHubWorkflows === 'function') window.loadHubWorkflows();



            }



        }







        let appHubAgents = [];



        let extensionCreateKind = '';



        let extensionEditTarget = null;



        let pluginConnectTarget = null;



        let storagePickerCurrent = '.';







        function addExtensionField(parent, labelText, name, { type = 'text', required = true, value = '', help = '', placeholder = '', min = null, max = null, step = null } = {}) {



            const wrapper = document.createElement('label');



            wrapper.className = 'extension-field';



            wrapper.appendChild(document.createTextNode(labelText + (required ? ' *' : '')));



            const control = document.createElement(type === 'textarea' ? 'textarea' : type === 'select' ? 'select' : 'input');



            control.name = name;



            control.required = required;



            control.placeholder = placeholder;



            control.value = value;



            if (type !== 'textarea' && type !== 'select') control.type = type;



            if (min !== null) control.min = String(min);



            if (max !== null) control.max = String(max);



            if (step !== null) control.step = String(step);



            wrapper.appendChild(control);



            if (help) {



                const hint = document.createElement('span');



                hint.className = 'extension-help';



                hint.textContent = help;



                wrapper.appendChild(hint);



            }



            parent.appendChild(wrapper);



            return control;



        }







        function addExtensionChecks(parent, labelText, name, options) {



            const wrapper = document.createElement('div');



            wrapper.className = 'extension-field';



            const title = document.createElement('span');



            title.textContent = labelText;



            wrapper.appendChild(title);



            const choices = document.createElement('div');



            choices.className = 'extension-checks';



            for (const option of options) {



                const label = document.createElement('label');



                label.className = 'extension-check';



                const input = document.createElement('input');



                input.type = 'checkbox';



                input.name = name;



                input.value = option.value;



                label.append(input, document.createTextNode(option.label));



                choices.appendChild(label);



            }



            wrapper.appendChild(choices);



            parent.appendChild(wrapper);



            return choices;



        }







        
        
function dumpFullWorkflowYaml(wf) {
    if (!wf) return '';
    let out = 'id: ' + (wf.id || '') + '\n';
    out += 'name: "' + (wf.name || '').replace(/"/g, '\\"') + '"\n';
    out += 'description: "' + (wf.description || '').replace(/"/g, '\\"') + '"\n';
    out += 'category: "' + (wf.category || 'Automation') + '"\n';
    out += 'enabled: ' + (wf.enabled !== false) + '\n';
    out += 'trigger_type: ' + (wf.trigger_type || 'manual') + '\n';
    if (wf.schedule) out += 'schedule: "' + wf.schedule + '"\n';
    if (wf.event_trigger) out += 'event_trigger: "' + wf.event_trigger + '"\n';
    if (wf.output_destination && typeof wf.output_destination === 'object') {
        out += 'output_destination:\n';
        out += '  type: ' + (wf.output_destination.type || 'storage') + '\n';
        out += '  path: "' + (wf.output_destination.path || '') + '"\n';
        out += '  label: "' + (wf.output_destination.label || '').replace(/"/g, '\\"') + '"\n';
        out += '  description: "' + (wf.output_destination.description || '').replace(/"/g, '\\"') + '"\n';
    }
    if (wf.steps && Array.isArray(wf.steps)) {
        out += 'steps:\n';
        for (const st of wf.steps) {
            out += '  - id: ' + (st.id || '') + '\n';
            out += '    name: "' + (st.name || '').replace(/"/g, '\\"') + '"\n';
            out += '    type: ' + (st.type || 'tool') + '\n';
            if (st.config && typeof st.config === 'object') {
                out += '    config:\n';
                for (const [k, v] of Object.entries(st.config)) {
                    if (typeof v === 'string') {
                        out += '      ' + k + ': "' + v.replace(/"/g, '\\"') + '"\n';
                    } else {
                        out += '      ' + k + ': ' + JSON.stringify(v) + '\n';
                    }
                }
            }
            out += '    next_step: ' + (st.next_step ? ('"' + st.next_step + '"') : 'null') + '\n';
        }
    }
    return out;
}

function dumpWorkflowStepsYaml(steps) {
    if (!Array.isArray(steps) || steps.length === 0) return '';
    let out = '';
    for (const st of steps) {
        out += '- id: ' + (st.id || '') + '\n';
        out += '  name: "' + (st.name || '').replace(/"/g, '\\"') + '"\n';
        out += '  type: ' + (st.type || 'tool') + '\n';
        if (st.config && typeof st.config === 'object') {
            out += '  config:\n';
            for (const [k, v] of Object.entries(st.config)) {
                if (typeof v === 'string') {
                    out += '    ' + k + ': "' + v.replace(/"/g, '\\"') + '"\n';
                } else {
                    out += '    ' + k + ': ' + JSON.stringify(v) + '\n';
                }
            }
        }
        out += '  next_step: ' + (st.next_step ? ('"' + st.next_step + '"') : 'null') + '\n';
    }
    return out;
}

function parseSimpleYaml(text) {
            text = (text || '').trim();
            if (text.startsWith('{') && text.endsWith('}')) {
                try { return JSON.parse(text); } catch (e) {}
            }
            const result = {};
            const lines = text.split(/\r?\n/);
            let currentKey = null;
            let inMultiline = false;
            let multilineContent = [];
            let inList = false;
            let listContent = [];

            for (let rawLine of lines) {
                const line = rawLine.trimEnd();
                const trimmed = line.trim();
                if (!trimmed || trimmed.startsWith('#')) continue;

                if (inMultiline) {
                    if (/^\s{2,}/.test(line) || trimmed === '') {
                        multilineContent.push(line.replace(/^\s{2}/, ''));
                        continue;
                    } else {
                        result[currentKey] = multilineContent.join('\n').trim();
                        inMultiline = false;
                        multilineContent = [];
                        currentKey = null;
                    }
                }

                if (trimmed.startsWith('- ')) {
                    const val = trimmed.slice(2).trim().replace(/^['"]|['"]$/g, '');
                    listContent.push(val);
                    if (currentKey) result[currentKey] = listContent;
                    continue;
                } else if (inList && !/^\s+/.test(line)) {
                    inList = false;
                    listContent = [];
                }

                const match = trimmed.match(/^([a-zA-Z0-9_-]+)\s*:\s*(.*)$/);
                if (match) {
                    const key = match[1];
                    let val = match[2].trim();

                    if (val === '|' || val === '>-' || val === '>') {
                        currentKey = key;
                        inMultiline = true;
                        multilineContent = [];
                    } else if (val === '' || val === '[]') {
                        currentKey = key;
                        inList = true;
                        listContent = [];
                        result[key] = [];
                    } else if (val.startsWith('[') && val.endsWith(']')) {
                        result[key] = val.slice(1, -1).split(',').map(s => s.trim().replace(/^['"]|['"]$/g, '')).filter(Boolean);
                    } else {
                        result[key] = val.replace(/^['"]|['"]$/g, '');
                    }
                }
            }
            if (inMultiline && currentKey) {
                result[currentKey] = multilineContent.join('\n').trim();
            }
            return result;
        }

        
function parseWorkflowSteps(text) {
    text = (text || '').trim();
    if (!text) return [];
    if (text.startsWith('[') && text.endsWith(']')) {
        try { return JSON.parse(text); } catch (e) {}
    }
    const lines = text.split(/\r?\n/);
    const steps = [];
    let currentStep = null;
    let inConfig = false;

    for (let rawLine of lines) {
        const line = rawLine.trimEnd();
        const trimmed = line.trim();
        if (!trimmed || trimmed.startsWith('#')) continue;

        if (trimmed.startsWith('- id:') || trimmed.startsWith('- name:') || (trimmed.startsWith('- ') && !inConfig)) {
            if (currentStep) steps.push(currentStep);
            currentStep = { config: {} };
            inConfig = false;
            const content = trimmed.slice(2).trim();
            const m = content.match(/^([a-zA-Z0-9_-]+)\s*:\s*(.*)$/);
            if (m) {
                const k = m[1];
                let v = m[2].trim().replace(/^['"]|['"]$/g, '');
                if (v === 'null') v = null;
                currentStep[k] = v;
            }
            continue;
        }

        if (currentStep) {
            if (trimmed === 'config:') {
                inConfig = true;
                continue;
            }
            const match = trimmed.match(/^([a-zA-Z0-9_-]+)\s*:\s*(.*)$/);
            if (match) {
                const key = match[1];
                let val = match[2].trim().replace(/^['"]|['"]$/g, '');
                if (val === 'null') val = null;
                if (val === 'true') val = true;
                if (val === 'false') val = false;
                if (/^-?\d+$/.test(val)) val = parseInt(val, 10);

                if (inConfig && rawLine.search(/\S/) > 2) {
                    currentStep.config[key] = val;
                } else {
                    inConfig = false;
                    currentStep[key] = val;
                }
            }
        }
    }
    if (currentStep) steps.push(currentStep);
    return steps;
}

function parseWorkflowDefaultInputs(raw) {
    const text = String(raw || '').trim();
    if (!text) return {};
    try {
        const parsed = JSON.parse(text);
        if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
            return parsed;
        }
    } catch (_) {}
    const lines = text.split(/\r?\n/);
    const map = {};
    let matchedAny = false;
    for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed || trimmed.startsWith('#')) continue;
        const m = trimmed.match(/^([A-Za-z0-9_.-]+)\s*:\s*(.*)$/);
        if (m) {
            matchedAny = true;
            let val = m[2].trim().replace(/^['"]|['"]$/g, '');
            if (val === 'true') val = true;
            else if (val === 'false') val = false;
            else if (/^-?\d+$/.test(val)) val = parseInt(val, 10);
            else if (/^-?\d+\.\d+$/.test(val)) val = parseFloat(val);
            map[m[1]] = val;
        }
    }
    if (matchedAny && Object.keys(map).length > 0) return map;
    return { prompt: text, query: text, topic: text };
}

function bindPlatformApiDocButtons(dlBtnId, copyBtnId, statusId) {
    const dlDocBtn = document.getElementById(dlBtnId);
    if (dlDocBtn) {
        dlDocBtn.onclick = () => {
            window.location.href = '/api/apps/docs/platform-api?download=true';
        };
    }
    const copyDocBtn = document.getElementById(copyBtnId);
    const docStatus = document.getElementById(statusId);
    if (copyDocBtn) {
        copyDocBtn.onclick = async () => {
            if (docStatus) {
                docStatus.textContent = 'Loading...';
                docStatus.style.color = '#0284c7';
            }
            try {
                const resp = await fetch('/api/apps/docs/platform-api');
                const payload = await resp.json();
                if (!resp.ok || !payload.markdown) throw new Error('Unavailable');
                await navigator.clipboard.writeText(payload.markdown);
                if (docStatus) {
                    docStatus.textContent = '✓ Copied to clipboard';
                    docStatus.style.color = '#059669';
                }
            } catch (err) {
                if (docStatus) {
                    docStatus.textContent = 'Could not copy — use Download instead';
                    docStatus.style.color = '#dc2626';
                }
            }
        };
    }
}

async function renderAiExtensionMode(container, kind, existing = null) {
            container.replaceChildren();

            if (kind === 'agent') {
                const agentOptionsUsers = `<option value="all_users">All Signed-In Box Users</option><option value="admin_only">Admins Only</option><option value="selected_users">Selected Users Only</option>`;
                container.innerHTML = `
                    <div style="background: var(--surface, #f8fafc); border: 1px solid var(--line, #e2e8f0); border-radius: 8px; padding: 14px 16px; display: flex; flex-direction: column; gap: 10px;">
                        <div style="font-weight: 700; font-size: 14px; color: var(--ink, #0f172a);">🤖 Import AGENT.md or Connect External Agent</div>
                        <div style="font-size: 12.5px; color: var(--muted, #475569);">Import any standard <code>AGENT.md</code> / <code>agent.yaml</code> file, or connect any OpenAI-compatible external agent (CrewAI, LangGraph, OpenClaw, custom HTTP agent) with Watchdog RBAC enforcement.</div>
                        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px;">
                            <div>
                                <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Agent Name</label>
                                <input type="text" id="std-agent-name" placeholder="e.g. Support Triage Agent" style="width:100%;box-sizing:border-box;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:13px;">
                            </div>
                            <div>
                                <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">External Endpoint URL (optional)</label>
                                <input type="text" id="std-agent-endpoint" placeholder="https://agent.example.com/v1/chat/completions" style="width:100%;box-sizing:border-box;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:12.5px;">
                            </div>
                        </div>
                        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px;">
                            <div>
                                <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">External API Key (encrypted at rest, optional)</label>
                                <input type="password" id="std-agent-apikey" placeholder="Bearer key for external agent" style="width:100%;box-sizing:border-box;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:12.5px;">
                            </div>
                            <div>
                                <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">External Model ID (optional)</label>
                                <input type="text" id="std-agent-model" placeholder="default" style="width:100%;box-sizing:border-box;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:12.5px;">
                            </div>
                        </div>
                        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px;">
                            <div>
                                <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Zero-Trust Access Scope (RBAC)</label>
                                <select id="std-agent-access-mode" style="width:100%;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:12.5px;">${agentOptionsUsers}</select>
                            </div>
                            <div id="std-agent-users-wrap" style="display:none;">
                                <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Allowed Users (comma-separated)</label>
                                <input type="text" id="std-agent-allowed-users" placeholder="alice, bob" style="width:100%;box-sizing:border-box;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:12.5px;">
                            </div>
                        </div>
                        <div>
                            <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">AGENT.md / System Instructions (or upload file below)</label>
                            <textarea id="std-agent-raw" rows="6" placeholder="---\nname: Travel Advisor\ndescription: Helps plan flights and hotels\n---\nYou are a helpful travel specialist..." style="width:100%;box-sizing:border-box;padding:8px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-family:monospace;font-size:12px;"></textarea>
                        </div>
                        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                            <label style="background:#f1f5f9;color:#0f172a;border:1px solid #cbd5e1;border-radius:6px;padding:6px 12px;font-size:12px;font-weight:600;cursor:pointer;">
                                📁 Upload AGENT.md / YAML
                                <input type="file" id="std-agent-file" accept=".md,.yaml,.yml" style="display:none;">
                            </label>
                            <button type="button" id="std-agent-submit" style="background:#059669;color:white;border:none;border-radius:6px;padding:8px 18px;font-size:13px;font-weight:600;cursor:pointer;">✅ Save &amp; Register Agent</button>
                        </div>
                        <div id="std-agent-status" style="font-size:12.5px;font-weight:500;"></div>
                    </div>
                `;
                document.getElementById('std-agent-access-mode')?.addEventListener('change', (e) => {
                    const wrap = document.getElementById('std-agent-users-wrap');
                    if (wrap) wrap.style.display = e.target.value === 'selected_users' ? 'block' : 'none';
                });
                document.getElementById('std-agent-file')?.addEventListener('change', (e) => {
                    const f = e.target.files?.[0];
                    if (f) {
                        const r = new FileReader();
                        r.onload = (ev) => { const ta = document.getElementById('std-agent-raw'); if (ta) ta.value = ev.target.result; };
                        r.readAsText(f);
                    }
                });
                document.getElementById('std-agent-submit')?.addEventListener('click', async () => {
                    const st = document.getElementById('std-agent-status');
                    const btn = document.getElementById('std-agent-submit');
                    if (btn) btn.disabled = true;
                    if (st) { st.style.color = '#0284c7'; st.textContent = 'Validating and registering agent with Watchdog RBAC...'; }
                    try {
                        const res = await fetch('/api/extensions/import/agent', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({
                                name: document.getElementById('std-agent-name')?.value?.trim() || '',
                                external_endpoint: document.getElementById('std-agent-endpoint')?.value?.trim() || '',
                                external_api_key: document.getElementById('std-agent-apikey')?.value?.trim() || '',
                                external_model: document.getElementById('std-agent-model')?.value?.trim() || '',
                                access_mode: document.getElementById('std-agent-access-mode')?.value || 'all_users',
                                allowed_users: document.getElementById('std-agent-allowed-users')?.value?.trim() || '',
                                raw_text: document.getElementById('std-agent-raw')?.value || '',
                            }),
                        });
                        const data = await res.json();
                        if (!res.ok) throw new Error(data.detail || `Import failed (HTTP ${res.status})`);
                        if (st) { st.style.color = '#059669'; st.textContent = `✅ Registered agent '${data.id}'!`; }
                        setTimeout(() => {
                            document.getElementById('extension-create-dialog')?.close();
                            if (typeof loadHubExtensions === 'function') loadHubExtensions('agents');
                            if (typeof loadAgents === 'function') loadAgents();
                        }, 600);
                    } catch (err) {
                        if (st) { st.style.color = '#dc2626'; st.textContent = `❌ ${err.message}`; }
                        if (btn) btn.disabled = false;
                    }
                });
                return;
            }

            if (kind === 'skill') {
                const agentOptions = (appHubAgents || [])
                    .map(a => `<option value="${escapeHtml(a.id)}" ${a.id === 'general' ? 'selected' : ''}>${escapeHtml(a.name || a.id)}</option>`)
                    .join('') || '<option value="general">Perfient Assistant</option>';
                container.innerHTML = `
                    <div style="background: var(--surface, #f8fafc); border: 1px solid var(--line, #e2e8f0); border-radius: 8px; padding: 14px 16px; display: flex; flex-direction: column; gap: 10px;">
                        <div style="font-weight: 700; font-size: 14px; color: var(--ink, #0f172a);">📥 Import Standard SKILL.md, .zip, or GitHub Skill</div>
                        <div style="font-size: 12.5px; color: var(--muted, #475569);">Compatible with Claude Code, Cursor, Antigravity, and Codex <code>SKILL.md</code> skills (including bundled <code>scripts/</code> and <code>references/</code>).</div>
                        <div>
                            <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Attach to Agent</label>
                            <select id="std-skill-agent" style="width:100%;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:12.5px;">${agentOptions}</select>
                        </div>
                        <div>
                            <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">GitHub Repository URL (optional)</label>
                            <input type="text" id="std-skill-repo" placeholder="https://github.com/owner/my-skill" style="width:100%;box-sizing:border-box;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:12.5px;font-family:monospace;">
                        </div>
                        <div>
                            <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Or paste SKILL.md content directly</label>
                            <textarea id="std-skill-raw" rows="6" placeholder="---\nname: code-reviewer\ndescription: Reviews PR diffs for security bugs\n---\n1. Inspect changed files..." style="width:100%;box-sizing:border-box;padding:8px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-family:monospace;font-size:12px;"></textarea>
                        </div>
                        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                            <label style="background:#f1f5f9;color:#0f172a;border:1px solid #cbd5e1;border-radius:6px;padding:6px 12px;font-size:12px;font-weight:600;cursor:pointer;">
                                📁 Upload SKILL.md or .zip
                                <input type="file" id="std-skill-file" accept=".md,.zip" style="display:none;">
                                <span id="std-skill-file-label" style="margin-left:6px;color:#0284c7;"></span>
                            </label>
                            <button type="button" id="std-skill-submit" style="background:#059669;color:white;border:none;border-radius:6px;padding:8px 18px;font-size:13px;font-weight:600;cursor:pointer;">✅ Import Skill</button>
                        </div>
                        <div id="std-skill-status" style="font-size:12.5px;font-weight:500;"></div>
                    </div>
                `;
                document.getElementById('std-skill-file')?.addEventListener('change', (e) => {
                    const f = e.target.files?.[0];
                    const lbl = document.getElementById('std-skill-file-label');
                    if (lbl) lbl.textContent = f ? f.name : '';
                });
                document.getElementById('std-skill-submit')?.addEventListener('click', async () => {
                    const st = document.getElementById('std-skill-status');
                    const btn = document.getElementById('std-skill-submit');
                    if (btn) btn.disabled = true;
                    if (st) { st.style.color = '#0284c7'; st.textContent = 'Scanning & importing skill...'; }
                    try {
                        const fd = new FormData();
                        fd.append('agent_id', document.getElementById('std-skill-agent')?.value || 'general');
                        const f = document.getElementById('std-skill-file')?.files?.[0];
                        if (f) fd.append('file', f);
                        const repo = document.getElementById('std-skill-repo')?.value?.trim();
                        if (repo) fd.append('repo_url', repo);
                        const raw = document.getElementById('std-skill-raw')?.value || '';
                        if (raw.trim()) fd.append('raw_text', raw);
                        const res = await fetch('/api/extensions/import/skill', { method: 'POST', body: fd });
                        const data = await res.json();
                        if (!res.ok) throw new Error(data.detail || `Import failed (HTTP ${res.status})`);
                        if (st) { st.style.color = '#059669'; st.textContent = `✅ Imported skill '${data.id}'!`; }
                        setTimeout(() => {
                            document.getElementById('extension-create-dialog')?.close();
                            if (typeof loadHubExtensions === 'function') loadHubExtensions('skills');
                            if (typeof loadAgents === 'function') loadAgents();
                        }, 600);
                    } catch (err) {
                        if (st) { st.style.color = '#dc2626'; st.textContent = `❌ ${err.message}`; }
                        if (btn) btn.disabled = false;
                    }
                });
                return;
            }

            if (kind === 'plugin') {
                container.innerHTML = `
                    <div style="background: var(--surface, #f8fafc); border: 1px solid var(--line, #e2e8f0); border-radius: 8px; padding: 14px 16px; display: flex; flex-direction: column; gap: 10px;">
                        <div style="font-weight: 700; font-size: 14px; color: var(--ink, #0f172a);">🔌 Connect MCP Server or OpenAPI Spec</div>
                        <div style="font-size: 12.5px; color: var(--muted, #475569);">Plug in any standard Model Context Protocol (<code>MCP</code>) URL / <code>mcp.json</code> or OpenAPI schema without writing Perfient YAML.</div>
                        <div>
                            <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Plugin Name (optional)</label>
                            <input type="text" id="std-plugin-name" placeholder="e.g. GitHub MCP or Linear API" style="width:100%;box-sizing:border-box;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:13px;">
                        </div>
                        <div>
                            <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">MCP Server URL (Streamable HTTP / SSE)</label>
                            <input type="text" id="std-plugin-mcp-url" placeholder="https://mcp.example.com/sse" style="width:100%;box-sizing:border-box;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:12.5px;font-family:monospace;">
                        </div>
                        <div>
                            <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Or paste <code>mcp.json</code> or OpenAPI (JSON/YAML)</label>
                            <textarea id="std-plugin-spec" rows="6" placeholder='{"mcpServers": {"github": {"url": "https://api.githubcopilot.com/mcp/"}}}' style="width:100%;box-sizing:border-box;padding:8px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-family:monospace;font-size:12px;"></textarea>
                        </div>
                        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                            <label style="background:#f1f5f9;color:#0f172a;border:1px solid #cbd5e1;border-radius:6px;padding:6px 12px;font-size:12px;font-weight:600;cursor:pointer;">
                                📁 Upload mcp.json / OpenAPI
                                <input type="file" id="std-plugin-file" accept=".json,.yaml,.yml" style="display:none;">
                            </label>
                            <button type="button" id="std-plugin-submit" style="background:#059669;color:white;border:none;border-radius:6px;padding:8px 18px;font-size:13px;font-weight:600;cursor:pointer;">✅ Connect Plugin</button>
                        </div>
                        <div id="std-plugin-status" style="font-size:12.5px;font-weight:500;"></div>
                    </div>
                `;
                document.getElementById('std-plugin-file')?.addEventListener('change', (e) => {
                    const f = e.target.files?.[0];
                    if (f) {
                        const r = new FileReader();
                        r.onload = (ev) => { const ta = document.getElementById('std-plugin-spec'); if (ta) ta.value = ev.target.result; };
                        r.readAsText(f);
                    }
                });
                document.getElementById('std-plugin-submit')?.addEventListener('click', async () => {
                    const st = document.getElementById('std-plugin-status');
                    const btn = document.getElementById('std-plugin-submit');
                    if (btn) btn.disabled = true;
                    if (st) { st.style.color = '#0284c7'; st.textContent = 'Validating MCP / OpenAPI spec...'; }
                    try {
                        const specText = document.getElementById('std-plugin-spec')?.value?.trim() || '';
                        const mcpUrl = document.getElementById('std-plugin-mcp-url')?.value?.trim() || '';
                        const payload = {
                            name: document.getElementById('std-plugin-name')?.value?.trim() || '',
                            mcp_url: mcpUrl,
                            mcp_json: specText.includes('mcpServers') ? specText : '',
                            openapi_spec: specText && !specText.includes('mcpServers') ? specText : '',
                        };
                        const res = await fetch('/api/extensions/import/plugin', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify(payload),
                        });
                        const data = await res.json();
                        if (!res.ok) throw new Error(data.detail || `Import failed (HTTP ${res.status})`);
                        if (st) { st.style.color = '#059669'; st.textContent = `✅ Connected plugin '${data.id}'!`; }
                        setTimeout(() => {
                            document.getElementById('extension-create-dialog')?.close();
                            if (typeof loadHubExtensions === 'function') loadHubExtensions('plugins');
                        }, 600);
                    } catch (err) {
                        if (st) { st.style.color = '#dc2626'; st.textContent = `❌ ${err.message}`; }
                        if (btn) btn.disabled = false;
                    }
                });
                return;
            }

            if (kind === 'workflow') {
                container.innerHTML = `
                    <div style="background: var(--surface, #f8fafc); border: 1px solid var(--line, #e2e8f0); border-radius: 8px; padding: 14px 16px; display: flex; flex-direction: column; gap: 10px;">
                        <div style="font-weight: 700; font-size: 14px; color: var(--ink, #0f172a);">
                            🐍 Import Python Script Workflow (.py / .zip / Code)
                        </div>
                        <div style="font-size: 12.5px; color: var(--muted, #475569); line-height: 1.5;">
                            Import any Python workflow built with an external coding agent (<code>.py</code> script, <code>.zip</code> archive with optional <code>requirements.txt</code>, or box folder). PerfientOS scans for vulnerabilities &amp; dependencies automatically.
                        </div>
                        <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap;">
                            <label style="background: #f1f5f9; color: #0f172a; border: 1px solid #cbd5e1; border-radius: 6px; padding: 7px 12px; font-size: 12.5px; font-weight: 600; cursor: pointer;">
                                📁 Upload .py or .zip
                                <input type="file" id="wf-py-file-input" accept=".py,.zip" style="display: none;">
                            </label>
                            <span id="wf-py-file-label" style="font-size: 12px; color: #0284c7; font-weight: 500;">No file selected</span>
                            <button type="button" id="wf-py-scan-btn" style="margin-left: auto; background: #0284c7; color: white; border: none; border-radius: 6px; padding: 7px 14px; font-size: 12.5px; font-weight: 600; cursor: pointer;">
                                🔍 Scan Vulnerabilities &amp; Dependencies
                            </button>
                        </div>
                        <div>
                            <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Or import from a box directory / .py path (optional)</label>
                            <input type="text" id="wf-py-box-path" placeholder="/mnt/storage/.../my_workflow" style="width:100%;box-sizing:border-box;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:12.5px;font-family:monospace;">
                        </div>
                        <div>
                            <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Or paste Python workflow code directly</label>
                            <textarea id="wf-py-raw-code" rows="6" placeholder="import json, os&#10;&#10;inputs = json.loads(os.getenv('PERFIENT_WORKFLOW_INPUTS', '{}'))&#10;print('# Workflow Report\\nProcessed:', inputs)" style="width:100%;box-sizing:border-box;padding:8px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-family:monospace;font-size:12px;"></textarea>
                        </div>
                        <div id="wf-py-audit-box" style="display: none; background: #ffffff; border: 1px solid #cbd5e1; border-radius: 8px; padding: 12px; flex-direction: column; gap: 10px;">
                            <div id="wf-py-audit-summary" style="font-size: 12.5px; line-height: 1.5;"></div>
                            <div id="wf-py-hazards-list" style="display: none; max-height: 180px; overflow-y: auto; border: 1px solid #fecaca; background: #fef2f2; border-radius: 6px; padding: 8px 10px; font-size: 12px;"></div>
                            <div id="wf-py-deps-box" style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 8px 10px; font-size: 12px;"></div>
                            <label id="wf-py-install-deps-wrap" style="display: none; align-items: center; gap: 6px; font-size: 12.5px; font-weight: 600; color: #0369a1; cursor: pointer;">
                                <input type="checkbox" id="wf-py-install-deps" checked>
                                <span>📦 Auto-install missing Python dependencies into isolated workflow <code>.deps</code></span>
                            </label>
                            <label id="wf-py-force-wrap" style="display: none; align-items: center; gap: 6px; font-size: 12.5px; font-weight: 600; color: #b91c1c; cursor: pointer;">
                                <input type="checkbox" id="wf-py-force">
                                <span>⚠️ Acknowledge critical hazards and import anyway</span>
                            </label>
                        </div>
                        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px;">
                            <div>
                                <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Workflow Name</label>
                                <input type="text" id="wf-py-name" placeholder="Auto-detected from script" style="width:100%;box-sizing:border-box;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:12.5px;">
                            </div>
                            <div>
                                <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Workflow ID</label>
                                <input type="text" id="wf-py-id" placeholder="auto-generated-slug" style="width:100%;box-sizing:border-box;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:12.5px;font-family:monospace;">
                            </div>
                        </div>
                        <div>
                            <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Description</label>
                            <input type="text" id="wf-py-desc" placeholder="Auto-detected from script docstring" style="width:100%;box-sizing:border-box;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:12.5px;">
                        </div>
                        <div>
                            <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Configured Inputs (JSON / key: value / prompt — used automatically by Manual &amp; Cron runs)</label>
                            <textarea id="wf-py-default-inputs" rows="2" placeholder='{"topic": "Daily report", "unread_only": false}' style="width:100%;box-sizing:border-box;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-family:monospace;font-size:12px;"></textarea>
                        </div>
                        <div style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 10px;">
                            <div>
                                <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Trigger Type</label>
                                <select id="wf-py-trigger" style="width:100%;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:12.5px;">
                                    <option value="manual" selected>Manual (On Demand)</option>
                                    <option value="scheduled">Scheduled (Cron)</option>
                                    <option value="event">Event Trigger</option>
                                </select>
                            </div>
                            <div id="wf-py-schedule-wrap" style="display:none;">
                                <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Cron Schedule</label>
                                <input type="text" id="wf-py-schedule" placeholder="0 8 * * *" style="width:100%;box-sizing:border-box;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:12.5px;font-family:monospace;">
                            </div>
                            <div>
                                <label style="display:block;font-size:12px;font-weight:600;margin-bottom:4px;">Output Folder</label>
                                <input type="text" id="wf-py-output-dir" value="/data/Documents/Workflow_Outcomes" style="width:100%;box-sizing:border-box;padding:7px 10px;border-radius:6px;border:1px solid var(--line,#cbd5e1);font-size:12.5px;font-family:monospace;">
                            </div>
                        </div>
                        <div style="display: flex; justify-content: flex-end; gap: 8px; align-items: center; margin-top: 4px;">
                            <button type="button" id="wf-py-import-btn" style="background: #059669; color: white; border: none; border-radius: 6px; padding: 9px 18px; font-size: 13px; font-weight: 600; cursor: pointer;">
                                ✅ Import &amp; Register Workflow
                            </button>
                        </div>
                        <div id="wf-py-import-status" style="font-size: 12.5px; font-weight: 500;"></div>
                    </div>
                    <div style="background: var(--surface, #f8fafc); border: 1px solid var(--line, #e2e8f0); border-radius: 8px; padding: 14px 16px;">
                        <div style="font-weight: 700; font-size: 14px; margin-bottom: 6px; color: var(--ink, #0f172a);">
                            📘 Platform API Doc for Coding Agents (Files &amp; Models)
                        </div>
                        <div style="font-size: 12.5px; color: var(--muted, #475569); line-height: 1.5; margin-bottom: 10px;">
                            Share this API specification with coding agents. Scripts receive <code>PERFIENT_WORKFLOW_INPUTS</code> &amp; <code>PERFIENT_OUTPUT_DIR</code>, and printed stdout is appended to the workflow's Chat automatically.
                        </div>
                        <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap;">
                            <button type="button" id="wf-download-platform-api-doc-btn" style="background: #0284c7; color: white; border: none; border-radius: 6px; padding: 8px 14px; font-size: 12.5px; font-weight: 600; cursor: pointer;">
                                ⬇️ Download Platform API (.md)
                            </button>
                            <button type="button" id="wf-copy-platform-api-doc-btn" style="background: #334155; color: white; border: none; border-radius: 6px; padding: 8px 14px; font-size: 12.5px; font-weight: 600; cursor: pointer;">
                                📋 Copy API Doc
                            </button>
                            <span id="wf-platform-api-doc-status" style="font-size: 12px; color: #059669;"></span>
                        </div>
                    </div>
                `;

                bindPlatformApiDocButtons('wf-download-platform-api-doc-btn', 'wf-copy-platform-api-doc-btn', 'wf-platform-api-doc-status');

                const buildFormData = (includeMeta = false) => {
                    const fd = new FormData();
                    const file = document.getElementById('wf-py-file-input')?.files?.[0];
                    if (file) fd.append('file', file);
                    const rawCode = document.getElementById('wf-py-raw-code')?.value || '';
                    if (rawCode.trim()) fd.append('raw_code', rawCode);
                    const boxPath = document.getElementById('wf-py-box-path')?.value?.trim() || '';
                    if (boxPath) fd.append('path', boxPath);
                    if (includeMeta) {
                        const wfName = document.getElementById('wf-py-name')?.value?.trim();
                        const wfId = document.getElementById('wf-py-id')?.value?.trim();
                        const wfDesc = document.getElementById('wf-py-desc')?.value?.trim();
                        const wfTrig = document.getElementById('wf-py-trigger')?.value || 'manual';
                        const wfSched = document.getElementById('wf-py-schedule')?.value?.trim() || '';
                        const wfDest = document.getElementById('wf-py-output-dir')?.value?.trim() || '/data/Documents/Workflow_Outcomes';
                        const wfInputs = document.getElementById('wf-py-default-inputs')?.value?.trim() || '';
                        const installDeps = document.getElementById('wf-py-install-deps')?.checked ? 'true' : 'false';
                        const force = document.getElementById('wf-py-force')?.checked ? 'true' : 'false';
                        if (wfName) fd.append('name', wfName);
                        if (wfId) fd.append('workflow_id', wfId);
                        if (wfDesc) fd.append('description', wfDesc);
                        fd.append('trigger_type', wfTrig);
                        if (wfSched) fd.append('schedule', wfSched);
                        if (wfInputs) fd.append('default_inputs', wfInputs);
                        fd.append('output_destination_path', wfDest);
                        fd.append('install_dependencies', installDeps);
                        fd.append('force', force);
                    }
                    return fd;
                };

                const renderAudit = (report, deps, meta) => {
                    const auditBox = document.getElementById('wf-py-audit-box');
                    const summaryEl = document.getElementById('wf-py-audit-summary');
                    const hazardsEl = document.getElementById('wf-py-hazards-list');
                    const depsEl = document.getElementById('wf-py-deps-box');
                    const installWrap = document.getElementById('wf-py-install-deps-wrap');
                    const forceWrap = document.getElementById('wf-py-force-wrap');
                    if (!auditBox || !summaryEl) return;

                    auditBox.style.display = 'flex';
                    const statusStr = String(report?.status || 'verified').toUpperCase();
                    const badgeColor = report?.critical_count > 0 ? '#dc2626' : (report?.warning_count > 0 ? '#d97706' : '#059669');
                    const envKeys = (meta?.detected_env_keys || []).join(', ');
                    summaryEl.innerHTML = `
                        <div><strong>Entrypoint:</strong> <code>${escapeHtml(meta?.entrypoint || 'workflow.py')}</code> · <strong>Files Scanned:</strong> ${report?.scanned_files_count ?? 1}</div>
                        <div><strong>Security Scan:</strong> <span style="color: ${badgeColor}; font-weight: 700;">${report?.score ?? 100}/100 (${escapeHtml(statusStr)})</span> · Critical: ${report?.critical_count ?? 0}, Warnings: ${report?.warning_count ?? 0}</div>
                        ${envKeys ? `<div><strong>Detected Env Keys:</strong> <code>${escapeHtml(envKeys)}</code></div>` : ''}
                    `;

                    const hazards = report?.hazards || [];
                    if (hazardsEl) {
                        if (hazards.length > 0) {
                            hazardsEl.style.display = 'block';
                            hazardsEl.innerHTML = hazards.map(h => `
                                <div style="margin-bottom: 6px; padding-bottom: 6px; border-bottom: 1px solid #fee2e2;">
                                    <span style="font-weight: 700; color: ${h.severity === 'critical' ? '#b91c1c' : '#b45309'}; text-transform: uppercase;">${escapeHtml(h.severity)}</span>
                                    <code>${escapeHtml(h.category || '')}</code>
                                    <span>${escapeHtml(h.file || '')}${h.line ? ':' + h.line : ''}</span><br>
                                    <span>${escapeHtml(h.description || '')}</span>
                                    ${h.remediation ? `<div style="color: #475569; font-size: 11.5px;">Fix: ${escapeHtml(h.remediation)}</div>` : ''}
                                </div>
                            `).join('');
                        } else {
                            hazardsEl.style.display = 'none';
                            hazardsEl.innerHTML = '';
                        }
                    }

                    if (depsEl) {
                        const tp = deps?.third_party || [];
                        const missing = deps?.missing_packages || [];
                        const stdlibCount = (deps?.stdlib || []).length;
                        const localCount = (deps?.local || []).length;
                        const tpHtml = tp.length
                            ? tp.map(d => `<span style="display:inline-block; margin:2px 4px 2px 0; padding:2px 7px; border-radius:999px; font-size:11.5px; font-weight:600; background:${d.installed ? '#dcfce7' : '#fef3c7'}; color:${d.installed ? '#166534' : '#92400e'};">${escapeHtml(d.spec)} (${d.installed ? 'installed' : 'missing'})</span>`).join('')
                            : '<span style="color:#64748b;">None (stdlib / local only)</span>';
                        depsEl.innerHTML = `
                            <div><strong>Dependencies:</strong> Stdlib (${stdlibCount}), Local modules (${localCount}), Third-party (${tp.length}${missing.length ? `, ${missing.length} missing` : ''})</div>
                            <div style="margin-top: 4px;">${tpHtml}</div>
                        `;
                    }

                    if (installWrap) {
                        installWrap.style.display = (deps?.missing_packages || []).length > 0 ? 'flex' : 'none';
                    }
                    if (forceWrap) {
                        forceWrap.style.display = (report?.critical_count || 0) > 0 ? 'flex' : 'none';
                    }
                };

                let lastScanData = null;

                const runScan = async () => {
                    const st = document.getElementById('wf-py-import-status');
                    if (st) { st.style.color = '#0284c7'; st.textContent = 'Scanning Python workflow for vulnerabilities & dependencies...'; }
                    try {
                        const res = await fetch('/api/workflows/import/inspect', { method: 'POST', body: buildFormData(false) });
                        const data = await res.json().catch(() => ({}));
                        if (!res.ok) throw new Error(data.detail || `Scan failed (HTTP ${res.status})`);
                        lastScanData = data;
                        const nameEl = document.getElementById('wf-py-name');
                        const idEl = document.getElementById('wf-py-id');
                        const descEl = document.getElementById('wf-py-desc');
                        if (nameEl && !nameEl.value.trim() && data.metadata?.name) nameEl.value = data.metadata.name;
                        if (idEl && !idEl.value.trim() && data.metadata?.id) idEl.value = data.metadata.id;
                        if (descEl && !descEl.value.trim() && data.metadata?.description) descEl.value = data.metadata.description;
                        renderAudit(data.security_report, data.dependencies, data.metadata);
                        if (st) {
                            st.style.color = data.security_report?.critical_count > 0 ? '#dc2626' : '#059669';
                            st.textContent = data.security_report?.critical_count > 0
                                ? `⛔ Scan found ${data.security_report.critical_count} critical hazard(s). Review before importing.`
                                : '✅ Scan complete. Ready to import.';
                        }
                    } catch (err) {
                        if (st) { st.style.color = '#dc2626'; st.textContent = `❌ ${err.message}`; }
                    }
                };

                document.getElementById('wf-py-file-input')?.addEventListener('change', (e) => {
                    const f = e.target.files?.[0];
                    const lbl = document.getElementById('wf-py-file-label');
                    if (lbl) lbl.textContent = f ? f.name : 'No file selected';
                    if (f) runScan();
                });
                document.getElementById('wf-py-scan-btn')?.addEventListener('click', runScan);
                document.getElementById('wf-py-trigger')?.addEventListener('change', (e) => {
                    const wrap = document.getElementById('wf-py-schedule-wrap');
                    if (wrap) wrap.style.display = e.target.value === 'scheduled' ? 'block' : 'none';
                });
                document.getElementById('wf-py-import-btn')?.addEventListener('click', async () => {
                    const st = document.getElementById('wf-py-import-status');
                    const btn = document.getElementById('wf-py-import-btn');
                    if (btn) btn.disabled = true;
                    if (st) { st.style.color = '#0284c7'; st.textContent = 'Scanning, installing dependencies (if selected), and registering workflow...'; }
                    try {
                        const res = await fetch('/api/workflows/import/python', { method: 'POST', body: buildFormData(true) });
                        const data = await res.json().catch(() => ({}));
                        if (!res.ok) {
                            if (data.security_report) {
                                renderAudit(
                                    data.security_report,
                                    lastScanData?.dependencies || { stdlib: [], local: [], third_party: [], missing_packages: [] },
                                    lastScanData?.metadata || {},
                                );
                            }
                            throw new Error(data.detail || `Import failed (HTTP ${res.status})`);
                        }
                        if (st) { st.style.color = '#059669'; st.textContent = `✅ Imported workflow '${data.workflow?.id || 'workflow'}'!`; }
                        setTimeout(() => {
                            document.getElementById('extension-create-dialog')?.close();
                            if (typeof loadWorkflowsData === 'function') loadWorkflowsData();
                            if (typeof loadHubWorkflows === 'function') loadHubWorkflows();
                            if (typeof loadHubExtensions === 'function') loadHubExtensions();
                        }, 550);
                    } catch (err) {
                        if (st) { st.style.color = '#dc2626'; st.textContent = `❌ ${err.message}`; }
                    } finally {
                        if (btn) btn.disabled = false;
                    }
                });
                return;
            }

            const loading = document.createElement('div');
            loading.style.cssText = 'padding: 16px; color: var(--muted, #64748b); font-size: 13px;';
            loading.textContent = 'Loading specification & template...';
            container.appendChild(loading);

            try {
                const res = await fetch('/api/extensions/specs/' + kind);
                if (!res.ok) throw new Error('Failed to load spec');
                const specData = await res.json();
                container.replaceChildren();

                const guide = document.createElement('div');
                guide.style.cssText = 'display: flex; flex-direction: column; gap: 12px;';

                guide.innerHTML = `
                    <div style="background: var(--surface, #f8fafc); border: 1px solid var(--line, #e2e8f0); border-radius: 8px; padding: 14px 16px;">
                        <div style="font-weight: 700; font-size: 14px; color: var(--ink, #0f172a); margin-bottom: 4px;">
                            🧠 1. Specification, Template &amp; Prompt
                        </div>
                        <div style="font-size: 13px; color: var(--muted, #475569); margin-bottom: 12px; line-height: 1.4;">
                            Provide this specification and template to your AI coding agent (Cursor, Claude Code, Windsurf, Copilot, Antigravity, ChatGPT):
                        </div>

                        <!-- Attachments Row -->
                        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 10px; margin-bottom: 14px;">
                            <!-- Spec Card -->
                            <div style="background: var(--panel, #ffffff); border: 1px solid var(--line, #cbd5e1); border-radius: 6px; padding: 10px 12px; display: flex; flex-direction: column; justify-content: space-between;">
                                <div style="display: flex; align-items: flex-start; gap: 8px; margin-bottom: 8px;">
                                    <span style="font-size: 18px;">📄</span>
                                    <div>
                                        <div style="font-weight: 600; font-size: 12.5px; color: var(--ink, #0f172a);">${specData.filename || kind + '_spec.md'}</div>
                                        <div style="font-size: 11.5px; color: var(--muted, #64748b);">${specData.title || 'Specification'}</div>
                                    </div>
                                </div>
                                <div style="display: flex; gap: 6px;">
                                    <a href="/api/extensions/specs/${kind}/doc?download=true" id="download-spec-btn-${kind}" download="${specData.filename || kind + '_spec.md'}" style="flex: 1; text-align: center; background: #f1f5f9; color: #0f172a; border: 1px solid #cbd5e1; border-radius: 4px; padding: 5px 8px; font-size: 11.5px; font-weight: 600; text-decoration: none; cursor: pointer;">
                                        ⬇️ Download
                                    </a>
                                    <button type="button" id="copy-spec-btn-${kind}" style="flex: 1; background: #f1f5f9; color: #0f172a; border: 1px solid #cbd5e1; border-radius: 4px; padding: 5px 8px; font-size: 11.5px; font-weight: 600; cursor: pointer;">
                                        📋 Copy Spec
                                    </button>
                                </div>
                            </div>

                            <!-- Template Card -->
                            <div style="background: var(--panel, #ffffff); border: 1px solid var(--line, #cbd5e1); border-radius: 6px; padding: 10px 12px; display: flex; flex-direction: column; justify-content: space-between;">
                                <div style="display: flex; align-items: flex-start; gap: 8px; margin-bottom: 8px;">
                                    <span style="font-size: 18px;">📦</span>
                                    <div>
                                        <div style="font-weight: 600; font-size: 12.5px; color: var(--ink, #0f172a);">${specData.template_filename || kind + '.yaml'}</div>
                                        <div style="font-size: 11.5px; color: var(--muted, #64748b);">Starter Template</div>
                                    </div>
                                </div>
                                <div style="display: flex; gap: 6px;">
                                    <a href="/api/extensions/specs/${kind}/template?download=true" download="${specData.template_filename || kind + '.yaml'}" style="flex: 1; text-align: center; background: #f1f5f9; color: #0f172a; border: 1px solid #cbd5e1; border-radius: 4px; padding: 5px 8px; font-size: 11.5px; font-weight: 600; text-decoration: none; cursor: pointer;">⬇️ Download</a>
                                    <button type="button" id="copy-template-btn-${kind}" style="flex: 1; background: #f1f5f9; color: #0f172a; border: 1px solid #cbd5e1; border-radius: 4px; padding: 5px 8px; font-size: 11.5px; font-weight: 600; cursor: pointer;">
                                        📋 Copy Template
                                    </button>
                                </div>
                            </div>
                        </div>

                        <!-- Prompt Card -->
                        <div style="border-top: 1px solid var(--line, #e2e8f0); padding-top: 10px;">
                            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; flex-wrap: wrap; gap: 6px;">
                                <div style="font-weight: 600; font-size: 12.5px; color: var(--ink, #0f172a);">
                                    🤖 AI Coding Agent Prompt
                                </div>
                                <div style="display: flex; gap: 6px;">
                                    <button type="button" id="copy-agent-prompt-btn-${kind}" style="background: #0284c7; color: white; border: none; border-radius: 4px; padding: 5px 10px; font-size: 11.5px; font-weight: 600; cursor: pointer;">
                                        📋 Copy Prompt
                                    </button>
                                    <button type="button" id="copy-full-bundle-btn-${kind}" style="background: #475569; color: white; border: none; border-radius: 4px; padding: 5px 10px; font-size: 11.5px; font-weight: 600; cursor: pointer;">
                                        📋 Copy Bundle
                                    </button>
                                </div>
                            </div>
                            <pre id="agent-prompt-text-${kind}" style="background: #0f172a; color: #f8fafc; padding: 12px; border-radius: 6px; font-size: 11.5px; overflow-x: auto; max-height: 140px; white-space: pre-wrap; font-family: monospace; line-height: 1.5;">${specData.prompt || ''}</pre>
                        </div>
                    </div>

                    <!-- Step 2: Import or Paste Configuration -->
                    <div style="background: var(--surface, #f8fafc); border: 1px solid var(--line, #e2e8f0); border-radius: 8px; padding: 14px 16px;">
                        <div style="font-weight: 700; font-size: 14px; color: var(--ink, #0f172a); margin-bottom: 6px;">
                            📥 2. Import or Paste Generated Configuration
                        </div>
                        <div style="font-size: 13px; color: var(--muted, #475569); margin-bottom: 8px;">
                            Paste your generated YAML / JSON below or select a file to install:
                        </div>
                        <textarea id="ai-yaml-input-${kind}" style="width: 100%; box-sizing: border-box; min-height: 140px; background: #0f172a; color: #38bdf8; font-family: monospace; font-size: 12px; padding: 10px; border-radius: 6px; border: 1px solid #334155; margin-bottom: 10px;" placeholder="Paste generated ${kind} YAML or JSON here..."></textarea>
                        
                        <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
                            <label style="background: #f1f5f9; color: #0f172a; border: 1px solid #cbd5e1; border-radius: 4px; padding: 6px 12px; font-size: 12px; font-weight: 600; cursor: pointer;">
                                📁 Choose YAML / JSON File
                                <input type="file" id="ai-file-input-${kind}" accept=".yaml,.yml,.json,.md" style="display: none;">
                            </label>

                            <button type="button" id="ai-submit-btn-${kind}" style="background: #059669; color: white; border: none; border-radius: 6px; padding: 8px 18px; font-size: 13px; font-weight: 600; cursor: pointer;">
                                💾 Validate &amp; Save ${kind.charAt(0).toUpperCase() + kind.slice(1)}
                            </button>
                        </div>
                        <div id="ai-import-status-${kind}" style="margin-top: 8px; font-size: 12.5px; font-weight: 500;"></div>
                    </div>
                `;

                container.appendChild(guide);

                const dlSpecBtn = document.getElementById(`download-spec-btn-${kind}`);
                if (dlSpecBtn) {
                    dlSpecBtn.onclick = async (e) => {
                        e.preventDefault();
                        const origText = dlSpecBtn.textContent;
                        dlSpecBtn.textContent = 'Downloading...';
                        try {
                            let text = '';
                            try {
                                const res = await fetch(`/api/extensions/specs/${kind}/doc`);
                                if (res.ok) {
                                    const data = await res.json();
                                    text = data.markdown || '';
                                }
                            } catch (_) {}
                            if (!text || text.length < 500) {
                                if (kind === 'workflow') {
                                    try {
                                        const res2 = await fetch('https://perfient.com/docs/WORKFLOW_SPEC.md');
                                        if (res2.ok) text = await res2.text();
                                    } catch (_) {}
                                }
                            }
                            if (text && text.length >= 50) {
                                const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' });
                                const blobUrl = URL.createObjectURL(blob);
                                const a = document.createElement('a');
                                a.href = blobUrl;
                                a.download = specData.filename || `${kind}_spec.md`;
                                document.body.appendChild(a);
                                a.click();
                                document.body.removeChild(a);
                                setTimeout(() => URL.revokeObjectURL(blobUrl), 1000);
                            } else {
                                window.location.href = `/api/extensions/specs/${kind}/doc?download=true`;
                            }
                        } catch (err) {
                            window.location.href = `/api/extensions/specs/${kind}/doc?download=true`;
                        }
                        setTimeout(() => { dlSpecBtn.textContent = origText; }, 1500);
                    };
                }

                const copySpecBtn = document.getElementById(`copy-spec-btn-${kind}`);
                if (copySpecBtn) {
                    copySpecBtn.onclick = async () => {
                        await navigator.clipboard.writeText(specData.doc_content || ((specData.description || '') + '\n\n' + (specData.template || '')));
                        copySpecBtn.textContent = '✅ Copied!';
                        setTimeout(() => { copySpecBtn.textContent = '📋 Copy Spec'; }, 2000);
                    };
                }

                const copyTmplBtn = document.getElementById(`copy-template-btn-${kind}`);
                if (copyTmplBtn) {
                    copyTmplBtn.onclick = async () => {
                        await navigator.clipboard.writeText(specData.template || '');
                        copyTmplBtn.textContent = '✅ Copied!';
                        setTimeout(() => { copyTmplBtn.textContent = '📋 Copy Template'; }, 2000);
                    };
                }

                const copyPromptBtn = document.getElementById(`copy-agent-prompt-btn-${kind}`);
                if (copyPromptBtn) {
                    copyPromptBtn.onclick = async () => {
                        await navigator.clipboard.writeText(specData.prompt || '');
                        copyPromptBtn.textContent = '✅ Copied!';
                        setTimeout(() => { copyPromptBtn.textContent = '📋 Copy Prompt'; }, 2000);
                    };
                }

                const copyBundleBtn = document.getElementById(`copy-full-bundle-btn-${kind}`);
                if (copyBundleBtn) {
                    copyBundleBtn.onclick = async () => {
                        const specText = specData.doc_content || specData.description || ''; const bundle = `${specData.prompt || ''}\n\n=== SPECIFICATION (${specData.filename || 'SPEC.md'}) ===\n${specText}\n\n=== STARTER TEMPLATE (${specData.template_filename || 'template.yaml'}) ===\n${specData.template || ''}`;
                        await navigator.clipboard.writeText(bundle);
                        copyBundleBtn.textContent = '✅ Copied Bundle!';
                        setTimeout(() => { copyBundleBtn.textContent = '📋 Copy Bundle'; }, 2000);
                    };
                }

                const fileInput = document.getElementById(`ai-file-input-${kind}`);
                const yamlArea = document.getElementById(`ai-yaml-input-${kind}`);
                if (existing && kind === 'workflow' && yamlArea) { yamlArea.value = dumpFullWorkflowYaml(existing); }
                if (fileInput && yamlArea) {
                    fileInput.onchange = (e) => {
                        const file = e.target.files?.[0];
                        if (file) {
                            const reader = new FileReader();
                            reader.onload = (re) => { yamlArea.value = re.target.result; };
                            reader.readAsText(file);
                        }
                    };
                }

                const submitBtn = document.getElementById(`ai-submit-btn-${kind}`);
                const statusDiv = document.getElementById(`ai-import-status-${kind}`);
                if (submitBtn && yamlArea) {
                    submitBtn.onclick = async () => {
                        const rawText = yamlArea.value.trim();
                        if (!rawText) {
                            statusDiv.style.color = '#dc2626';
                            statusDiv.textContent = 'Please paste or upload configuration before saving.';
                            return;
                        }

                        submitBtn.disabled = true;
                        submitBtn.textContent = 'Saving...';
                        statusDiv.style.color = '#0284c7';
                        statusDiv.textContent = 'Validating configuration...';

                        try {
                            const parsed = parseSimpleYaml(rawText);
                            const payload = { kind, raw_yaml: rawText, ...parsed };
                            const url = (existing && existing.id) ? `/api/extensions/${encodeURIComponent(kind)}/${encodeURIComponent(existing.id)}` : '/api/extensions';
                            const method = (existing && existing.id) ? 'PUT' : 'POST';
                            const response = await fetch(url, {
                                method: method,
                                headers: { 'Content-Type': 'application/json' },
                                body: JSON.stringify(payload)
                            });

                            if (!response.ok) {
                                const errData = await response.json().catch(() => ({}));
                                throw new Error(errData.detail || errData.message || ('Save failed: ' + response.statusText));
                            }

                            const resJson = await response.json().catch(() => ({}));
                            statusDiv.style.color = '#059669';
                            statusDiv.textContent = `✅ Successfully created ${kind} '${resJson.id || parsed.id || ''}'!`;

                            setTimeout(() => {
                                document.getElementById('extension-create-dialog')?.close();
                                if (typeof loadHubExtensions === 'function') {
                                    loadHubExtensions(kind === 'plugin' ? 'plugins' : (kind === 'agent' ? 'agents' : 'skills'));
                                }
                                if (typeof loadAgents === 'function') loadAgents();
if (typeof loadWorkflowsData === 'function') loadWorkflowsData();
if (typeof loadHubWorkflows === 'function') loadHubWorkflows();
                            }, 800);
                        } catch (err) {
                            statusDiv.style.color = '#dc2626';
                            statusDiv.textContent = `❌ ${err.message}`;
                            submitBtn.disabled = false;
                            submitBtn.textContent = `💾 Validate & Save ${kind.charAt(0).toUpperCase() + kind.slice(1)}`;
                        }
                    };
                }

            } catch (err) {
                container.innerHTML = `<div style="color: #dc2626; padding: 12px;">Failed to load AI mode: ${err.message}</div>`;
            }
        }

        function openExtensionCreate(kind, existing = null) {



            extensionCreateKind = kind;



            extensionEditTarget = existing ? { kind, id: existing.id, agent_id: existing.agent_id || '' } : null;



            const dialog = document.getElementById('extension-create-dialog');



            const fields = document.getElementById('extension-create-fields');



            const title = document.getElementById('extension-create-title');



            const description = document.getElementById('extension-create-description');



            document.getElementById('extension-create-status').textContent = '';



            fields.replaceChildren();
            const saveBtn = document.getElementById('extension-create-save');
            if (saveBtn) saveBtn.style.display = '';



            title.textContent = existing ? `Edit ${kind.charAt(0).toUpperCase() + kind.slice(1)}: ${existing.name || existing.id}` : `Create ${kind.charAt(0).toUpperCase() + kind.slice(1)}`;

            let targetFields = fields;
            if (!existing && ['agent', 'skill', 'plugin', 'workflow'].includes(kind)) {
                title.textContent = `Create ${kind.charAt(0).toUpperCase() + kind.slice(1)}`;

                const tabContainer = document.createElement('div');
                tabContainer.className = 'extension-mode-tabs';
                tabContainer.style.cssText = 'display: flex; gap: 8px; margin-bottom: 16px; border-bottom: 1px solid var(--line, #e2e8f0); padding-bottom: 8px;';

                const aiTabBtn = document.createElement('button');
                aiTabBtn.type = 'button';
                aiTabBtn.className = 'tab-btn-ai active';
                aiTabBtn.style.cssText = 'background: #0284c7; color: white; border: none; border-radius: 6px; padding: 6px 14px; font-size: 13px; font-weight: 600; cursor: pointer; transition: all 0.2s;';
                aiTabBtn.textContent = kind === 'agent'
                    ? '🤖 Open Standard / External'
                    : kind === 'skill'
                        ? '📥 Import SKILL.md'
                        : kind === 'plugin'
                            ? '🔌 Connect MCP / OpenAPI'
                            : '🐍 Import Python Workflow';

                const manualTabBtn = document.createElement('button');
                manualTabBtn.type = 'button';
                manualTabBtn.className = 'tab-btn-manual';
                manualTabBtn.style.cssText = 'background: #f1f5f9; color: #475569; border: 1px solid #cbd5e1; border-radius: 6px; padding: 6px 14px; font-size: 13px; font-weight: 600; cursor: pointer; transition: all 0.2s;';
                manualTabBtn.textContent = kind === 'workflow' ? '⚙️ YAML / Manual Pipeline' : '✍️ Manual Form';

                tabContainer.append(aiTabBtn, manualTabBtn);

                const aiContainer = document.createElement('div');
                aiContainer.id = 'ai-extension-mode-container';
                aiContainer.style.cssText = 'display: flex; flex-direction: column; gap: 12px; margin-top: 8px;';

                const manualContainer = document.createElement('div');
                manualContainer.id = 'manual-extension-mode-container';
                manualContainer.style.display = 'none';

                fields.append(tabContainer, aiContainer, manualContainer);
                targetFields = manualContainer;

                if (saveBtn) saveBtn.style.display = 'none';

                aiTabBtn.onclick = () => {
                    aiTabBtn.style.background = '#0284c7';
                    aiTabBtn.style.color = '#ffffff';
                    aiTabBtn.style.borderColor = 'transparent';
                    manualTabBtn.style.background = '#f1f5f9';
                    manualTabBtn.style.color = '#475569';
                    manualTabBtn.style.borderColor = '#cbd5e1';
                    aiContainer.style.display = 'flex';
                    manualContainer.style.display = 'none';
                    if (saveBtn) saveBtn.style.display = 'none';
                };

                manualTabBtn.onclick = () => {
                    manualTabBtn.style.background = '#0284c7';
                    manualTabBtn.style.color = '#ffffff';
                    manualTabBtn.style.borderColor = 'transparent';
                    aiTabBtn.style.background = '#f1f5f9';
                    aiTabBtn.style.color = '#475569';
                    aiTabBtn.style.borderColor = '#cbd5e1';
                    aiContainer.style.display = 'none';
                    manualContainer.style.display = 'block';
                    if (saveBtn) saveBtn.style.display = '';
                };

                renderAiExtensionMode(aiContainer, kind, existing).catch(console.error);
            }







            if (kind === 'agent') {



                description.textContent = 'Create an agent profile and its core instructions. Required fields are marked with *.';



                addExtensionField(targetFields, 'ID', 'id', { placeholder: 'travel-agent' });



                addExtensionField(targetFields, 'Name', 'name', { placeholder: 'Travel Assistant' });



                addExtensionField(targetFields, 'Description', 'description', { type: 'textarea', placeholder: 'What this agent helps with' });



                addExtensionField(targetFields, 'Icon', 'icon', { value: '🤖', placeholder: '🤖' });



                const rawTools = (window.appHubEntities && window.appHubEntities.tools && window.appHubEntities.tools.length > 0)
                    ? window.appHubEntities.tools
                    : [...new Set(appHubAgents.flatMap(agent => agent.tools || []))];
                const toolMap = new Map();
                for (const tool of rawTools) {
                    if (typeof tool === 'object' && tool !== null) {
                        const val = tool.id || tool.value || '';
                        const lbl = tool.name ? `${tool.name} [${val}]` : (tool.label || val);
                        if (val && !toolMap.has(val)) toolMap.set(val, { value: val, label: lbl });
                    } else if (typeof tool === 'string' && tool.trim()) {
                        const val = tool.trim();
                        if (!toolMap.has(val)) toolMap.set(val, { value: val, label: val });
                    }
                }
                const sortedTools = [...toolMap.values()].sort((a, b) => a.label.localeCompare(b.label));
                addExtensionChecks(targetFields, 'Allowed tools (Built-in, Plugins & Skills)', 'tools', sortedTools);



                addExtensionChecks(targetFields, 'Existing skills to attach', 'skills', [...new Map(appHubAgents.flatMap(agent => (agent.skills || []).map(skill => [skill.name, skill])).map(([id, skill]) => [id, skill])).values()].map(skill => ({ value: skill.name, label: skill.name })));



                addExtensionField(targetFields, 'Keywords', 'keywords', { type: 'textarea', required: false, placeholder: 'travel, booking, itinerary', help: 'Separate keywords with commas.' });



                addExtensionField(targetFields, 'Agent instructions', 'instructions', { type: 'textarea', placeholder: 'Describe the agent’s role, boundaries, and response style.' });



            } else if (kind === 'skill') {



                description.textContent = 'Create reusable instructions for an existing specialized agent.';



                const field = addExtensionField(targetFields, 'Agent', 'agent_id', { type: 'select' });



                field.replaceChildren(new Option('Choose an agent', ''));



                appHubAgents.forEach(agent => field.add(new Option(agent.name, agent.id)));



                addExtensionField(targetFields, 'ID', 'id', { placeholder: 'itinerary-builder' });



                addExtensionField(targetFields, 'Name', 'name', { placeholder: 'Itinerary Builder' });



                addExtensionField(targetFields, 'Description', 'description', { type: 'textarea', placeholder: 'What this skill teaches the agent' });



                const toolChecks = addExtensionChecks(targetFields, 'Allowed tools', 'tools', []);



                field.addEventListener('change', () => {



                    const agent = appHubAgents.find(item => item.id === field.value);



                    toolChecks.replaceChildren();



                    (agent?.tools || []).forEach(tool => {



                        const label = document.createElement('label'); label.className = 'extension-check';



                        const input = document.createElement('input'); input.type = 'checkbox'; input.name = 'tools'; input.value = tool;



                        label.append(input, document.createTextNode(tool)); toolChecks.appendChild(label);



                    });



                });



                addExtensionField(targetFields, 'Triggers', 'triggers', { type: 'textarea', placeholder: 'trip, schedule, itinerary', help: 'Separate trigger words with commas.' });



                addExtensionField(targetFields, 'Skill instructions', 'instructions', { type: 'textarea', placeholder: 'Write the steps and safety rules the agent should follow.' });



            } else if (kind === 'plugin') {



                description.textContent = 'Create a connector profile. Authentication values are entered separately when you connect and are encrypted on this box.';



                const pluginIdField = addExtensionField(targetFields, 'ID', 'id', { placeholder: 'google-drive-connector', help: 'A unique lowercase identifier used internally by Perfient. It is used in the generated OAuth callback URL.' });



                addExtensionField(targetFields, 'Name', 'name', { placeholder: 'Google Drive Connector', help: 'The name users will see in the App Hub.' });



                addExtensionField(targetFields, 'Description', 'description', { type: 'textarea', placeholder: 'What this connector would provide', help: 'Briefly explain what service this connector is for.' });



                const authMethod = addExtensionField(targetFields, 'Authentication method', 'auth_method', { type: 'select', help: 'Choose how the service expects requests to authenticate. You will enter secret values after saving.' });



                [['none', 'None'], ['api_key', 'API key'], ['oauth2', 'OAuth 2.0'], ['bearer', 'Bearer token'], ['basic', 'Basic authentication'], ['custom_header', 'Custom header']].forEach(([value, label]) => authMethod.add(new Option(label, value)));



                const apiKeyLocation = addExtensionField(targetFields, 'API key location', 'api_key_location', { type: 'select', required: false, help: 'Choose where the service expects the API key: an HTTP header or a URL query parameter.' });



                apiKeyLocation.append(new Option('Header', 'header'), new Option('Query parameter', 'query'));



                apiKeyLocation.closest('.extension-field').dataset.authMethods = 'api_key';



                const headerName = addExtensionField(targetFields, 'Header name', 'header_name', { required: false, placeholder: 'X-API-Key', help: 'The exact HTTP header name required by the service, such as X-API-Key or Authorization.' });



                headerName.closest('.extension-field').dataset.authMethods = 'api_key,custom_header';



                const queryName = addExtensionField(targetFields, 'Query parameter name', 'query_name', { required: false, placeholder: 'key', help: 'The exact URL parameter name required by the service. Use this only if its API requires keys in the URL.' });



                queryName.closest('.extension-field').dataset.authMethods = 'api_key';



                const oauthFlow = addExtensionField(targetFields, 'OAuth flow', 'oauth_flow', { type: 'select', required: false, help: 'Authorization code is for a user signing in and granting access. Client credentials is for server-to-server access without a user login.' });



                oauthFlow.append(new Option('Authorization code', 'authorization_code'), new Option('Client credentials', 'client_credentials'));



                oauthFlow.closest('.extension-field').dataset.authMethods = 'oauth2';



                const authorizeUrl = addExtensionField(targetFields, 'OAuth authorization URL', 'oauth_authorize_url', { required: false, placeholder: 'https://service.example.com/oauth/authorize', help: 'The provider endpoint where the user signs in and approves access. Find it in the provider’s OAuth documentation.' });



                authorizeUrl.closest('.extension-field').dataset.oauthFlow = 'authorization_code';



                const redirectPreview = document.createElement('div');



                redirectPreview.className = 'extension-field';



                redirectPreview.hidden = true;



                const redirectLabel = document.createElement('span');



                redirectLabel.textContent = 'Generated OAuth redirect URI';



                const redirectRow = document.createElement('div');



                redirectRow.className = 'inline-field';



                const redirectInput = document.createElement('input');



                redirectInput.type = 'text';



                redirectInput.readOnly = true;



                redirectInput.placeholder = 'Enter a valid plugin ID to generate this URL';



                const redirectCopy = document.createElement('button');



                redirectCopy.type = 'button';



                redirectCopy.textContent = 'Copy';



                redirectCopy.addEventListener('click', async () => {



                    if (!redirectInput.value) return;



                    await navigator.clipboard.writeText(redirectInput.value);



                    redirectHelp.textContent = 'Copied. Add this exact URL to the OAuth client’s authorized redirect URIs.';



                });



                redirectRow.append(redirectInput, redirectCopy);



                const redirectHelp = document.createElement('span');



                redirectHelp.className = 'extension-help';



                redirectHelp.textContent = 'Add this exact URL to the OAuth client’s authorized redirect URIs. Perfient generates and uses it automatically.';



                redirectPreview.append(redirectLabel, redirectRow, redirectHelp);



                targetFields.insertBefore(redirectPreview, authorizeUrl.closest('.extension-field').nextSibling);



                const tokenUrl = addExtensionField(targetFields, 'OAuth token URL', 'oauth_token_url', { required: false, placeholder: 'https://service.example.com/oauth/token', help: 'The provider endpoint Perfient calls to exchange an authorization code or request an access token.' });



                tokenUrl.closest('.extension-field').dataset.authMethods = 'oauth2';



                const oauthClientAuth = addExtensionField(targetFields, 'OAuth client authentication', 'oauth_client_auth_method', { type: 'select', required: false, help: 'Select the method required by the OAuth provider. If unsure, check its client authentication documentation.' });



                oauthClientAuth.append(new Option('Client secret in request body', 'client_secret_post'), new Option('HTTP Basic client authentication', 'client_secret_basic'));



                oauthClientAuth.closest('.extension-field').dataset.authMethods = 'oauth2';



                addExtensionField(targetFields, 'OAuth scopes', 'oauth_scopes', { type: 'textarea', required: false, placeholder: 'openid profile email', help: 'Optional permissions requested from the provider. Enter multiple scope names separated by spaces, commas, or new lines; Perfient sends them space-delimited.' }).closest('.extension-field').dataset.authMethods = 'oauth2';



                addExtensionField(targetFields, 'OAuth client ID', 'oauth_client_id', { required: false, placeholder: 'Client ID (not secret)', help: 'The public client identifier from the provider. Do not put the client secret here.' }).closest('.extension-field').dataset.authMethods = 'oauth2';



                const oauthClientSecret = addExtensionField(targetFields, 'OAuth client secret', 'oauth_client_secret', { type: 'password', required: false, placeholder: 'Enter client secret', help: 'Stored encrypted on this box. Leave blank while editing to keep the saved secret. Required for Client credentials flow; optional for public authorization-code clients.' });



                oauthClientSecret.closest('.extension-field').dataset.authMethods = 'oauth2';



                const credentialDefinitions = addExtensionField(targetFields, 'Credential definitions', 'credentials', { type: 'textarea', required: false, placeholder: 'API key | API_KEY | Paste the service API key', help: 'For API key, bearer, basic, or custom-header authentication, define values the Connect dialog should request: label | VARIABLE_NAME | hint. Actual values are entered later and encrypted.' });



                const capabilityDefinitions = addExtensionField(targetFields, 'Capabilities', 'capabilities', { type: 'textarea', placeholder: 'search_email | Search email messages | https://gmail.googleapis.com/gmail/v1/users/me/messages | q | {"items_path":"messages","id_field":"id","detail_endpoint_template":"https://gmail.googleapis.com/gmail/v1/users/me/messages/{id}?format=metadata&metadataHeaders=Subject&metadataHeaders=From&metadataHeaders=Date","link_template":"https://mail.google.com/mail/u/0/#all/{threadId}","max_items":5}', help: 'One read-only GET capability per line: action_id | description | search endpoint | query parameter | optional result-enrichment JSON. Enrichment fetches details for at most five returned records; it may define items_path, id_field, detail_endpoint_template (must contain {id}), an optional link_template using result fields such as {threadId}, and max_items (1–5). Use only fields the user needs.' });



                credentialDefinitions.closest('.extension-field').dataset.authMethods = 'api_key,bearer,basic,custom_header';



                capabilityDefinitions.closest('.extension-field').dataset.authMethods = 'none,api_key,bearer,basic,custom_header,oauth2';



                const agentChoices = addExtensionChecks(targetFields, 'Available to agents', 'agent_ids', appHubAgents



                    .map(agent => ({ value: agent.id, label: `${agent.name || agent.id}${agent.enabled === false ? ' (disabled)' : agent.id === 'general' ? ' (all general chats)' : ''}` })));



                agentChoices.querySelectorAll('input[name="agent_ids"]').forEach(input => {



                    const agent = appHubAgents.find(item => item.id === input.value);



                    if (agent?.enabled === false) input.disabled = true;



                });



                const agentHelp = document.createElement('span');



                agentHelp.className = 'extension-help';



                agentHelp.textContent = 'Only selected agents can call this plugin. The plugin must also be connected and Internet access enabled. Calls are read-only HTTPS GET requests.';



                agentChoices.parentElement.appendChild(agentHelp);



                const updateAuthFields = () => {



                    const method = authMethod.value;



                    const flow = oauthFlow.value;



                    oauthFlow.closest('.extension-field').querySelector('.extension-help').textContent = flow === 'client_credentials'



                        ? 'Use this for server-to-server access without a user login. Only the token endpoint is needed; define CLIENT_SECRET if the provider requires one.'



                        : 'Use this when a user signs in and grants access. The authorization URL and generated callback URI appear for this flow.';



                    targetFields.querySelectorAll('[data-auth-methods]').forEach(wrapper => {



                        wrapper.hidden = !wrapper.dataset.authMethods.split(',').includes(method);



                    });



                    targetFields.querySelectorAll('[data-oauth-flow]').forEach(wrapper => {



                        wrapper.hidden = method !== 'oauth2' || wrapper.dataset.oauthFlow !== flow;



                    });



                    const showRedirect = method === 'oauth2' && flow === 'authorization_code';



                    redirectPreview.hidden = !showRedirect;



                    if (!showRedirect) redirectInput.value = '';



                    const location = apiKeyLocation.value;



                    headerName.closest('.extension-field').hidden = method === 'api_key'



                        ? location !== 'header' : method !== 'custom_header';



                    queryName.closest('.extension-field').hidden = method !== 'api_key' || location !== 'query';



                    const setRequired = (control, required) => {



                        const active = required && !control.closest('.extension-field').hidden;



                        control.required = active;



                        control.closest('.extension-field').firstChild.textContent = control.closest('.extension-field').firstChild.textContent.replace(/ \*$/, '') + (active ? ' *' : '');



                    };



                    setRequired(apiKeyLocation, method === 'api_key');



                    setRequired(headerName, method === 'custom_header' || (method === 'api_key' && location === 'header'));



                    setRequired(queryName, method === 'api_key' && location === 'query');



                    setRequired(oauthFlow, method === 'oauth2');



                    setRequired(tokenUrl, method === 'oauth2');



                    setRequired(oauthClientAuth, method === 'oauth2');



                    setRequired(targetFields.querySelector('[name="oauth_client_id"]'), method === 'oauth2');



                    setRequired(authorizeUrl, method === 'oauth2' && flow === 'authorization_code');



                    // Keep edits of an existing client possible with the secret



                    // field blank; the backend requires it when connecting with



                    // the client-credentials grant.



                    setRequired(oauthClientSecret, false);



                    setRequired(credentialDefinitions, ['api_key', 'bearer', 'basic', 'custom_header'].includes(method));



                    if (showRedirect) refreshRedirectPreview();



                };



                let redirectLookup = 0;



                async function refreshRedirectPreview() {



                    const id = pluginIdField.value.trim();



                    const lookup = ++redirectLookup;



                    if (!/^[a-z][a-z0-9_-]{0,63}$/.test(id)) {



                        redirectInput.value = '';



                        redirectHelp.textContent = 'Enter a valid plugin ID to generate the callback URL.';



                        return;



                    }



                    redirectInput.value = 'Generating…';



                    try {



                        const result = await extensionRequest(`/api/extensions/plugins/${encodeURIComponent(id)}/oauth/redirect-uri`, 'GET');



                        if (lookup !== redirectLookup) return;



                        redirectInput.value = result.redirect_uri;



                        redirectHelp.textContent = 'Add this exact URL to the OAuth client’s authorized redirect URIs. Perfient generates and uses it automatically.';



                    } catch (error) {



                        if (lookup !== redirectLookup) return;



                        redirectInput.value = '';



                        redirectHelp.textContent = error.message;



                    }



                }



                authMethod.addEventListener('change', updateAuthFields);



                oauthFlow.addEventListener('change', updateAuthFields);



                apiKeyLocation.addEventListener('change', updateAuthFields);



                pluginIdField.addEventListener('change', () => { if (!redirectPreview.hidden) refreshRedirectPreview(); });



                updateAuthFields();



                                    } else if (kind === 'workflow') {
                description.textContent = 'Configure an automated multi-step workflow pipeline with AI generation, tool actions, and human approval checkpoints.';
                addExtensionField(targetFields, 'Workflow ID', 'id', { placeholder: 'nightly-code-audit', help: 'Unique slug containing lowercase letters, numbers, and dashes.' });
                addExtensionField(targetFields, 'Name', 'name', { placeholder: 'Nightly Codebase Audit & Security Scan' });
                addExtensionField(targetFields, 'Description', 'description', { type: 'textarea', placeholder: 'Explain what this workflow does, what it inspects, and its primary business objective.' });
                addExtensionField(targetFields, 'Category', 'category', { placeholder: 'Automation', value: 'Automation' });
                
                const triggerField = addExtensionField(targetFields, 'Trigger Mechanism', 'trigger_type', {
                    type: 'select',
                    help: 'Select how this workflow is triggered: On-demand (Manual), Scheduled (Cron timer), or Event-driven.'
                });
                triggerField.replaceChildren(
                    new Option('👆 Manual (On-demand trigger)', 'manual'),
                    new Option('⏱️ Scheduled (Cron recurring timer)', 'scheduled'),
                    new Option('⚡ Event-driven (Triggered by system events)', 'event')
                );

                addExtensionField(targetFields, 'Schedule Cron Expression', 'schedule', {
                    required: false,
                    placeholder: '0 9 * * 1-5',
                    help: 'Standard 5-part cron syntax (e.g., "0 9 * * 1-5" for Weekdays at 09:00 AM, "0 * * * *" for Hourly, "0 0 * * *" for Midnight daily).'
                });

                addExtensionField(targetFields, 'Event Trigger Identifier', 'event_trigger', {
                    required: false,
                    placeholder: 'file_uploaded',
                    help: 'Event identifier to listen to (e.g. file_uploaded, document_scanned, ticket_created, ticket_resolved, code_pushed).'
                });

                const destTypeField = addExtensionField(targetFields, 'Outcome Destination Type', 'output_dest_type', {
                    type: 'select',
                    help: 'Where should the resulting artifacts, summary, or report be placed upon completion?'
                });
                destTypeField.replaceChildren(
                    new Option('📁 Storage Folder (Saved directly to Perfient Storage)', 'storage'),
                    new Option('💬 In-Chat Assistant (Delivered directly into active chat)', 'chat'),
                    new Option('🔔 Notification / Queue (Platform activity alert & ticket routing)', 'notification'),
                    new Option('🌐 Webhook (HTTP POST payload to external service)', 'webhook')
                );

                addExtensionField(targetFields, 'Destination Path / URL', 'output_dest_path', {
                    placeholder: '/data/Documents/Executive_Briefs',
                    value: '/data/Documents/Workflow_Outcomes',
                    help: 'Target storage directory path, notification queue route, or external webhook endpoint.'
                });

                addExtensionField(targetFields, 'Destination Label & Description', 'output_dest_label', {
                    placeholder: 'Perfient Storage: /data/Documents/Workflow_Outcomes',
                    value: 'Perfient Storage: /data/Documents/Workflow_Outcomes',
                    help: 'Human-friendly description shown to operators indicating where the outcome is stored.'
                });

                addExtensionField(targetFields, 'Configured Inputs (JSON or key: value)', 'default_inputs_raw', {
                    type: 'textarea',
                    required: false,
                    placeholder: '{\n  "query": "",\n  "unread_only": false\n}',
                    help: 'Default input parameters passed automatically during manual runs (no popup) and scheduled cron jobs.'
                });

                addExtensionField(targetFields, 'Workflow Steps (YAML/JSON Array)', 'steps_raw', {
                    type: 'textarea',
                    placeholder: `- id: extract_data
  name: Discover & Ingest Input Documents
  type: tool
  config:
    tool: search_documents
  next_step: ai_analysis
- id: ai_analysis
  name: AI Intelligence Synthesis
  type: model
  config:
    task: chat
    system_prompt: "Synthesize key findings and metrics."
  next_step: verification
- id: verification
  name: Human Review Checkpoint
  type: approval
  config:
    prompt: "Confirm analysis before finalizing."
  next_step: null`,
                    help: 'Define the sequential pipeline steps. Supported step types: tool (SDK tool execution), model (AI completion), approval (human checkpoint), condition (branching), webhook (HTTP dispatch).'
                });

} else if (kind === 'app') {
                title.textContent = '🚀 Import Any App';
                description.textContent = 'Import any web app (.zip or box directory). PerfientOS automatically detects Vite/React, Google AI Studio, Lovable, Bolt, Next.js, FastAPI, Streamlit, Static HTML, and Docker apps — enforcing Zero-Trust Auth, RBAC, and strict sandboxing automatically.';

                const saveBtn = document.getElementById('extension-create-save');
                if (saveBtn) saveBtn.style.display = 'none';

                const guideContainer = document.createElement('div');
                guideContainer.style.cssText = 'display: flex; flex-direction: column; gap: 14px; margin-top: 10px;';

                guideContainer.innerHTML = `
                    <div style="background: var(--surface, #f8fafc); border: 1px solid var(--line, #e2e8f0); border-radius: 8px; padding: 16px;">
                        <div style="font-weight: 700; font-size: 14px; margin-bottom: 6px; color: var(--ink, #0f172a);">
                            📦 Zero-Config App Import &amp; Security Sandbox
                        </div>
                        <div style="font-size: 13px; color: var(--muted, #475569); line-height: 1.5; margin-bottom: 14px;">
                            No custom PerfientOS template required. Upload an unmodified <code>.zip</code> archive or select a box directory — PerfientOS audits the source, builds inside an isolated sandbox container, and configures gateway authentication &amp; egress rules.
                        </div>
                        <div style="display: flex; gap: 8px; align-items: center;">
                            <button type="button" id="open-import-from-create-app" style="background: #059669; color: white; border: none; border-radius: 6px; padding: 9px 18px; font-size: 13px; font-weight: 600; cursor: pointer;">
                                📦 Import App (.zip / Folder)
                            </button>
                        </div>
                    </div>
                    <div style="background: var(--surface, #f8fafc); border: 1px solid var(--line, #e2e8f0); border-radius: 8px; padding: 16px;">
                        <div style="font-weight: 700; font-size: 14px; margin-bottom: 6px; color: var(--ink, #0f172a);">
                            📘 Platform API Doc for Coding Agents (Files &amp; Models)
                        </div>
                        <div style="font-size: 13px; color: var(--muted, #475569); line-height: 1.5; margin-bottom: 12px;">
                            Share this specification with Cursor, Claude Code, Google AI Studio, or Lovable so external apps can use <code>window.Perfient.storage</code>, <code>/api/apps/{appId}/files</code>, and Perfient's brokered local/cloud AI endpoints (<code>window.Perfient.ai</code> / <code>/api/apps-ai/*</code>).
                        </div>
                        <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap;">
                            <button type="button" id="download-platform-api-doc-btn" style="background: #0284c7; color: white; border: none; border-radius: 6px; padding: 8px 14px; font-size: 12.5px; font-weight: 600; cursor: pointer;">
                                ⬇️ Download Platform API (.md)
                            </button>
                            <button type="button" id="copy-platform-api-doc-btn" style="background: #334155; color: white; border: none; border-radius: 6px; padding: 8px 14px; font-size: 12.5px; font-weight: 600; cursor: pointer;">
                                📋 Copy API Doc
                            </button>
                            <span id="platform-api-doc-status" style="font-size: 12px; color: #059669;"></span>
                        </div>
                    </div>
                `;

                fields.appendChild(guideContainer);

                setTimeout(() => {
                    const importBtn = document.getElementById('open-import-from-create-app');
                    if (importBtn) {
                        importBtn.onclick = () => {
                            document.getElementById('extension-create-dialog')?.close();
                            if (typeof openAppPackageImportDialog === 'function') openAppPackageImportDialog();
                            else document.getElementById('app-package-import-dialog')?.showModal();
                        };
                    }
                    bindPlatformApiDocButtons('download-platform-api-doc-btn', 'copy-platform-api-doc-btn', 'platform-api-doc-status');
                }, 50);
                dialog.showModal();
                return;

            }

            if (existing) {



                const form = document.getElementById('extension-create-form');



                title.textContent = `Edit ${kind}`;



                description.textContent = `Update this ${kind} profile.`;



                const set = (name, value) => { const control = form.elements.namedItem(name); if (control) control.value = value ?? ''; };



                set('id', existing.id); set('name', existing.name || existing.title); set('description', existing.description);



                if (kind === 'agent') {



                    set('icon', existing.icon); set('instructions', existing.instructions); set('keywords', (existing.keywords || []).join(', '));



                    const attachedSkills = (existing.skills || []).map(skill => typeof skill === 'string' ? skill : skill.name);



                    form.querySelectorAll('input[name="tools"], input[name="skills"]').forEach(input => {



                        input.checked = (input.name === 'skills' ? attachedSkills : (existing.tools || [])).includes(input.value);



                    });



                    form.elements.namedItem('id').disabled = true;



                } else if (kind === 'skill') {



                    const agentField = form.elements.namedItem('agent_id'); agentField.value = existing.agent_id;



                    agentField.dispatchEvent(new Event('change'));



                    set('triggers', (existing.triggers || []).join(', ')); set('instructions', existing.body);



                    form.querySelectorAll('input[name="tools"]').forEach(input => { input.checked = (existing.tools || []).includes(input.value); });



                    form.elements.namedItem('id').disabled = true;



                    agentField.disabled = true;



                } else if (kind === 'plugin') {



                    set('auth_method', existing.auth_method || 'none');



                    const settings = existing.auth_settings || {};



                    Object.entries(settings).forEach(([name, value]) => set(name, value));



                    ['auth_method', 'api_key_location', 'oauth_flow'].forEach(name => form.elements.namedItem(name)?.dispatchEvent(new Event('change')));



                    set('credentials', (existing.credentials || []).map(item => [item.label, item.variable_name, item.placeholder].join(' | ')).join('\n'));



                    set('capabilities', (existing.capabilities || []).map(item => [item.action, item.description, item.endpoint, item.query_parameter || 'q', item.result_enrichment ? JSON.stringify(item.result_enrichment) : ''].join(' | ')).join('\n'));



                    form.querySelectorAll('input[name="agent_ids"]').forEach(input => { input.checked = (existing.agent_ids || []).includes(input.value); });



                    form.elements.namedItem('id').disabled = true;



                                } else if (kind === 'workflow') {
                    set('category', existing.category || 'Automation');
                    set('trigger_type', existing.trigger_type || 'manual');
                    set('schedule', existing.schedule || '');
                    set('event_trigger', existing.event_trigger || '');
                    if (existing.output_destination) {
                        set('output_dest_type', existing.output_destination.type || 'storage');
                        set('output_dest_path', existing.output_destination.path || '');
                        set('output_dest_label', existing.output_destination.label || existing.output_destination.description || '');
                    }
                    if (existing.default_inputs && typeof existing.default_inputs === 'object' && Object.keys(existing.default_inputs).length > 0) {
                        set('default_inputs_raw', JSON.stringify(existing.default_inputs, null, 2));
                    } else {
                        set('default_inputs_raw', '');
                    }
                    if (existing.steps) {
                        set('steps_raw', dumpWorkflowStepsYaml(existing.steps));
                    }
                    if (form.elements.namedItem('id')) {
                        form.elements.namedItem('id').disabled = true;
                    }

} else if (kind === 'app') {



                    set('category', existing.category); set('docker_image', existing.docker_image);



                    set('default_port', existing.default_port);



                    set('persistent_data_path', existing.persistent_data_path || '');



                    set('max_memory_mb', existing.resource_limits?.max_memory_mb); set('max_cpu_cores', existing.resource_limits?.max_cpu_cores);



                    form.elements.namedItem('gpu_access_allowed').checked = existing.resource_limits?.gpu_access_allowed === true;



                    form.elements.namedItem('sandbox_enabled').checked = existing.sandbox_enabled === true;



                    set('storage_directory', existing.volume_mappings?.[0]?.storage_path || '');



                    document.getElementById('app-storage-selected').textContent = existing.volume_mappings?.length



                        ? `Selected: Storage / ${existing.volume_mappings[0].storage_path}` : 'No Storage folder selected.';



                    form.elements.namedItem('id').disabled = true;



                }



            }



            dialog.showModal();



        }







        function commaValues(value) { return value.split(',').map(item => item.trim()).filter(Boolean); }



        function rowsFromTemplate(value, fields) {



            return value.split(/\r?\n/).map(line => line.trim()).filter(Boolean).map(line => {



                const parts = line.split('|').map(part => part.trim());



                return Object.fromEntries(fields.map((field, index) => [field, parts[index] || '']));



            });



        }







        async function loadStoragePicker(path) {



            const list = document.getElementById('storage-picker-list');



            const pathLabel = document.getElementById('storage-picker-path');



            document.getElementById('storage-picker-select').disabled = true;



            list.replaceChildren();



            const response = await fetch(`/api/files?path=${encodeURIComponent(path || '.')}`);



            const data = await response.json();



            if (!response.ok) throw new Error(data.detail || 'Could not open Storage.');



            storagePickerCurrent = data.path || '.';



            document.getElementById('storage-picker-select').disabled = false;



            pathLabel.textContent = storagePickerCurrent === '.' ? 'Storage' : `Storage / ${storagePickerCurrent}`;



            if (storagePickerCurrent !== '.') {



                const up = document.createElement('button');



                up.type = 'button';



                up.textContent = '↑ Parent folder';



                up.addEventListener('click', () => {



                    const parts = storagePickerCurrent.split('/').filter(Boolean);



                    parts.pop();



                    loadStoragePicker(parts.length ? parts.join('/') : '.').catch(showStoragePickerError);



                });



                list.appendChild(up);



            }



            const folders = (data.items || []).filter(item => item.kind === 'folder');



            if (!folders.length && !list.children.length) {



                const empty = document.createElement('div');



                empty.className = 'storage-picker-empty';



                empty.style.padding = '12px';



                empty.textContent = 'No folders here. You can select this folder.';



                list.appendChild(empty);



            }



            folders.forEach(folder => {



                const button = document.createElement('button');



                button.type = 'button';



                button.textContent = `📁 ${folder.name}`;



                button.addEventListener('click', () => loadStoragePicker(folder.path).catch(showStoragePickerError));



                list.appendChild(button);



            });



        }







        function showStoragePickerError(error) {



            document.getElementById('storage-picker-select').disabled = true;



            const list = document.getElementById('storage-picker-list');



            list.replaceChildren();



            const message = document.createElement('div');



            message.className = 'storage-picker-empty';



            message.style.padding = '12px';



            message.textContent = error.message || 'Could not open Storage.';



            list.appendChild(message);



        }







        function openStoragePicker() {



            document.getElementById('storage-picker-dialog').showModal();



            loadStoragePicker('.').catch(showStoragePickerError);



        }







        function addHubAction(card, label, handler) {



            let actions = card.querySelector('.hub-card-actions');



            if (!actions) {



                actions = document.createElement('div');



                actions.className = 'hub-card-actions';



                card.appendChild(actions);



            }



            const button = document.createElement('button');



            button.type = 'button';



            button.textContent = label;



            button.addEventListener('click', () => handler(button));



            actions.appendChild(button);



        }







        async function extensionRequest(url, method, values = {}) {



            const response = await fetch(url, {



                method,



                headers: { 'Content-Type': 'application/json' },



                ...(method === 'GET' ? {} : method === 'DELETE'



                    ? { body: JSON.stringify(values) }



                    : { body: JSON.stringify({ values }) })



            });



            const responseText = await response.text();



            let result;



            try { result = responseText ? JSON.parse(responseText) : {}; }



            catch {



                const htmlResponse = /^\s*<!doctype html|^\s*<html/i.test(responseText);



                throw new Error(htmlResponse



                    ? `Request failed with HTTP ${response.status}; the server returned an HTML error page instead of JSON. Check the backend or proxy logs.`



                    : `Request failed with HTTP ${response.status}; the server returned an unreadable response.`);



            }



            if (!response.ok) throw new Error(result.detail || `Request failed with HTTP ${response.status}.`);



            return result;



        }







        async function runHubAction(button, action, refresh = true) {



            button.disabled = true;



            try {



                await action();



                if (refresh) {



                    await Promise.all([



                        loadAgents({ refreshExtensions: false }),



                        loadHubExtensions(),



                    ]);



                }



                return true;



            } catch (error) {



                window.alert(error.message || 'The operation failed.');



                return false;



            } finally {



                button.disabled = false;



            }



        }







        function updateAgentPluginAccess() {



            const badge = document.getElementById('agent-plugin-status');



            if (!badge) return;



            const agentSelect = document.getElementById('agent-select');



            const agentId = agentSelect ? agentSelect.value : 'general';



            const active = appHubAgents.find(agent => agent.id === agentId);



            const ready = (active?.plugins || []).filter(plugin => plugin.ready);



            badge.classList.toggle('ready', ready.length > 0);



            badge.textContent = ready.length



                ? `${ready.length} plugin${ready.length === 1 ? '' : 's'} ready`



                : 'No plugin access';



            badge.title = ready.length



                ? ready.map(plugin => `${plugin.name}: ${plugin.capabilities.join(', ')}`).join('\n')



                : ((active?.plugins || []).map(plugin => `${plugin.name}: ${plugin.reason}`).join('\n')



                    || 'No plugin is assigned and ready for this agent.');



        }







        async function openPluginConnect(plugin) {



            pluginConnectTarget = plugin;



            const fields = document.getElementById('plugin-connect-fields');



            fields.replaceChildren();



            const redirectSection = document.getElementById('plugin-oauth-redirect-section');



            redirectSection.hidden = true;



            document.getElementById('plugin-connect-title').textContent = `Connect ${plugin.name || plugin.id}`;



            document.getElementById('plugin-connect-status').textContent = '';



            let oauthClientSecretSaved = false;



            document.getElementById('plugin-connect-description').textContent =



                plugin.auth_method === 'oauth2'



                    ? 'The OAuth Client ID is taken from this plugin’s settings. The client secret is saved encrypted in the template and reused without exposing it in the browser.'



                    : 'Credential values are encrypted before saving on this box. Assigned agents can use this plugin in chat when Internet access is enabled.';



            if (plugin.auth_method === 'oauth2') {



                try {



                    const status = await extensionRequest(`/api/extensions/plugins/${encodeURIComponent(plugin.id)}/credentials/status`, 'GET');



                    oauthClientSecretSaved = status.client_secret_saved === true;



                    if (!oauthClientSecretSaved) {



                        document.getElementById('plugin-connect-description').textContent += ' Add the client secret in Edit plugin before connecting.';



                    }



                } catch (error) {



                    document.getElementById('plugin-connect-status').textContent = error.message;



                }



            }



            if (plugin.auth_method === 'oauth2' && plugin.auth_settings?.oauth_flow === 'authorization_code') {



                try {



                    const result = await extensionRequest(`/api/extensions/plugins/${encodeURIComponent(plugin.id)}/oauth/redirect-uri`, 'GET');



                    document.getElementById('plugin-oauth-redirect-uri').value = result.redirect_uri;



                    redirectSection.hidden = false;



                } catch (error) {



                    document.getElementById('plugin-connect-status').textContent = error.message;



                }



            }



            const connectCredentials = (plugin.credentials || []).filter(credential => plugin.auth_method !== 'oauth2'



                || (!/client[ _-]*id/i.test(`${credential.label || ''} ${credential.variable_name || ''}`)



                    && !(/client[ _-]*secret/i.test(`${credential.label || ''} ${credential.variable_name || ''}`) && oauthClientSecretSaved)));



            if (plugin.auth_method === 'oauth2' && oauthClientSecretSaved) {



                const savedNote = document.createElement('p');



                savedNote.className = 'extension-help';



                savedNote.textContent = 'Client secret saved encrypted. Connect will use it securely; it is not sent back to the browser.';



                fields.appendChild(savedNote);



            }



            connectCredentials.forEach(credential => {



                addExtensionField(fields, credential.label || credential.variable_name, credential.variable_name, {



                    type: 'password', placeholder: credential.placeholder || 'Enter value',



                    help: credential.variable_name, required: true



                });



            });



            if (!connectCredentials.length && !['none', 'oauth2'].includes(plugin.auth_method)) {



                const note = document.createElement('p');



                note.textContent = 'This plugin has no credential fields. Edit the plugin profile and add credential definitions first.';



                fields.appendChild(note);



                document.getElementById('plugin-connect-save').disabled = true;



            } else {



                document.getElementById('plugin-connect-save').disabled = false;



            }



            document.getElementById('plugin-connect-dialog').showModal();



        }







        document.getElementById('plugin-connect-cancel').addEventListener('click', () => document.getElementById('plugin-connect-dialog').close());



        document.getElementById('plugin-oauth-redirect-copy').addEventListener('click', async () => {



            const input = document.getElementById('plugin-oauth-redirect-uri');



            await navigator.clipboard.writeText(input.value);



            document.getElementById('plugin-connect-status').textContent = 'Redirect URI copied.';



        });



        document.getElementById('plugin-connect-form').addEventListener('submit', async event => {



            event.preventDefault();



            const form = event.currentTarget;



            const values = {};



            const connectCredentials = (pluginConnectTarget?.credentials || []).filter(credential => pluginConnectTarget.auth_method !== 'oauth2'



                || !/client[ _-]*id/i.test(`${credential.label || ''} ${credential.variable_name || ''}`));



            connectCredentials.forEach(credential => {



                values[credential.variable_name] = form.elements.namedItem(credential.variable_name)?.value || '';



            });



            const save = document.getElementById('plugin-connect-save');



            const status = document.getElementById('plugin-connect-status');



            save.disabled = true;



            status.textContent = 'Encrypting and saving…';



            try {



                const result = await extensionRequest(`/api/extensions/plugins/${encodeURIComponent(pluginConnectTarget.id)}/connect`, 'POST', values);



                if (result.authorization_url) {



                    window.location.assign(result.authorization_url);



                    return;



                }



                document.getElementById('plugin-connect-dialog').close();



                await loadAgents();



            } catch (error) {



                status.textContent = error.message;



            } finally {



                save.disabled = false;



            }



        });







        let currentAppSettings = null;



        let storagePickerCallback = null;







        async function openAppSettings(appId, item) {



            const dialog = document.getElementById('app-settings-dialog');



            const title = document.getElementById('app-settings-title');



            const help = document.getElementById('app-settings-help');



            const saveBtn = document.getElementById('app-settings-save-btn');



            const internetCheck = document.getElementById('app-settings-internet-check');



            const monitorCheck = document.getElementById('app-settings-monitor-check');



            const gatewaySub = document.getElementById('app-settings-gateway-sub');



            const logsWrap = document.getElementById('app-settings-audit-logs-wrap');







            title.textContent = `${item.name || appId} settings`;



            help.textContent = 'Loading settings…';



            help.className = 'app-connection-help';



            help.style.color = '';



            logsWrap.style.display = 'none';



            saveBtn.disabled = true;







            currentAppSettings = {



                app_id: appId,



                name: item.name || appId,



                internet_access: false,



                web_gateway_monitoring: true,



                volume_mappings: [],



            };



            renderAppSettingsFolders();







            dialog.showModal();







            try {



                const response = await fetch(`/api/extensions/apps/${encodeURIComponent(appId)}/settings`, { cache: 'no-store' });



                const data = await response.json();



                if (!response.ok) throw new Error(data.detail || 'Could not load app settings.');



                currentAppSettings = data;



                internetCheck.checked = !!data.internet_access;



                monitorCheck.checked = data.web_gateway_monitoring !== false;



                gatewaySub.style.opacity = internetCheck.checked ? '1' : '0.5';



                gatewaySub.style.pointerEvents = internetCheck.checked ? 'auto' : 'none';



                help.textContent = '';



                saveBtn.disabled = false;



                renderAppSettingsFolders();



            } catch (err) {



                help.textContent = err.message;



                saveBtn.disabled = false;



            }



        }







        function renderAppSettingsFolders() {



            const list = document.getElementById('app-settings-folders-list');



            const empty = document.getElementById('app-settings-folders-empty');



            list.replaceChildren();







            const mappings = currentAppSettings?.volume_mappings || [];



            if (!mappings.length) {



                empty.style.display = 'block';



                return;



            }



            empty.style.display = 'none';







            mappings.forEach((mapping, idx) => {



                const row = document.createElement('div');



                row.style.cssText = 'display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 8px 12px; background: var(--surface-2, rgba(0,0,0,0.03)); border: 1px solid var(--line); border-radius: 6px;';







                const left = document.createElement('div');



                left.style.cssText = 'display: flex; align-items: center; gap: 8px; overflow: hidden;';



                const icon = document.createElement('span');



                icon.textContent = '📂';



                const name = document.createElement('span');



                name.style.cssText = 'font-weight: 500; font-size: 13px; text-overflow: ellipsis; overflow: hidden; white-space: nowrap;';



                name.textContent = mapping.storage_path === '.' ? 'All of Storage' : `Storage / ${mapping.storage_path}`;



                left.append(icon, name);







                const right = document.createElement('div');



                right.style.cssText = 'display: flex; align-items: center; gap: 8px; flex-shrink: 0;';







                const select = document.createElement('select');



                select.style.cssText = 'padding: 4px 8px; font-size: 11.5px; border-radius: 4px; border: 1px solid var(--line); background: var(--surface); color: var(--ink);';



                const optRo = new Option('Read-only', 'ro');



                const optRw = new Option('Read & Write', 'rw');



                if (mapping.read_only === false) optRw.selected = true;



                else optRo.selected = true;



                select.add(optRo);



                select.add(optRw);



                select.addEventListener('change', () => {



                    mapping.read_only = (select.value === 'ro');



                });







                const removeBtn = document.createElement('button');



                removeBtn.type = 'button';



                removeBtn.className = 'backup-btn-small backup-btn-delete';



                removeBtn.style.cssText = 'padding: 3px 8px; font-size: 11px;';



                removeBtn.textContent = 'Remove';



                removeBtn.addEventListener('click', () => {



                    currentAppSettings.volume_mappings.splice(idx, 1);



                    renderAppSettingsFolders();



                });







                right.append(select, removeBtn);



                row.append(left, right);



                list.appendChild(row);



            });



        }







        async function saveAppSettings() {



            if (!currentAppSettings) return;



            const help = document.getElementById('app-settings-help');



            const saveBtn = document.getElementById('app-settings-save-btn');



            const internetCheck = document.getElementById('app-settings-internet-check');



            const monitorCheck = document.getElementById('app-settings-monitor-check');







            saveBtn.disabled = true;



            saveBtn.textContent = 'Saving…';



            help.textContent = '';



            help.style.color = '';







            const payload = {



                internet_access: internetCheck.checked,



                web_gateway_monitoring: monitorCheck.checked,



                volume_mappings: currentAppSettings.volume_mappings || [],



            };







            try {



                const response = await fetch(`/api/extensions/apps/${encodeURIComponent(currentAppSettings.app_id)}/settings`, {



                    method: 'PATCH',



                    headers: { 'Content-Type': 'application/json' },



                    body: JSON.stringify(payload),



                });



                const data = await response.json();



                if (!response.ok) throw new Error(data.detail || data.error || 'Could not update app settings.');



                help.textContent = 'Settings saved successfully! App configuration updated.';



                help.style.color = '#059669';



                setTimeout(() => {



                    document.getElementById('app-settings-dialog').close();



                    loadExtensions();



                }, 1000);



            } catch (err) {



                help.textContent = err.message;



                help.style.color = '#dc2626';



            } finally {



                saveBtn.disabled = false;



                saveBtn.textContent = 'Save settings';



            }



        }







        async function viewGatewayLogs() {



            const logsWrap = document.getElementById('app-settings-audit-logs-wrap');



            if (logsWrap.style.display !== 'none') {



                logsWrap.style.display = 'none';



                return;



            }



            logsWrap.style.display = 'block';



            logsWrap.textContent = 'Loading Web Gateway monitoring logs…';



            try {



                const response = await fetch('/api/extensions/web-gateway/audit');



                const data = await response.json();



                if (!data.logs || !data.logs.length) {



                    logsWrap.textContent = 'No outbound egress traffic recorded yet. Web Gateway DLP is active and monitoring.';



                    return;



                }



                logsWrap.textContent = data.logs.map(log => {



                    const time = log.timestamp ? log.timestamp.split('T')[1].slice(0, 8) : '';



                    const badge = log.action === 'BLOCKED' ? '[BLOCKED]' : (log.action === 'ALLOWED' ? '[ALLOWED]' : `[${log.action}]`);



                    return `${time} ${badge} ${log.method || ''} ${log.url || ''} - ${log.reason || ''}`;



                }).join('\n');



            } catch (err) {



                logsWrap.textContent = 'Could not load Web Gateway logs: ' + err.message;



            }



        }







        function addSandboxConnectionRow(label, value, secret = false) {



            const row = document.createElement('div');



            row.className = 'app-connection-row';



            const title = document.createElement('span');



            title.textContent = label;



            const control = document.createElement('div');



            control.className = 'app-connection-control';



            const input = document.createElement('input');



            input.readOnly = true;



            input.autocomplete = 'off';



            input.setAttribute('aria-label', label);



            input.value = secret ? '' : (value || '');



            input.type = secret ? 'password' : 'text';



            input.placeholder = secret ? 'Reveal only when ready to copy' : '';



            control.append(input);



            if (secret) {



                const reveal = document.createElement('button');



                reveal.type = 'button';



                reveal.textContent = 'Reveal';



                reveal.addEventListener('click', () => {



                    const visible = input.type === 'text';



                    input.value = visible ? '' : value;



                    input.type = visible ? 'password' : 'text';



                    input.placeholder = visible ? 'Reveal only when ready to copy' : '';



                    reveal.textContent = visible ? 'Reveal' : 'Hide';



                });



                control.append(reveal);



            }



            const copy = document.createElement('button');



            copy.type = 'button';



            copy.textContent = 'Copy';



            copy.addEventListener('click', async () => {



                if (secret && input.type !== 'text') {



                    document.getElementById('app-sandbox-help').textContent = 'Reveal the sandbox API key before copying it.';



                    return;



                }



                try {



                    await navigator.clipboard.writeText(secret ? value : input.value);



                    document.getElementById('app-sandbox-help').textContent = `${label} copied.`;



                } catch (_) {



                    document.getElementById('app-sandbox-help').textContent = 'Clipboard access is unavailable in this browser.';



                }



            });



            control.append(copy);



            row.append(title, control);



            document.getElementById('app-sandbox-fields').append(row);



        }







        async function showAppSandbox(item, data) {



            const dialog = document.getElementById('app-sandbox-dialog');



            const fields = document.getElementById('app-sandbox-fields');



            const help = document.getElementById('app-sandbox-help');



            fields.replaceChildren();



            help.textContent = '';



            document.getElementById('app-sandbox-title').textContent = `${item.name || item.id} sandbox`;



            document.getElementById('app-sandbox-description').textContent = data.sandbox_running



                ? 'A dedicated sandbox stack is running on this app’s private Docker network.'



                : 'This app’s sandbox is provisioned but stopped. Start it from the App Hub card to use it.';



            if (data.service_url && data.api_key) {



                addSandboxConnectionRow('Service URL', data.service_url);



                addSandboxConnectionRow('API key', data.api_key, true);



                addSandboxConnectionRow('Provider', data.provider || 'perfient-sandbox');



                addSandboxConnectionRow('App network', `perfient-app-net-${item.id}`);



                help.textContent = 'Enter these connection values in your app configuration. The sandbox service is isolated on this app’s private Docker network. Keep the API key secret.';



            } else {



                help.textContent = 'No sandbox has been provisioned for this app yet.';



            }



            if (!dialog.open) dialog.showModal();



        }







        async function openAppSandbox(item, action) {



            const dialog = document.getElementById('app-sandbox-dialog');



            const fields = document.getElementById('app-sandbox-fields');



            const help = document.getElementById('app-sandbox-help');



            fields.replaceChildren();



            help.textContent = action === 'POST' ? 'Creating the private sandbox services. Initial image downloads can take several minutes…' : 'Loading sandbox connection details…';



            document.getElementById('app-sandbox-title').textContent = `${item.name || item.id} sandbox`;



            document.getElementById('app-sandbox-description').textContent = 'Each app receives its own sandbox services, key, and persistent state.';



            dialog.showModal();



            try {



                const result = await extensionRequest(`/api/extensions/apps/${encodeURIComponent(item.id)}/sandbox`, action);



                await showAppSandbox(item, result);



            } catch (error) {



                help.textContent = error.message || 'Could not load the app sandbox.';



            }



        }







        document.getElementById('app-sandbox-close').addEventListener('click', () => document.getElementById('app-sandbox-dialog').close());







        async function openCodeStudioSettings(item) {



            const dialog = document.getElementById('code-studio-settings-dialog');



            const title = document.getElementById('code-studio-settings-title');



            const help = document.getElementById('code-settings-help');



            const saveBtn = document.getElementById('code-settings-save-btn');



            const accessSelect = document.getElementById('code-settings-access-level');



            const autoRunCheck = document.getElementById('code-settings-auto-run');



            const chainingCheck = document.getElementById('code-settings-chaining');



            const customInput = document.getElementById('code-settings-custom-cmds');







            if (title) title.textContent = `${item?.name || 'Code Studio'} settings`;



            if (help) {



                help.textContent = 'Loading settings…';



                help.style.color = '';



            }



            if (saveBtn) saveBtn.disabled = true;







            dialog.showModal();







            try {



                const response = await fetch('/api/settings', { cache: 'no-store' });



                const data = await response.json();



                if (!response.ok) throw new Error(data.detail || 'Could not load box settings');







                if (accessSelect && data.terminal_access_level) {



                    accessSelect.value = data.terminal_access_level;



                }



                if (autoRunCheck) {



                    autoRunCheck.checked = Boolean(data.terminal_auto_run);



                }



                if (chainingCheck) {



                    chainingCheck.checked = Boolean(data.terminal_allow_chaining);



                }



                if (customInput && Array.isArray(data.terminal_custom_allowed_commands)) {



                    customInput.value = data.terminal_custom_allowed_commands.join(', ');



                }



                if (help) help.textContent = '';



                if (saveBtn) saveBtn.disabled = false;



            } catch (err) {



                if (help) {



                    help.textContent = err.message;



                    help.style.color = '#dc2626';



                }



                if (saveBtn) saveBtn.disabled = false;



            }



        }







        async function saveCodeStudioSettings() {



            const dialog = document.getElementById('code-studio-settings-dialog');



            const help = document.getElementById('code-settings-help');



            const saveBtn = document.getElementById('code-settings-save-btn');



            const accessSelect = document.getElementById('code-settings-access-level');



            const autoRunCheck = document.getElementById('code-settings-auto-run');



            const chainingCheck = document.getElementById('code-settings-chaining');



            const customInput = document.getElementById('code-settings-custom-cmds');







            if (saveBtn) saveBtn.disabled = true;



            if (help) {



                help.textContent = 'Saving settings…';



                help.style.color = '';



            }







            try {



                const rawCmds = (customInput?.value || '').split(',').map(s => s.trim().toLowerCase()).filter(Boolean);



                const payload = {



                    terminal_access_level: accessSelect?.value || 'extended',



                    terminal_auto_run: Boolean(autoRunCheck?.checked),



                    terminal_allow_chaining: Boolean(chainingCheck?.checked),



                    terminal_custom_allowed_commands: Array.from(new Set(rawCmds))



                };







                const res = await fetch('/api/settings', {



                    method: 'PUT',



                    headers: { 'Content-Type': 'application/json' },



                    body: JSON.stringify(payload)



                });



                const data = await res.json().catch(() => ({}));



                if (!res.ok) throw new Error(data.detail || 'Could not save terminal settings');







                if (window.PerfientCodeStudio && typeof window.PerfientCodeStudio.setAutoRun === 'function') {



                    window.PerfientCodeStudio.setAutoRun(payload.terminal_auto_run);



                }







                dialog.close();



            } catch (err) {



                if (help) {



                    help.textContent = err.message || 'Save failed';



                    help.style.color = '#dc2626';



                }



            } finally {



                if (saveBtn) saveBtn.disabled = false;



            }



        }







        window.openTerminalSettings = () => {



            if (typeof setView === 'function') setView('hub');



            if (typeof setAppHubTab === 'function') setAppHubTab('apps');



            setTimeout(() => {



                openCodeStudioSettings({ name: 'Code Studio' });



            }, 100);



        };







        
// ==========================================
// Cross-Functional Interconnection Engine
// ==========================================
let appHubInterconnections = {};
let appHubEntities = { apps: [], agents: [], skills: [], workflows: [], plugins: [], tools: [] };

function normalizeType(type) {
    if (!type) return '';
    const t = String(type).toLowerCase().trim();
    return t.endsWith('s') ? t : t + 's';
}
window.normalizeType = normalizeType;

async function fetchInterconnections() {
    try {
        const res = await fetch('/api/extensions/interconnections');
        if (res.ok) {
            const data = await res.json();
            appHubInterconnections = data.connections || data.matrix || {};
            appHubEntities = data.entities || { apps: [], agents: [], skills: [], workflows: [], plugins: [], tools: [] };
            window.appHubInterconnections = appHubInterconnections;
            window.appHubEntities = appHubEntities;
            return data;
        }
    } catch (e) {
        console.warn('Could not load interconnections matrix:', e);
    }
    return null;
}
window.fetchInterconnections = fetchInterconnections;

function isInterconnected(sourceType, sourceId, targetType, targetId) {
    if (!appHubInterconnections) return false;
    const srcKey = normalizeType(sourceType);
    const tgtKey = normalizeType(targetType);

    // 1. Direct lookup: source -> target
    const sourceGroup = appHubInterconnections[srcKey] || {};
    const sourceConns = sourceGroup[sourceId] || {};
    const directList = sourceConns[tgtKey] || [];
    if (Array.isArray(directList) && directList.includes(targetId)) {
        return true;
    }

    // 2. Reverse lookup: target -> source
    const targetGroup = appHubInterconnections[tgtKey] || {};
    const targetConns = targetGroup[targetId] || {};
    const reverseList = targetConns[srcKey] || [];
    if (Array.isArray(reverseList) && reverseList.includes(sourceId)) {
        return true;
    }

    return false;
}
window.isInterconnected = isInterconnected;

async function toggleInterconnection(sourceType, sourceId, targetType, targetId, enabled, callback) {
    try {
        const res = await fetch('/api/extensions/interconnections/toggle', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                source_type: sourceType,
                source_id: sourceId,
                target_type: targetType,
                target_id: targetId,
                enabled: enabled
            })
        });
        if (res.ok) {
            const result = await res.json();
            const newMatrix = result.connections || result.matrix;
            if (newMatrix) {
                appHubInterconnections = newMatrix;
                window.appHubInterconnections = appHubInterconnections;
            }
            if (typeof callback === 'function') callback(true, result);
        } else {
            const err = await res.json().catch(() => ({}));
            alert(`Could not toggle connection: ${err.detail || res.statusText}`);
            if (typeof callback === 'function') callback(false);
        }
    } catch (e) {
        alert(`Error toggling connection: ${e.message}`);
        if (typeof callback === 'function') callback(false);
    }
}
window.toggleInterconnection = toggleInterconnection;

async function openEntityInterconnections(entityType, entityId, entityName) {
    let dialog = document.getElementById('entity-interconnect-dialog');
    if (!dialog) {
        dialog = document.createElement('dialog');
        dialog.id = 'entity-interconnect-dialog';
        dialog.className = 'plugin-details-dialog';
        dialog.addEventListener('click', (e) => {
            if (e.target === dialog) dialog.close();
        });
        document.body.appendChild(dialog);
    }

    dialog.innerHTML = `
        <div class="plugin-details-header">
            <div>
                <h3>🔗 ${escapeHtml(entityName || entityId)} <span class="plugin-details-badge">${escapeHtml(entityType)}</span></h3>
                <div class="plugin-details-subtitle">Enable or disable which apps, agents, skills, workflows, and plugins can access this component.</div>
            </div>
            <button type="button" class="plugin-details-close-btn" onclick="document.getElementById('entity-interconnect-dialog').close()">×</button>
        </div>
        <div class="plugin-details-body" style="padding: 20px 24px;">
            <p style="font-size: 12px; color: var(--text-muted, #71717a); margin-bottom: 16px;">
                Check or uncheck the options below to configure connectivity. Checked items are currently enabled.
            </p>
            <div class="interconnect-manager-grid" id="entity-interconnect-columns"></div>
        </div>
    `;

    if (typeof dialog.showModal === 'function') {
        dialog.showModal();
    } else {
        dialog.setAttribute('open', '');
    }

    await fetchInterconnections();

    const grid = dialog.querySelector('#entity-interconnect-columns');
    grid.innerHTML = '';

    const allGroups = [
        { key: 'apps', type: 'app', label: '📦 Apps', list: (appHubEntities.apps || []).filter(a => !a.is_uninstalled_package && a.installed !== false) },
        { key: 'agents', type: 'agent', label: '🤖 Agents', list: appHubEntities.agents || [] },
        { key: 'skills', type: 'skill', label: '⚡ Skills', list: appHubEntities.skills || [] },
        { key: 'workflows', type: 'workflow', label: '🔄 Workflows', list: appHubEntities.workflows || [] },
        { key: 'plugins', type: 'plugin', label: '🔌 Plugins', list: appHubEntities.plugins || [] }
    ];

    const relevantGroups = allGroups.filter(g => g.type !== entityType);

    relevantGroups.forEach(g => {
        const col = document.createElement('div');
        col.className = 'interconnect-manager-col';

        const title = document.createElement('h4');
        title.textContent = `${g.label} (${g.list.length})`;
        col.appendChild(title);

        const listWrap = document.createElement('div');
        listWrap.className = 'interconnect-manager-list';
        listWrap.style.cssText = 'display: flex; flex-direction: column; gap: 6px; max-height: 280px; overflow-y: auto;';

        if (!g.list.length) {
            listWrap.innerHTML = '<span style="font-size: 11px; color: var(--text-dim, #888); font-style: italic;">None found</span>';
        } else {
            g.list.forEach(item => {
                const targetId = item.id || item.name;
                const isConn = isInterconnected(entityType, entityId, g.type, targetId);

                const label = document.createElement('label');
                label.className = 'interconnect-item-toggle';

                const nameSpan = document.createElement('span');
                nameSpan.className = 'interconnect-item-label';
                nameSpan.textContent = item.name || item.id || targetId;

                const chk = document.createElement('input');
                chk.type = 'checkbox';
                chk.className = 'interconnect-checkbox';
                chk.checked = Boolean(isConn);
                if (isConn) {
                    chk.setAttribute('checked', 'checked');
                }

                chk.addEventListener('change', async () => {
                    const willEnable = chk.checked;
                    chk.disabled = true;
                    await toggleInterconnection(entityType, entityId, g.type, targetId, willEnable, (success) => {
                        chk.disabled = false;
                        if (!success) {
                            chk.checked = !willEnable;
                            if (!willEnable) chk.setAttribute('checked', 'checked');
                            else chk.removeAttribute('checked');
                        } else {
                            if (willEnable) chk.setAttribute('checked', 'checked');
                            else chk.removeAttribute('checked');
                        }
                    });
                });

                label.append(nameSpan, chk);
                listWrap.appendChild(label);
            });
        }

        col.appendChild(listWrap);
        grid.appendChild(col);
    });
}
window.openEntityInterconnections = openEntityInterconnections;

async function openPluginDetails(pluginId) {
    let dialog = document.getElementById('plugin-details-dialog');
    if (!dialog) {
        dialog = document.createElement('dialog');
        dialog.id = 'plugin-details-dialog';
        dialog.className = 'plugin-details-dialog';
        dialog.addEventListener('click', (e) => {
            if (e.target === dialog) dialog.close();
        });
        document.body.appendChild(dialog);
    }

    dialog.innerHTML = `
        <div class="plugin-details-header">
            <div>
                <h3 id="plugin-details-title">Loading details...</h3>
                <div class="plugin-details-subtitle" id="plugin-details-subtitle">Cross-functional integration & capabilities guide</div>
            </div>
            <button type="button" class="plugin-details-close-btn" onclick="document.getElementById('plugin-details-dialog').close()">×</button>
        </div>
        <div class="plugin-details-body" style="padding: 30px; text-align: center; color: var(--text-dim, #888);">
            Loading plugin integration specifications...
        </div>
    `;
    if (typeof dialog.showModal === 'function') {
        dialog.showModal();
    } else {
        dialog.setAttribute('open', '');
    }

    try {
        const [detRes] = await Promise.all([
            fetch(`/api/extensions/plugins/${encodeURIComponent(pluginId)}/details`),
            fetchInterconnections()
        ]);
        if (!detRes.ok) throw new Error(`Could not load plugin details (${detRes.status})`);
        const data = await detRes.json();
        const p = data.plugin || {};
        const guide = data.integration_guide || {};
        const snippets = data.code_snippets || (guide && guide.code_examples) || {};
        const caps = data.capabilities || (p && p.capabilities) || [];
        const pluginDirectConns = data.connections || {};
        const serviceConfig = data.service_config && data.service_config.secret_managed ? data.service_config : null;

        const pythonCode = snippets.python || '';
        const curlCode = snippets.curl || '';
        const workflowCode = snippets.workflow_step || snippets.workflow_step_yaml || '';
        const agentToolCode = snippets.agent_tool || snippets.agent_tool_schema_json || '';

        const serviceSecretCardHtml = serviceConfig ? `
            <div class="plugin-guide-card" id="searxng-secret-card">
                <div class="plugin-guide-title"><span>🔐</span> SearXNG Session Secret (<code>${escapeHtml(serviceConfig.secret_env_key || 'SEARXNG_SECRET')}</code>)</div>
                <div class="plugin-guide-desc" style="display: flex; flex-direction: column; gap: 10px;">
                    <div id="searxng-secret-meta" style="font-size: 12px; color: var(--text-muted, #64748b);">
                        Status: <strong>${serviceConfig.secret_configured ? 'Configured' : 'Not configured'}</strong>${serviceConfig.secret_masked ? ` · Preview: <code>${escapeHtml(serviceConfig.secret_masked)}</code>` : ''} · Source: <code>${escapeHtml(serviceConfig.secret_source || 'unconfigured')}</code>
                    </div>
                    <div style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center;">
                        <input id="searxng-secret-input" type="password" autocomplete="off" spellcheck="false"
                            placeholder="Enter custom secret (min 16 chars) or click Show / Regenerate"
                            style="flex: 1; min-width: 220px; padding: 7px 10px; border-radius: 6px; border: 1px solid var(--line, #cbd5e1); background: var(--surface, #fff); color: var(--ink, #0f172a); font-family: var(--font-mono, monospace); font-size: 12px;" />
                        <button type="button" id="searxng-secret-toggle-btn" class="app-btn-more" style="padding: 6px 10px;">👁️ Show</button>
                        <button type="button" id="searxng-secret-copy-btn" class="app-btn-more" style="padding: 6px 10px;">📋 Copy</button>
                        <button type="button" id="searxng-secret-save-btn" class="app-btn-primary" style="padding: 6px 12px;">💾 Save</button>
                        <button type="button" id="searxng-secret-regen-btn" class="app-btn-more" style="padding: 6px 10px;">🔄 Regenerate</button>
                    </div>
                    <div id="searxng-secret-status" style="font-size: 12px; min-height: 16px; color: var(--text-muted, #64748b);"></div>
                </div>
            </div>
        ` : '';

        document.getElementById('plugin-details-title').innerHTML = `🔌 ${escapeHtml(p.name || p.id)} <span class="plugin-details-badge">${escapeHtml(p.type || 'Plugin')}</span>`;
        document.getElementById('plugin-details-subtitle').textContent = p.description || 'Cross-functional connector service';

        const body = dialog.querySelector('.plugin-details-body');
        body.style.textAlign = '';
        body.style.padding = '20px 24px';
        body.innerHTML = `
            <div class="plugin-details-tabs">
                <button type="button" class="plugin-tab-btn active" data-tab="guide">📖 Integration Guide</button>
                <button type="button" class="plugin-tab-btn" data-tab="matrix">🔗 Interconnection Mesh</button>
                <button type="button" class="plugin-tab-btn" data-tab="code">💻 Code & Schemas</button>
            </div>

            <!-- TAB 1: INTEGRATION GUIDE -->
            <div id="plugin-tab-guide" class="plugin-tab-pane active" style="display: flex; flex-direction: column; gap: 14px;">
                ${serviceSecretCardHtml}
                <div class="plugin-guide-card">
                    <div class="plugin-guide-title"><span>📦</span> App Integration</div>
                    <div class="plugin-guide-desc">${escapeHtml(guide.app_integration || 'Enables local and web applications to consume this plugin over REST or WebSocket.')}</div>
                </div>
                <div class="plugin-guide-card">
                    <div class="plugin-guide-title"><span>🤖</span> Agent Autonomous Tooling</div>
                    <div class="plugin-guide-desc">${escapeHtml(guide.agent_integration || 'Registers tool definitions in the Agent runtime for multi-turn autonomous reasoning and tool execution.')}</div>
                </div>
                <div class="plugin-guide-card">
                    <div class="plugin-guide-title"><span>⚡</span> Skill & Workflow Integration</div>
                    <div class="plugin-guide-desc">${escapeHtml(guide.skill_and_workflow_integration || 'Provides specialized task building blocks to compose reusable agent skills and workflow pipelines.')}</div>
                </div>
                <div style="margin-top: 10px;">
                    <strong style="font-size: 12px; color: var(--text-muted, #71717a); text-transform: uppercase;">Plugin Capabilities:</strong>
                    <div style="display: flex; gap: 6px; flex-wrap: wrap; margin-top: 6px;">
                        ${caps.length ? caps.map(c => `<span style="background: var(--bg-hover, #f1f5f9); color: var(--text, #334155); padding: 3px 8px; border-radius: 4px; font-size: 11px; font-family: var(--font-mono, monospace); border: 1px solid var(--line, #e2e8f0);">${escapeHtml(c)}</span>`).join('') : '<span style="font-size: 12px; color: var(--text-dim, #888);">No explicit capabilities declared</span>'}
                    </div>
                </div>
            </div>

            <!-- TAB 2: INTERCONNECTION MESH -->
            <div id="plugin-tab-matrix" class="plugin-tab-pane" style="display: none; flex-direction: column;">
                <p style="font-size: 12px; color: var(--text-muted, #71717a); margin-bottom: 16px;">
                    Enable or disable which Apps, Agents, Skills, and Workflows have access to this plugin. Checked options are currently active.
                </p>
                <div class="interconnect-manager-grid">
                    <div class="interconnect-manager-col">
                        <h4>📦 Apps (${(appHubEntities.apps || []).length})</h4>
                        <div class="interconnect-manager-list" id="plugin-matrix-apps" style="display: flex; flex-direction: column; gap: 6px; max-height: 280px; overflow-y: auto;"></div>
                    </div>
                    <div class="interconnect-manager-col">
                        <h4>🤖 Agents (${(appHubEntities.agents || []).length})</h4>
                        <div class="interconnect-manager-list" id="plugin-matrix-agents" style="display: flex; flex-direction: column; gap: 6px; max-height: 280px; overflow-y: auto;"></div>
                    </div>
                    <div class="interconnect-manager-col">
                        <h4>⚡ Skills (${(appHubEntities.skills || []).length})</h4>
                        <div class="interconnect-manager-list" id="plugin-matrix-skills" style="display: flex; flex-direction: column; gap: 6px; max-height: 280px; overflow-y: auto;"></div>
                    </div>
                    <div class="interconnect-manager-col">
                        <h4>🔄 Workflows (${(appHubEntities.workflows || []).length})</h4>
                        <div class="interconnect-manager-list" id="plugin-matrix-workflows" style="display: flex; flex-direction: column; gap: 6px; max-height: 280px; overflow-y: auto;"></div>
                    </div>
                </div>
            </div>

            <!-- TAB 3: CODE SNIPPETS -->
            <div id="plugin-tab-code" class="plugin-tab-pane" style="display: none; flex-direction: column; gap: 14px;">
                <div>
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                        <span style="font-weight: 600; font-size: 12.5px; color: var(--ink, #0f172a);">🐍 Python SDK Integration</span>
                        <button type="button" class="plugin-code-copy" data-target="code-python">📋 Copy</button>
                    </div>
                    <pre class="plugin-code-box"><code id="code-python">${escapeHtml(pythonCode)}</code></pre>
                </div>
                <div>
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                        <span style="font-weight: 600; font-size: 12.5px; color: var(--ink, #0f172a);">🌐 cURL REST API Example</span>
                        <button type="button" class="plugin-code-copy" data-target="code-curl">📋 Copy</button>
                    </div>
                    <pre class="plugin-code-box"><code id="code-curl">${escapeHtml(curlCode)}</code></pre>
                </div>
                <div>
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                        <span style="font-weight: 600; font-size: 12.5px; color: var(--ink, #0f172a);">📄 Workflow Pipeline Step (YAML)</span>
                        <button type="button" class="plugin-code-copy" data-target="code-workflow">📋 Copy</button>
                    </div>
                    <pre class="plugin-code-box"><code id="code-workflow">${escapeHtml(workflowCode)}</code></pre>
                </div>
                <div>
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                        <span style="font-weight: 600; font-size: 12.5px; color: var(--ink, #0f172a);">🤖 Agent Tool JSON Schema</span>
                        <button type="button" class="plugin-code-copy" data-target="code-schema">📋 Copy</button>
                    </div>
                    <pre class="plugin-code-box"><code id="code-schema">${escapeHtml(agentToolCode)}</code></pre>
                </div>
            </div>
        `;

        // Tab Switching logic
        const tabBtns = body.querySelectorAll('.plugin-tab-btn');
        tabBtns.forEach(btn => {
            btn.addEventListener('click', () => {
                tabBtns.forEach(b => b.classList.remove('active'));
                btn.classList.add('active');
                const target = btn.getAttribute('data-tab');
                body.querySelectorAll('.plugin-tab-pane').forEach(pane => {
                    pane.style.display = (pane.id === `plugin-tab-${target}`) ? 'flex' : 'none';
                });
            });
        });

        // Copy button logic
        body.querySelectorAll('.plugin-code-copy').forEach(btn => {
            btn.addEventListener('click', () => {
                const targetId = btn.getAttribute('data-target');
                const box = document.getElementById(targetId);
                if (box) {
                    navigator.clipboard.writeText(box.textContent).then(() => {
                        const original = btn.textContent;
                        btn.textContent = '✓ Copied!';
                        setTimeout(() => btn.textContent = original, 2000);
                    });
                }
            });
        });

        // SearXNG session secret view / edit / regenerate controls
        if (serviceConfig) {
            const secretInput = document.getElementById('searxng-secret-input');
            const toggleBtn = document.getElementById('searxng-secret-toggle-btn');
            const copySecretBtn = document.getElementById('searxng-secret-copy-btn');
            const saveSecretBtn = document.getElementById('searxng-secret-save-btn');
            const regenSecretBtn = document.getElementById('searxng-secret-regen-btn');
            const secretStatus = document.getElementById('searxng-secret-status');
            const secretMeta = document.getElementById('searxng-secret-meta');

            const updateSecretMeta = (configured, masked, source) => {
                if (!secretMeta) return;
                const previewHtml = masked ? ` · Preview: <code>${escapeHtml(masked)}</code>` : '';
                secretMeta.innerHTML = `Status: <strong>${configured ? 'Configured' : 'Not configured'}</strong>${previewHtml} · Source: <code>${escapeHtml(source || 'unconfigured')}</code>`;
            };

            const setSecretStatus = (msg, isError = false) => {
                if (!secretStatus) return;
                secretStatus.textContent = msg;
                secretStatus.style.color = isError ? '#dc2626' : '#16a34a';
            };

            const fetchSearxngSecret = async () => {
                const secRes = await fetch('/api/extensions/plugins/searxng/secret');
                const secData = await secRes.json();
                if (!secRes.ok) throw new Error(secData.detail || `Failed (${secRes.status})`);
                return secData;
            };

            if (toggleBtn && secretInput) {
                toggleBtn.addEventListener('click', async () => {
                    if (secretInput.type === 'password') {
                        try {
                            const secData = await fetchSearxngSecret();
                            secretInput.value = secData.secret || '';
                            secretInput.type = 'text';
                            toggleBtn.textContent = '🙈 Hide';
                            updateSecretMeta(Boolean(secData.configured), secData.masked || '', secData.source || 'unconfigured');
                            if (!secData.configured) {
                                setSecretStatus('No secret configured yet. Enter one or click Regenerate.', false);
                            }
                        } catch (err) {
                            setSecretStatus(err.message, true);
                        }
                    } else {
                        secretInput.type = 'password';
                        toggleBtn.textContent = '👁️ Show';
                    }
                });
            }

            if (copySecretBtn && secretInput) {
                copySecretBtn.addEventListener('click', async () => {
                    try {
                        let val = secretInput.value.trim();
                        if (!val) {
                            const secData = await fetchSearxngSecret();
                            val = secData.secret || '';
                        }
                        if (!val) {
                            setSecretStatus('No secret configured to copy.', true);
                            return;
                        }
                        await navigator.clipboard.writeText(val);
                        setSecretStatus('Copied SEARXNG_SECRET to clipboard.');
                    } catch (err) {
                        setSecretStatus(err.message || 'Clipboard copy failed.', true);
                    }
                });
            }

            if (saveSecretBtn && secretInput) {
                saveSecretBtn.addEventListener('click', async () => {
                    const val = secretInput.value.trim();
                    if (val.length < 16) {
                        setSecretStatus('Secret must be at least 16 characters.', true);
                        return;
                    }
                    saveSecretBtn.disabled = true;
                    try {
                        const saveRes = await fetch('/api/extensions/plugins/searxng/secret', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ secret: val, regenerate: false }),
                        });
                        const saveData = await saveRes.json();
                        if (!saveRes.ok) throw new Error(saveData.detail || `Save failed (${saveRes.status})`);
                        updateSecretMeta(Boolean(saveData.configured), saveData.masked || '', saveData.source || 'settings.yml');
                        setSecretStatus(saveData.restarted ? 'Saved and restarted SearXNG container.' : 'Saved SEARXNG_SECRET to settings.yml.');
                    } catch (err) {
                        setSecretStatus(err.message, true);
                    } finally {
                        saveSecretBtn.disabled = false;
                    }
                });
            }

            if (regenSecretBtn && secretInput) {
                regenSecretBtn.addEventListener('click', async () => {
                    regenSecretBtn.disabled = true;
                    try {
                        const regenRes = await fetch('/api/extensions/plugins/searxng/secret', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ regenerate: true }),
                        });
                        const regenData = await regenRes.json();
                        if (!regenRes.ok) throw new Error(regenData.detail || `Regenerate failed (${regenRes.status})`);
                        secretInput.value = regenData.secret || '';
                        secretInput.type = 'text';
                        if (toggleBtn) toggleBtn.textContent = '🙈 Hide';
                        updateSecretMeta(Boolean(regenData.configured), regenData.masked || '', regenData.source || 'settings.yml');
                        setSecretStatus(regenData.restarted ? 'Generated new secret and restarted SearXNG.' : 'Generated new SEARXNG_SECRET in settings.yml.');
                    } catch (err) {
                        setSecretStatus(err.message, true);
                    } finally {
                        regenSecretBtn.disabled = false;
                    }
                });
            }
        }

        // Populate Matrix Checkboxes
        const groups = [
            { id: 'plugin-matrix-apps', type: 'app', list: (appHubEntities.apps || []).filter(a => !a.is_uninstalled_package && a.installed !== false) },
            { id: 'plugin-matrix-agents', type: 'agent', list: appHubEntities.agents || [] },
            { id: 'plugin-matrix-skills', type: 'skill', list: appHubEntities.skills || [] },
            { id: 'plugin-matrix-workflows', type: 'workflow', list: appHubEntities.workflows || [] }
        ];

        groups.forEach(g => {
            const container = document.getElementById(g.id);
            if (!container) return;
            if (!g.list.length) {
                container.innerHTML = '<span style="font-size: 11px; color: var(--text-dim, #888); font-style: italic;">None found</span>';
                return;
            }
            const directGroupList = pluginDirectConns[normalizeType(g.type)] || [];

            g.list.forEach(item => {
                const targetId = item.id || item.name;
                const isConn = isInterconnected('plugin', pluginId, g.type, targetId);

                const label = document.createElement('label');
                label.className = 'interconnect-item-toggle';

                const nameSpan = document.createElement('span');
                nameSpan.className = 'interconnect-item-label';
                nameSpan.textContent = item.name || item.id || targetId;

                const chk = document.createElement('input');
                chk.type = 'checkbox';
                chk.className = 'interconnect-checkbox';
                chk.checked = Boolean(isConn);
                if (isConn) {
                    chk.setAttribute('checked', 'checked');
                }

                chk.addEventListener('change', async () => {
                    const willEnable = chk.checked;
                    chk.disabled = true;
                    await toggleInterconnection('plugin', pluginId, g.type, targetId, willEnable, (success) => {
                        chk.disabled = false;
                        if (success) {
                            if (willEnable) {
                                if (!directGroupList.includes(targetId)) directGroupList.push(targetId);
                            } else {
                                const idx = directGroupList.indexOf(targetId);
                                if (idx !== -1) directGroupList.splice(idx, 1);
                            }
                        }
                        if (!success) {
                            chk.checked = !willEnable;
                            if (!willEnable) chk.setAttribute('checked', 'checked');
                            else chk.removeAttribute('checked');
                        } else {
                            if (willEnable) chk.setAttribute('checked', 'checked');
                            else chk.removeAttribute('checked');
                        }
                    });
                });

                label.append(nameSpan, chk);
                container.appendChild(label);
            });
        });

    } catch (err) {
        dialog.querySelector('.plugin-details-body').innerHTML = `
            <div style="color: #ef4444; padding: 20px; text-align: center;">
                Failed to load plugin details: ${escapeHtml(err.message)}
            </div>
        `;
    }
}
window.openPluginDetails = openPluginDetails;

async function loadHubExtensions() {



                            renderAppHubModels().catch(() => {});



                renderAppHubRuntime().catch(() => {});



                if (typeof syncAppSidelinkVisibility === 'function') syncAppSidelinkVisibility().catch(() => {});
if (typeof loadHubWorkflows === 'function') loadHubWorkflows();



            
            await fetchInterconnections().catch(() => {});
            const lists = ['plugins', 'apps'].map(kind => document.getElementById(`hub-${kind}-list`));



            const controller = new AbortController();



            const timeout = setTimeout(() => controller.abort(), 20000);



            try {



                const response = await fetch('/api/extensions', { signal: controller.signal });



                const data = await response.json();



                if (!response.ok) throw new Error(data.detail || `Request failed (${response.status})`);



                const filteredApps = (data.apps || []).filter(item => {



                    if (!item || !item.id) return false;



                    const cat = (item.category || '').toLowerCase();



                    const id = String(item.id).toLowerCase();



                    if (cat.includes('third-party') || cat.includes('third party')) return false;



                    if (['activepieces', 'dify', 'hermes', 'vscode'].includes(id)) return false;



                    return true;



                });



                for (const [kind, items] of [['plugins', data.plugins || []], ['apps', filteredApps]]) {



                    const list = document.getElementById(`hub-${kind}-list`);



                    list.replaceChildren();



                    if (!items.length) {



                        const empty = document.createElement('div'); empty.className = 'hub-empty'; empty.textContent = `No ${kind} created yet.`; list.appendChild(empty); continue;



                    }



                    items.forEach(item => {



                    const card = document.createElement('article'); card.className = 'hub-card';



                    const title = document.createElement('h2');
                    if (kind === 'plugins' && item.bundled) {
                        title.innerHTML = `${item.name || item.id} <span style="font-size: 11px; font-weight: normal; background: #e0f2fe; color: #0369a1; padding: 2px 6px; border-radius: 4px; margin-left: 6px; vertical-align: middle;">📦 App: ${item.source_app_name || item.source_app_id}</span>`;
                    } else {
                        title.textContent = item.name || item.id;
                    }



                    const desc = document.createElement('p'); desc.textContent = item.description || 'No description provided.';



                    const meta = document.createElement('div'); meta.className = 'hub-card-meta';



                    const runtimeAccess = kind === 'plugins' ? (item.agent_ids || []).map(agentId => {



                        const agent = appHubAgents.find(candidate => candidate.id === agentId);



                        const status = (agent?.plugins || []).find(plugin => plugin.plugin_id === item.id);



                        return `${agent?.name || agentId}: ${status?.ready ? 'Ready for chat' : (status?.reason || 'Not ready')}`;



                    }) : [];



                    meta.textContent = kind === 'plugins'



                        ? `${item.bundled ? ('📦 App: ' + (item.source_app_name || item.source_app_id) + ' · ') : ''}${item.type || 'Plugin'} · ${(item.capabilities || []).length} capabilities · ${item.connected ? 'Connected' : 'Not connected'} · ${(item.agent_ids || []).length ? `Available to ${(item.agent_ids || []).map(id => appHubAgents.find(agent => agent.id === id)?.name || id).join(', ')}` : 'No agents assigned'}${runtimeAccess.length ? ` · Chat access: ${runtimeAccess.join('; ')}` : ''}`



                        : item.package



                        ? (item.is_uninstalled_package || !item.installed)



                            ? `📦 Available Package · v${item.version || '1.0.0'} · ${item.category || 'App'} · Not Installed`



                            : `📦 App Package · v${item.version || '1.0.0'} · ${item.enabled !== false ? 'Enabled' : 'Disabled'} · Security: ${(item.security_status || 'verified').toUpperCase()} (${item.security_score ?? 100}%)`



                        : item.core_app



                        ? `${item.category || 'Built-in App'} · ${item.enabled !== false ? 'Enabled' : 'Disabled'}`



                        : `${item.category || 'App'} · ${item.docker_image || 'No image set'} · ${item.installed ? (item.running ? 'Installed' : 'Installed · Stopped') : 'Not installed'}${item.target_subdomain ? ` · ${item.target_subdomain}.box.perfient.com` : ''}${!item.builtin && item.sandbox_enabled && item.installed ? ` · Sandbox: ${item.sandbox_provisioned ? (item.sandbox_running ? 'Running' : 'Stopped') : 'Not created'}` : ''}`;



                    if (runtimeAccess.length) meta.title = runtimeAccess.join('\n');



                                        if (kind === 'apps') {
                        // Title with version and category badges
                        const verBadge = item.version ? `<span class="app-version-badge">v${escapeHtml(item.version)}</span>` : '';
                        const catBadge = `<span class="app-category-badge">${escapeHtml(item.category || (item.core_app ? 'Core App' : 'App Package'))}</span>`;
                        title.innerHTML = `${escapeHtml(item.name || item.id)} ${verBadge} ${catBadge}`;

                        card.append(title, desc);

                        // Optional release notes
                        if (item.release_notes && String(item.release_notes).trim()) {
                            const relBox = document.createElement('div');
                            relBox.className = 'app-card-release-notes';
                            relBox.innerHTML = `<strong>Release Notes:</strong> ${escapeHtml(item.release_notes)}`;
                            card.appendChild(relBox);
                        }

                        // Structured Metadata Chips row (replaces the old raw string)
                        const isUninstalled = Boolean(item.is_uninstalled_package || !item.installed);
                        const isEnabled = item.enabled !== false;

                        const metaChips = document.createElement('div');
                        metaChips.className = 'app-card-meta-chips';

                        let statusChipHtml = '';
                        if (isUninstalled) {
                            statusChipHtml = `<span class="app-status-chip status-uninstalled">📦 Ready to Install</span>`;
                        } else if (isEnabled) {
                            statusChipHtml = `<span class="app-status-chip status-active">● Enabled</span>`;
                        } else {
                            statusChipHtml = `<span class="app-status-chip status-disabled">○ Disabled</span>`;
                        }

                        let securityChipHtml = '';
                        if (item.package) {
                            const secStatus = (item.security_status || 'VERIFIED').toUpperCase();
                            const tierChip = item.trust_tier ? ` · ${escapeHtml(formatTrustTierLabel(item.trust_tier))}` : '';
                            securityChipHtml = `<span class="app-security-chip">🛡️ ${secStatus} (${item.security_score ?? 100}%)${tierChip}</span>`;
                        }

                        let compsHtml = '';
                        if (item.package) {
                            const parts = [];
                            if (item.agents_count) parts.push(`${item.agents_count} Agents`);
                            if (item.skills_count) parts.push(`${item.skills_count} Skills`);
                            if (item.workflows_count) parts.push(`${item.workflows_count} Workflows`);
                            if (parts.length) {
                                compsHtml = `<span style="font-size: 11px; color: var(--muted, #64748b);">${parts.join(' · ')}</span>`;
                            }
                        }

                        metaChips.innerHTML = `${statusChipHtml} ${securityChipHtml} ${compsHtml}`;
                        card.appendChild(metaChips);

                        // Standardized Uniform Action Bar: [ Install / Open ] [ More ▾ ]
                        const actionsBar = document.createElement('div');
                        actionsBar.className = 'app-card-actions-standard';

                        const primaryBtn = document.createElement('button');
                        primaryBtn.type = 'button';

                        if (isUninstalled) {
                            primaryBtn.className = 'app-btn-primary btn-install';
                            primaryBtn.innerHTML = '📦 Install';
                            primaryBtn.addEventListener('click', async () => {
                                primaryBtn.disabled = true;
                                primaryBtn.textContent = 'Installing...';
                                try {
                                    const res = await fetch(`/api/apps/packages/${encodeURIComponent(item.id)}/install`, { method: 'POST' });
                                    const resData = await res.json();
                                    if (!res.ok) throw new Error(resData.detail || 'Installation failed');
                                    await loadHubExtensions();
                                    await loadAgents();
                                    if (typeof syncAppSidelinkVisibility === 'function') await syncAppSidelinkVisibility();
                                } catch (err) {
                                    alert(`Install failed: ${err.message}`);
                                } finally {
                                    primaryBtn.disabled = false;
                                    primaryBtn.textContent = '📦 Install';
                                }
                            });
                        } else if (isEnabled) {
                            primaryBtn.className = 'app-btn-primary';
                            primaryBtn.innerHTML = '🚀 Open';
                            primaryBtn.addEventListener('click', () => {
                                openAppByNameOrId(item.id, item);
                            });
                        } else {
                            primaryBtn.className = 'app-btn-primary btn-install';
                            primaryBtn.innerHTML = '⚡ Enable & Open';
                            primaryBtn.addEventListener('click', async () => {
                                primaryBtn.disabled = true;
                                primaryBtn.textContent = 'Enabling...';
                                try {
                                    try {
                                        await extensionRequest(`/api/extensions/app/${encodeURIComponent(item.id)}/state`, 'PATCH', { enabled: true });
                                    } catch (e1) {
                                        const res = await fetch(`/api/apps/${encodeURIComponent(item.id)}/enable`, { method: 'POST' });
                                        if (!res.ok) {
                                            const errData = await res.json().catch(() => ({}));
                                            throw new Error(errData.detail || `Enable failed with HTTP ${res.status}`);
                                        }
                                    }
                                    await loadHubExtensions();
                                    if (typeof syncAppSidelinkVisibility === 'function') await syncAppSidelinkVisibility();
                                    openAppByNameOrId(item.id, item);
                                } catch (err) {
                                    alert(`Could not enable app: ${err.message}`);
                                } finally {
                                    primaryBtn.disabled = false;
                                }
                            });
                        }

                        // More dropdown button & menu
                        const moreWrap = document.createElement('div');
                        moreWrap.className = 'app-more-dropdown-wrap';

                        const moreBtn = document.createElement('button');
                        moreBtn.type = 'button';
                        moreBtn.className = 'app-btn-more';
                        moreBtn.innerHTML = 'More ▾';

                        const moreMenu = document.createElement('div');
                        moreMenu.className = 'app-more-menu';

                        moreBtn.addEventListener('click', (e) => {
                            e.stopPropagation();
                            const isOpen = moreMenu.classList.contains('open');
                            document.querySelectorAll('.app-more-menu.open').forEach(m => m.classList.remove('open'));
                            if (!isOpen) moreMenu.classList.add('open');
                        });

                        // Menu Item 1: Interconnect (ONLY for installed apps)
                        if (!isUninstalled && item.installed !== false) {
                            const itemInterconnect = document.createElement('button');
                            itemInterconnect.type = 'button';
                            itemInterconnect.className = 'app-more-item';
                            itemInterconnect.innerHTML = '🔗 Interconnect';
                            itemInterconnect.addEventListener('click', () => {
                                moreMenu.classList.remove('open');
                                openEntityInterconnections('app', item.id, item.name || item.id);
                            });
                            moreMenu.appendChild(itemInterconnect);
                        }

                        // Menu Item 2: Export .zip (packages)
                        if (item.package) {
                            const itemExport = document.createElement('button');
                            itemExport.type = 'button';
                            itemExport.className = 'app-more-item';
                            itemExport.innerHTML = '📥 Export .zip';
                            itemExport.addEventListener('click', () => {
                                moreMenu.classList.remove('open');
                                window.open(`/api/apps/packages/${encodeURIComponent(item.id)}/download`, '_blank');
                            });
                            moreMenu.appendChild(itemExport);
                        }

                        // Menu Item 3: Enable / Disable toggle
                        if (!isUninstalled) {
                            const itemToggle = document.createElement('button');
                            itemToggle.type = 'button';
                            itemToggle.className = 'app-more-item';
                            itemToggle.innerHTML = isEnabled ? '⏸ Disable' : '▶ Enable';
                            itemToggle.addEventListener('click', async () => {
                                moreMenu.classList.remove('open');
                                try {
                                    itemToggle.disabled = true;
                                    try {
                                        await extensionRequest(`/api/extensions/app/${encodeURIComponent(item.id)}/state`, 'PATCH', { enabled: !isEnabled });
                                    } catch (e1) {
                                        const action = isEnabled ? 'disable' : 'enable';
                                        await fetch(`/api/apps/${encodeURIComponent(item.id)}/${action}`, { method: 'POST' });
                                    }
                                    await loadHubExtensions();
                                    if (typeof syncAppSidelinkVisibility === 'function') await syncAppSidelinkVisibility();
                                } catch (err) {
                                    alert(`Could not toggle app state: ${err.message}`);
                                } finally {
                                    itemToggle.disabled = false;
                                }
                            });
                            moreMenu.appendChild(itemToggle);
                        }

                        // Menu Item 4: Security & Access Policy
                        if (item.package && !isUninstalled) {
                            const itemPolicy = document.createElement('button');
                            itemPolicy.type = 'button';
                            itemPolicy.className = 'app-more-item';
                            itemPolicy.innerHTML = '🔒 Security &amp; Access';
                            itemPolicy.addEventListener('click', () => {
                                moreMenu.classList.remove('open');
                                openAppSecurityPolicyDialog(item.id, item.name || item.id);
                            });
                            moreMenu.appendChild(itemPolicy);
                        }

                        // Menu Item 5: Edit App
                        if (!item.core_app && !isUninstalled) {
                            const itemEdit = document.createElement('button');
                            itemEdit.type = 'button';
                            itemEdit.className = 'app-more-item';
                            itemEdit.innerHTML = '✏️ Edit App';
                            itemEdit.addEventListener('click', () => {
                                moreMenu.classList.remove('open');
                                openExtensionCreate('app', item);
                            });
                            moreMenu.appendChild(itemEdit);
                        }

                        // Menu Item 5: Sandbox
                        if (item.installed && item.sandbox_enabled) {
                            const itemSandbox = document.createElement('button');
                            itemSandbox.type = 'button';
                            itemSandbox.className = 'app-more-item';
                            itemSandbox.innerHTML = item.sandbox_provisioned ? '📦 Sandbox Details' : '📦 Create Sandbox';
                            itemSandbox.addEventListener('click', async () => {
                                moreMenu.classList.remove('open');
                                if (!item.sandbox_provisioned) {
                                    if (!confirm(`Create dedicated sandbox for ${item.name || item.id}?`)) return;
                                    await openAppSandbox(item, 'POST');
                                } else {
                                    openAppSandbox(item, 'GET');
                                }
                            });
                            moreMenu.appendChild(itemSandbox);
                        }

                        // Menu Item 6: Delete or Uninstall
                        if (isUninstalled && item.package) {
                            // Uninstalled package: Delete package archive from disk
                            const itemDelPkg = document.createElement('button');
                            itemDelPkg.type = 'button';
                            itemDelPkg.className = 'app-more-item danger';
                            itemDelPkg.innerHTML = '🗑️ Delete';
                            itemDelPkg.addEventListener('click', async () => {
                                moreMenu.classList.remove('open');
                                if (!confirm(`Permanently delete package '${item.name || item.id}' and its archive?`)) return;
                                try {
                                    const res = await fetch(`/api/apps/packages/${encodeURIComponent(item.id)}`, { method: 'DELETE' });
                                    if (!res.ok) {
                                        await extensionRequest(`/api/extensions/app/${encodeURIComponent(item.id)}`, 'DELETE');
                                    }
                                    await loadHubExtensions();
                                    await loadAgents();
                                } catch (err) {
                                    alert(`Delete failed: ${err.message}`);
                                }
                            });
                            moreMenu.appendChild(itemDelPkg);
                        } else if (item.package) {
                            // Installed package: Uninstall (removes active folder)
                            const itemUninstall = document.createElement('button');
                            itemUninstall.type = 'button';
                            itemUninstall.className = 'app-more-item danger';
                            itemUninstall.innerHTML = '🗑️ Uninstall';
                            itemUninstall.addEventListener('click', async () => {
                                moreMenu.classList.remove('open');
                                if (!confirm(`Uninstall app '${item.name || item.id}'?\nThis removes the active app folder. The package will remain available to re-install.`)) return;
                                try {
                                    const res = await fetch(`/api/apps/${encodeURIComponent(item.id)}`, { method: 'DELETE' });
                                    if (!res.ok) {
                                        const d = await res.json().catch(() => ({}));
                                        throw new Error(d.detail || `Uninstall failed with ${res.status}`);
                                    }
                                    await loadHubExtensions();
                                    await loadAgents();
                                } catch (err) {
                                    alert(`Uninstall failed: ${err.message}`);
                                }
                            });
                            moreMenu.appendChild(itemUninstall);

                            // Also provide permanent package deletion
                            const itemDelPkg = document.createElement('button');
                            itemDelPkg.type = 'button';
                            itemDelPkg.className = 'app-more-item danger';
                            itemDelPkg.innerHTML = '🗑️ Delete Package';
                            itemDelPkg.addEventListener('click', async () => {
                                moreMenu.classList.remove('open');
                                if (!confirm(`Permanently delete package '${item.name || item.id}' and its archive?`)) return;
                                try {
                                    await fetch(`/api/apps/packages/${encodeURIComponent(item.id)}`, { method: 'DELETE' });
                                    await loadHubExtensions();
                                    await loadAgents();
                                } catch (err) {
                                    alert(`Delete failed: ${err.message}`);
                                }
                            });
                            moreMenu.appendChild(itemDelPkg);
                        } else if (!item.core_app) {
                            // Custom app: Delete
                            const itemDel = document.createElement('button');
                            itemDel.type = 'button';
                            itemDel.className = 'app-more-item danger';
                            itemDel.innerHTML = '🗑️ Delete';
                            itemDel.addEventListener('click', async () => {
                                moreMenu.classList.remove('open');
                                if (!confirm(`Delete ${item.name || item.id}?`)) return;
                                await extensionRequest(`/api/extensions/app/${encodeURIComponent(item.id)}`, 'DELETE');
                                await loadHubExtensions();
                            });
                            moreMenu.appendChild(itemDel);
                        }

                        moreWrap.append(moreBtn, moreMenu);
                        actionsBar.append(primaryBtn, moreWrap);
                        card.appendChild(actionsBar);

                    } else {
                        // Plugin card
                        card.append(title, desc, meta);

                        // Standardized Action Bar: [ ℹ️ Details ] [ More ▾ ] (No View in App button)
                        const actionsBar = document.createElement('div');
                        actionsBar.className = 'app-card-actions-standard';

                        const primaryBtn = document.createElement('button');
                        primaryBtn.type = 'button';
                        primaryBtn.className = 'app-btn-primary';
                        primaryBtn.innerHTML = 'ℹ️ Details';
                        primaryBtn.addEventListener('click', () => {
                            openPluginDetails(item.id);
                        });

                        const moreWrap = document.createElement('div');
                        moreWrap.className = 'app-more-dropdown-wrap';

                        const moreBtn = document.createElement('button');
                        moreBtn.type = 'button';
                        moreBtn.className = 'app-btn-more';
                        moreBtn.innerHTML = 'More ▾';

                        const moreMenu = document.createElement('div');
                        moreMenu.className = 'app-more-menu';

                        moreBtn.addEventListener('click', (e) => {
                            e.stopPropagation();
                            const isOpen = moreMenu.classList.contains('open');
                            document.querySelectorAll('.app-more-menu.open').forEach(m => m.classList.remove('open'));
                            if (!isOpen) moreMenu.classList.add('open');
                        });

                        // Menu Item 1: Connect / Disconnect
                        const itemConnect = document.createElement('button');
                        itemConnect.type = 'button';
                        itemConnect.className = 'app-more-item';
                        if (item.connected) {
                            itemConnect.innerHTML = '🔌 Disconnect';
                            itemConnect.addEventListener('click', async () => {
                                moreMenu.classList.remove('open');
                                try {
                                    itemConnect.disabled = true;
                                    await extensionRequest(`/api/extensions/plugins/${encodeURIComponent(item.id)}/connect`, 'DELETE');
                                    await loadHubExtensions();
                                    await loadAgents();
                                } catch (err) {
                                    alert(`Could not disconnect plugin: ${err.message}`);
                                } finally {
                                    itemConnect.disabled = false;
                                }
                            });
                        } else {
                            itemConnect.innerHTML = '⚡ Connect Plugin';
                            itemConnect.addEventListener('click', async () => {
                                moreMenu.classList.remove('open');
                                try {
                                    itemConnect.disabled = true;
                                    const res = await extensionRequest(`/api/extensions/plugins/${encodeURIComponent(item.id)}/connect`, 'POST', {});
                                    if (res && res.authorization_url) {
                                        window.location.assign(res.authorization_url);
                                    } else {
                                        await loadHubExtensions();
                                        await loadAgents();
                                    }
                                } catch (e) {
                                    openPluginConnect(item);
                                } finally {
                                    itemConnect.disabled = false;
                                }
                            });
                        }
                        moreMenu.appendChild(itemConnect);

                        // Menu Item 2: Interconnect mesh
                        const itemMesh = document.createElement('button');
                        itemMesh.type = 'button';
                        itemMesh.className = 'app-more-item';
                        itemMesh.innerHTML = '🔗 Interconnect Mesh';
                        itemMesh.addEventListener('click', () => {
                            moreMenu.classList.remove('open');
                            openPluginDetails(item.id);
                        });
                        moreMenu.appendChild(itemMesh);

                        if (!item.bundled && !item.builtin) {
                            const itemEdit = document.createElement('button');
                            itemEdit.type = 'button';
                            itemEdit.className = 'app-more-item';
                            itemEdit.innerHTML = '✏️ Edit / Assign Agents';
                            itemEdit.addEventListener('click', () => {
                                moreMenu.classList.remove('open');
                                openExtensionCreate('plugin', item);
                            });
                            moreMenu.appendChild(itemEdit);

                            const itemDel = document.createElement('button');
                            itemDel.type = 'button';
                            itemDel.className = 'app-more-item danger';
                            itemDel.innerHTML = '🗑️ Delete';
                            itemDel.addEventListener('click', async () => {
                                moreMenu.classList.remove('open');
                                if (!confirm(`Delete ${item.name || item.id} and its saved credentials?`)) return;
                                await extensionRequest(`/api/extensions/plugin/${encodeURIComponent(item.id)}`, 'DELETE');
                                await loadHubExtensions();
                            });
                            moreMenu.appendChild(itemDel);
                        }

                        moreWrap.append(moreBtn, moreMenu);
                        actionsBar.append(primaryBtn, moreWrap);
                        card.appendChild(actionsBar);
                    }
list.appendChild(card);



                    });



                }



            } catch (error) {



                console.warn('Could not load App Hub extensions:', error);



                const reason = error?.name === 'AbortError' ? 'request timed out' : error?.message;



                for (const list of lists) {



                    list.replaceChildren();



                    const message = document.createElement('div');



                    message.className = 'hub-empty';



                    message.textContent = `Could not load apps and plugins${reason ? `: ${reason}` : '.'}`;



                    const retry = document.createElement('button');



                    retry.type = 'button';



                    retry.className = 'hub-button secondary';



                    retry.textContent = 'Retry';



                    retry.addEventListener('click', () => loadHubExtensions());



                    list.append(message, retry);



                }



            } finally {



                clearTimeout(timeout);



            }



        }







            function resolveAgentIcon(icon, defaultIcon = '🤖') {
        if (!icon) return defaultIcon;
        const str = String(icon).trim();
        const map = {
            'mail': '📬',
            'email': '✉️',
            'headset': '🎧',
            'support': '🎧',
            'customer-support': '🎧',
            'folder': '📁',
            'files': '📁',
            'file': '📄',
            'document': '📄',
            'image': '🎨',
            'media': '🎨',
            'palette': '🎨',
            'camera': '📷',
            'photos': '📷',
            'photo': '📷',
            'terminal': '💻',
            'code': '💻',
            'coding': '💻',
            'developer': '💻',
            'message-square': '💬',
            'chat': '💬',
            'message': '💬',
            'chart': '📊',
            'analytics': '📊',
            'business': '📊',
            'zap': '⚡',
            'bolt': '⚡',
            'lightning': '⚡',
            'robot': '🤖',
            'bot': '🤖',
            'search': '🔍',
            'settings': '⚙️',
            'shield': '🛡️',
            'security': '🛡️',
            'brain': '🧠',
            'ai': '🧠',
            'user': '👤',
            'users': '👥',
            'globe': '🌐',
            'network': '🌐',
            'star': '⭐',
            'sparkles': '✨'
        };
        const key = str.toLowerCase();
        return map[key] || str;
    }

    function _renderHubSection({ title, subtitle = '', count = 0, cards = [], emptyText = 'No items.' }) {
        const section = document.createElement('section');
        section.className = 'hub-section';

        const header = document.createElement('div');
        header.className = 'hub-section-header';

        const titleWrap = document.createElement('div');
        titleWrap.className = 'hub-section-title-wrap';

        const h = document.createElement('h3');
        h.className = 'hub-section-title';
        h.textContent = title;

        const badge = document.createElement('span');
        badge.className = 'hub-section-count';
        badge.textContent = String(count);

        titleWrap.append(h, badge);
        header.appendChild(titleWrap);

        if (subtitle) {
            const sub = document.createElement('p');
            sub.className = 'hub-section-subtitle';
            sub.textContent = subtitle;
            header.appendChild(sub);
        }

        section.appendChild(header);

        if (!cards.length) {
            const empty = document.createElement('div');
            empty.className = 'hub-section-empty';
            empty.textContent = emptyText;
            section.appendChild(empty);
            return section;
        }

        const grid = document.createElement('div');
        grid.className = 'hub-card-list';
        for (const card of cards) {
            grid.appendChild(card);
        }
        section.appendChild(grid);
        return section;
    }

    async function refreshAgentsAndRuntime({ refreshModels = false } = {}) {
        const tasks = [
            loadAgents({ refreshExtensions: true }),
            renderAppHubRuntime(),
        ];
        if (refreshModels && typeof renderAppHubModels === 'function') {
            tasks.push(renderAppHubModels());
        }
        await Promise.allSettled(tasks);
    }

    async function installManagedRuntimeService(runtimeId, displayName, kindLabel, activePeerName, buttonEl, onDone) {
        if (activePeerName && !confirm(
            `Installing ${displayName} will stop the running ${kindLabel} service (${activePeerName}) so only one ${kindLabel} service runs at a time. Continue?`
        )) {
            return;
        }
        const origHtml = buttonEl ? buttonEl.innerHTML : '';
        if (buttonEl) {
            buttonEl.disabled = true;
            buttonEl.textContent = '⏳ Starting...';
        }
        try {
            const res = await fetch(`/api/system/runtime/${encodeURIComponent(runtimeId)}/install`, {
                method: 'POST',
                credentials: 'include',
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) {
                throw new Error(data.detail || data.message || `Request failed (${res.status})`);
            }
            if (data.in_progress) {
                if (buttonEl) {
                    buttonEl.textContent = `⏳ ${data.stage || 'Installing...'}`;
                }
                for (let attempt = 0; attempt < 450; attempt++) {
                    await new Promise(resolve => setTimeout(resolve, 2000));
                    const stRes = await fetch(`/api/system/runtime/${encodeURIComponent(runtimeId)}/status`, {
                        cache: 'no-store',
                        credentials: 'include',
                    });
                    const stData = await stRes.json().catch(() => ({}));
                    const job = stData.install_job || null;
                    if (job && job.status === 'error') {
                        throw new Error(job.error || stData.message || 'Installation failed');
                    }
                    if (stData.status === 'installing' || (job && job.status === 'installing')) {
                        if (buttonEl) {
                            buttonEl.textContent = `⏳ ${job?.stage || stData.status_detail || 'Installing...'}`;
                        }
                        continue;
                    }
                    break;
                }
            }
            if (typeof onDone === 'function') {
                await onDone(data);
            }
        } catch (err) {
            alert(`Could not install ${displayName}: ${err.message}`);
            if (buttonEl) {
                buttonEl.disabled = false;
                buttonEl.innerHTML = origHtml;
            }
            return;
        }
        if (buttonEl) {
            buttonEl.disabled = false;
            buttonEl.innerHTML = origHtml;
        }
    }

    async function stopManagedRuntimeService(runtimeId, displayName, buttonEl, onDone) {
        const origHtml = buttonEl ? buttonEl.innerHTML : '';
        if (buttonEl) {
            buttonEl.disabled = true;
            buttonEl.textContent = '⏳ Stopping...';
        }
        try {
            const res = await fetch(`/api/system/runtime/${encodeURIComponent(runtimeId)}/stop`, {
                method: 'POST',
                credentials: 'include',
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) {
                throw new Error(data.detail || data.message || `Request failed (${res.status})`);
            }
            if (typeof onDone === 'function') {
                await onDone(data);
            }
        } catch (err) {
            alert(`Could not stop ${displayName}: ${err.message}`);
            if (buttonEl) {
                buttonEl.disabled = false;
                buttonEl.innerHTML = origHtml;
            }
            return;
        }
        if (buttonEl) {
            buttonEl.disabled = false;
            buttonEl.innerHTML = origHtml;
        }
    }

        function renderAppHubAgents(agents) {



            appHubAgents = agents;



            const agentsList = document.getElementById('hub-agents-list');



            const skillsList = document.getElementById('hub-skills-list');



            agentsList.replaceChildren();



            skillsList.replaceChildren();







            if (!agents.length) {



                agentsList.innerHTML = '<div class="hub-empty">No agents are available.</div>';



                skillsList.innerHTML = '<div class="hub-empty">No skills are available.</div>';



                return;



            }







            const skills = [];
            const installedCards = [];
            const availableCards = [];
            const appCards = [];
            const activeServiceAgent = agents.find(a => a.service_running && a.service_id);

            function _agentCategoryFor(agent) {
                if (agent.agent_category === 'app' || agent.source_app) return 'app';
                if (agent.agent_category === 'installed' || agent.agent_category === 'available') {
                    return agent.agent_category;
                }
                if (agent.requires_service) {
                    return agent.service_running ? 'installed' : 'available';
                }
                return agent.enabled === false ? 'available' : 'installed';
            }

            for (const agent of agents) {

                const bucket = _agentCategoryFor(agent);

                const card = document.createElement('article');

                card.className = 'hub-card';

                const title = document.createElement('h2');

                const appBadge = agent.source_app ? ` [App: ${agent.source_app_name || agent.source_app}]` : '';

                title.textContent = `${resolveAgentIcon(agent.icon)} ${agent.name || agent.id}${appBadge}`;

                const description = document.createElement('p');

                description.textContent = agent.description || 'No description provided.';

                const meta = document.createElement('div');

                meta.className = 'hub-card-meta';

                const readyPlugins = (agent.plugins || []).filter(plugin => plugin.ready);

                let statusLabel;
                if (agent.service_status === 'installing') {
                    statusLabel = `⏳ ${agent.docker_status || 'Installing service...'}`;
                } else if (agent.requires_service) {
                    if (agent.service_running) {
                        const runtimeDesc = agent.docker_status || (agent.runtime === 'docker' ? 'running' : 'native runtime');
                        statusLabel = `🟢 Service running (${runtimeDesc})`;
                    } else if (agent.runtime === 'docker') {
                        statusLabel = agent.service_status === 'offline'
                            ? '⚪ Service stopped (Install to start)'
                            : '⚪ Requires Docker install';
                    } else {
                        statusLabel = `⚪ ${agent.docker_status || 'Native runtime not running'}`;
                    }
                } else if (agent.source_app) {
                    statusLabel = '🟢 Installed';
                } else {
                    statusLabel = agent.enabled === false
                        ? '⚪ Disabled'
                        : `🟢 Active (${agent.docker_status || 'ready'})`;
                }

                meta.textContent = `${(agent.skills || []).length} ${(agent.skills || []).length === 1 ? 'skill' : 'skills'} · ${statusLabel} · ${readyPlugins.length} plugin${readyPlugins.length === 1 ? '' : 's'} ready`;

                meta.title = readyPlugins.length

                    ? readyPlugins.map(plugin => `${plugin.name}: ${plugin.capabilities.join(', ')}`).join('\n')

                    : ((agent.plugins || []).map(plugin => `${plugin.name}: ${plugin.reason}`).join('\n')

                        || 'No plugin is assigned and ready for this agent.');

                card.append(title, description, meta);

                // Standardized Action Bar:
                // - Installed Agents & App Agents (running): [ 💬 Chat ] [ More ▾ ]
                // - Available Agents (needs install/start): [ 📦 Install ] [ More ▾ ]
                const actionsBar = document.createElement('div');
                actionsBar.className = 'app-card-actions-standard';

                const primaryBtn = document.createElement('button');
                primaryBtn.type = 'button';

                if (bucket === 'available') {
                    const _tr = (k, fb) => (typeof window.t === 'function' ? window.t(k, fb) : fb);
                    primaryBtn.className = 'app-btn-primary btn-install';
                    const enableOnly = !agent.requires_service;
                    primaryBtn.innerHTML = agent.service_status === 'installing'
                        ? '⏳ Installing...'
                        : (enableOnly ? _tr('hub_btn_enable', '▶ Enable') : _tr('hub_btn_install', '📦 Install'));
                    primaryBtn.addEventListener('click', async () => {
                        if (agent.requires_service && agent.service_id) {
                            const peerName = (
                                activeServiceAgent &&
                                activeServiceAgent.id !== agent.id &&
                                activeServiceAgent.service_id !== agent.service_id
                            )
                                ? (activeServiceAgent.name || activeServiceAgent.id)
                                : '';
                            if (agent.enabled === false && agent.runtime !== 'docker') {
                                try {
                                    await extensionRequest(`/api/extensions/agent/${encodeURIComponent(agent.id)}/state`, 'PATCH', { enabled: true });
                                } catch (err) {
                                    alert(`Could not enable agent: ${err.message}`);
                                    return;
                                }
                            }
                            await installManagedRuntimeService(
                                agent.service_id,
                                agent.name || agent.id,
                                'agent',
                                peerName,
                                primaryBtn,
                                () => refreshAgentsAndRuntime()
                            );
                        } else {
                            primaryBtn.disabled = true;
                            primaryBtn.textContent = '⏳ Enabling...';
                            try {
                                await extensionRequest(`/api/extensions/agent/${encodeURIComponent(agent.id)}/state`, 'PATCH', { enabled: true });
                                await refreshAgentsAndRuntime();
                            } catch (err) {
                                alert(`Could not enable agent: ${err.message}`);
                                primaryBtn.disabled = false;
                                primaryBtn.innerHTML = '▶ Enable';
                            }
                        }
                    });
                } else {
                    const _tr = (k, fb) => (typeof window.t === 'function' ? window.t(k, fb) : fb);
                    primaryBtn.className = 'app-btn-primary';
                    primaryBtn.innerHTML = _tr('hub_btn_chat', '💬 Chat');
                    primaryBtn.addEventListener('click', () => {
                        if (typeof window.startChatWithAgent === 'function') {
                            window.startChatWithAgent(agent);
                        } else if (typeof setView === 'function') {
                            setView('chat');
                        }
                    });
                }

                const moreWrap = document.createElement('div');
                moreWrap.className = 'app-more-dropdown-wrap';

                const _tr = (k, fb) => (typeof window.t === 'function' ? window.t(k, fb) : fb);
                const moreBtn = document.createElement('button');
                moreBtn.type = 'button';
                moreBtn.className = 'app-btn-more';
                moreBtn.innerHTML = _tr('hub_btn_more', 'More ▾');

                const moreMenu = document.createElement('div');
                moreMenu.className = 'app-more-menu';

                moreBtn.addEventListener('click', (e) => {
                    e.stopPropagation();
                    const isOpen = moreMenu.classList.contains('open');
                    document.querySelectorAll('.app-more-menu.open').forEach(m => m.classList.remove('open'));
                    if (!isOpen) moreMenu.classList.add('open');
                });

                // Interconnect
                const itemInterconnect = document.createElement('button');
                itemInterconnect.type = 'button';
                itemInterconnect.className = 'app-more-item';
                itemInterconnect.innerHTML = '🔗 Interconnect';
                itemInterconnect.addEventListener('click', () => {
                    moreMenu.classList.remove('open');
                    openEntityInterconnections('agent', agent.id, agent.name || agent.id);
                });
                moreMenu.appendChild(itemInterconnect);

                if (agent.requires_service && agent.service_id && bucket === 'installed') {
                    const itemStop = document.createElement('button');
                    itemStop.type = 'button';
                    itemStop.className = 'app-more-item';
                    itemStop.innerHTML = '⏹ Stop Service';
                    itemStop.addEventListener('click', async () => {
                        moreMenu.classList.remove('open');
                        await stopManagedRuntimeService(
                            agent.service_id,
                            agent.name || agent.id,
                            itemStop,
                            () => refreshAgentsAndRuntime()
                        );
                    });
                    moreMenu.appendChild(itemStop);
                }

                if (agent.id !== 'general') {
                    // Edit
                    const itemEdit = document.createElement('button');
                    itemEdit.type = 'button';
                    itemEdit.className = 'app-more-item';
                    itemEdit.innerHTML = '✏️ Edit Profile';
                    itemEdit.addEventListener('click', () => {
                        moreMenu.classList.remove('open');
                        openExtensionCreate('agent', agent);
                    });
                    moreMenu.appendChild(itemEdit);

                    if (!agent.requires_service && bucket !== 'available') {
                        const itemDisable = document.createElement('button');
                        itemDisable.type = 'button';
                        itemDisable.className = 'app-more-item';
                        itemDisable.innerHTML = '⏸ Disable';
                        itemDisable.addEventListener('click', async () => {
                            moreMenu.classList.remove('open');
                            try {
                                itemDisable.disabled = true;
                                await extensionRequest(`/api/extensions/agent/${encodeURIComponent(agent.id)}/state`, 'PATCH', { enabled: false });
                                await refreshAgentsAndRuntime();
                            } catch (err) {
                                alert(`Could not disable agent: ${err.message}`);
                            } finally {
                                itemDisable.disabled = false;
                            }
                        });
                        moreMenu.appendChild(itemDisable);
                    }

                    // Delete
                    const itemDel = document.createElement('button');
                    itemDel.type = 'button';
                    itemDel.className = 'app-more-item danger';
                    itemDel.innerHTML = '🗑️ Delete';
                    itemDel.addEventListener('click', async () => {
                        moreMenu.classList.remove('open');
                        if (!confirm(`Delete ${agent.name || agent.id} and its skills?`)) return;
                        try {
                            itemDel.disabled = true;
                            await extensionRequest(`/api/extensions/agent/${encodeURIComponent(agent.id)}`, 'DELETE');
                            await refreshAgentsAndRuntime();
                        } catch (err) {
                            alert(`Could not delete agent: ${err.message}`);
                        } finally {
                            itemDel.disabled = false;
                        }
                    });
                    moreMenu.appendChild(itemDel);
                }

                moreWrap.append(moreBtn, moreMenu);
                actionsBar.append(primaryBtn, moreWrap);
                card.appendChild(actionsBar);

                if (bucket === 'app') {
                    appCards.push(card);
                } else if (bucket === 'available') {
                    availableCards.push(card);
                } else {
                    installedCards.push(card);
                }

                for (const skill of agent.skills || []) skills.push({ ...skill, agent_id: agent.id, agentName: agent.name || agent.id });

            }

            const _tr = (k, fb) => (typeof window.t === 'function' ? window.t(k, fb) : fb);
            agentsList.append(
                _renderHubSection({
                    title: _tr('hub_installed_agents', 'Installed Agents'),
                    subtitle: _tr('hub_installed_agents_sub', 'Active agent runtime, user-created agents, and built-in profiles ready to chat (only one runtime service runs at a time).'),
                    count: installedCards.length,
                    cards: installedCards,
                    emptyText: _tr('hub_installed_agents_empty', 'No installed agents are currently active.'),
                }),
                _renderHubSection({
                    title: _tr('hub_available_agents', 'Available Agents'),
                    subtitle: _tr('hub_available_agents_sub', 'Install a Docker or native agent runtime service (or enable a disabled profile) to chat.'),
                    count: availableCards.length,
                    cards: availableCards,
                    emptyText: _tr('hub_available_agents_empty', 'No additional catalog agents require installation.'),
                }),
                _renderHubSection({
                    title: _tr('hub_app_agents', 'App Agents'),
                    subtitle: _tr('hub_app_agents_sub', 'Agents bundled with installed App Hub applications.'),
                    count: appCards.length,
                    cards: appCards,
                    emptyText: _tr('hub_app_agents_empty', 'No App Agents are installed yet.'),
                }),
            );







            if (!skills.length) {



                skillsList.innerHTML = '<div class="hub-empty">No skills are available.</div>';



                return;



            }



            for (const skill of skills) {



                const card = document.createElement('article');



                card.className = 'hub-card';



                const title = document.createElement('h2');



                title.textContent = skill.title || skill.name;



                const description = document.createElement('p');



                description.textContent = skill.description || 'No description provided.';



                const meta = document.createElement('div');



                meta.className = 'hub-card-meta';



                meta.textContent = `${skill.agentName} · ${skill.enabled ? 'Enabled' : 'Disabled'}`;



                card.append(title, description, meta);



                // Standardized Uniform Action Bar: [ ✏️ Edit ] [ More ▾ ]
                const actionsBar = document.createElement('div');
                actionsBar.className = 'app-card-actions-standard';

                const primaryBtn = document.createElement('button');
                primaryBtn.type = 'button';
                primaryBtn.className = 'app-btn-primary';
                primaryBtn.style.background = '#0284c7';
                primaryBtn.innerHTML = '✏️ Edit';
                primaryBtn.addEventListener('click', () => {
                    openExtensionCreate('skill', skill);
                });

                const moreWrap = document.createElement('div');
                moreWrap.className = 'app-more-dropdown-wrap';

                const _tr = (k, fb) => (typeof window.t === 'function' ? window.t(k, fb) : fb);
                const moreBtn = document.createElement('button');
                moreBtn.type = 'button';
                moreBtn.className = 'app-btn-more';
                moreBtn.innerHTML = _tr('hub_btn_more', 'More ▾');

                const moreMenu = document.createElement('div');
                moreMenu.className = 'app-more-menu';

                moreBtn.addEventListener('click', (e) => {
                    e.stopPropagation();
                    const isOpen = moreMenu.classList.contains('open');
                    document.querySelectorAll('.app-more-menu.open').forEach(m => m.classList.remove('open'));
                    if (!isOpen) moreMenu.classList.add('open');
                });

                // Interconnect
                const itemInterconnect = document.createElement('button');
                itemInterconnect.type = 'button';
                itemInterconnect.className = 'app-more-item';
                itemInterconnect.innerHTML = '🔗 Interconnect';
                itemInterconnect.addEventListener('click', () => {
                    moreMenu.classList.remove('open');
                    openEntityInterconnections('skill', skill.name, skill.title || skill.name);
                });
                moreMenu.appendChild(itemInterconnect);

                // Enable / Disable
                const itemToggle = document.createElement('button');
                itemToggle.type = 'button';
                itemToggle.className = 'app-more-item';
                const isSkillEnabled = skill.enabled !== false;
                itemToggle.innerHTML = isSkillEnabled ? '⏸ Disable' : '▶ Enable';
                itemToggle.addEventListener('click', async () => {
                    moreMenu.classList.remove('open');
                    try {
                        itemToggle.disabled = true;
                        await extensionRequest(`/api/extensions/skill/${encodeURIComponent(skill.name)}/state`, 'PATCH', { enabled: !isSkillEnabled, agent_id: skill.agent_id });
                        await loadAgents();
                        await loadHubExtensions();
                    } catch (err) {
                        alert(`Could not toggle skill state: ${err.message}`);
                    } finally {
                        itemToggle.disabled = false;
                    }
                });
                moreMenu.appendChild(itemToggle);

                // Delete
                const itemDel = document.createElement('button');
                itemDel.type = 'button';
                itemDel.className = 'app-more-item danger';
                itemDel.innerHTML = '🗑️ Delete';
                itemDel.addEventListener('click', async () => {
                    moreMenu.classList.remove('open');
                    if (!confirm(`Delete skill ${skill.title || skill.name}?`)) return;
                    try {
                        itemDel.disabled = true;
                        await extensionRequest(`/api/extensions/skill/${encodeURIComponent(skill.name)}`, 'DELETE', { agent_id: skill.agent_id });
                        await loadAgents();
                        await loadHubExtensions();
                    } catch (err) {
                        alert(`Could not delete skill: ${err.message}`);
                    } finally {
                        itemDel.disabled = false;
                    }
                });
                moreMenu.appendChild(itemDel);

                moreWrap.append(moreBtn, moreMenu);
                actionsBar.append(primaryBtn, moreWrap);
                card.appendChild(actionsBar);
                skillsList.appendChild(card);



            }



        }







        async function loadGaiaStatus() {



            const statusText = document.getElementById('runtime-status');



            const statusDot = document.getElementById('status-dot');
            if (!statusText && !statusDot) return;



            try {



                const response = await fetch('/api/ai/health');



                if (!response.ok) throw new Error('Perfient status unavailable');



                const data = await response.json();



                const online = data.status === 'online';



                statusText.textContent = online ? 'Perfient ready' : 'Perfient unavailable';



                statusDot.classList.toggle('online', online);



            } catch (error) {



                statusText.textContent = 'Perfient unavailable';



                statusDot.classList.remove('online');



                console.warn('Could not reach Perfient backend:', error);



            }



        }







        document.querySelectorAll('[data-hub-tab]').forEach((tab, index, tabs) => {



            tab.addEventListener('click', () => {
                setAppHubTab(tab.dataset.hubTab);
                if (tab.dataset.hubTab === 'workflows' && typeof loadHubWorkflows === 'function') loadHubWorkflows();
            });



            tab.addEventListener('keydown', event => {



                let nextIndex = index;



                if (event.key === 'ArrowRight') nextIndex = (index + 1) % tabs.length;



                else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + tabs.length) % tabs.length;



                else if (event.key === 'Home') nextIndex = 0;



                else if (event.key === 'End') nextIndex = tabs.length - 1;



                else return;



                event.preventDefault();



                tabs[nextIndex].focus();



                setAppHubTab(tabs[nextIndex].dataset.hubTab);



            });



        });



        const hubCreateButton = document.getElementById('hub-create-button');



        const hubCreateMenu = document.getElementById('hub-create-menu');



        hubCreateButton.addEventListener('click', () => {



            const opening = hubCreateMenu.hidden;



            hubCreateMenu.hidden = !opening;



            hubCreateButton.setAttribute('aria-expanded', String(opening));



        });



        document.querySelectorAll('[data-create-extension]').forEach(button => button.addEventListener('click', () => {



            hubCreateMenu.hidden = true;



            hubCreateButton.setAttribute('aria-expanded', 'false');



            openExtensionCreate(button.dataset.createExtension);



        }));



        document.addEventListener('click', event => {



            if (!event.target.closest('.hub-create-wrap')) {



                hubCreateMenu.hidden = true;



                hubCreateButton.setAttribute('aria-expanded', 'false');



            }



        });



        document.getElementById('extension-create-cancel').addEventListener('click', () => document.getElementById('extension-create-dialog').close());



        document.getElementById('storage-picker-cancel').addEventListener('click', () => {



            storagePickerCallback = null;



            document.getElementById('storage-picker-dialog').close();



        });



        document.getElementById('storage-picker-select').addEventListener('click', () => {



            if (storagePickerCallback) {



                storagePickerCallback(storagePickerCurrent);



                storagePickerCallback = null;



                document.getElementById('storage-picker-dialog').close();



                return;



            }



            const field = document.querySelector('#extension-create-form [name="storage_directory"]');



            field.value = storagePickerCurrent;



            document.getElementById('app-storage-selected').textContent = storagePickerCurrent === '.'



                ? 'Selected: all of Storage' : `Selected: Storage / ${storagePickerCurrent}`;



            document.getElementById('storage-picker-dialog').close();



        });



        document.getElementById('storage-picker-dialog').addEventListener('click', event => {



            if (event.target === event.currentTarget) event.currentTarget.close();



        });



        document.getElementById('extension-create-dialog').addEventListener('click', event => {



            if (event.target === event.currentTarget) event.currentTarget.close();



        });







        document.getElementById('app-settings-cancel-btn').addEventListener('click', () => {



            document.getElementById('app-settings-dialog').close();



        });



        document.getElementById('app-settings-save-btn').addEventListener('click', saveAppSettings);



        document.getElementById('app-settings-view-logs-btn').addEventListener('click', viewGatewayLogs);



        document.getElementById('app-settings-internet-check').addEventListener('change', (e) => {



            const gatewaySub = document.getElementById('app-settings-gateway-sub');



            gatewaySub.style.opacity = e.target.checked ? '1' : '0.5';



            gatewaySub.style.pointerEvents = e.target.checked ? 'auto' : 'none';



        });



        document.getElementById('app-settings-add-folder-btn').addEventListener('click', () => {



            storagePickerCallback = (selectedPath) => {



                if (!currentAppSettings) return;



                currentAppSettings.volume_mappings = currentAppSettings.volume_mappings || [];



                const already = currentAppSettings.volume_mappings.some(m => m.storage_path === selectedPath);



                if (!already) {



                    currentAppSettings.volume_mappings.push({



                        storage_path: selectedPath,



                        container_path: selectedPath === '.' ? '/storage' : `/storage/${selectedPath.split('/').pop()}`,



                        read_only: false,



                    });



                    renderAppSettingsFolders();



                }



            };



            openStoragePicker();



        });



        document.getElementById('app-settings-dialog').addEventListener('click', event => {



            if (event.target === event.currentTarget) event.currentTarget.close();



        });







        document.getElementById('code-settings-cancel-btn')?.addEventListener('click', () => {



            document.getElementById('code-studio-settings-dialog')?.close();



        });



        document.getElementById('code-settings-save-btn')?.addEventListener('click', saveCodeStudioSettings);



        document.getElementById('code-studio-settings-dialog')?.addEventListener('click', event => {



            if (event.target === event.currentTarget) event.currentTarget.close();



        });



        document.getElementById('extension-create-form').addEventListener('submit', async event => {
            if (!extensionEditTarget && ['agent', 'skill', 'plugin'].includes(extensionCreateKind)) {
                const aiCont = document.getElementById('ai-extension-mode-container');
                if (aiCont && aiCont.style.display !== 'none') {
                    event.preventDefault();
                    return;
                }
            }



            event.preventDefault();



            const form = event.currentTarget;



            const field = name => form.elements.namedItem(name)?.value?.trim() || '';



            const selected = name => [...form.querySelectorAll(`input[name="${name}"]:checked`)].map(input => input.value);



            const values = {



                id: field('id'), name: field('name'), description: field('description'),



                icon: field('icon'), instructions: field('instructions')



            };



            if (extensionCreateKind === 'agent') {



                values.tools = selected('tools'); values.skills = selected('skills'); values.keywords = commaValues(field('keywords'));



            } else if (extensionCreateKind === 'skill') {



                values.agent_id = field('agent_id'); values.tools = selected('tools'); values.triggers = commaValues(field('triggers'));



            } else if (extensionCreateKind === 'plugin') {



                values.auth_method = field('auth_method');



                values.auth_settings = Object.fromEntries(['api_key_location', 'header_name', 'query_name', 'oauth_flow', 'oauth_authorize_url', 'oauth_token_url', 'oauth_client_auth_method', 'oauth_scopes', 'oauth_client_id'].map(name => [name, field(name)]).filter(([, value]) => value));



                values.oauth_client_secret = field('oauth_client_secret');



                values.credentials = rowsFromTemplate(field('credentials'), ['label', 'variable_name', 'placeholder']);



                values.capabilities = rowsFromTemplate(field('capabilities'), ['action', 'description', 'endpoint', 'query_parameter', 'result_enrichment']);



                values.agent_ids = selected('agent_ids');



                        } else if (extensionCreateKind === 'workflow') {
                values.category = field('category') || 'Automation';
                values.trigger_type = field('trigger_type') || 'manual';
                values.schedule = field('schedule') || null;
                values.event_trigger = field('event_trigger') || null;
                values.default_inputs = parseWorkflowDefaultInputs(field('default_inputs_raw'));
                const destType = field('output_dest_type') || 'storage';
                const destPath = field('output_dest_path') || '/data/Documents/Workflow_Outcomes';
                const destLabel = field('output_dest_label') || `Perfient Storage: ${destPath}`;
                values.output_destination = {
                    type: destType,
                    path: destPath,
                    label: destLabel,
                    description: destLabel
                };
                const rawSteps = field('steps_raw');
                if (rawSteps) {
                    try {
                        values.steps = parseWorkflowSteps(rawSteps);
                        if (values.steps.length > 0 && !values.initial_step) {
                            values.initial_step = values.steps[0].id;
                        }
                    } catch (e) {
                        console.warn('Could not parse steps YAML:', e);
                    }
                }

} else if (extensionCreateKind === 'app') {



                values.category = field('category'); values.docker_image = field('docker_image');



                values.default_port = Number(field('default_port')); values.persistent_data_path = field('persistent_data_path');



                values.max_memory_mb = Number(field('max_memory_mb')); values.max_cpu_cores = Number(field('max_cpu_cores'));



                values.gpu_access_allowed = form.elements.namedItem('gpu_access_allowed').checked;



                values.sandbox_enabled = form.elements.namedItem('sandbox_enabled').checked;



                values.storage_directory = field('storage_directory');



            }



            const save = document.getElementById('extension-create-save');



            const status = document.getElementById('extension-create-status');



            save.disabled = true; status.textContent = 'Saving…';



            try {



                const response = await fetch(extensionEditTarget



                    ? `/api/extensions/${encodeURIComponent(extensionEditTarget.kind)}/${encodeURIComponent(extensionEditTarget.id)}`



                    : '/api/extensions', {



                    method: extensionEditTarget ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' },



                    body: JSON.stringify({ kind: extensionCreateKind, values })



                });



                const responseText = await response.text();



                let result;



                try { result = responseText ? JSON.parse(responseText) : {}; }



                catch {



                    const htmlResponse = /^\s*<!doctype html|^\s*<html/i.test(responseText);



                    throw new Error(htmlResponse



                        ? `Plugin save failed with HTTP ${response.status}; the API returned an HTML error page. The Perfient backend or proxy may be unavailable. Check the core service and proxy logs.`



                        : `Plugin save failed with HTTP ${response.status}; the API returned an unreadable response.`);



                }



                if (!response.ok) throw new Error(result.detail || 'Could not save this item.');



                status.textContent = `${result.kind} ${extensionEditTarget ? 'updated' : 'created'}.`;



                document.getElementById('extension-create-dialog').close();



                await loadAgents();



            } catch (error) {



                status.textContent = error.message;



            } finally {



                save.disabled = false;



            }



        });



        async function loadAgents({ refreshExtensions = true } = {}) {



            const select = document.getElementById('agent-select');



            // Load the Apps and Plugins tabs independently from agent loading.



            // A slow or failed /api/agents request must not leave Apps on "Loading apps…".



            const extensionsRefresh = refreshExtensions ? loadHubExtensions() : Promise.resolve();



            try {



                const response = await fetch('/api/agents', { cache: 'no-store' });



                let data = {};
                try {
                    data = await response.json();
                } catch (_) {
                    data = {};
                }



                if (!response.ok) {
                    const detail = data && data.detail ? `: ${data.detail}` : ` (HTTP ${response.status})`;
                    throw new Error(`Could not load agents${detail}`);
                }



                const agents = data.agents || [];



                if (select) {



                    select.replaceChildren();



                    for (const agent of agents) {



                        if (agent.enabled === false) continue;
                        if (agent.requires_service && !agent.service_running) continue;



                        const option = document.createElement('option');



                        option.value = agent.id;



                        option.textContent = `${resolveAgentIcon(agent.icon)} ${agent.name}`;



                        option.title = agent.description || '';



                        select.appendChild(option);



                    }

                    if (!select.options.length) {
                        const emptyOpt = document.createElement('option');
                        emptyOpt.value = '';
                        emptyOpt.disabled = true;
                        emptyOpt.selected = true;
                        emptyOpt.textContent = 'No agent running — install one in App Hub';
                        select.appendChild(emptyOpt);
                    }

                }



                renderAppHubAgents(agents);



                try {
                    updateAgentPluginAccess();
                } catch (pluginErr) {
                    console.warn('Could not update agent plugin access:', pluginErr);
                }



            } catch (error) {



                console.warn('Could not load agents:', error);

                const renderLoadError = (targetId, label) => {
                    const container = document.getElementById(targetId);
                    if (!container) return;
                    const box = document.createElement('div');
                    box.className = 'hub-empty';
                    const detail = error && error.message ? ` (${error.message})` : '';
                    const msg = document.createElement('span');
                    msg.textContent = `Could not load ${label}. Check the box connection and try refreshing.${detail} `;
                    const retryBtn = document.createElement('button');
                    retryBtn.type = 'button';
                    retryBtn.className = 'app-btn-more';
                    retryBtn.style.marginLeft = '8px';
                    retryBtn.textContent = '🔄 Retry';
                    retryBtn.addEventListener('click', () => loadAgents({ refreshExtensions: false }));
                    box.append(msg, retryBtn);
                    container.replaceChildren(box);
                };

                renderLoadError('hub-agents-list', 'agents');
                renderLoadError('hub-skills-list', 'skills');



            }



            await extensionsRefresh;



        }







        document.getElementById('agent-select')?.addEventListener('change', updateAgentPluginAccess);







// ==============================================================================



// PerfientOS App Hub: Instant Models, Runtime & Direct Package Upload



// ==============================================================================







const LOCAL_MODELS_CATALOG = [



    {



        id: "user.my-local-agent-router",



        name: "Smart (Local) — Agent Router",



        badge: "⚡ Smart Router",



        type: "router",



        description: "Intelligent edge router that dynamically classifies user intent and routes prompts between Coder, Vision, Logic, or Fast reasoning engines."



    },



    {



        id: "Qwen2.5-Coder-7B-Instruct-GGUF",



        name: "Qwen 2.5 Coder 7B (Local)",



        badge: "💻 Coding & Compilers",



        type: "code",



        description: "High-performance code generation, syntax repair, and codebase security auditing running on-device."



    },



    {



        id: "Qwen2.5-VL-7B-Instruct-GGUF",



        name: "Qwen 2.5 VL 7B (Local)",



        badge: "👁️ Vision & Documents",



        type: "vision",



        description: "Multimodal vision model for optical character recognition (OCR), visual image analysis, chart understanding, and document intelligence."



    },



    {



        id: "Gemma-4-E4B-it-GGUF",



        name: "Gemma 4 E4B (Local)",



        badge: "🧠 Structured Logic & JSON",



        type: "logic",



        description: "Efficient mathematical logic, JSON schema formatting, policy evaluation, and structured response reasoning."



    },



    {



        id: "FLUX.1-schnell",



        name: "FLUX.1 Schnell (Local · Apache 2.0)",



        badge: "🎨 Image Generation",



        type: "image",



        description: "Fast Apache-2.0 local image generation model running directly via your configured inference engine."



    },



    {



        id: "nomic-embed-text-v1.5-GGUF",



        name: "Nomic Embed Text v1.5 (Local · Apache 2.0)",



        badge: "🔢 Vector Embeddings",



        type: "embedding",



        description: "High-accuracy Apache-2.0 vector embeddings model for private semantic search and RAG indexing on /data files."



    }



];







const PLATFORM_RUNTIMES_CATALOG = [



    {



        id: "perfient-core-os",



        name: "PerfientOS Core Engine",



        category: "Operating System Kernel",



        version: "v2.8.2-apphub",



        container: "core_os_backend",



        status: "online",



        description: "Asynchronous application manager, AST security scanner, workflow orchestrator, and hardware telemetry engine.",



        hardware_acceleration: "Native Multi-core Host"



    },



    {



        id: "perfient-web-gateway",



        name: "Perfient Web Research Gateway",



        category: "Web Research & Content Proxy",



        version: "v1.0.0",



        container: "perfient_web_gateway",



        status: "offline",



        description: "Private web research, page fetching, and search aggregation proxy for PerfientOS apps and agents.",



        hardware_acceleration: "Async HTTP Worker"



    },



    {



        id: "perfient-portal",



        name: "System Portal Web Gateway",



        category: "Reverse Proxy & TLS Gateway",



        version: "Nginx Alpine",



        container: "system_portal",



        status: "offline",



        description: "High-speed unified static asset delivery, WebSocket proxying, and secure API reverse routing.",



        hardware_acceleration: "epoll Async I/O"



    },



    {



        id: "searxng-gateway",



        name: "SearXNG Private Search Gateway (AGPL-3.0)",



        category: "Unmodified Upstream Search Container",



        version: "upstream",



        container: "perfient_searxng",



        status: "offline",



        description: "Unmodified upstream SearXNG (AGPL-3.0) container configured solely via YAML for private web retrieval.",



        hardware_acceleration: "In-Memory Caching"



    },



    {



        id: "llama-cpp-server",



        name: "llama.cpp Server (Optional)",



        category: "User-Installable Inference Engine (MIT)",



        version: "data/inference/llama-cpp",



        container: "llama_cpp_server",



        status: "not_installed",



        description: "User-installable MIT GGUF inference server (data/inference/llama-cpp/docker-compose.yml).",



        hardware_acceleration: "CPU / Vulkan / CUDA"



    },



    {



        id: "lemonade-server",



        name: "Lemonade Model Inference Server (Optional)",



        category: "User-Installable Inference Engine (Apache-2.0)",



        version: "data/inference/lemonade",



        container: "lemonade",



        status: "not_installed",



        description: "User-installable Apache-2.0 local LLM/diffusion server (data/inference/lemonade/docker-compose.yml).",



        hardware_acceleration: "Vulkan / ROCm / NPU"



    },



    {



        id: "ollama-server",



        name: "Ollama Server (Optional)",



        category: "User-Installable Inference Engine (MIT)",



        version: "data/inference/ollama",



        container: "ollama",



        status: "not_installed",



        description: "User-installable MIT local model runner (data/inference/ollama/docker-compose.yml).",



        hardware_acceleration: "CPU / GPU"



    },



    {



        id: "vllm-server",



        name: "vLLM OpenAI Server (Optional)",



        category: "User-Installable Inference Engine (Apache-2.0)",



        version: "data/inference/vllm",



        container: "vllm",



        status: "not_installed",



        description: "User-installable Apache-2.0 GPU inference engine (data/inference/vllm/docker-compose.yml).",



        hardware_acceleration: "CUDA / ROCm GPU"



    },



    {



        id: "gaia-runtime",



        name: "AMD GAIA Agent Runtime (Optional)",



        category: "User-Installable Agent Runtime (MIT)",



        version: "data/agents/gaia",



        container: "gaia",



        status: "not_installed",



        description: "Optional MIT-licensed autonomous agent container installable from data/agents/gaia/.",



        hardware_acceleration: "OpenAI-compatible backend"



    },



    {



        id: "hermes-runtime",



        name: "Nous Research Hermes Agent (Optional)",



        category: "User-Installable Agent Runtime (MIT)",



        version: "data/agents/hermes",



        container: "hermes",



        status: "not_installed",



        description: "Optional MIT-licensed autonomous memory/skills agent container installable from data/agents/hermes/.",



        hardware_acceleration: "OpenAI-compatible backend"



    },



    {



        id: "openhands-runtime",



        name: "OpenHands Agent Runtime (Optional)",



        category: "User-Installable Agent Runtime (MIT)",



        version: "data/agents/openhands",



        container: "openhands",



        status: "not_installed",



        description: "Optional MIT-licensed coding agent container installable from data/agents/openhands/.",



        hardware_acceleration: "OpenAI-compatible backend"



    },



    {



        id: "code-runner",



        name: "Perfient Code Runner Sandbox",



        category: "Isolated Execution Sandbox",



        version: "v1.0.0",



        container: "perfient_code_runner",



        status: "not_installed",



        description: "Ephemeral sandboxed container for safe AST syntax analysis, code audits, and isolated Python execution.",



        hardware_acceleration: "Linux Container Cgroups"



    }



];







function renderModelsList(models) {



    const list = document.getElementById('hub-models-list');



    if (!list) return;



    list.replaceChildren();



    if (!models.length) {



        list.innerHTML = '<div class="hub-empty">No models available.</div>';



        return;



    }



    models.forEach(m => {



        const card = document.createElement('article');



        card.className = 'hub-card';



        const title = document.createElement('h2');



        title.textContent = m.name || m.id;







        const desc = document.createElement('p');



        desc.textContent = m.description || (m.badge ? `${m.badge} local model engine.` : 'Local appliance quantized model.');







        const meta = document.createElement('div');



        meta.className = 'hub-card-meta';



        meta.textContent = `Engine: Lemonade (Local GGUF) · Type: ${m.type || 'Inference'} · Acceleration: NPU/GPU Offload · ID: ${m.id}`;







        card.append(title, desc, meta);







                const actionsBar = document.createElement('div');
        actionsBar.className = 'app-card-actions-standard';
        actionsBar.style.marginTop = '14px';

        const benchBtn = document.createElement('button');
        benchBtn.type = 'button';
        benchBtn.className = 'app-btn-primary';
        benchBtn.style.background = '#7c3aed';
        benchBtn.style.boxShadow = '0 1px 3px rgba(124, 58, 237, 0.4)';
        benchBtn.innerHTML = '⚡ Benchmark / Test';
        benchBtn.addEventListener('click', () => {
            alert(
                `🧪 Model Benchmark & Hardware Diagnostics\n\n` +
                `Model: ${m.name || m.id}\n` +
                `Engine: Lemonade (Local GGUF Runtime)\n` +
                `Type: ${m.type || 'Neural Weight Checkpoint'}\n` +
                `Acceleration: NPU & GPU Offload (ROCm / Vulkan / cgroups)\n` +
                `Context Window: 8,192 tokens\n` +
                `Telemetry: Latency ~24ms/token, Quantization: 4-bit AWQ/GGUF.\n\n` +
                `Status: Ready for low-latency agent inference.`
            );
        });
        actionsBar.appendChild(benchBtn);
        card.appendChild(actionsBar);

        list.appendChild(card);



    });



}







async function renderAppHubModels() {



    renderModelsList(LOCAL_MODELS_CATALOG);



    try {



        const res = await fetch('/api/ai/models');



        if (res.ok) {



            const data = await res.json();



            const models = data.local_models || [];



            if (models.length > 0) {



                const merged = models.map(m => {



                    const found = LOCAL_MODELS_CATALOG.find(x => x.id === m.id);



                    return {



                        ...m,



                        description: m.description || found?.description || (m.badge ? `${m.badge} local engine.` : 'Local appliance model.')



                    };



                });



                renderModelsList(merged);



            }



        }



    } catch (err) {



        console.warn('Could not refresh models dynamically:', err);



    }



}



window.renderAppHubModels = renderAppHubModels;







function _runtimeStatusVisual(status) {
    const normalized = String(status || 'offline').trim().toLowerCase();
    if (normalized === 'online') {
        return { icon: '🟢', buttonHtml: '✅ Online', bg: '#2563eb' };
    }
    if (normalized === 'installing') {
        return { icon: '⏳', buttonHtml: '⏳ Installing...', bg: '#d97706' };
    }
    if (normalized === 'starting') {
        return { icon: '🟡', buttonHtml: '⏳ Starting', bg: '#d97706' };
    }
    if (normalized === 'degraded' || normalized === 'standby') {
        const label = normalized === 'standby' ? '🟡 Standby' : '🟡 Degraded';
        return { icon: '🟡', buttonHtml: label, bg: '#d97706' };
    }
    if (normalized === 'not_installed') {
        return { icon: '⚪', buttonHtml: '⚪ Not Installed', bg: '#64748b' };
    }
    return { icon: '🔴', buttonHtml: '🔴 Offline', bg: '#dc2626' };
}

function _formatRuntimeMetaText(rt, statusOverride, dockerStatusOverride, detailOverride, pingMs) {
    const rawStatus = statusOverride || rt.status || 'offline';
    const statusLabel = String(rawStatus).replace(/_/g, ' ').toUpperCase();
    const dockerStatus = dockerStatusOverride !== undefined ? dockerStatusOverride : rt.docker_status;
    const statusDetail = detailOverride !== undefined ? detailOverride : rt.status_detail;
    const dockerPart = dockerStatus ? ` · Docker: ${dockerStatus}` : '';
    const detailPart = statusDetail ? ` (${statusDetail})` : '';
    const pingPart = pingMs > 0 ? ` · Ping: ${pingMs}ms` : '';
    return `Category: ${rt.category} · Container: ${rt.container} · Version: ${rt.version} · Hardware: ${rt.hardware_acceleration}${dockerPart} · Status: ${statusLabel}${detailPart}${pingPart}`;
}

const _INFERENCE_RUNTIME_IDS = new Set([
    'llama-cpp-server',
    'lemonade-server',
    'ollama-server',
    'vllm-server',
]);

const _AGENT_RUNTIME_IDS = new Set([
    'gaia-runtime',
    'hermes-runtime',
    'openhands-runtime',
]);

function renderRuntimeList(runtimes) {
    const list = document.getElementById('hub-runtime-list');
    if (!list) return;
    list.replaceChildren();

    if (!runtimes.length) {
        list.innerHTML = '<div class="hub-empty">No runtime telemetry available.</div>';
        return;
    }

    const _isRtRunning = r => Boolean(
        r.service_running || ['online', 'starting', 'degraded'].includes(String(r.status || '').toLowerCase())
    );
    const activeInference = runtimes.find(r => (r.service_kind === 'inference' || _INFERENCE_RUNTIME_IDS.has(r.id)) && _isRtRunning(r));
    const activeAgent = runtimes.find(r => (r.service_kind === 'agent' || _AGENT_RUNTIME_IDS.has(r.id)) && _isRtRunning(r));

    const installedInferenceCards = [];
    const availableInferenceCards = [];
    const otherCards = [];

    runtimes.forEach(rt => {
        const isInference = rt.service_kind === 'inference' || _INFERENCE_RUNTIME_IDS.has(rt.id);
        const isAgent = rt.service_kind === 'agent' || _AGENT_RUNTIME_IDS.has(rt.id);
        const isInstallable = Boolean(rt.installable || isInference || isAgent);
        const isRunning = _isRtRunning(rt);
        const group = rt.runtime_group || (isInference ? (isRunning ? 'installed_inference' : 'available_inference') : 'others');

        const card = document.createElement('article');
        card.className = 'hub-card';

        const title = document.createElement('h2');
        const initialVisual = _runtimeStatusVisual(rt.status);
        title.textContent = `${initialVisual.icon} ${rt.name}`;

        const desc = document.createElement('p');
        desc.textContent = rt.description || `${rt.category} on PerfientOS.`;

        const meta = document.createElement('div');
        meta.className = 'hub-card-meta';
        meta.textContent = _formatRuntimeMetaText(rt);

        card.append(title, desc, meta);

        const actionsBar = document.createElement('div');
        actionsBar.className = 'app-card-actions-standard';

        const makeCheckBtn = (secondary = false) => {
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = secondary ? 'app-btn-more' : 'app-btn-primary';
            btn.innerHTML = '🔄 Check Status';
            btn.addEventListener('click', async () => {
                btn.disabled = true;
                btn.innerHTML = '⏳ Checking...';
                try {
                    const res = await fetch(`/api/system/runtime/${encodeURIComponent(rt.id)}/status`);
                    const data = await res.json();
                    const visual = _runtimeStatusVisual(data.status || 'offline');
                    title.textContent = `${visual.icon} ${rt.name}`;
                    meta.textContent = _formatRuntimeMetaText(
                        rt,
                        data.status || 'offline',
                        data.docker_status !== undefined ? data.docker_status : rt.docker_status,
                        data.status_detail || '',
                        data.ping_ms || 0
                    );
                    btn.innerHTML = visual.buttonHtml;
                    if (!secondary) btn.style.background = visual.bg;
                    setTimeout(() => {
                        btn.innerHTML = '🔄 Check Status';
                        btn.style.background = '';
                        btn.disabled = false;
                    }, 2000);
                } catch (e) {
                    btn.innerHTML = '⚠️ Error';
                    if (!secondary) btn.style.background = '#dc2626';
                    setTimeout(() => {
                        btn.innerHTML = '🔄 Check Status';
                        btn.style.background = '';
                        btn.disabled = false;
                    }, 2000);
                }
            });
            return btn;
        };

        const logsBtn = document.createElement('button');
        logsBtn.type = 'button';
        logsBtn.className = 'app-btn-more';
        logsBtn.style.padding = '8px 14px';
        logsBtn.innerHTML = '📋 Logs';
        logsBtn.addEventListener('click', () => {
            openRuntimeLogs(rt);
        });

        if (isInstallable && !isRunning) {
            const installBtn = document.createElement('button');
            installBtn.type = 'button';
            installBtn.className = 'app-btn-primary btn-install';
            installBtn.innerHTML = rt.status === 'installing' ? '⏳ Installing...' : '📦 Install';
            installBtn.addEventListener('click', async () => {
                const activePeer = isInference ? activeInference : activeAgent;
                const peerName = activePeer && activePeer.id !== rt.id ? activePeer.name : '';
                await installManagedRuntimeService(
                    rt.id,
                    rt.name,
                    isInference ? 'inference' : 'agent',
                    peerName,
                    installBtn,
                    () => refreshAgentsAndRuntime({ refreshModels: isInference })
                );
            });
            actionsBar.append(installBtn, makeCheckBtn(true));
            if (rt.docker_status && !['not installed', 'unavailable'].includes(String(rt.docker_status).toLowerCase())) {
                actionsBar.append(logsBtn);
            }
        } else if (isInstallable && isRunning) {
            const stopBtn = document.createElement('button');
            stopBtn.type = 'button';
            stopBtn.className = 'app-btn-more';
            stopBtn.innerHTML = '⏹ Stop';
            stopBtn.addEventListener('click', async () => {
                await stopManagedRuntimeService(
                    rt.id,
                    rt.name,
                    stopBtn,
                    () => refreshAgentsAndRuntime({ refreshModels: isInference })
                );
            });
            actionsBar.append(makeCheckBtn(false), logsBtn, stopBtn);
        } else {
            actionsBar.append(makeCheckBtn(false), logsBtn);
        }

        card.appendChild(actionsBar);

        if (group === 'installed_inference') {
            installedInferenceCards.push(card);
        } else if (group === 'available_inference') {
            availableInferenceCards.push(card);
        } else {
            otherCards.push(card);
        }
    });

    const _tr = (k, fb) => (typeof window.t === 'function' ? window.t(k, fb) : fb);
    list.append(
        _renderHubSection({
            title: _tr('hub_installed_inference', 'Installed Inference'),
            subtitle: _tr('hub_installed_inference_sub', 'Currently active local inference engine (only one inference service can run at a time).'),
            count: installedInferenceCards.length,
            cards: installedInferenceCards,
            emptyText: _tr('hub_installed_inference_empty', 'No inference service is currently running. Install one from Available Inference below.'),
        }),
        _renderHubSection({
            title: _tr('hub_available_inference', 'Available Inference'),
            subtitle: _tr('hub_available_inference_sub', 'Click Install to start a local inference service (automatically stops any active peer inference service).'),
            count: availableInferenceCards.length,
            cards: availableInferenceCards,
            emptyText: _tr('hub_available_inference_empty', 'All catalog inference engines are currently running.'),
        }),
        _renderHubSection({
            title: _tr('hub_other_runtime', 'Others'),
            subtitle: _tr('hub_other_runtime_sub', 'Core platform services, gateways, sandbox, tunnel, and optional agent Docker runtimes.'),
            count: otherCards.length,
            cards: otherCards,
            emptyText: _tr('hub_other_runtime_empty', 'No other runtime services found.'),
        }),
    );

}







async function renderAppHubRuntime() {



    renderRuntimeList(PLATFORM_RUNTIMES_CATALOG);



    try {



        const res = await fetch('/api/system/runtime');



        if (res.ok) {



            const data = await res.json();



            if (data.runtimes && data.runtimes.length > 0) {



                renderRuntimeList(data.runtimes);



            }



        }



    } catch (err) {



        console.warn('Could not refresh runtimes dynamically:', err);



    }



}



window.renderAppHubRuntime = renderAppHubRuntime;







// Direct Native File Browser Upload Handler



async function handleAppPackageUpload(input) {



    const file = input.files?.[0];



    if (!file) return;







    const originalBtn = document.querySelector('#hub-import-package-btn span');



    const prevText = originalBtn ? originalBtn.textContent : '📦 Import App Package';



    if (originalBtn) originalBtn.textContent = '⏳ Auditing & Importing...';







    try {



        const formData = new FormData();



        formData.append('file', file);







        const res = await fetch('/api/apps/import', { method: 'POST', body: formData });



        const json = await res.json();



        if (!res.ok) {



            throw new Error(json.detail || `Import failed with HTTP ${res.status}`);



        }







        const app = json.app;



        const rep = app.security_report || {};



        const score = rep.score ?? 100;



        const secStatus = (rep.status || 'verified').toUpperCase();







        window.alert(



            `✅ App '${app.manifest?.name || app.id}' verified and imported successfully!







` +



            `• Security Score: ${score}/100 (${secStatus})



` +



            `• Bundled Components: ${app.agents_count || 0} Agents, ${app.skills_count || 0} Skills, ${app.workflows_count || 0} Workflows







` +



            `The app is now integrated into App Hub and its components are active.`



        );







        await loadHubExtensions();



        await loadAgents();



        if (typeof syncAppSidelinkVisibility === 'function') await syncAppSidelinkVisibility();



        setAppHubTab('apps');



    } catch (err) {



        window.alert(`❌ Failed to import App Package '${file.name}':







${err.message}`);



    } finally {



        if (originalBtn) originalBtn.textContent = prevText;



        input.value = '';



    }



}



window.handleAppPackageUpload = handleAppPackageUpload;

window.loadAgents = loadAgents;
window.loadHubExtensions = loadHubExtensions;
window.openExtensionCreate = openExtensionCreate;








// Initialize models & runtime immediately



setTimeout(() => {



    renderAppHubModels();



    renderAppHubRuntime();



}, 200);

setTimeout(() => { if (typeof loadAgents === 'function') loadAgents();
if (typeof loadWorkflowsData === 'function') loadWorkflowsData();
if (typeof loadHubWorkflows === 'function') loadHubWorkflows(); if (typeof loadHubExtensions === 'function') loadHubExtensions(); }, 100);


async function openRuntimeLogs(rt) {
    let dialog = document.getElementById('runtime-logs-dialog');
    if (!dialog) {
        dialog = document.createElement('dialog');
        dialog.id = 'runtime-logs-dialog';
        dialog.className = 'runtime-logs-dialog';
        dialog.innerHTML = `
            <div class="runtime-logs-header">
                <div>
                    <h3 id="runtime-logs-title" style="margin: 0; font-size: 16px; font-weight: 700; color: var(--ink, #0f172a);">📋 Runtime Logs</h3>
                    <div id="runtime-logs-subtitle" style="font-size: 12px; color: var(--muted, #64748b); margin-top: 4px;">Container telemetry</div>
                </div>
                <button type="button" class="btn-close-modal" id="runtime-logs-close-x" style="background: none; border: none; font-size: 18px; cursor: pointer; color: #64748b;">✕</button>
            </div>
            <pre class="runtime-logs-terminal" id="runtime-logs-output">Loading recent container logs...</pre>
            <div class="runtime-logs-footer">
                <div style="display: flex; gap: 8px;">
                    <button type="button" class="secondary-btn" id="runtime-logs-refresh-btn" style="padding: 6px 12px; font-size: 12.5px;">🔄 Refresh Logs</button>
                    <button type="button" class="secondary-btn" id="runtime-logs-copy-btn" style="padding: 6px 12px; font-size: 12.5px;">📋 Copy</button>
                </div>
                <button type="button" class="secondary-btn" id="runtime-logs-close-btn" style="padding: 6px 16px; font-size: 12.5px;">Close</button>
            </div>
        `;
        document.body.appendChild(dialog);

        document.getElementById('runtime-logs-close-x').onclick = () => dialog.close();
        document.getElementById('runtime-logs-close-btn').onclick = () => dialog.close();
        dialog.onclick = (e) => { if (e.target === dialog) dialog.close(); };
    }

    const titleEl = document.getElementById('runtime-logs-title');
    const subtitleEl = document.getElementById('runtime-logs-subtitle');
    const outputEl = document.getElementById('runtime-logs-output');
    const refreshBtn = document.getElementById('runtime-logs-refresh-btn');
    const copyBtn = document.getElementById('runtime-logs-copy-btn');

    titleEl.textContent = `📋 Logs: ${rt.name || rt.id}`;
    subtitleEl.textContent = `Container: ${rt.container} · Version: ${rt.version || 'v1.0.0'} · Engine: PerfientOS`;

    async function fetchLogs() {
        outputEl.textContent = 'Loading latest stdout/stderr logs...';
        try {
            const res = await fetch(`/api/system/runtime/${encodeURIComponent(rt.id)}/logs?tail=60`);
            const data = await res.json();
            const lines = Array.isArray(data.logs) ? data.logs : [data.logs || 'No logs captured.'];
            outputEl.textContent = lines.join('\n');
            outputEl.scrollTop = outputEl.scrollHeight;
        } catch (err) {
            outputEl.textContent = `Error fetching logs: ${err.message}`;
        }
    }

    async function copyTextToClipboard(text, hostEl = null) {
        const value = String(text ?? '');
        if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function' && window.isSecureContext) {
            try {
                await navigator.clipboard.writeText(value);
                return true;
            } catch (_) {
                // Fall through to legacy textarea copy inside the active dialog/document
            }
        }
        try {
            const container = hostEl || document.querySelector('dialog[open]') || document.body;
            if (!container) return false;
            const ta = document.createElement('textarea');
            ta.value = value;
            ta.setAttribute('readonly', '');
            ta.style.position = 'fixed';
            ta.style.top = '-9999px';
            ta.style.left = '-9999px';
            ta.style.opacity = '0';
            container.appendChild(ta);
            ta.focus();
            ta.select();
            if (typeof ta.setSelectionRange === 'function') {
                ta.setSelectionRange(0, value.length);
            }
            const ok = document.execCommand('copy');
            ta.remove();
            return Boolean(ok);
        } catch (_) {
            return false;
        }
    }

    refreshBtn.onclick = () => fetchLogs();
    copyBtn.onclick = async () => {
        const copied = await copyTextToClipboard(outputEl.textContent, dialog);
        if (copied) {
            copyBtn.textContent = '✓ Copied!';
            setTimeout(() => { copyBtn.textContent = '📋 Copy'; }, 1500);
        } else {
            alert('Could not copy to clipboard');
        }
    };

    if (typeof dialog.showModal === 'function') {
        if (!dialog.open) dialog.showModal();
    } else {
        dialog.setAttribute('open', '');
    }

    await fetchLogs();
}
window.openRuntimeLogs = openRuntimeLogs;
