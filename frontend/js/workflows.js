/**
 * PerfientOS Native Workflows Management, Pipeline Inspector & Approval UI
 */
(function() {
    let activeWorkflowList = [];
    let recentExecutions = [];

    function cronToHuman(cron) {
        if (!cron) return 'Manual on-demand';
        const c = String(cron).trim();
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
            default:
                return { icon: '⚙️', label: type || 'Step', cls: '' };
        }
    }

    async function loadWorkflows() {
        try {
            const res = await fetch('/api/workflows');
            if (!res.ok) return;
            const data = await res.json();
            activeWorkflowList = data.workflows || [];
            renderWorkflowsList('hub-workflows-list');
        } catch (err) {
            console.error('Error fetching workflows:', err);
        }
    }

    async function loadExecutions() {
        try {
            const res = await fetch('/api/workflows/executions/list');
            if (!res.ok) return;
            const data = await res.json();
            recentExecutions = data.executions || [];
            renderExecutionsTable();
        } catch (err) {
            console.error('Error fetching workflow executions:', err);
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

            const steps = wf.steps || [];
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

            const isCustom = !wf.id.startsWith('chat-') && !wf.id.startsWith('code-') && !wf.id.startsWith('customer-support-') && !wf.id.startsWith('files-') && !wf.id.startsWith('media-') && !wf.id.startsWith('photos-') && wf.id !== 'doc-ingest-summary';

            return `
                <div class="wf-card" data-workflow-id="${escapeHtml(wf.id)}">
                    <div class="wf-card-header">
                        <div class="wf-card-title-group">
                            <div class="wf-card-icon">⚡</div>
                            <div>
                                <h3 class="wf-card-title">${escapeHtml(wf.name)}</h3>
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
                        ${steps.length} ${steps.length === 1 ? 'step' : 'steps'} · Destination: ${escapeHtml(destLabel)}
                    </div>

                    <div class="app-card-actions-standard" style="margin-top: 14px;">
                        <button type="button" class="app-btn-primary run-workflow-btn" data-run-id="${escapeHtml(wf.id)}" style="background: #059669;">
                            ▶ Run Workflow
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
                                <button type="button" class="app-more-item interconnect-wf-btn" data-wf-id="${escapeHtml(wf.id)}" data-wf-name="${escapeHtml(wf.name || wf.id)}">
                                    🔗 Interconnect
                                </button>
                                ${isCustom ? `
                                <button type="button" class="app-more-item danger delete-wf-btn" data-wf-id="${escapeHtml(wf.id)}">
                                    🗑️ Delete
                                </button>
                                ` : ''}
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
            btn.addEventListener('click', async (e) => {
                const wfId = e.currentTarget.getAttribute('data-wf-id');
                if (!confirm(`Are you sure you want to delete workflow '${wfId}'?`)) return;
                try {
                    const res = await fetch(`/api/workflows/${encodeURIComponent(wfId)}`, { method: 'DELETE' });
                    const resData = await res.json();
                    if (res.ok && resData.ok) {
                        loadWorkflows();
                    } else {
                        alert(`Delete failed: ${resData.detail || 'Unknown error'}`);
                    }
                } catch (err) {
                    alert(`Network error: ${err.message}`);
                }
            });
        });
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
                <div style="display: flex; gap: 8px; margin-bottom: 4px;">
                    <button type="button" class="secondary-btn" id="inspect-modal-edit-btn" style="padding: 5px 12px; font-size: 12px; display: inline-flex; align-items: center; gap: 5px;">
                        ✏️ Edit Configuration
                    </button>
                    <button type="button" class="primary-btn" id="inspect-modal-run-btn" style="padding: 5px 14px; font-size: 12px; display: inline-flex; align-items: center; gap: 5px;">
                        ▶ Run Workflow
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
                        ${isWaiting ? `
                            <button type="button" class="primary-btn review-checkpoint-btn" data-exec-id="${escapeHtml(ex.execution_id)}" style="padding: 5px 12px; font-size: 11.5px; background: #eab308; border-color: #ca8a04; color: #000; font-weight: 600;">
                                ⚠️ Review Checkpoint
                            </button>
                        ` : `
                            <button type="button" class="secondary-btn inspect-exec-btn" data-exec-id="${escapeHtml(ex.execution_id)}" style="padding: 4px 10px; font-size: 11.5px;">
                                Details
                            </button>
                        `}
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

    window.runWorkflowPrompt = async function(workflowId) {
        const inputPrompt = prompt(`Trigger workflow '${workflowId}'. Enter optional initial document or prompt:`, "/data/Documents/quarterly_report.pdf");
        if (inputPrompt === null) return;

        try {
            const res = await fetch(`/api/workflows/${encodeURIComponent(workflowId)}/run`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ inputs: { file_path: inputPrompt, prompt: inputPrompt, topic: inputPrompt } })
            });
            const data = await res.json();
            if (data.ok) {
                loadExecutions();
                if (data.execution && data.execution.status === 'waiting_approval') {
                    openApprovalModal(data.execution.execution_id);
                } else if (data.execution && data.execution.status === 'completed') {
                    const dest = data.execution.outputs?._destination;
                    const destMsg = dest ? `\nOutcome placed in: ${dest.label || dest.path}` : '';
                    alert(`✅ Workflow '${workflowId}' executed successfully!${destMsg}`);
                }
            } else {
                alert(`Workflow run error: ${data.detail || 'Unknown error'}`);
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
                alert(approved ? "Workflow checkpoint approved! Execution resumed." : "Workflow checkpoint rejected. Execution cancelled.");
                loadExecutions();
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
            alert(`Execution Details:\nID: ${data.execution_id}\nWorkflow: ${data.workflow_id}\nStatus: ${data.status}\nStarted: ${new Date(data.started_at * 1000).toLocaleString()}\n${data.completed_at ? 'Completed: ' + new Date(data.completed_at * 1000).toLocaleString() + '\n' : ''}${data.error ? 'Error: ' + data.error + '\n' : ''}Steps executed: ${Object.keys(data.step_results || {}).length}${destStr}`);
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

    document.addEventListener('DOMContentLoaded', () => {
        loadWorkflows();
        loadExecutions();

        const wfBtn = document.getElementById('workflows-btn');
        if (wfBtn) {
            wfBtn.addEventListener('click', () => {
                if (typeof setView === 'function') setView('workflows');
                window.loadWorkflowsData();
            });
        }
        const refreshBtn = document.getElementById('workflows-refresh-btn');
        if (refreshBtn) {
            refreshBtn.addEventListener('click', () => {
                window.loadWorkflowsData();
            });
        }
        const createBtn = document.getElementById('workflows-create-btn');
        if (createBtn) {
            createBtn.addEventListener('click', () => {
                window.openWorkflowCreateDialog();
            });
        }
    });
})();
