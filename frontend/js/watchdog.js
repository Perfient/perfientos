/**
 * Perfient Watchdog Security Subsystem Frontend Controller.
 */
(function () {
    let currentTab = 'overview';
    let overviewData = null;
    let agentsData = [];
    let findingsData = [];
    let frameworksData = [];

    async function fetchJSON(url, options = {}) {
        try {
            const res = await fetch(url, options);
            if (!res.ok) {
                const errData = await res.json().catch(() => ({}));
                throw new Error(errData.detail || `Request failed with status ${res.status}`);
            }
            return await res.json();
        } catch (err) {
            console.error("Watchdog API Error:", err);
            throw err;
        }
    }

    window.initWatchdog = function () {
        setupTabs();
        loadTab(currentTab);
    };

    function setupTabs() {
        const tabBtns = document.querySelectorAll('.watchdog-tab-btn');
        tabBtns.forEach(btn => {
            btn.addEventListener('click', () => {
                currentTab = btn.getAttribute('data-tab');
                loadTab(currentTab);
            });
        });

        const stopBtn = document.getElementById('watchdog-emergency-stop-btn');
        if (stopBtn) {
            stopBtn.addEventListener('click', triggerEmergencyStop);
        }
    }

    function updateActiveTabButton(tabName) {
        const effective = (tabName === 'frameworks') ? 'scanners' : tabName;
        const tabBtns = document.querySelectorAll('.watchdog-tab-btn');
        tabBtns.forEach(btn => {
            if (btn.getAttribute('data-tab') === effective) {
                btn.classList.add('active');
            } else {
                btn.classList.remove('active');
            }
        });
    }

    async function loadTab(tabName) {
        const container = document.getElementById('watchdog-tab-content');
        if (!container) return;

        updateActiveTabButton(tabName);
        container.innerHTML = `<div style="padding: 24px; text-align: center; color: var(--muted);">Loading ${tabName} telemetry…</div>`;

        try {
            if (tabName === 'overview') {
                await renderOverview(container);
            } else if (tabName === 'agents') {
                await renderAgents(container);
            } else if (tabName === 'findings') {
                await renderFindings(container);
            } else if (tabName === 'logs') {
                await renderLogs(container);
            } else if (tabName === 'scanners' || tabName === 'frameworks') {
                await renderScanners(container);
            } else if (tabName === 'policies') {
                await renderPolicies(container);
            }
        } catch (err) {
            container.innerHTML = `<div style="padding: 24px; color: #ef4444;">Error loading ${tabName}: ${err.message}</div>`;
        }
    }

    // --- 1. Security Overview ---
    async function renderOverview(container) {
        overviewData = await fetchJSON('/api/watchdog/overview');
        const p = overviewData.posture;
        const metrics = p.metrics || {};

        let badgeClass = 'posture-good';
        if (p.posture_rating === 'EXCELLENT') badgeClass = 'posture-excellent';
        else if (p.posture_rating === 'MODERATE RISK') badgeClass = 'posture-moderate';
        else if (p.posture_rating === 'CRITICAL RISK') badgeClass = 'posture-critical';

        container.innerHTML = `
            <div class="watchdog-grid-4">
                <div class="watchdog-metric-card">
                    <span class="metric-label">Security Posture Score</span>
                    <div class="metric-value" style="color: ${p.status_color === 'green' ? '#22c55e' : p.status_color === 'red' ? '#ef4444' : '#3b82f6'};">
                        ${p.overall_score}<span style="font-size: 16px; font-weight: 500; color: var(--muted);"> / 100</span>
                    </div>
                    <div><span class="posture-badge ${badgeClass}">${p.posture_rating}</span></div>
                </div>
                <div class="watchdog-metric-card">
                    <span class="metric-label">Open Critical & High</span>
                    <div class="metric-value" style="color: ${metrics.open_critical_findings > 0 ? '#ef4444' : 'var(--ink)'};">
                        ${metrics.open_critical_findings} <span style="font-size: 16px; color: #fb923c;">/ ${metrics.open_high_findings}</span>
                    </div>
                    <span style="font-size: 12px; color: var(--muted);">${metrics.total_open_findings} total findings</span>
                </div>
                <div class="watchdog-metric-card">
                    <span class="metric-label">Active Executions</span>
                    <div class="metric-value">${overviewData.active_executions_count}</div>
                    <span style="font-size: 12px; color: var(--muted);">${overviewData.total_registered_agents} agents governed</span>
                </div>
                <div class="watchdog-metric-card">
                    <span class="metric-label">Security Frameworks</span>
                    <div class="metric-value">${overviewData.enabled_frameworks_count}</div>
                    <span style="font-size: 12px; color: #22c55e;">Isolated execution sandbox</span>
                </div>
            </div>

            <div class="watchdog-card">
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom: 12px;">
                    <h3 style="margin: 0; font-size: 15px;">Recent Security Audit Events</h3>
                    <button class="secondary-btn" style="padding: 4px 10px; font-size: 11px;" onclick="document.querySelector('[data-tab=logs]').click()">View All Logs</button>
                </div>
                <table class="watchdog-table">
                    <thead>
                        <tr>
                            <th>Time</th>
                            <th>Severity</th>
                            <th>Category</th>
                            <th>Action</th>
                            <th>Decision</th>
                            <th>Agent / Target</th>
                        </tr>
                    </thead>
                    <tbody>
                        ${(overviewData.recent_audit_events || []).map(evt => `
                            <tr>
                                <td style="color: var(--muted); font-family: monospace;">${new Date(evt.timestamp * 1000).toLocaleTimeString()}</td>
                                <td><span class="badge-${evt.severity}">${evt.severity}</span></td>
                                <td>${evt.category}</td>
                                <td>${evt.action_attempted}</td>
                                <td style="color: ${evt.policy_decision === 'allow' ? '#22c55e' : '#ef4444'}; font-weight: 600;">${evt.policy_decision}</td>
                                <td style="font-family: monospace;">${evt.agent_id || evt.app_id || 'system'}</td>
                            </tr>
                        `).join('') || '<tr><td colspan="6" style="text-align:center; color: var(--muted);">No recent events</td></tr>'}
                    </tbody>
                </table>
            </div>
        `;
    }

    // --- 2. Agent Monitor ---
    async function renderAgents(container) {
        agentsData = await fetchJSON('/api/watchdog/agents');
        container.innerHTML = `
            <div class="watchdog-card">
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom: 12px;">
                    <div>
                        <h3 style="margin: 0; font-size: 15px;">Governed Agents</h3>
                        <p style="margin: 4px 0 0; font-size: 12px; color: var(--muted);">First-class identity, runtime status, risk indicators, and action controls.</p>
                    </div>
                </div>
                <table class="watchdog-table">
                    <thead>
                        <tr>
                            <th>Agent</th>
                            <th>Application</th>
                            <th>Status</th>
                            <th>Risk Score</th>
                            <th>Allowed Tools</th>
                            <th>Filesystem Scope</th>
                            <th>Execution</th>
                            <th>Actions</th>
                        </tr>
                    </thead>
                    <tbody>
                        ${agentsData.map(a => `
                            <tr>
                                <td><strong>${a.name}</strong> <span style="font-size: 11px; color: var(--muted); font-family: monospace;">(${a.agent_id})</span></td>
                                <td>${a.application_id}</td>
                                <td><span class="posture-badge ${a.status === 'approved' ? 'posture-excellent' : a.status === 'suspended' ? 'posture-moderate' : 'posture-critical'}">${a.status}</span></td>
                                <td><strong style="color: ${a.risk_score > 50 ? '#ef4444' : a.risk_score > 20 ? '#eab308' : '#22c55e'};">${a.risk_score}</strong>/100</td>
                                <td>${a.tools_count} tools</td>
                                <td>Read: ${a.permissions_summary.fs_read} | Write: ${a.permissions_summary.fs_write}</td>
                                <td>${a.is_running ? '<span style="color:#22c55e; font-weight:600;">● Running</span>' : '<span style="color:var(--muted);">Idle</span>'}</td>
                                <td>
                                    <div style="display: flex; gap: 6px;">
                                        ${a.status === 'approved' ? `
                                            <button class="secondary-btn" style="padding: 4px 8px; font-size: 11px; color: #facc15;" onclick="window.watchdogSetAgentStatus('${a.agent_id}', 'suspended')">Suspend</button>
                                        ` : `
                                            <button class="secondary-btn" style="padding: 4px 8px; font-size: 11px; color: #22c55e;" onclick="window.watchdogSetAgentStatus('${a.agent_id}', 'approved')">Approve</button>
                                        `}
                                        <button class="secondary-btn" style="padding: 4px 8px; font-size: 11px; color: #ef4444;" onclick="window.watchdogSetAgentStatus('${a.agent_id}', 'disabled')">Disable</button>
                                    </div>
                                </td>
                            </tr>
                        `).join('')}
                    </tbody>
                </table>
            </div>
        `;
    }

    window.watchdogSetAgentStatus = async function (agentId, status) {
        if (!confirm(`Are you sure you want to change agent '${agentId}' status to ${status.toUpperCase()}?`)) return;
        try {
            await fetchJSON(`/api/watchdog/agents/${agentId}/status`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ status: status, reason: 'Admin dashboard action' }),
            });
            loadTab('agents');
        } catch (err) {
            alert(`Failed: ${err.message}`);
        }
    };

    // --- 3. Security Findings ---
    async function renderFindings(container) {
        findingsData = await fetchJSON('/api/watchdog/findings?limit=100');
        container.innerHTML = `
            <div class="watchdog-card">
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom: 12px;">
                    <div>
                        <h3 style="margin: 0; font-size: 15px;">Vulnerability & Risk Findings</h3>
                        <p style="margin: 4px 0 0; font-size: 12px; color: var(--muted);">Unified findings across AST code analysis, secret scanner, dependencies, and external frameworks.</p>
                    </div>
                </div>
                <table class="watchdog-table">
                    <thead>
                        <tr>
                            <th>Severity</th>
                            <th>Title & Description</th>
                            <th>Target</th>
                            <th>Scanner</th>
                            <th>Location</th>
                            <th>Status</th>
                            <th>Action</th>
                        </tr>
                    </thead>
                    <tbody>
                        ${findingsData.map(f => `
                            <tr>
                                <td><span class="badge-${f.severity}">${f.severity}</span></td>
                                <td>
                                    <strong>${f.title}</strong>
                                    <div style="font-size: 12px; color: var(--muted); margin-top: 2px;">${f.description}</div>
                                    ${f.recommended_remediation ? `<div style="font-size: 11px; color: #3b82f6; margin-top: 2px;">💡 ${f.recommended_remediation}</div>` : ''}
                                </td>
                                <td style="font-family: monospace;">${f.target_id}</td>
                                <td>${f.scanner_name}</td>
                                <td style="font-family: monospace; font-size: 11px;">${f.file_location || '-'}${f.line_number ? `:${f.line_number}` : ''}</td>
                                <td><span class="posture-badge ${f.status === 'open' ? 'posture-critical' : f.status === 'resolved' ? 'posture-excellent' : 'posture-moderate'}">${f.status}</span></td>
                                <td>
                                    <select onchange="window.watchdogUpdateFindingStatus('${f.finding_id}', this.value)" style="background: #ffffff; color: var(--ink); border: 1px solid var(--line); padding: 4px; border-radius: 4px; font-size: 11px;">
                                        <option value="open" ${f.status === 'open' ? 'selected' : ''}>Open</option>
                                        <option value="acknowledged" ${f.status === 'acknowledged' ? 'selected' : ''}>Acknowledged</option>
                                        <option value="resolved" ${f.status === 'resolved' ? 'selected' : ''}>Resolved</option>
                                        <option value="accepted_risk" ${f.status === 'accepted_risk' ? 'selected' : ''}>Accepted Risk</option>
                                        <option value="suppressed" ${f.status === 'suppressed' ? 'selected' : ''}>Suppressed</option>
                                    </select>
                                </td>
                            </tr>
                        `).join('') || '<tr><td colspan="7" style="text-align:center; color: var(--muted);">No findings detected. System clean.</td></tr>'}
                    </tbody>
                </table>
            </div>
        `;
    }

    window.watchdogUpdateFindingStatus = async function (findingId, newStatus) {
        try {
            await fetchJSON(`/api/watchdog/findings/${findingId}/status`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ status: newStatus, notes: 'Updated from Watchdog UI' }),
            });
            loadTab('findings');
        } catch (err) {
            alert(`Failed: ${err.message}`);
        }
    };

    // --- 4. Security Logs ---
    async function renderLogs(container) {
        const logResp = await fetchJSON('/api/watchdog/logs?limit=50');
        const events = logResp.events || [];

        container.innerHTML = `
            <div class="watchdog-card">
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom: 12px;">
                    <div>
                        <h3 style="margin: 0; font-size: 15px;">Cryptographic Audit Trail</h3>
                        <p style="margin: 4px 0 0; font-size: 12px; color: var(--muted);">Tamper-evident HMAC-SHA256 hash chained event store with secret scrubbing.</p>
                    </div>
                    <div style="display: flex; gap: 8px;">
                        <button class="primary-btn" id="verify-audit-chain-btn" onclick="window.watchdogVerifyChain()" style="padding: 6px 14px; font-size: 12px;">🔒 Verify Hash Chain</button>
                    </div>
                </div>
                <div id="chain-verify-result" style="margin-bottom: 12px;"></div>
                <table class="watchdog-table">
                    <thead>
                        <tr>
                            <th>Seq / Time</th>
                            <th>Severity</th>
                            <th>Category</th>
                            <th>Action Attempted</th>
                            <th>Decision</th>
                            <th>Outcome</th>
                            <th>Agent / Entity</th>
                            <th>Event Hash</th>
                        </tr>
                    </thead>
                    <tbody>
                        ${events.map(e => `
                            <tr>
                                <td style="font-family: monospace; font-size: 11px;">${new Date(e.timestamp * 1000).toLocaleString()}</td>
                                <td><span class="badge-${e.severity}">${e.severity}</span></td>
                                <td>${e.category}</td>
                                <td>${e.action_attempted}</td>
                                <td style="font-weight: 600; color: ${e.policy_decision === 'allow' ? '#22c55e' : '#ef4444'};">${e.policy_decision}</td>
                                <td>${e.execution_outcome}</td>
                                <td style="font-family: monospace;">${e.agent_id || e.app_id || 'system'}</td>
                                <td style="font-family: monospace; font-size: 10px; color: var(--muted);">${(e.event_hash || '').substring(0, 14)}…</td>
                            </tr>
                        `).join('') || '<tr><td colspan="8" style="text-align:center; color: var(--muted);">No audit events recorded yet.</td></tr>'}
                    </tbody>
                </table>
            </div>
        `;
    }

    window.watchdogVerifyChain = async function () {
        const resDiv = document.getElementById('chain-verify-result');
        if (resDiv) resDiv.innerHTML = `<span style="color: var(--muted);">Verifying cryptographic HMAC hash chain…</span>`;
        try {
            const res = await fetchJSON('/api/watchdog/logs/verify');
            if (res.valid) {
                resDiv.innerHTML = `<div style="background: rgba(34, 197, 94, 0.15); border: 1px solid #22c55e; color: #22c55e; padding: 10px 14px; border-radius: 6px; font-size: 13px;">
                    ✓ <strong>Hash Chain Verified</strong>: Cryptographic continuity confirmed unbroken across all ${res.verified_events_count} audit events.
                </div>`;
            } else {
                resDiv.innerHTML = `<div style="background: rgba(239, 68, 68, 0.15); border: 1px solid #ef4444; color: #ef4444; padding: 10px 14px; border-radius: 6px; font-size: 13px;">
                    ⚠️ <strong>Tampering Detected</strong>: ${res.reason}
                </div>`;
            }
        } catch (err) {
            if (resDiv) resDiv.innerHTML = `<span style="color: #ef4444;">Verification error: ${err.message}</span>`;
        }
    };

    // --- 5. Security Scanners & Framework Registry ---
    async function renderScanners(container) {
        frameworksData = await fetchJSON('/api/watchdog/frameworks');
        container.innerHTML = `
            <div class="watchdog-card">
                <h3 style="margin: 0 0 8px; font-size: 15px;">On-Demand Vulnerability &amp; Package Scanner</h3>
                <p style="margin: 0 0 16px; font-size: 13px; color: var(--muted);">Inspect application packages, AST dangerous functions, supply chain dependencies, path traversal, and hardcoded secrets.</p>
                <div style="display: flex; gap: 10px; max-width: 600px;">
                    <input type="text" id="watchdog-scan-target" placeholder="App or package name (e.g. customer-support, chat)" style="flex:1; padding: 8px 12px; background: #ffffff; color: var(--ink); border: 1px solid var(--line); border-radius: 6px;" />
                    <button class="primary-btn" onclick="window.watchdogTriggerScan()" style="padding: 8px 16px;">Scan Package</button>
                </div>
                <div id="watchdog-scan-output" style="margin-top: 16px;"></div>
            </div>

            <div class="watchdog-card">
                <div style="margin-bottom: 16px;">
                    <h3 style="margin: 0; font-size: 15px;">External Security Framework Registry</h3>
                    <p style="margin: 4px 0 0; font-size: 12px; color: var(--muted);">Curated open-source security tools (NVIDIA Garak, PyRIT, NeMo Guardrails, OWASP Agentic AI, AgentDojo, Promptfoo, UK AISI Inspect) executed in isolated sandboxes.</p>
                </div>
                <div style="display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 16px;">
                    ${frameworksData.map(fw => `
                        <div class="watchdog-card" style="margin: 0; display: flex; flex-direction: column; justify-content: space-between;">
                            <div>
                                <div style="display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 8px;">
                                    <h4 style="margin: 0; font-size: 15px;">${fw.name}</h4>
                                    <span class="posture-badge ${fw.status === 'enabled' ? 'posture-excellent' : 'posture-moderate'}">${fw.status}</span>
                                </div>
                                <div style="font-size: 11px; color: var(--muted); margin-bottom: 8px;">
                                    v${fw.version} • ${fw.license} • <code>${fw.kind}</code>
                                </div>
                                <p style="font-size: 12px; color: var(--muted); margin: 0 0 12px; line-height: 1.4;">${fw.description}</p>
                                <div style="display: flex; flex-wrap: wrap; gap: 4px; margin-bottom: 12px;">
                                    ${fw.capabilities.map(c => `<span style="background: #f1f5f9; padding: 2px 6px; border-radius: 4px; font-size: 10px;">${c}</span>`).join('')}
                                </div>
                            </div>
                            <div style="display: flex; gap: 8px; border-top: 1px solid var(--line); padding-top: 12px;">
                                <button class="primary-btn" style="flex:1; padding: 6px 12px; font-size: 12px;" onclick="window.watchdogRunFramework('${fw.id}')">Run Assessment</button>
                                ${fw.status === 'enabled' ? `
                                    <button class="secondary-btn" style="padding: 6px 12px; font-size: 12px;" onclick="window.watchdogToggleFramework('${fw.id}', 'disabled')">Disable</button>
                                ` : `
                                    <button class="secondary-btn" style="padding: 6px 12px; font-size: 12px; color:#22c55e;" onclick="window.watchdogToggleFramework('${fw.id}', 'enabled')">Enable</button>
                                `}
                            </div>
                        </div>
                    `).join('')}
                </div>
            </div>
        `;
    }

    async function renderFrameworks(container) {
        await renderScanners(container);
    }

    window.watchdogTriggerScan = async function () {
        const input = document.getElementById('watchdog-scan-target');
        const output = document.getElementById('watchdog-scan-output');
        const targetId = (input.value || '').trim();
        if (!targetId) {
            alert('Please enter a target app or package ID.');
            return;
        }

        output.innerHTML = `<span style="color: var(--muted);">Scanning ${targetId}…</span>`;
        try {
            const res = await fetchJSON('/api/watchdog/scans/run', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ target_id: targetId }),
            });
            output.innerHTML = `
                <div style="background: #fafafa; border: 1px solid var(--line); border-radius: 6px; padding: 14px;">
                    <strong>Scan Completed for '${res.target_id}':</strong> ${res.findings_count} findings detected.
                    ${res.findings_count > 0 ? `
                        <ul style="margin-top: 8px; padding-left: 20px; font-size: 12px;">
                            ${res.findings.map(f => `<li>[<strong>${f.severity}</strong>] ${f.title} (${f.scanner_name})</li>`).join('')}
                        </ul>
                    ` : '<div style="color:#22c55e; margin-top: 4px;">✓ No security hazards detected.</div>'}
                </div>
            `;
        } catch (err) {
            output.innerHTML = `<span style="color: #ef4444;">Scan failed: ${err.message}</span>`;
        }
    };

    window.watchdogRunFramework = async function (frameworkId) {
        const target = prompt(`Enter target agent or application ID for ${frameworkId}:`, 'general');
        if (!target) return;
        try {
            const res = await fetchJSON(`/api/watchdog/frameworks/${frameworkId}/run`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ target_id: target }),
            });
            alert(`Assessment complete! ${res.findings_count} findings normalized and recorded into Security Findings tab.`);
            loadTab('findings');
        } catch (err) {
            alert(`Failed to run framework: ${err.message}`);
        }
    };

    window.watchdogToggleFramework = async function (frameworkId, newStatus) {
        try {
            await fetchJSON(`/api/watchdog/frameworks/${frameworkId}/status`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ status: newStatus }),
            });
            loadTab('scanners');
        } catch (err) {
            alert(`Failed: ${err.message}`);
        }
    };

    // --- 7. Policies & Permissions ---
    async function renderPolicies(container) {
        const creds = await fetchJSON('/api/watchdog/credentials');
        container.innerHTML = `
            <div class="watchdog-card">
                <h3 style="margin: 0 0 8px; font-size: 15px;">Agent Governance Policies</h3>
                <p style="font-size: 12px; color: var(--muted); margin: 0 0 16px;">Define deterministic execution ceilings and credential access boundaries.</p>
                
                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 20px;">
                    <div style="background: #fafafa; border: 1px solid var(--line); border-radius: 6px; padding: 14px;">
                        <h4 style="margin: 0 0 8px; font-size: 13px;">Default Execution Ceilings</h4>
                        <ul style="font-size: 12px; color: var(--muted); margin: 0; padding-left: 18px; line-height: 1.6;">
                            <li>Max Execution Time: <strong>300 seconds</strong> (fail-safe abort)</li>
                            <li>Max Tool Invocations: <strong>50 calls</strong> per turn</li>
                            <li>Retry Threshold: <strong>3 attempts</strong></li>
                            <li>Raw Shell Execution: <strong>Denied by default</strong></li>
                        </ul>
                    </div>
                    <div style="background: #fafafa; border: 1px solid var(--line); border-radius: 6px; padding: 14px;">
                        <h4 style="margin: 0 0 8px; font-size: 13px;">Credential Isolation Broker</h4>
                        <p style="font-size: 12px; color: var(--muted); margin: 0 0 8px;">Credentials encrypted at rest. Ephemeral short-lived leases issued only to authorized agent IDs.</p>
                        <button class="primary-btn" onclick="window.watchdogPromptAddCred()" style="padding: 6px 12px; font-size: 12px;">+ Register Encrypted Secret</button>
                    </div>
                </div>

                <h4 style="margin: 16px 0 8px; font-size: 14px;">Registered Encrypted Credentials</h4>
                <table class="watchdog-table">
                    <thead>
                        <tr>
                            <th>Secret ID</th>
                            <th>Name</th>
                            <th>Tenant</th>
                            <th>Authorized Agents</th>
                            <th>Updated</th>
                        </tr>
                    </thead>
                    <tbody>
                        ${creds.map(c => `
                            <tr>
                                <td style="font-family: monospace;">${c.secret_id}</td>
                                <td><strong>${c.name}</strong></td>
                                <td>${c.tenant_id}</td>
                                <td>${(c.allowed_agents || []).map(a => `<span style="background: #f1f5f9; padding: 2px 6px; border-radius: 4px; font-size: 11px;">${a}</span>`).join(' ') || 'None'}</td>
                                <td style="color: var(--muted); font-size: 11px;">${new Date(c.updated_at * 1000).toLocaleString()}</td>
                            </tr>
                        `).join('') || '<tr><td colspan="5" style="text-align:center; color: var(--muted);">No credentials registered.</td></tr>'}
                    </tbody>
                </table>
            </div>
        `;
    }

    window.watchdogPromptAddCred = async function () {
        const secretId = prompt("Enter secret ID (e.g. openai_api_key):");
        if (!secretId) return;
        const name = prompt("Enter descriptive name (e.g. OpenAI Production Key):");
        if (!name) return;
        const secretVal = prompt("Enter secret value (will be encrypted at rest immediately):");
        if (!secretVal) return;
        const agents = prompt("Enter comma-separated allowed agent IDs (or * for all):", "general");

        try {
            await fetchJSON('/api/watchdog/credentials', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    secret_id: secretId,
                    name: name,
                    secret_value: secretVal,
                    allowed_agents: agents ? agents.split(',').map(s => s.trim()) : [],
                }),
            });
            alert("Credential securely encrypted and stored.");
            loadTab('policies');
        } catch (err) {
            alert(`Failed: ${err.message}`);
        }
    };

    // --- Emergency Stop Action ---
    async function triggerEmergencyStop() {
        const reason = prompt("EMERGENCY KILL SWITCH: Enter reason for immediate intervention:", "Administrator emergency stop triggered");
        if (!reason) return;

        try {
            const res = await fetchJSON('/api/watchdog/emergency-stop', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ reason: reason }),
            });
            alert(`EMERGENCY STOP ENGAGED!\nCancelled ${res.cancelled_executions_count} active executions. Running agents suspended.`);
            loadTab(currentTab);
        } catch (err) {
            alert(`Emergency stop failed: ${err.message}`);
        }
    }
})();
