/**
 * PerfientOS Native Workflows Management, Pipeline Inspector & Approval UI
 */
(function() {
    let activeWorkflowList = [];
    let recentExecutions = [];
    const activeExecutionPolls = new Set();
    let toastTimer = null;

    function showWorkflowToast(message, durationMs = 4500) {
        const toast = document.getElementById('doc-toast');
        if (!toast) return;
        toast.textContent = message;
        toast.classList.remove('hidden');
        if (toastTimer) {
            clearTimeout(toastTimer);
            toastTimer = null;
        }
        if (durationMs > 0) {
            toastTimer = setTimeout(() => {
                toast.classList.add('hidden');
            }, durationMs);
        }
    }

    function cronToHuman(cron) {
        if (!cron) return 'Manual on-demand';
        const c = String(cron).trim();
        if (c === '0 8 * * *') return 'Daily at 08:00 AM';
        if (c === '0 9 * * 1-5') return 'Weekdays at 09:00 AM';
        if (c === '0 2 * * *') return 'Nightly at 02:00 AM';
        if (c === '0 22 * * 0') return 'Sundays at 10:00 PM';
        if (c === '0 * * * *') return 'Hourly';
        if (c === '0 0 * * *') return 'Midnight daily';
        if (c === '*/15 * * * *') return 'Every 15 minutes';
        if (c === '*/30 * * * *') return 'Every 30 minutes';
        return c;
    }

    function getStepTypeMeta(type) {
        switch ((type || '').toLowerCase()) {
            case 'tool':
                return { icon: '🛠️', label: 'Tool', cls: 'node-tool' };
            case 'model':
                return { icon: '🤖', label: 'AI Agent', cls: 'node-model' };
            case 'approval':
                return { icon: '⚠️', label: 'Human Checkpoint', cls: 'node-approval' };
            case 'condition':
                return { icon: '🔀', label: 'Condition', cls: 'node-condition' };
            case 'webhook':
                return { icon: '🌐', label: 'Webhook', cls: 'node-tool' };
            case 'python':
                return { icon: '🐍', label: 'Python Script', cls: 'node-tool' };
            default:
                return { icon: '⚙️', label: type || 'Step', cls: '' };
        }
    }

    function renderWorkflowsLoadError(containerId, message) {
        const container = document.getElementById(containerId);
        if (!container) return;
        container.innerHTML = `
            <div class="hub-empty" style="display: flex; flex-direction: column; align-items: center; gap: 10px; padding: 24px; color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca; border-radius: 10px;">
                <div>⚠️ Could not load workflows: ${escapeHtml(message || 'Unknown error')}</div>
                <button type="button" class="secondary-btn wf-retry-load-btn" style="padding: 6px 14px; font-size: 12.5px;">🔄 Retry</button>
            </div>
        `;
        container.querySelector('.wf-retry-load-btn')?.addEventListener('click', () => {
            loadWorkflows();
        });
    }

    async function loadWorkflows() {
        try {
            const res = await fetch('/api/workflows', { cache: 'no-store' });
            const rawText = await res.text();
            let data = {};
            try {
                data = rawText ? JSON.parse(rawText) : {};
            } catch (_parseErr) {
                if (!res.ok) {
                    renderWorkflowsLoadError('hub-workflows-list', `HTTP ${res.status}`);
                    return;
                }
                throw new Error('Invalid JSON response from /api/workflows');
            }
            if (!res.ok) {
                renderWorkflowsLoadError('hub-workflows-list', data.detail || `HTTP ${res.status}`);
                return;
            }
            activeWorkflowList = Array.isArray(data) ? data : (data.workflows || []);
            renderWorkflowsList('hub-workflows-list');
        } catch (err) {
            console.error('Error fetching workflows:', err);
            renderWorkflowsLoadError('hub-workflows-list', err?.message || 'Network error');
        }
    }

    async function loadExecutions() {
        const tbody = document.getElementById('workflows-executions-body');
        try {
            const res = await fetch('/api/workflows/executions/list', { cache: 'no-store' });
            const rawText = await res.text();
            let data = {};
            try {
                data = rawText ? JSON.parse(rawText) : {};
            } catch (_parseErr) {
                data = {};
            }
            if (!res.ok) {
                if (tbody) {
                    tbody.innerHTML = `<tr><td colspan="5" style="text-align:center; padding: 20px; color: #b91c1c;">⚠️ Could not load executions: ${escapeHtml(data.detail || `HTTP ${res.status}`)}</td></tr>`;
                }
                return;
            }
            recentExecutions = data.executions || [];
            renderExecutionsTable();
        } catch (err) {
            console.error('Error fetching workflow executions:', err);
            if (tbody) {
                tbody.innerHTML = `<tr><td colspan="5" style="text-align:center; padding: 20px; color: #b91c1c;">⚠️ Could not load executions: ${escapeHtml(err?.message || 'Network error')}</td></tr>`;
            }
        }
    }

    function renderWorkflowsList(containerId) {
        const container = document.getElementById(containerId);
        if (!container) return;

        if (activeWorkflowList.length === 0) {
            container.innerHTML = '<div class="hub-empty">No workflows configured.</div>';
            return;
        }

        container.innerHTML = activeWorkflowList.map(wf => {
            const triggerType = wf.trigger_type || 'manual';
            let triggerBadge = '';
            if (triggerType === 'scheduled') {
                triggerBadge = `<span class="wf-badge wf-badge-scheduled" title="Schedule: ${escapeHtml(wf.schedule || '')}">⏱️ Cron: ${escapeHtml(cronToHuman(wf.schedule))}</span>`;
            } else if (triggerType === 'event') {
                triggerBadge = `<span class="wf-badge wf-badge-event" title="Event Trigger: ${escapeHtml(wf.event_trigger || '')}">⚡ Event: on ${escapeHtml(wf.event_trigger || 'system_event')}</span>`;
            } else {
                triggerBadge = `<span class="wf-badge wf-badge-manual">👆 Manual (On Demand)</span>`;
            }

            const dest = (wf.output_destination && typeof wf.output_destination === 'object' && Object.keys(wf.output_destination).length > 0) ? wf.output_destination : null;
            const destLabel = (dest && (dest.label || dest.path || dest.type)) ? (dest.label || dest.path || dest.type) : 'In-Chat Summary & Vector Store';
            const destDesc = (dest && (dest.description || dest.label)) ? (dest.description || dest.label) : 'Results are returned directly to the caller and recorded in execution history.';
            const destType = (dest && dest.type) ? String(dest.type).toUpperCase() : 'OUTCOME';

            const destHtml = `
                <div class="wf-outcome-box" style="${dest ? '' : 'background: #f4f4f5; border-color: #e4e4e7;'}">
                    <div class="wf-outcome-header" style="${dest ? '' : 'color: #71717a;'}">📁 Outcome Destination: ${escapeHtml(destLabel)}</div>
                    <div class="wf-outcome-desc" style="${dest ? '' : 'color: #52525b;'}">${escapeHtml(destDesc)}</div>
                </div>
            `;

            const wfName = wf.name || wf.id || 'Unnamed Workflow';
            const steps = Array.isArray(wf.steps) ? wf.steps : [];
            const pipelineNodes = steps.map((st, i) => {
                const meta = getStepTypeMeta(st.type);
                return `
                    <div class="wf-step-node ${meta.cls}" title="Step ${i+1}: ${escapeHtml(st.name || st.id)} (${meta.label})">
                        <span>${meta.icon}</span>
                        <span style="font-weight: 500;">${escapeHtml(st.name || st.id)}</span>
                    </div>
                `;
            });

            // Add final destination node to pipeline
            const outcomeNode = `
                <div class="wf-step-node node-outcome" title="Destination: ${escapeHtml(destLabel)}">
                    <span>🎯</span>
                    <span style="font-weight: 600;">${escapeHtml(destType)}</span>
                </div>
            `;
            const fullPipelineHtml = pipelineNodes.concat([outcomeNode]).join('<span class="wf-step-arrow">➔</span>');

            return `
                <div class="wf-card" data-workflow-id="${escapeHtml(wf.id)}">
                    <div class="wf-card-header">
                        <div class="wf-card-title-group">
                            <div class="wf-card-icon">⚡</div>
                            <div>
                                <h3 class="wf-card-title">${escapeHtml(wfName)}</h3>
                                <div class="wf-card-badges">
                                    <span class="wf-badge wf-badge-category">${escapeHtml(wf.category || 'Automation')}</span>
                                    ${triggerBadge}
                                </div>
                            </div>
                        </div>
                    </div>

                    <div class="wf-card-desc">
                        ${escapeHtml(wf.description || 'Automated multi-step agent workflow pipeline')}
                    </div>

                    <div class="hub-card-meta" style="margin-top: 4px;">
                        ${steps.length} ${steps.length === 1 ? 'step' : 'steps'}${wf.default_inputs && Object.keys(wf.default_inputs).length ? ` · ${Object.keys(wf.default_inputs).length} configured ${Object.keys(wf.default_inputs).length === 1 ? 'input' : 'inputs'}` : ''} · Destination: ${escapeHtml(destLabel)}
                    </div>

                    <div class="app-card-actions-standard" style="margin-top: 14px;">
                        <button type="button" class="app-btn-primary run-workflow-btn" data-run-id="${escapeHtml(wf.id)}" style="background: #059669;">
                            ▶ Run Workflow
                        </button>
                        <button type="button" class="secondary-btn delete-wf-btn" data-wf-id="${escapeHtml(wf.id)}" title="Delete workflow" style="padding: 8px 11px; font-size: 12.5px; color: #dc2626; border-color: #fecaca;">
                            🗑️ Delete
                        </button>
                        <div class="app-more-dropdown-wrap">
                            <button type="button" class="app-btn-more wf-more-btn">More ▾</button>
                            <div class="app-more-menu wf-more-menu">
                                <button type="button" class="app-more-item inspect-wf-btn" data-wf-id="${escapeHtml(wf.id)}">
                                    🔍 Inspect Pipeline
                                </button>
                                <button type="button" class="app-more-item edit-wf-btn" data-wf-id="${escapeHtml(wf.id)}">
                                    ✏️ Edit Configuration
                                </button>
                                <button type="button" class="app-more-item interconnect-wf-btn" data-wf-id="${escapeHtml(wf.id)}" data-wf-name="${escapeHtml(wfName)}">
                                    🔗 Interconnect
                                </button>
                                <button type="button" class="app-more-item danger delete-wf-btn" data-wf-id="${escapeHtml(wf.id)}">
                                    🗑️ Delete
                                </button>
                            </div>
                        </div>
                    </div>
                </div>
            `;
        }).join('');

                container.querySelectorAll('.wf-more-btn').forEach(btn => {
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                const menu = btn.nextElementSibling;
                const isOpen = menu && menu.classList.contains('open');
                document.querySelectorAll('.app-more-menu.open').forEach(m => m.classList.remove('open'));
                if (menu && !isOpen) menu.classList.add('open');
            });
        });

        container.querySelectorAll('.interconnect-wf-btn').forEach(btn => {
            btn.addEventListener('click', (e) => {
                const wfId = e.currentTarget.getAttribute('data-wf-id');
                const wfName = e.currentTarget.getAttribute('data-wf-name');
                if (typeof window.openEntityInterconnections === 'function') {
                    window.openEntityInterconnections('workflow', wfId, wfName);
                }
            });
        });

        // Wire event handlers
        container.querySelectorAll('.run-workflow-btn').forEach(btn => {
            btn.addEventListener('click', (e) => {
                const wfId = e.currentTarget.getAttribute('data-run-id');
                window.runWorkflowPrompt(wfId);
            });
        });

        container.querySelectorAll('.inspect-wf-btn').forEach(btn => {
            btn.addEventListener('click', (e) => {
                const wfId = e.currentTarget.getAttribute('data-wf-id');
                window.openInspectWorkflowDialog(wfId);
            });
        });

        container.querySelectorAll('.edit-wf-btn').forEach(btn => {
            btn.addEventListener('click', (e) => {
                const wfId = e.currentTarget.getAttribute('data-wf-id');
                window.openWorkflowEdit(wfId);
            });
        });

        container.querySelectorAll('.delete-wf-btn').forEach(btn => {
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                document.querySelectorAll('.app-more-menu.open').forEach(m => m.classList.remove('open'));
                const wfId = e.currentTarget.getAttribute('data-wf-id');
                deleteWorkflowById(wfId);
            });
        });
    }

    async function deleteWorkflowById(wfId) {
        if (!wfId || !confirm(`Are you sure you want to delete workflow '${wfId}'?`)) return false;
        try {
            const res = await fetch(`/api/workflows/${encodeURIComponent(wfId)}`, { method: 'DELETE' });
            const resData = await res.json().catch(() => ({}));
            if (res.ok && resData.ok) {
                await loadWorkflows();
                if (typeof window.loadHubExtensions === 'function') window.loadHubExtensions();
                return true;
            }
            alert(`Delete failed: ${resData.detail || 'Unknown error'}`);
        } catch (err) {
            alert(`Network error: ${err.message}`);
        }
        return false;
    }

    window.openInspectWorkflowDialog = async function(wfOrId) {
        let wf = (typeof wfOrId === 'object' && wfOrId !== null) ? wfOrId : activeWorkflowList.find(w => w.id === wfOrId);
        if (!wf && typeof wfOrId === 'string') {
            try {
                const res = await fetch(`/api/workflows/${encodeURIComponent(wfOrId)}`);
                if (res.ok) wf = await res.json();
            } catch (e) {
                console.error('Could not fetch workflow details:', e);
            }
        }
        if (!wf) {
            alert(`Workflow '${wfOrId}' could not be loaded.`);
            return;
        }

        const dialog = document.getElementById('workflow-inspect-dialog');
        const title = document.getElementById('workflow-inspect-title');
        const subtitle = document.getElementById('workflow-inspect-subtitle');
        const content = document.getElementById('workflow-inspect-content');
        if (!dialog || !content) {
            console.error('workflow-inspect-dialog element not found in DOM.');
            return;
        }

        title.textContent = wf.name || wf.id;
        subtitle.textContent = `ID: ${wf.id}  •  Category: ${wf.category || 'Automation'}  •  Trigger: ${wf.trigger_type || 'manual'}`;

        const triggerType = wf.trigger_type || 'manual';
        let triggerDetails = 'Triggered on-demand by operator or API call.';
        if (triggerType === 'scheduled') {
            triggerDetails = `Scheduled execution via cron '${wf.schedule || ''}' (${cronToHuman(wf.schedule)}).`;
        } else if (triggerType === 'event') {
            triggerDetails = `Triggered dynamically upon event '${wf.event_trigger || 'system_event'}'.`;
        }

        const dest = (wf.output_destination && typeof wf.output_destination === 'object' && Object.keys(wf.output_destination).length > 0) ? wf.output_destination : null;
        let destDetails = 'Returns execution records and in-chat response to caller.';
        if (dest) {
            const dType = (dest.type || 'storage').toUpperCase();
            const dPath = dest.path || 'N/A';
            const dDesc = dest.description || dest.label || '';
            destDetails = `Type: ${dType} | Path: ${dPath}\n${dDesc}`;
        }

        const stepsHtml = (wf.steps || []).map((s, idx) => {
            const meta = getStepTypeMeta(s.type);
            let configSummary = '';
            if (s.config && typeof s.config === 'object') {
                if (s.type === 'tool') {
                    configSummary = `SDK Tool: <code>${escapeHtml(s.config.tool || '')}</code>`;
                } else if (s.type === 'model') {
                    configSummary = `Task: <code>${escapeHtml(s.config.task || 'chat')}</code><br>System Prompt: <em>${escapeHtml(s.config.system_prompt || '')}</em>`;
                } else if (s.type === 'approval') {
                    configSummary = `Checkpoint Prompt: <strong>${escapeHtml(s.config.prompt || '')}</strong>`;
                } else if (s.type === 'condition') {
                    configSummary = `Evaluates: <code>${escapeHtml(s.config.key || s.config.field || '')} == ${escapeHtml(s.config.value || s.config.equals || '')}</code>`;
                } else if (s.type === 'python') {
                    const deps = (s.config.dependencies || []).join(', ') || 'stdlib only';
                    const sec = s.config.security_score != null ? ` · Security: ${escapeHtml(String(s.config.security_score))}/100` : '';
                    configSummary = `Python Script: <code>${escapeHtml(s.config.entrypoint || 'workflow.py')}</code><br>Dependencies: <em>${escapeHtml(deps)}</em>${sec}`;
                } else {
                    configSummary = `<pre style="margin: 0; font-size: 11px;">${escapeHtml(JSON.stringify(s.config, null, 2))}</pre>`;
                }
            }

            return `
                <div style="background: #f8fafc; border: 1px solid var(--line); border-radius: 8px; padding: 12px 14px;">
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                        <div style="display: flex; align-items: center; gap: 8px;">
                            <span style="font-size: 16px;">${meta.icon}</span>
                            <strong style="color: var(--ink); font-size: 13px;">Step ${idx + 1}: ${escapeHtml(s.name || s.id)}</strong>
                            <span class="wf-badge ${meta.cls}">${meta.label}</span>
                        </div>
                        <span style="font-family: var(--font-mono, monospace); font-size: 11px; color: var(--muted);">ID: ${escapeHtml(s.id)}</span>
                    </div>
                    <div style="font-size: 12px; color: var(--muted); margin-bottom: 6px;">${configSummary}</div>
                    <div style="font-size: 11px; color: var(--muted);">Next step: <code>${escapeHtml(s.next_step || 'End of workflow')}</code></div>
                </div>
            `;
        }).join('');

        content.innerHTML = `
            <div style="display: flex; flex-direction: column; gap: 14px;">
                <div style="display: flex; gap: 8px; margin-bottom: 4px; flex-wrap: wrap;">
                    <button type="button" class="secondary-btn" id="inspect-modal-edit-btn" style="padding: 5px 12px; font-size: 12px; display: inline-flex; align-items: center; gap: 5px;">
                        ✏️ Edit Configuration
                    </button>
                    <button type="button" class="primary-btn" id="inspect-modal-run-btn" style="padding: 5px 14px; font-size: 12px; display: inline-flex; align-items: center; gap: 5px;">
                        ▶ Run Workflow
                    </button>
                    <button type="button" class="secondary-btn" id="inspect-modal-delete-btn" style="padding: 5px 12px; font-size: 12px; display: inline-flex; align-items: center; gap: 5px; color: #dc2626; border-color: #fecaca; margin-left: auto;">
                        🗑️ Delete Workflow
                    </button>
                </div>

                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px;">
                    <div style="background: #f0f9ff; border: 1px solid #bae6fd; border-radius: 8px; padding: 12px;">
                        <strong style="color: #0369a1; font-size: 12px; text-transform: uppercase;">⏱️ Trigger & Scheduling</strong>
                        <p style="margin: 6px 0 0; font-size: 12px; color: #334155; line-height: 1.4;">${escapeHtml(triggerDetails)}</p>
                    </div>
                    <div style="background: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 8px; padding: 12px;">
                        <strong style="color: #15803d; font-size: 12px; text-transform: uppercase;">📁 Outcome Destination</strong>
                        <p style="margin: 6px 0 0; font-size: 12px; color: #334155; line-height: 1.4;">${escapeHtml(destDetails)}</p>
                    </div>
                </div>

                <div style="background: #f8fafc; border: 1px solid var(--line); border-radius: 8px; padding: 12px;">
                    <strong style="color: #334155; font-size: 12px; text-transform: uppercase;">📥 Configured Inputs (Manual &amp; Cron)</strong>
                    <div style="margin: 6px 0 0; font-size: 12px; color: #475569;">
                        ${(wf.default_inputs && Object.keys(wf.default_inputs).length > 0)
                            ? `<pre style="margin: 0; font-size: 11.5px; font-family: var(--font-mono, monospace);">${escapeHtml(JSON.stringify(wf.default_inputs, null, 2))}</pre>`
                            : 'None configured — click <em>Edit Configuration</em> to pre-configure inputs for manual and cron runs.'}
                    </div>
                </div>

                <div>
                    <h4 style="margin: 0 0 8px 0; font-size: 12.5px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em;">Sequential Step Elements (${(wf.steps || []).length} Steps)</h4>
                    <div style="display: flex; flex-direction: column; gap: 8px;">
                        ${stepsHtml}
                    </div>
                </div>

                <div>
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                        <h4 style="margin: 0; font-size: 12px; color: var(--muted); text-transform: uppercase;">Raw Definition (JSON)</h4>
                        <button type="button" class="secondary-btn" id="copy-wf-json-btn" style="padding: 3px 8px; font-size: 11px;">📋 Copy JSON</button>
                    </div>
                    <textarea readonly id="wf-raw-json-textarea" style="width: 100%; height: 120px; font-family: var(--font-mono, monospace); font-size: 11.5px; background: #fafafa; border: 1px solid var(--line); border-radius: 6px; padding: 8px; color: var(--ink); box-sizing: border-box;">${escapeHtml(JSON.stringify(wf, null, 2))}</textarea>
                </div>
            </div>
        `;

        document.getElementById('inspect-modal-edit-btn')?.addEventListener('click', () => {
            dialog.close();
            window.openWorkflowEdit(wf.id);
        });

        document.getElementById('inspect-modal-run-btn')?.addEventListener('click', () => {
            dialog.close();
            window.runWorkflowPrompt(wf.id);
        });

        document.getElementById('inspect-modal-delete-btn')?.addEventListener('click', async () => {
            const deleted = await deleteWorkflowById(wf.id);
            if (deleted) dialog.close();
        });

        document.getElementById('copy-wf-json-btn')?.addEventListener('click', () => {
            const ta = document.getElementById('wf-raw-json-textarea');
            if (navigator.clipboard && navigator.clipboard.writeText) {
                navigator.clipboard.writeText(JSON.stringify(wf, null, 2)).then(() => {
                    alert('Workflow JSON copied to clipboard!');
                }).catch(() => {
                    if (ta) { ta.select(); document.execCommand('copy'); alert('Copied!'); }
                });
            } else if (ta) {
                ta.select();
                document.execCommand('copy');
                alert('Workflow JSON copied to clipboard!');
            }
        });

        dialog.onclick = (e) => {
            if (e.target === dialog) dialog.close();
        };

        if (typeof dialog.showModal === 'function') {
            if (!dialog.open) dialog.showModal();
        } else {
            dialog.setAttribute('open', '');
        }
    };

    window.openWorkflowEdit = async function(wfId) {
        let wf = activeWorkflowList.find(w => w.id === wfId);
        if (!wf && typeof wfId === 'string') {
            try {
                const res = await fetch(`/api/workflows/${encodeURIComponent(wfId)}`);
                if (res.ok) wf = await res.json();
            } catch (e) {
                console.error('Could not fetch workflow details:', e);
            }
        }
        if (typeof window.openExtensionCreate === 'function') {
            window.openExtensionCreate('workflow', wf || { id: wfId });
        } else {
            console.warn('openExtensionCreate is not yet available.');
        }
    };

    function renderExecutionsTable() {
        const container = document.getElementById('workflows-executions-body');
        if (!container) return;

        const clearBtn = document.getElementById('workflows-clear-executions-btn');
        if (clearBtn) {
            clearBtn.disabled = recentExecutions.length === 0;
            clearBtn.style.opacity = recentExecutions.length === 0 ? '0.5' : '1';
        }

        if (recentExecutions.length === 0) {
            container.innerHTML = '<tr><td colspan="5" style="text-align:center; padding: 24px; color: var(--muted);">No recent executions recorded.</td></tr>';
            return;
        }

        container.innerHTML = recentExecutions.map(ex => {
            const statusClass = getStatusBadgeClass(ex.status);
            const startedDate = new Date(ex.started_at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
            const isWaiting = ex.status === 'waiting_approval';
            return `
                <tr style="border-bottom: 1px solid var(--line);">
                    <td style="padding: 12px 16px; font-family: var(--font-mono, monospace); font-size: 11.5px; color: var(--ink);">${escapeHtml(ex.execution_id)}</td>
                    <td style="padding: 12px 16px;"><strong style="color: var(--ink);">${escapeHtml(ex.workflow_id)}</strong></td>
                    <td style="padding: 12px 16px;"><span class="status-badge ${statusClass}">${escapeHtml(ex.status)}</span></td>
                    <td style="padding: 12px 16px; font-size: 12px; color: var(--muted);">${startedDate}</td>
                    <td style="padding: 12px 16px;">
                        <div style="display: inline-flex; gap: 6px; align-items: center; flex-wrap: wrap;">
                        ${isWaiting ? `
                            <button type="button" class="primary-btn review-checkpoint-btn" data-exec-id="${escapeHtml(ex.execution_id)}" style="padding: 5px 12px; font-size: 11.5px; background: #eab308; border-color: #ca8a04; color: #000; font-weight: 600;">
                                ⚠️ Review Checkpoint
                            </button>
                        ` : `
                            <button type="button" class="secondary-btn inspect-exec-btn" data-exec-id="${escapeHtml(ex.execution_id)}" style="padding: 4px 10px; font-size: 11.5px;">
                                Details
                            </button>
                        `}
                        ${ex.chat_id ? `
                            <button type="button" class="secondary-btn open-exec-chat-btn" data-chat-id="${escapeHtml(ex.chat_id)}" style="padding: 4px 10px; font-size: 11.5px; color: #0284c7; border-color: #bae6fd;">
                                💬 Open Chat
                            </button>
                        ` : ''}
                            <button type="button" class="secondary-btn delete-exec-btn" data-exec-id="${escapeHtml(ex.execution_id)}" style="padding: 4px 9px; font-size: 11.5px; color: #dc2626; border-color: #fecaca;">
                                🗑️ Delete
                            </button>
                        </div>
                    </td>
                </tr>
            `;
        }).join('');

        container.querySelectorAll('.review-checkpoint-btn').forEach(btn => {
            btn.addEventListener('click', (e) => {
                const execId = e.currentTarget.getAttribute('data-exec-id');
                openApprovalModal(execId);
            });
        });

        container.querySelectorAll('.inspect-exec-btn').forEach(btn => {
            btn.addEventListener('click', (e) => {
                const execId = e.currentTarget.getAttribute('data-exec-id');
                inspectExecutionDetails(execId);
            });
        });

        container.querySelectorAll('.open-exec-chat-btn').forEach(btn => {
            btn.addEventListener('click', (e) => {
                const chatId = e.currentTarget.getAttribute('data-chat-id');
                if (typeof window.openChatById === 'function') {
                    window.openChatById(chatId);
                }
            });
        });

        container.querySelectorAll('.delete-exec-btn').forEach(btn => {
            btn.addEventListener('click', async (e) => {
                const execId = e.currentTarget.getAttribute('data-exec-id');
                await deleteExecutionById(execId);
            });
        });
    }

    async function deleteExecutionById(execId) {
        if (!execId || !confirm(`Delete execution record '${execId}'?`)) return;
        try {
            const res = await fetch(`/api/workflows/executions/${encodeURIComponent(execId)}`, { method: 'DELETE' });
            const resData = await res.json().catch(() => ({}));
            if (res.ok && resData.ok) {
                loadExecutions();
            } else {
                alert(`Delete failed: ${resData.detail || 'Unknown error'}`);
            }
        } catch (err) {
            alert(`Network error: ${err.message}`);
        }
    }

    async function clearExecutionsHistory() {
        if (!confirm('Delete all executed workflow records?')) return;
        try {
            const res = await fetch('/api/workflows/executions', { method: 'DELETE' });
            const resData = await res.json().catch(() => ({}));
            if (res.ok && resData.ok) {
                loadExecutions();
            } else {
                alert(`Clear history failed: ${resData.detail || 'Unknown error'}`);
            }
        } catch (err) {
            alert(`Network error: ${err.message}`);
        }
    }

    function getStatusBadgeClass(status) {
        switch (status) {
            case 'completed': return 'badge-completed';
            case 'running': return 'badge-running';
            case 'waiting_approval': return 'badge-waiting';
            case 'failed': return 'badge-failed';
            case 'cancelled': return 'badge-cancelled';
            default: return '';
        }
    }

    async function handleTerminalExecution(execRec, workflowId) {
        loadExecutions();
        const resolvedWfId = workflowId || execRec?.workflow_id || 'workflow';
        const execChatId = execRec?.chat_id || execRec?.outputs?._chat_id;
        if (execChatId && typeof window.refreshChatHistory === 'function') {
            window.refreshChatHistory();
        }
        if (execRec && execRec.status === 'waiting_approval') {
            openApprovalModal(execRec.execution_id);
        } else if (execChatId && typeof window.openChatById === 'function') {
            showWorkflowToast(`✅ Workflow '${resolvedWfId}' finished.`, 3500);
            await window.openChatById(execChatId);
        } else if (execRec && execRec.status === 'completed') {
            const dest = execRec.outputs?._destination;
            const destMsg = dest ? `\nOutcome placed in: ${dest.label || dest.path}` : '';
            alert(`✅ Workflow '${resolvedWfId}' executed successfully!${destMsg}`);
        } else if (execRec && execRec.status === 'failed') {
            alert(`Workflow '${resolvedWfId}' failed: ${execRec.error || 'Unknown error'}`);
        }
    }

    async function pollWorkflowExecution(execId, workflowId) {
        if (!execId || activeExecutionPolls.has(execId)) return;
        activeExecutionPolls.add(execId);
        const maxAttempts = 600; // Up to 20 minutes at 2s intervals
        const pollIntervalMs = 2000;
        let lastStepId = null;

        try {
            for (let attempt = 1; attempt <= maxAttempts; attempt++) {
                await new Promise((resolve) => setTimeout(resolve, pollIntervalMs));
                let rec = null;
                try {
                    const res = await fetch(`/api/workflows/executions/${encodeURIComponent(execId)}`);
                    if (!res.ok) {
                        // Tolerate transient proxy/502/503/504 hiccups while running
                        continue;
                    }
                    rec = await res.json();
                } catch (_pollErr) {
                    continue;
                }
                if (!rec || !rec.status) continue;
                if (rec.status === 'running' || rec.status === 'pending') {
                    if (rec.current_step_id !== lastStepId || attempt % 3 === 0) {
                        lastStepId = rec.current_step_id;
                        loadExecutions();
                    }
                    continue;
                }
                await handleTerminalExecution(rec, workflowId);
                return;
            }
            showWorkflowToast(`⏳ Workflow '${workflowId}' is still running in the background. Check Execution History shortly.`, 6000);
        } finally {
            activeExecutionPolls.delete(execId);
        }
    }

    window.runWorkflowPrompt = async function(workflowId) {
        try {
            const res = await fetch(`/api/workflows/${encodeURIComponent(workflowId)}/run`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ inputs: {}, async_run: true })
            });
            let data = {};
            try {
                data = await res.json();
            } catch (_jsonErr) {
                data = { ok: false, detail: `HTTP ${res.status}` };
            }
            if (res.ok && data.ok) {
                loadExecutions();
                const execRec = data.execution;
                if (execRec && (execRec.status === 'running' || execRec.status === 'pending')) {
                    showWorkflowToast(`⏳ Running '${workflowId}' in background… results will appear in Chat when ready.`, 5000);
                    pollWorkflowExecution(execRec.execution_id, workflowId);
                } else {
                    await handleTerminalExecution(execRec, workflowId);
                }
            } else {
                alert(`Workflow run error: ${data.detail || `HTTP ${res.status}` || 'Unknown error'}`);
            }
        } catch (err) {
            alert(`Network error: ${err.message}`);
        }
    };

    async function openApprovalModal(execId) {
        try {
            const res = await fetch(`/api/workflows/executions/${encodeURIComponent(execId)}`);
            if (!res.ok) return;
            const data = await res.json();
            const stepId = data.requires_approval_step;
            const stepResult = data.step_results && data.step_results[stepId];
            const promptText = (stepResult && stepResult.output) ? stepResult.output : 'Human confirmation is required to proceed.';

            const approved = confirm(`[HUMAN-IN-THE-LOOP CHECKPOINT]\n\nWorkflow: ${data.workflow_id}\nExecution: ${execId}\nStep: ${stepId}\n\nDecision Required:\n"${promptText}"\n\nClick OK to APPROVE & RESUME, or Cancel to REJECT.`);
            const comments = prompt(approved ? "Optional approval notes/audit reason:" : "Rejection explanation:", approved ? "Verified by platform operator" : "Rejected");

            const approveRes = await fetch(`/api/workflows/executions/${encodeURIComponent(execId)}/approve`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    step_id: stepId,
                    approved: approved,
                    comments: comments || ""
                })
            });
            const approveData = await approveRes.json();
            if (approveData.ok) {
                loadExecutions();
                const execChatId = approveData.execution?.chat_id || approveData.execution?.outputs?._chat_id;
                if (execChatId && typeof window.refreshChatHistory === 'function') {
                    window.refreshChatHistory();
                }
                if (execChatId && typeof window.openChatById === 'function') {
                    await window.openChatById(execChatId);
                } else {
                    alert(approved ? "Workflow checkpoint approved! Execution resumed." : "Workflow checkpoint rejected. Execution cancelled.");
                }
            }
        } catch (err) {
            console.error('Approval error:', err);
        }
    }

    async function inspectExecutionDetails(execId) {
        try {
            const res = await fetch(`/api/workflows/executions/${encodeURIComponent(execId)}`);
            if (!res.ok) return;
            const data = await res.json();
            const outcomeDest = data.outputs?._destination;
            const destStr = outcomeDest ? `\nOutcome Destination: ${outcomeDest.label || outcomeDest.path}` : '';
            const kb = data.outputs?.build_knowledge_base;
            let kbStr = '';
            if (kb && typeof kb === 'object') {
                const c = kb.counts || {};
                const summaryPreview = kb.summary ? `\nSummary: ${String(kb.summary).slice(0, 240)}` : '';
                kbStr = `\nEmails read: ${c.emails_read ?? 0} | WhatsApp read: ${c.whatsapp_messages_read ?? 0}`
                    + `\nAction items: ${c.action_items ?? 0} | Reminders: ${c.reminders ?? 0} | KB articles: ${c.knowledge_base_entries ?? 0}`
                    + summaryPreview;
            }
            alert(`Execution Details:\nID: ${data.execution_id}\nWorkflow: ${data.workflow_id}\nStatus: ${data.status}\nStarted: ${new Date(data.started_at * 1000).toLocaleString()}\n${data.completed_at ? 'Completed: ' + new Date(data.completed_at * 1000).toLocaleString() + '\n' : ''}${data.error ? 'Error: ' + data.error + '\n' : ''}Steps executed: ${Object.keys(data.step_results || {}).length}${destStr}${kbStr}`);
        } catch (err) {
            console.error(err);
        }
    }

    function escapeHtml(str) {
        if (!str) return '';
        return String(str).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    window.openWorkflowCreateDialog = function() {
        if (typeof window.openExtensionCreate === 'function') {
            window.openExtensionCreate('workflow');
        } else {
            console.warn('openExtensionCreate is not yet available.');
        }
    };

    window.loadWorkflowsData = function() {
        loadWorkflows();
        loadExecutions();
    };

    window.loadHubWorkflows = function() {
        loadWorkflows();
    };

    // Initial load
    loadWorkflows();
    loadExecutions();

    function bindWorkflowControls() {
        const wfBtn = document.getElementById('workflows-btn');
        if (wfBtn && !wfBtn.dataset.wfBound) {
            wfBtn.dataset.wfBound = '1';
            wfBtn.addEventListener('click', () => {
                if (typeof setView === 'function') setView('workflows');
                window.loadWorkflowsData();
            });
        }
        const refreshBtn = document.getElementById('workflows-refresh-btn');
        if (refreshBtn && !refreshBtn.dataset.wfBound) {
            refreshBtn.dataset.wfBound = '1';
            refreshBtn.addEventListener('click', () => {
                window.loadWorkflowsData();
            });
        }
        const hubRefreshBtn = document.getElementById('hub-workflows-refresh-btn');
        if (hubRefreshBtn && !hubRefreshBtn.dataset.wfBound) {
            hubRefreshBtn.dataset.wfBound = '1';
            hubRefreshBtn.addEventListener('click', () => {
                loadWorkflows();
            });
        }
        const createBtn = document.getElementById('workflows-create-btn');
        if (createBtn && !createBtn.dataset.wfBound) {
            createBtn.dataset.wfBound = '1';
            createBtn.addEventListener('click', () => {
                window.openWorkflowCreateDialog();
            });
        }
        const clearBtn = document.getElementById('workflows-clear-executions-btn');
        if (clearBtn && !clearBtn.dataset.wfBound) {
            clearBtn.dataset.wfBound = '1';
            clearBtn.addEventListener('click', () => {
                clearExecutionsHistory();
            });
        }
    }

    if (document.readyState !== 'loading') {
        bindWorkflowControls();
    }

    document.addEventListener('DOMContentLoaded', () => {
        loadWorkflows();
        loadExecutions();
        bindWorkflowControls();
    });
})();
