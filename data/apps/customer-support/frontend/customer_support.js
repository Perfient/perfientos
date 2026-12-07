/**
 * Perfient Customer Support Frontend Controller
 * Manages Customer Support Settings modal (Tabs A-I), Website Integration Guide (Details modal),
 * Live Agent Workspace (Conversations, Handoff Queue, Leads, Analytics), and Live Widget Preview.
 */
(function () {
    'use strict';

    let currentSites = [];
    let selectedSiteId = null;
    let currentGlobalSettings = null;
    let handoffPollInterval = null;

    // -----------------------------------------------------------------------
    // Helper: Toast Notifications
    // -----------------------------------------------------------------------
    function showCsToast(msg, isError = false) {
        const toast = document.getElementById('doc-toast');
        if (!toast) return;
        toast.textContent = msg;
        toast.style.background = isError ? '#dc2626' : '#18181b';
        toast.style.color = '#ffffff';
        toast.classList.remove('hidden');
        setTimeout(() => toast.classList.add('hidden'), 3500);
    }

    // -----------------------------------------------------------------------
    // Sidelink Visibility and View Registration
    // -----------------------------------------------------------------------
    function setupCustomerSupport() {
        const csBtn = document.getElementById('customer-support-btn');
        if (csBtn && !csBtn.dataset.csBound) {
            csBtn.dataset.csBound = 'true';
            csBtn.addEventListener('click', () => {
                if (typeof setView === 'function') setView('customer-support');
            });
        }
        initCustomerSupportWorkspace();
    }
    window.initCustomerSupportWorkspace = initCustomerSupportWorkspace;
    if (document.readyState === 'loading') {
        window.addEventListener('DOMContentLoaded', setupCustomerSupport);
    } else {
        setupCustomerSupport();
    }

    // -----------------------------------------------------------------------
    // Tab Controller for Settings Dialog
    // -----------------------------------------------------------------------
    window.setCsSettingsTab = function (tabKey) {
        document.querySelectorAll('[data-cs-tab]').forEach(btn => {
            const active = btn.dataset.csTab === tabKey;
            btn.classList.toggle('active', active);
            btn.setAttribute('aria-selected', String(active));
        });
        document.querySelectorAll('[data-cs-panel]').forEach(panel => {
            const active = panel.dataset.csPanel === tabKey;
            panel.classList.toggle('active', active);
            panel.style.display = active ? 'block' : 'none';
        });

        if (tabKey === 'widget') {
            updateLiveWidgetPreview();
        }
    };

    // -----------------------------------------------------------------------
    // Load Sites and Global Settings
    // -----------------------------------------------------------------------
    async function loadCsSites() {
        try {
            const res = await fetch('/api/customer-support/sites', { cache: 'no-store' });
            if (!res.ok) throw new Error('Could not load customer support websites');
            const data = await res.json();
            currentSites = data.sites || [];
            if (!selectedSiteId && currentSites.length > 0) {
                selectedSiteId = currentSites[0].site_id;
            }
            renderWebsitesList();
            renderSitesDropdowns();
            return currentSites;
        } catch (err) {
            console.error('[Customer Support] Load sites error:', err);
            return [];
        }
    }

    async function loadCsGlobalSettings() {
        try {
            const res = await fetch('/api/customer-support/settings', { cache: 'no-store' });
            if (res.ok) {
                currentGlobalSettings = await res.json();
            }
        } catch (err) {
            console.warn('[Customer Support] Settings load fallback:', err);
        }
    }

    function renderSitesDropdowns() {
        const selectors = [
            document.getElementById('cs-workspace-site-select'),
            document.getElementById('cs-details-site-select'),
            document.getElementById('cs-settings-site-select')
        ];
        selectors.forEach(sel => {
            if (!sel) return;
            const prevVal = sel.value;
            sel.innerHTML = '';
            if (!currentSites.length) {
                sel.add(new Option('No websites configured', ''));
                return;
            }
            currentSites.forEach(s => {
                sel.add(new Option(`${s.name} (${s.url})`, s.site_id));
            });
            if (prevVal && currentSites.some(s => s.site_id === prevVal)) {
                sel.value = prevVal;
            } else if (selectedSiteId) {
                sel.value = selectedSiteId;
            }
        });

        // Ensure settings website select reacts dynamically to user selection
        const settingsSiteSel = document.getElementById('cs-settings-site-select');
        if (settingsSiteSel && !settingsSiteSel._boundListener) {
            settingsSiteSel._boundListener = true;
            settingsSiteSel.addEventListener('change', async () => {
                selectedSiteId = settingsSiteSel.value;
                const activeSite = currentSites.find(s => s.site_id === selectedSiteId) || currentSites[0];
                const cfg = (activeSite && activeSite.config) ? activeSite.config : (currentGlobalSettings || {});
                await loadAvailableAiModels(cfg.ai?.model_name);
                populateSettingsForm();
            });
        }
    }

    // -----------------------------------------------------------------------
    // Open Settings Modal (App Hub Card Action)
    // -----------------------------------------------------------------------
    window.openCustomerSupportSettings = async function (item = null) {
        const dialog = document.getElementById('customer-support-settings-dialog');
        if (!dialog) return;

        await loadCsSites();
        await loadCsGlobalSettings();

        const activeSite = currentSites.find(s => s.site_id === selectedSiteId) || currentSites[0];
        const cfg = (activeSite && activeSite.config) ? activeSite.config : (currentGlobalSettings || {});
        const savedModel = cfg.ai?.model_name;

        await loadAvailableAiModels(savedModel);

        // Populate Form
        populateSettingsForm();
        setCsSettingsTab('general');
        dialog.showModal();
    };

    async function loadAvailableAiModels(selectedModel = null) {
        const modelSelect = document.getElementById('cs-ai-model-select');
        if (!modelSelect) return;

        let modelsData = null;
        try {
            const res = await fetch('/api/customer-support/models');
            if (res.ok) {
                modelsData = await res.json();
            }
        } catch (_) {}

        modelSelect.innerHTML = '';

        const localGroup = document.createElement('optgroup');
        localGroup.label = '⚡ Local Models (Appliance)';

        const cloudGroup = document.createElement('optgroup');
        cloudGroup.label = '🌐 Frontier Cloud Models (OpenRouter)';

        const defaultLocal = [
            { id: 'user.my-local-agent-router', name: '⚡ Smart Local (Agent Router)' },
            { id: 'Qwen2.5-Coder-7B-Instruct-GGUF', name: '💻 Qwen 2.5 Coder 7B' },
            { id: 'Qwen2.5-VL-7B-Instruct-GGUF', name: '👁️ Qwen 2.5 VL 7B' },
            { id: 'Gemma-4-E4B-it-GGUF', name: '💎 Gemma 4 E4B' }
        ];

        const defaultCloud = [
            { id: 'google/gemini-2.0-flash-001', name: '⚡ Gemini 2.0 Flash (Fastest, Recommended)' },
            { id: 'openai/gpt-4o-mini', name: '🚀 GPT-4o Mini (Fast & Smart)' },
            { id: 'anthropic/claude-3.5-sonnet', name: '🧠 Claude 3.5 Sonnet' },
            { id: 'openai/gpt-4o', name: '✨ GPT-4o' },
            { id: 'deepseek/deepseek-chat', name: '⚡ DeepSeek V3' },
            { id: 'meta-llama/llama-3.3-70b-instruct', name: '🦙 Llama 3.3 70B' },
            { id: 'qwen/qwen-2.5-coder-32b-instruct', name: '💻 Qwen 2.5 Coder 32B' }
        ];

        const locals = (modelsData && Array.isArray(modelsData.local_models) && modelsData.local_models.length) ? modelsData.local_models : defaultLocal;
        const clouds = (modelsData && Array.isArray(modelsData.cloud_models) && modelsData.cloud_models.length) ? modelsData.cloud_models : defaultCloud;

        locals.forEach(m => {
            localGroup.appendChild(new Option(m.name || m.id, m.id));
        });
        clouds.forEach(m => {
            cloudGroup.appendChild(new Option(m.name || m.id, m.id));
        });

        modelSelect.appendChild(localGroup);
        modelSelect.appendChild(cloudGroup);

        if (selectedModel) {
            modelSelect.value = selectedModel;
        } else if (modelsData && modelsData.recommended_fast_model) {
            modelSelect.value = modelsData.recommended_fast_model;
        } else {
            modelSelect.value = 'user.my-local-agent-router';
        }

        // Auto-update provider input on change
        modelSelect.onchange = function () {
            const val = modelSelect.value;
            const provInput = document.getElementById('cs-ai-provider');
            if (provInput) {
                provInput.value = val.includes('/') ? 'openrouter' : 'gaia';
            }
        };
    }

    function populateSettingsForm() {
        const siteSelectEl = document.getElementById('cs-settings-site-select');
        if (siteSelectEl && siteSelectEl.value) {
            selectedSiteId = siteSelectEl.value;
        }
        const activeSite = currentSites.find(s => s.site_id === selectedSiteId) || currentSites[0];
        const cfg = (activeSite && activeSite.config) ? activeSite.config : (currentGlobalSettings || {});

        const gen = cfg.general || {};
        const ai = cfg.ai || {};
        const wid = cfg.widget || {};
        const ho = cfg.handoff || {};
        const sec = cfg.security || {};
        const priv = cfg.privacy || {};
        const integ = cfg.integrations || {};

        // Harmonize welcome message between General and Widget
        const effectiveWelcome = gen.welcome_message || wid.welcome_message || 'Hi there! How can we help you today?';

        // Tab A: General
        setVal('cs-gen-app-name', gen.app_name || 'Customer Support');
        setVal('cs-gen-biz-name', gen.business_name || (activeSite?.name || ''));
        setVal('cs-gen-welcome-msg', gen.welcome_message || effectiveWelcome);
        setVal('cs-gen-def-lang', gen.default_language || 'en');
        setVal('cs-gen-timezone', gen.timezone || 'UTC');
        setVal('cs-gen-desc', gen.business_description || '');
        setCheck('cs-gen-enabled', gen.enabled !== false);

        // Tab D: AI Configuration
        setVal('cs-ai-provider', ai.model_provider || (ai.model_name?.includes('/') ? 'openrouter' : 'gaia'));
        if (ai.model_name) setVal('cs-ai-model-select', ai.model_name);
        setVal('cs-ai-embedding-model', ai.embedding_model || 'nomic-embed-text-v1.5-GGUF');
        setVal('cs-ai-temp', ai.temperature !== undefined ? ai.temperature : 0.2);
        setVal('cs-ai-max-tokens', ai.max_tokens || 800);
        setVal('cs-ai-confidence', ai.confidence_threshold !== undefined ? ai.confidence_threshold : 0.35);
        setVal('cs-ai-fallback', ai.fallback_response || '');
        setVal('cs-ai-sys-prompt', ai.system_prompt || '');
        setVal('cs-ai-citations', ai.citation_behavior || 'always');

        // Tab E: Chat Widget
        setVal('cs-wid-title', wid.title || (activeSite?.name ? `${activeSite.name} Support` : 'Customer Support'));
        setVal('cs-wid-welcome', wid.welcome_message || effectiveWelcome);
        setVal('cs-wid-primary-color', wid.primary_color || '#18181b');
        setVal('cs-wid-color-picker', wid.primary_color || '#18181b');
        setVal('cs-wid-bg-color', wid.background_color || '#ffffff');
        setVal('cs-wid-position', wid.position || 'bottom-right');
        setVal('cs-wid-launcher-icon', wid.launcher_icon || 'chat');
        setVal('cs-wid-size', wid.size || 'standard');
        setCheck('cs-wid-hide-branding', Boolean(wid.hide_branding));
        setVal('cs-wid-branding-text', wid.custom_branding_text || 'Powered by Perfient');
        setVal('cs-wid-branding-url', wid.custom_branding_url || 'https://perfient.com');

        // Keep General and Widget welcome messages in sync when typed
        const genMsgEl = document.getElementById('cs-gen-welcome-msg');
        const widMsgEl = document.getElementById('cs-wid-welcome');
        if (genMsgEl && widMsgEl && !genMsgEl._syncBound) {
            genMsgEl._syncBound = true;
            genMsgEl.addEventListener('input', () => {
                if (!widMsgEl.dataset.customized) {
                    widMsgEl.value = genMsgEl.value;
                }
            });
            widMsgEl.addEventListener('input', () => {
                widMsgEl.dataset.customized = 'true';
            });
        }

        // Tab F: Human Handoff
        setCheck('cs-ho-enabled', ho.enabled !== false);
        setVal('cs-ho-threshold', ho.low_confidence_threshold !== undefined ? ho.low_confidence_threshold : 0.35);
        setVal('cs-ho-phrases', (ho.escalation_phrases || []).join(', '));
        setVal('cs-ho-hours', ho.business_hours || '09:00 - 17:00');
        setVal('cs-ho-timezone', ho.timezone || 'UTC');
        setVal('cs-ho-offline-msg', ho.offline_message || '');
        setVal('cs-ho-email', ho.contact_email || '');
        setVal('cs-ho-phone', ho.contact_phone || '');
        setCheck('cs-ho-notify', ho.notify_agent !== false);

        // Tab G: Security
        setVal('cs-sec-domains', (sec.allowed_domains || ['*']).join(', '));
        setCheck('cs-sec-domain-val', Boolean(sec.domain_validation));
        setVal('cs-sec-ratelimit', sec.rate_limit_per_min || 60);
        setVal('cs-sec-session-ttl', sec.session_ttl_hours || 24);
        setCheck('cs-sec-require-https', Boolean(sec.require_https));
        loadSriHash();

        // Tab H: Data and Privacy
        setVal('cs-priv-retention', priv.conversation_retention_days || 90);
        setVal('cs-priv-lead-retention', priv.lead_retention_days || 365);
        setVal('cs-priv-logging', priv.logging_level || 'standard');

        // Tab I: Integrations
        setVal('cs-integ-webhook-url', integ.webhook_url || '');
        setVal('cs-integ-secret', integ.webhook_secret || '');
        setCheck('cs-integ-notify-lead', integ.notify_on_lead !== false);
        setCheck('cs-integ-notify-handoff', integ.notify_on_handoff !== false);

        // Refresh Sub-lists
        loadKnowledgeDocuments();
        loadQAList();
    }

    async function loadSriHash() {
        const sriInput = document.getElementById('cs-sec-sri-hash');
        if (!sriInput) return;
        try {
            const res = await fetch('/api/customer-support/sri-hash');
            if (res.ok) {
                const data = await res.json();
                sriInput.value = data.sha384 || '';
            }
        } catch (_) {}
    }

    function setVal(id, val) {
        const el = document.getElementById(id);
        if (el) el.value = val;
    }
    function setCheck(id, val) {
        const el = document.getElementById(id);
        if (el) el.checked = Boolean(val);
    }
    function getVal(id) {
        const el = document.getElementById(id);
        return el ? el.value : '';
    }
    function getCheck(id) {
        const el = document.getElementById(id);
        return el ? Boolean(el.checked) : false;
    }

    // -----------------------------------------------------------------------
    // Save Settings
    // -----------------------------------------------------------------------
    window.saveCustomerSupportSettings = async function () {
        const saveBtn = document.getElementById('cs-settings-save-btn');
        if (saveBtn) saveBtn.disabled = true;

        const siteSelectEl = document.getElementById('cs-settings-site-select');
        const targetSiteId = siteSelectEl?.value || selectedSiteId || (currentSites && currentSites[0] ? currentSites[0].site_id : null);
        if (targetSiteId) {
            selectedSiteId = targetSiteId;
        }

        const genWelcome = getVal('cs-gen-welcome-msg');
        let widWelcome = getVal('cs-wid-welcome');
        // If user customized General welcome message, keep widget welcome message synchronized
        if (genWelcome) {
            widWelcome = genWelcome;
            setVal('cs-wid-welcome', genWelcome);
        }

        const updatedConfig = {
            general: {
                app_name: getVal('cs-gen-app-name'),
                business_name: getVal('cs-gen-biz-name'),
                welcome_message: genWelcome,
                default_language: getVal('cs-gen-def-lang'),
                timezone: getVal('cs-gen-timezone'),
                business_description: getVal('cs-gen-desc'),
                enabled: getCheck('cs-gen-enabled'),
            },
            ai: {
                model_provider: getVal('cs-ai-provider'),
                model_name: getVal('cs-ai-model-select'),
                embedding_model: getVal('cs-ai-embedding-model'),
                temperature: parseFloat(getVal('cs-ai-temp')) || 0.2,
                max_tokens: parseInt(getVal('cs-ai-max-tokens')) || 800,
                confidence_threshold: parseFloat(getVal('cs-ai-confidence')) || 0.35,
                fallback_response: getVal('cs-ai-fallback'),
                system_prompt: getVal('cs-ai-sys-prompt'),
                citation_behavior: getVal('cs-ai-citations'),
            },
            widget: {
                title: getVal('cs-wid-title'),
                welcome_message: genWelcome || widWelcome || 'Hi there! How can we help you today?',
                primary_color: getVal('cs-wid-primary-color'),
                background_color: getVal('cs-wid-bg-color'),
                position: getVal('cs-wid-position'),
                launcher_icon: getVal('cs-wid-launcher-icon'),
                size: getVal('cs-wid-size'),
                hide_branding: getCheck('cs-wid-hide-branding'),
                custom_branding_text: getVal('cs-wid-branding-text'),
                custom_branding_url: getVal('cs-wid-branding-url'),
            },
            handoff: {
                enabled: getCheck('cs-ho-enabled'),
                low_confidence_threshold: parseFloat(getVal('cs-ho-threshold')) || 0.35,
                escalation_phrases: getVal('cs-ho-phrases').split(',').map(s => s.trim()).filter(Boolean),
                business_hours: getVal('cs-ho-hours'),
                timezone: getVal('cs-ho-timezone'),
                offline_message: getVal('cs-ho-offline-msg'),
                contact_email: getVal('cs-ho-email'),
                contact_phone: getVal('cs-ho-phone'),
                notify_agent: getCheck('cs-ho-notify'),
            },
            security: {
                allowed_domains: getVal('cs-sec-domains').split(',').map(s => s.trim()).filter(Boolean),
                domain_validation: getCheck('cs-sec-domain-val'),
                rate_limit_per_min: parseInt(getVal('cs-sec-ratelimit')) || 60,
                session_ttl_hours: parseInt(getVal('cs-sec-session-ttl')) || 24,
                require_https: getCheck('cs-sec-require-https'),
            },
            privacy: {
                conversation_retention_days: parseInt(getVal('cs-priv-retention')) || 90,
                lead_retention_days: parseInt(getVal('cs-priv-lead-retention')) || 365,
                logging_level: getVal('cs-priv-logging'),
            },
            integrations: {
                webhook_url: getVal('cs-integ-webhook-url'),
                webhook_secret: getVal('cs-integ-secret'),
                notify_on_lead: getCheck('cs-integ-notify-lead'),
                notify_on_handoff: getCheck('cs-integ-notify-handoff'),
            }
        };

        try {
            if (targetSiteId) {
                const res = await fetch(`/api/customer-support/sites/${encodeURIComponent(targetSiteId)}`, {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ config: updatedConfig })
                });
                if (!res.ok) throw new Error('Failed to update website configuration');
            }
            if (Array.isArray(currentSites)) {
                for (const s of currentSites) {
                    if (s.site_id && s.site_id !== targetSiteId) {
                        try {
                            await fetch(`/api/customer-support/sites/${encodeURIComponent(s.site_id)}`, {
                                method: 'PUT',
                                headers: { 'Content-Type': 'application/json' },
                                body: JSON.stringify({ config: updatedConfig })
                            });
                        } catch (_) {}
                    }
                }
            }
            // Always persist as global default configuration as well
            await fetch('/api/customer-support/settings', {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(updatedConfig)
            });
            showCsToast('Customer Support settings saved successfully');
            document.getElementById('customer-support-settings-dialog')?.close();
            await loadCsSites();
            await loadCsGlobalSettings();
        } catch (err) {
            showCsToast(err.message, true);
        } finally {
            if (saveBtn) saveBtn.disabled = false;
        }
    };

    // -----------------------------------------------------------------------
    // Tab B: Websites Management
    // -----------------------------------------------------------------------
    function renderWebsitesList() {
        const tbody = document.getElementById('cs-websites-table-body');
        if (!tbody) return;
        tbody.innerHTML = '';

        if (!currentSites.length) {
            tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;padding:24px;color:var(--muted);">No websites added yet. Click "+ Add Website" to connect your first domain.</td></tr>`;
            return;
        }

        currentSites.forEach(s => {
            const tr = document.createElement('tr');
            tr.innerHTML = `
                <td><strong>${s.name}</strong><br><small style="color:var(--muted);font-family:monospace;">${s.site_id}</small></td>
                <td><a href="${s.url}" target="_blank" rel="noopener" style="color:var(--ink);text-decoration:underline;">${s.url}</a></td>
                <td><span class="cs-status-badge ${s.last_crawl_status || 'not_started'}">${s.last_crawl_status || 'Not started'}</span></td>
                <td>${s.pages_indexed || 0} pages</td>
                <td>${s.last_crawl_at ? new Date(s.last_crawl_at * 1000).toLocaleString() : 'Never'}</td>
                <td style="text-align:right;">
                    <button type="button" class="backup-btn-small cs-crawl-btn" data-site="${s.site_id}">Recrawl</button>
                    <button type="button" class="backup-btn-small cs-del-site-btn" data-site="${s.site_id}" style="color:#dc2626;">Delete</button>
                </td>
            `;
            tbody.appendChild(tr);
        });

        tbody.querySelectorAll('.cs-crawl-btn').forEach(b => {
            b.addEventListener('click', async () => {
                b.textContent = 'Crawling…';
                b.disabled = true;
                try {
                    await fetch(`/api/customer-support/sites/${encodeURIComponent(b.dataset.site)}/crawl`, { method: 'POST' });
                    showCsToast('Website crawl started');
                    setTimeout(loadCsSites, 2000);
                } catch (e) {
                    showCsToast('Failed to start crawl', true);
                } finally {
                    b.textContent = 'Recrawl';
                    b.disabled = false;
                }
            });
        });

        tbody.querySelectorAll('.cs-del-site-btn').forEach(b => {
            b.addEventListener('click', async () => {
                if (!confirm('Are you sure you want to delete this website and its entire indexed knowledge base?')) return;
                try {
                    await fetch(`/api/customer-support/sites/${encodeURIComponent(b.dataset.site)}`, { method: 'DELETE' });
                    showCsToast('Website deleted');
                    await loadCsSites();
                } catch (e) {
                    showCsToast('Delete failed', true);
                }
            });
        });
    }

    window.promptAddWebsite = async function () {
        const name = prompt('Enter Website Name (e.g., Perfient Official):');
        if (!name) return;
        const url = prompt('Enter Website URL (e.g., https://example.com):');
        if (!url) return;

        try {
            const res = await fetch('/api/customer-support/sites', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ name, url })
            });
            if (!res.ok) throw new Error('Failed to create website');
            showCsToast('Website added successfully');
            await loadCsSites();
        } catch (e) {
            showCsToast(e.message, true);
        }
    };

    // -----------------------------------------------------------------------
    // Tab C: Knowledge Base (Documents + Q&A)
    // -----------------------------------------------------------------------
    async function loadKnowledgeDocuments() {
        const list = document.getElementById('cs-docs-list');
        if (!list || !selectedSiteId) return;
        list.innerHTML = '<div style="padding:12px;color:var(--muted);font-size:12px;">Loading documents…</div>';

        try {
            const res = await fetch(`/api/customer-support/sites/${encodeURIComponent(selectedSiteId)}/documents`);
            const data = await res.json();
            const docs = data.documents || [];
            list.innerHTML = '';
            if (!docs.length) {
                list.innerHTML = '<div style="padding:16px;text-align:center;color:var(--muted);font-size:12.5px;">No documents uploaded for this site yet.</div>';
                return;
            }
            docs.forEach(d => {
                const row = document.createElement('div');
                row.className = 'cs-doc-item';
                row.innerHTML = `
                    <div style="display:flex;align-items:center;gap:10px;">
                        <span style="font-size:16px;">📄</span>
                        <div>
                            <strong>${d.filename}</strong>
                            <div style="font-size:11px;color:var(--muted);">${d.file_type.toUpperCase()} · ${(d.file_size / 1024).toFixed(1)} KB · ${d.chars} chars</div>
                        </div>
                    </div>
                    <button type="button" class="backup-btn-small cs-del-doc" data-doc="${d.doc_id}" style="color:#dc2626;">Delete</button>
                `;
                list.appendChild(row);
            });
            list.querySelectorAll('.cs-del-doc').forEach(b => {
                b.addEventListener('click', async () => {
                    await fetch(`/api/customer-support/sites/${encodeURIComponent(selectedSiteId)}/documents/${encodeURIComponent(b.dataset.doc)}`, { method: 'DELETE' });
                    showCsToast('Document deleted');
                    loadKnowledgeDocuments();
                });
            });
        } catch (_) {}
    }

    window.uploadKnowledgeDocument = async function (input) {
        if (!input.files || !input.files[0] || !selectedSiteId) return;
        const file = input.files[0];
        const formData = new FormData();
        formData.append('file', file);

        showCsToast(`Uploading & indexing ${file.name}…`);
        try {
            const res = await fetch(`/api/customer-support/sites/${encodeURIComponent(selectedSiteId)}/documents`, {
                method: 'POST',
                body: formData
            });
            if (!res.ok) {
                const err = await res.json();
                throw new Error(err.detail || 'Upload failed');
            }
            showCsToast(`Indexed ${file.name} successfully`);
            input.value = '';
            loadKnowledgeDocuments();
        } catch (e) {
            showCsToast(e.message, true);
        }
    };

    async function loadQAList() {
        const list = document.getElementById('cs-qa-list');
        if (!list || !selectedSiteId) return;
        list.innerHTML = '<div style="padding:12px;color:var(--muted);font-size:12px;">Loading Q&A…</div>';

        try {
            const res = await fetch(`/api/customer-support/sites/${encodeURIComponent(selectedSiteId)}/qa`);
            const data = await res.json();
            const pairs = data.qa_pairs || [];
            list.innerHTML = '';
            if (!pairs.length) {
                list.innerHTML = '<div style="padding:16px;text-align:center;color:var(--muted);font-size:12.5px;">No custom Q&A pairs added yet. Click "+ Add Q&A" to train direct answers.</div>';
                return;
            }
            pairs.forEach(q => {
                const card = document.createElement('div');
                card.className = 'cs-qa-card';
                card.innerHTML = `
                    <div style="flex:1;">
                        <div style="font-weight:600;font-size:13.5px;color:var(--ink);margin-bottom:4px;">Q: ${q.question}</div>
                        <div style="font-size:12.5px;color:var(--muted);line-height:1.4;">A: ${q.answer}</div>
                    </div>
                    <div style="display:flex;gap:6px;align-items:center;">
                        <button type="button" class="backup-btn-small cs-toggle-qa" data-qa="${q.qa_id}" data-active="${q.is_active}">${q.is_active ? 'Active' : 'Disabled'}</button>
                        <button type="button" class="backup-btn-small cs-del-qa" data-qa="${q.qa_id}" style="color:#dc2626;">Delete</button>
                    </div>
                `;
                list.appendChild(card);
            });
            list.querySelectorAll('.cs-toggle-qa').forEach(b => {
                b.addEventListener('click', async () => {
                    const next = b.dataset.active !== '1';
                    await fetch(`/api/customer-support/sites/${encodeURIComponent(selectedSiteId)}/qa/${encodeURIComponent(b.dataset.qa)}`, {
                        method: 'PUT',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ is_active: next })
                    });
                    loadQAList();
                });
            });
            list.querySelectorAll('.cs-del-qa').forEach(b => {
                b.addEventListener('click', async () => {
                    await fetch(`/api/customer-support/sites/${encodeURIComponent(selectedSiteId)}/qa/${encodeURIComponent(b.dataset.qa)}`, { method: 'DELETE' });
                    showCsToast('Q&A deleted');
                    loadQAList();
                });
            });
        } catch (_) {}
    }

    window.promptAddQA = async function () {
        if (!selectedSiteId) {
            showCsToast('Select a website first', true);
            return;
        }
        const question = prompt('Enter customer question (e.g., What is your refund policy?):');
        if (!question) return;
        const answer = prompt('Enter verified answer:');
        if (!answer) return;

        try {
            await fetch(`/api/customer-support/sites/${encodeURIComponent(selectedSiteId)}/qa`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ question, answer })
            });
            showCsToast('Q&A pair saved');
            loadQAList();
        } catch (e) {
            showCsToast(e.message, true);
        }
    };

    // -----------------------------------------------------------------------
    // Tab E: Live Widget Preview
    // -----------------------------------------------------------------------
    function updateLiveWidgetPreview() {
        const previewHeader = document.getElementById('cs-preview-header');
        const previewLauncher = document.getElementById('cs-preview-launcher');
        const previewTitle = document.getElementById('cs-preview-title');
        const previewWelcome = document.getElementById('cs-preview-welcome');
        const previewBranding = document.getElementById('cs-preview-branding');

        const primary = getVal('cs-wid-primary-color') || '#18181b';
        const title = getVal('cs-wid-title') || 'Support';
        const welcome = getVal('cs-wid-welcome') || 'Hi! How can I help you today?';
        const hideBrand = getCheck('cs-wid-hide-branding');
        const brandText = getVal('cs-wid-branding-text') || 'Powered by Perfient';

        if (previewHeader) previewHeader.style.backgroundColor = primary;
        if (previewLauncher) previewLauncher.style.backgroundColor = primary;
        if (previewTitle) previewTitle.textContent = title;
        if (previewWelcome) previewWelcome.textContent = welcome;
        if (previewBranding) {
            previewBranding.style.display = hideBrand ? 'none' : 'block';
            previewBranding.textContent = brandText;
        }
    }

    window.onWidgetColorInput = function (picker) {
        setVal('cs-wid-primary-color', picker.value);
        updateLiveWidgetPreview();
    };

    // -----------------------------------------------------------------------
    // Details Button (Website Integration Guide Modal)
    // -----------------------------------------------------------------------
    window.openCustomerSupportDetails = async function (item = null) {
        const dialog = document.getElementById('customer-support-details-dialog');
        if (!dialog) return;

        await loadCsSites();
        updateIntegrationSnippets();
        dialog.showModal();
    };

    window.updateIntegrationSnippets = function () {
        const siteSelect = document.getElementById('cs-details-site-select');
        const siteId = siteSelect?.value || selectedSiteId || 'cs_demo_site';
        const activeSite = currentSites.find(s => s.site_id === siteId);

        const currentOrigin = window.location.origin;
        const scriptUrl = `${currentOrigin}/api/customer-support/widget.js`;

        const codeSnippet = `<script\n  src="${scriptUrl}"\n  data-site-id="${siteId}"\n  data-api-url="${currentOrigin}"\n  async>\n</script>`;

        const codeBlock = document.getElementById('cs-snippet-html');
        if (codeBlock) codeBlock.textContent = codeSnippet;

        // Platform Snippets
        const wpBlock = document.getElementById('cs-snippet-wordpress');
        if (wpBlock) {
            wpBlock.textContent = `<!-- In your WordPress Theme header.php or Footer Scripts -->\n${codeSnippet}`;
        }
        const reactBlock = document.getElementById('cs-snippet-react');
        if (reactBlock) {
            reactBlock.textContent = `// In React App (e.g. App.jsx or useEffect)\nimport { useEffect } from 'react';\n\nexport default function App() {\n  useEffect(() => {\n    const script = document.createElement('script');\n    script.src = '${scriptUrl}';\n    script.setAttribute('data-site-id', '${siteId}');\n    script.setAttribute('data-api-url', '${currentOrigin}');\n    script.async = true;\n    document.body.appendChild(script);\n    return () => script.remove();\n  }, []);\n\n  return <div>Your Application</div>;\n}`;
        }
        const nextBlock = document.getElementById('cs-snippet-nextjs');
        if (nextBlock) {
            nextBlock.textContent = `// In Next.js (app/layout.jsx or pages/_app.jsx)\nimport Script from 'next/script';\n\nexport default function RootLayout({ children }) {\n  return (\n    <html lang="en">\n      <body>\n        {children}\n        <Script\n          src="${scriptUrl}"\n          data-site-id="${siteId}"\n          data-api-url="${currentOrigin}"\n          strategy="afterInteractive"\n        />\n      </body>\n    </html>\n  );\n}`;
        }

        const siteUrlPill = document.getElementById('cs-details-target-url');
        if (siteUrlPill && activeSite) {
            siteUrlPill.textContent = activeSite.url;
        }
    };

    window.copyIntegrationCode = async function (btn) {
        const codeBlock = document.getElementById('cs-snippet-html');
        if (!codeBlock) return;
        try {
            await navigator.clipboard.writeText(codeBlock.textContent);
            const orig = btn.textContent;
            btn.textContent = '✓ Copied to Clipboard';
            btn.style.background = '#10b981';
            btn.style.borderColor = '#10b981';
            btn.style.color = '#ffffff';
            setTimeout(() => {
                btn.textContent = orig;
                btn.style.background = '';
                btn.style.borderColor = '';
                btn.style.color = '';
            }, 2500);
        } catch (_) {
            showCsToast('Could not copy automatically', true);
        }
    };

    window.setDetailsPlatformTab = function (tabKey) {
        document.querySelectorAll('[data-cs-platform-tab]').forEach(b => {
            const act = b.dataset.csPlatformTab === tabKey;
            b.classList.toggle('active', act);
        });
        document.querySelectorAll('[data-cs-platform-panel]').forEach(p => {
            const act = p.dataset.csPlatformPanel === tabKey;
            p.style.display = act ? 'block' : 'none';
        });
    };

    // -----------------------------------------------------------------------
    // Customer Support Dedicated Workspace (Launch / Open Action)
    // -----------------------------------------------------------------------
    function initCustomerSupportWorkspace() {
        const siteSel = document.getElementById('cs-workspace-site-select');
        if (siteSel) {
            siteSel.addEventListener('change', () => {
                selectedSiteId = siteSel.value;
                loadWorkspaceData();
            });
        }
        document.querySelectorAll('[data-cs-ws-tab]').forEach(tab => {
            tab.addEventListener('click', () => {
                const k = tab.dataset.csWsTab;
                document.querySelectorAll('[data-cs-ws-tab]').forEach(t => t.classList.toggle('active', t === tab));
                document.querySelectorAll('[data-cs-ws-panel]').forEach(p => {
                    p.style.display = p.dataset.csWsPanel === k ? 'block' : 'none';
                });
            });
        });
    }

    window.loadWorkspaceData = async function () {
        await loadCsSites();
        loadAnalyticsSummary();
        loadConversationsInbox();
        loadHandoffQueue();
        loadLeadsList();
    };

    async function loadAnalyticsSummary() {
        try {
            const url = selectedSiteId ? `/api/customer-support/analytics?site_id=${encodeURIComponent(selectedSiteId)}` : '/api/customer-support/analytics';
            const res = await fetch(url);
            if (!res.ok) return;
            const data = await res.json();
            setTxt('cs-stat-convs', data.total_conversations || 0);
            setTxt('cs-stat-handoffs', data.total_handoffs || 0);
            setTxt('cs-stat-leads', data.total_leads || 0);
            setTxt('cs-stat-docs', data.total_documents || 0);
            setTxt('cs-stat-csat', `${data.satisfaction_rate || 100}%`);
        } catch (_) {}
    }

    function setTxt(id, txt) {
        const el = document.getElementById(id);
        if (el) el.textContent = String(txt);
    }

    async function loadConversationsInbox() {
        const list = document.getElementById('cs-convs-list');
        if (!list) return;
        list.innerHTML = '<div style="padding:14px;color:var(--muted);">Loading conversations…</div>';
        try {
            const url = selectedSiteId ? `/api/customer-support/conversations?site_id=${encodeURIComponent(selectedSiteId)}` : '/api/customer-support/conversations';
            const res = await fetch(url);
            const data = await res.json();
            const convs = data.conversations || [];
            list.innerHTML = '';
            if (!convs.length) {
                list.innerHTML = '<div style="padding:24px;text-align:center;color:var(--muted);">No conversations recorded yet. When website visitors interact with your widget, chats appear here.</div>';
                return;
            }
            convs.forEach(c => {
                const item = document.createElement('div');
                item.className = 'cs-inbox-item';
                item.innerHTML = `
                    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">
                        <strong>${c.visitor_name || c.visitor_email || 'Website Visitor'}</strong>
                        <span class="cs-status-badge ${c.status}">${c.status}</span>
                    </div>
                    <div style="font-size:12.5px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${c.first_message || 'Conversation started'}</div>
                    <div style="font-size:11px;color:var(--muted);margin-top:4px;">${new Date(c.updated_at * 1000).toLocaleString()} · ${c.message_count} messages</div>
                `;
                item.addEventListener('click', () => openConversationTranscript(c.session_id));
                list.appendChild(item);
            });
        } catch (_) {}
    }

    async function openConversationTranscript(sessionId) {
        const pane = document.getElementById('cs-transcript-pane');
        if (!pane) return;
        pane.innerHTML = '<div style="padding:16px;color:var(--muted);">Loading transcript…</div>';
        try {
            const res = await fetch(`/api/customer-support/conversations/${encodeURIComponent(sessionId)}`);
            const data = await res.json();
            const msgs = data.messages || [];
            pane.innerHTML = `
                <div style="padding:12px 16px;border-bottom:1px solid var(--line);background:var(--surface);display:flex;justify-content:space-between;align-items:center;">
                    <div><strong>Session: ${sessionId}</strong><br><small style="color:var(--muted);">${data.conversation.visitor_email || 'No email provided'}</small></div>
                    <span class="cs-status-badge ${data.conversation.status}">${data.conversation.status}</span>
                </div>
                <div style="padding:16px;display:flex;flex-direction:column;gap:12px;overflow-y:auto;max-height:480px;">
                    ${msgs.map(m => `
                        <div class="perfient-cs-bubble ${m.role}">
                            <div style="font-size:11px;opacity:0.6;margin-bottom:2px;display:flex;justify-content:space-between;align-items:center;">
                                <span>${m.role.toUpperCase()}</span>
                                ${m.model_used ? `<span style="font-size:10px;color:var(--primary);font-weight:600;background:var(--surface);padding:1px 6px;border-radius:4px;border:1px solid var(--line);">Model: ${m.model_used}</span>` : ''}
                            </div>
                            <div>${m.content}</div>
                        </div>
                    `).join('')}
                </div>
            `;
        } catch (_) {}
    }

    async function loadHandoffQueue() {
        const queueList = document.getElementById('cs-handoff-queue-list');
        if (!queueList) return;
        try {
            const res = await fetch('/api/customer-support/handoff/queue');
            const data = await res.json();
            const tickets = data.queue || [];
            queueList.innerHTML = '';
            if (!tickets.length) {
                queueList.innerHTML = '<div style="padding:24px;text-align:center;color:var(--muted);">No pending handoff requests. Your support queue is all clear!</div>';
                return;
            }
            tickets.forEach(t => {
                const card = document.createElement('div');
                card.className = 'cs-handoff-card';
                card.innerHTML = `
                    <div style="display:flex;justify-content:space-between;align-items:flex-start;">
                        <div>
                            <strong>${t.visitor_name || t.visitor_email || 'Visitor'}</strong>
                            <div style="font-size:12px;color:var(--muted);margin-top:2px;">Site: ${t.site_name || t.site_id} · Reason: ${t.reason}</div>
                        </div>
                        <span class="cs-status-badge ${t.status}">${t.status}</span>
                    </div>
                    <div style="margin-top:10px;display:flex;gap:8px;">
                        <input type="text" class="cs-agent-reply-input" placeholder="Type response to visitor…" style="flex:1;padding:6px 10px;border:1px solid var(--line);border-radius:6px;font-size:12px;" />
                        <button type="button" class="primary-btn cs-reply-btn" style="padding:4px 12px;font-size:12px;">Reply</button>
                        <button type="button" class="backup-btn-small cs-close-ticket-btn" style="color:#10b981;">Resolve</button>
                    </div>
                `;
                const input = card.querySelector('.cs-agent-reply-input');
                card.querySelector('.cs-reply-btn').addEventListener('click', async () => {
                    if (!input.value.trim()) return;
                    await fetch(`/api/customer-support/handoff/${encodeURIComponent(t.handoff_id)}/reply`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ content: input.value.trim() })
                    });
                    input.value = '';
                    showCsToast('Reply sent to visitor');
                    loadHandoffQueue();
                });
                card.querySelector('.cs-close-ticket-btn').addEventListener('click', async () => {
                    await fetch(`/api/customer-support/handoff/${encodeURIComponent(t.handoff_id)}/close`, { method: 'POST' });
                    showCsToast('Ticket resolved');
                    loadHandoffQueue();
                });
                queueList.appendChild(card);
            });
        } catch (_) {}
    }

    async function loadLeadsList() {
        const tbody = document.getElementById('cs-leads-table-body');
        if (!tbody) return;
        try {
            const url = selectedSiteId ? `/api/customer-support/leads/list?site_id=${encodeURIComponent(selectedSiteId)}` : '/api/customer-support/leads/list';
            const res = await fetch(url);
            const data = await res.json();
            const leads = data.leads || [];
            tbody.innerHTML = '';
            if (!leads.length) {
                tbody.innerHTML = '<tr><td colspan="5" style="text-align:center;padding:24px;color:var(--muted);">No leads captured yet.</td></tr>';
                return;
            }
            leads.forEach(l => {
                const tr = document.createElement('tr');
                tr.innerHTML = `
                    <td><strong>${l.name || 'Anonymous'}</strong></td>
                    <td><a href="mailto:${l.email}">${l.email || '—'}</a></td>
                    <td>${l.site_name || l.site_id}</td>
                    <td>${l.source}</td>
                    <td>${new Date(l.captured_at * 1000).toLocaleString()}</td>
                `;
                tbody.appendChild(tr);
            });
        } catch (_) {}
    }

    window.exportCustomerSupportData = function (format = 'json') {
        const url = selectedSiteId ? `/api/customer-support/leads/list?site_id=${encodeURIComponent(selectedSiteId)}` : '/api/customer-support/leads/list';
        fetch(url)
            .then(r => r.json())
            .then(data => {
                const blob = new Blob([JSON.stringify(data.leads || [], null, 2)], { type: 'application/json' });
                const a = document.createElement('a');
                a.href = URL.createObjectURL(blob);
                a.download = `perfient_customer_support_leads_${Date.now()}.json`;
                a.click();
            });
    };
})();
