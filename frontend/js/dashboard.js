/**
 * PerfientOS Unified Enterprise Dashboard UI
 */
(function() {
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

    let dashboardData = null;

    async function loadDashboard() {
        try {
            const res = await fetch('/api/dashboard/overview');
            if (!res.ok) return;
            dashboardData = await res.json();
            renderDashboard(dashboardData);
        } catch (err) {
            console.error('Failed to load dashboard:', err);
        }
    }

    function renderDashboard(data) {
        if (!data) return;

        // 1. Stat cards
        const agentsCountEl = document.getElementById('dash-stat-agents');
        if (agentsCountEl) agentsCountEl.textContent = data.stats.agents_count;

        const wfCountEl = document.getElementById('dash-stat-workflows');
        if (wfCountEl) wfCountEl.textContent = data.stats.workflows_count;

        const approvalsCountEl = document.getElementById('dash-stat-approvals');
        if (approvalsCountEl) {
            approvalsCountEl.textContent = data.stats.pending_approvals_count;
            approvalsCountEl.parentElement.classList.toggle('has-alert', data.stats.pending_approvals_count > 0);
        }

        const modelNameEl = document.getElementById('dash-ai-model-name');
        if (modelNameEl) modelNameEl.textContent = data.ai_runtime.model;

        const modelStatusEl = document.getElementById('dash-ai-status');
        if (modelStatusEl) {
            modelStatusEl.textContent = data.ai_runtime.status.toUpperCase();
            modelStatusEl.className = 'status-badge ' + (data.ai_runtime.status === 'online' ? 'badge-completed' : 'badge-failed');
        }

        const providerLabelEl = document.getElementById('dash-ai-provider-label');
        if (providerLabelEl && data.ai_runtime) {
            providerLabelEl.textContent = data.ai_runtime.status === 'online' ? 'On-Device Engine' : 'Engine Offline / Port 13305';
        }

        // Resources
        const ramUsedEl = document.getElementById('dash-ram-metric');
        if (ramUsedEl && data.resources.ram) {
            ramUsedEl.textContent = `${data.resources.ram.used_gb || 0} / ${data.resources.ram.total_gb || 0} GB`;
        }

        const diskUsedEl = document.getElementById('dash-disk-metric');
        if (diskUsedEl && data.resources.disk) {
            diskUsedEl.textContent = `${data.resources.disk.used_gb || 0} / ${data.resources.disk.total_gb || 0} GB (${data.resources.disk.used_pct || 0}%)`;
        }

        // 2. Pending Approvals Banner
        const approvalBanner = document.getElementById('dash-approvals-banner');
        if (approvalBanner) {
            if (data.pending_approvals && data.pending_approvals.length > 0) {
                approvalBanner.style.display = 'flex';
                const countBadge = document.getElementById('dash-approvals-count-badge');
                if (countBadge) countBadge.textContent = `${data.pending_approvals.length} Action Required`;
            } else {
                approvalBanner.style.display = 'none';
            }
        }

        // 3. Deployed Agents Grid
        const agentsGrid = document.getElementById('dash-agents-grid');
        if (agentsGrid && data.agents) {
            agentsGrid.innerHTML = data.agents.map(a => `
                <div class="dash-agent-card" data-agent-id="${escapeHtml(a.id)}">
                    <div class="dash-agent-icon">${escapeHtml(resolveAgentIcon(a.icon))}</div>
                    <div class="dash-agent-info">
                        <div class="dash-agent-title">${escapeHtml(a.name)}</div>
                        <div class="dash-agent-desc">${escapeHtml(a.description || 'Enterprise agent')}</div>
                        <div class="dash-agent-meta">${a.skills_count} skills configured</div>
                    </div>
                </div>
            `).join('');

            agentsGrid.querySelectorAll('.dash-agent-card').forEach(card => {
                card.addEventListener('click', () => {
                    const agentId = card.getAttribute('data-agent-id');
                    const agentObj = (data.agents || []).find(a => a.id === agentId) || { id: agentId };
                    if (typeof window.startChatWithAgent === 'function') {
                        window.startChatWithAgent(agentObj);
                    } else if (typeof setView === 'function') {
                        setView('chat');
                    }
                });
            });
        }

        // 4. Recent Events List
        const eventsList = document.getElementById('dash-events-list');
        if (eventsList) {
            if (!data.recent_events || data.recent_events.length === 0) {
                eventsList.innerHTML = '<div style="padding: 14px; color: var(--muted); font-size: 13px;">No recent activity recorded.</div>';
            } else {
                eventsList.innerHTML = data.recent_events.map(ev => {
                    const timeStr = ev.timestamp ? new Date(ev.timestamp * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '';
                    return `
                        <div class="dash-event-item">
                            <div class="dash-event-icon">⚡</div>
                            <div class="dash-event-content">
                                <div class="dash-event-title">${escapeHtml(ev.title)} <span class="status-badge ${getStatusBadgeClass(ev.status)}">${escapeHtml(ev.status)}</span></div>
                                <div class="dash-event-detail">${escapeHtml(ev.detail || '')}</div>
                            </div>
                            <div class="dash-event-time">${timeStr}</div>
                        </div>
                    `;
                }).join('');
            }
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

    function escapeHtml(str) {
        if (!str) return '';
        return String(str).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    window.loadDashboardData = function() {
        loadDashboard();
    };

    document.addEventListener('DOMContentLoaded', () => {
        const dashBtn = document.getElementById('dashboard-btn');
        if (dashBtn) {
            dashBtn.addEventListener('click', () => {
                if (typeof setView === 'function') setView('dashboard');
            });
        }

        const reviewBannerBtn = document.getElementById('dash-approvals-review-btn');
        if (reviewBannerBtn) {
            reviewBannerBtn.addEventListener('click', () => {
                if (typeof setView === 'function') setView('workflows');
            });
        }

        const refreshBtn = document.getElementById('dash-refresh-btn');
        if (refreshBtn) {
            refreshBtn.addEventListener('click', () => {
                loadDashboard();
            });
        }

        // Auto-load if dashboard is active
        const dashView = document.getElementById('dashboard-view');
        if (dashView && dashView.classList.contains('active')) {
            loadDashboard();
        }
    });
})();
