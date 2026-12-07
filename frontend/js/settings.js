        function openSettings(defaultTab) {
            if (typeof setView === 'function') {
                setView('settings');
            } else {
                const sv = document.getElementById('settings-view');
                if (sv) sv.classList.add('active');
            }

            environmentSecretsRevealed = false;
            connectionKeyRevealed = false;
            const connKey = document.getElementById('connection-api-key');
            if (connKey) {
                connKey.value = '';
                connKey.placeholder = 'Reveal to load the key';
                connKey.type = 'password';
            }
            const connRev = document.getElementById('connection-reveal-key');
            if (connRev) connRev.textContent = 'Reveal';
            const envRev = document.getElementById('env-reveal-toggle');
            if (envRev) envRev.textContent = 'Show secrets';
            const internetNotice = document.getElementById('internet-notice');
            if (internetNotice) internetNotice.textContent = '';
            const devNotice = document.getElementById('device-power-notice');
            if (devNotice) devNotice.textContent = '';

            const validTabs = ['device', 'users', 'general', 'compute', 'backup', 'network', 'internet', 'frontier', 'connection', 'environment'];
            const urlParams = new URLSearchParams(window.location.search);
            const paramTab = urlParams.get('tab') || (window.location.hash ? window.location.hash.replace('#', '') : null);
            const targetTab = defaultTab || (validTabs.includes(paramTab) ? paramTab : 'device');
            selectSettingsTab(targetTab);

            const settings = getSettings();
            const syncChats = document.getElementById('sync-chats');
            if (syncChats) syncChats.checked = settings.syncChats;
            const syncNotice = document.getElementById('sync-notice');
            if (syncNotice) syncNotice.textContent = '';
            const writeAccessToggle = document.getElementById('ai-write-access');
            if (writeAccessToggle) {
                writeAccessToggle.checked = false;
                fetch('/api/settings')
                    .then(response => response.ok ? response.json() : Promise.reject(new Error('Could not load box settings')))
                    .then(boxSettings => {
                        writeAccessToggle.checked = boxSettings.ai_write_access === true;
                    })
                    .catch(() => { writeAccessToggle.checked = false; });
            }
            if (targetTab !== 'device') loadDeviceSettings();
        }

        let environmentSecretsRevealed = false;
        let connectionKeyRevealed = false;

        let deviceAccessDomains = { remote: '', local: window.location.origin };

        function updateDeviceAccessUI(enabled, isRunning, remoteDomain, localDomain) {
            if (typeof remoteDomain === 'string') {
                deviceAccessDomains.remote = remoteDomain.trim();
            }
            if (typeof localDomain === 'string' && localDomain.trim()) {
                deviceAccessDomains.local = localDomain.trim();
            }
            const pill = document.getElementById('device-access-status-pill');
            const text = document.getElementById('device-access-status-text');
            const badge = document.getElementById('device-access-endpoint-badge');
            const label = document.getElementById('device-access-endpoint-label');
            if (pill) {
                if (enabled) {
                    pill.className = 'status-pill online';
                    pill.textContent = isRunning ? '● Remote Access Enabled' : '● Connecting Tunnel…';
                } else {
                    pill.className = 'status-pill stopped';
                    pill.textContent = '○ Local Network Only (Isolated)';
                }
            }
            if (text) {
                text.textContent = enabled
                    ? 'Cloud tunnel is active. Box is accessible remotely.'
                    : 'Cloud tunnel is stopped. Device is strictly restricted to local area network (LAN).';
            }
            if (badge) {
                const targetUrl = enabled
                    ? deviceAccessDomains.remote
                    : (deviceAccessDomains.local || window.location.origin);
                if (targetUrl) {
                    badge.textContent = targetUrl;
                    badge.href = targetUrl;
                    badge.style.pointerEvents = '';
                    badge.style.opacity = '';
                } else {
                    badge.textContent = 'Not configured (set PERFIENT_PUBLIC_BASE_URL in .env)';
                    badge.removeAttribute('href');
                    badge.style.pointerEvents = 'none';
                    badge.style.opacity = '0.75';
                }
                badge.style.display = 'inline-block';
            }
            if (label) {
                label.textContent = enabled ? 'Remote Access Link:' : 'Local Access Link:';
            }
        }

        async function loadDeviceTunnelAccess() {
            try {
                const res = await fetch('/api/device/tunnel', { cache: 'no-store' });
                if (!res.ok) throw new Error('Could not load tunnel status');
                const data = await res.json();
                const devAccessToggle = document.getElementById('device-access-toggle');
                const isDevAccessEnabled = data.device_access !== false;
                const isTunnelRunning = Boolean(data.tunnel_active !== false && isDevAccessEnabled);
                if (devAccessToggle) {
                    devAccessToggle.checked = isDevAccessEnabled;
                }
                updateDeviceAccessUI(isDevAccessEnabled, isTunnelRunning, data.remote_domain, data.local_domain);
            } catch (err) {
                try {
                    const sRes = await fetch('/api/settings', { cache: 'no-store' });
                    if (sRes.ok) {
                        const sData = await sRes.json();
                        const isEnabled = sData.device_access !== false;
                        const devToggle = document.getElementById('device-access-toggle');
                        if (devToggle) devToggle.checked = isEnabled;
                        updateDeviceAccessUI(isEnabled, Boolean(sData.device_access_tunnel_active));
                    }
                } catch (_) {}
            }
        }

        async function loadInternetSettings() {
            const notice = document.getElementById('internet-notice');
            if (notice) notice.textContent = 'Loading internet settings…';
            try {
                const response = await fetch('/api/settings/internet', { cache: 'no-store' });
                if (!response.ok) throw new Error('Could not load internet settings');
                const data = await response.json();

                if (data.searxng_url) {
                    const urlInput = document.getElementById('searxng-instance-url');
                    if (urlInput) urlInput.value = data.searxng_url;
                }
                if (data.searxng_search_url) {
                    const searchInput = document.getElementById('searxng-search-endpoint');
                    if (searchInput) searchInput.value = data.searxng_search_url;
                }

                const relaxedToggle = document.getElementById('relaxed-web-query');
                if (relaxedToggle) relaxedToggle.checked = Boolean(data.relaxed_web_query);

                const allowedAgents = new Set(data.internet_access_agents || []);
                const allowedPlugins = new Set(data.internet_access_plugins || []);
                const allowedApps = new Set(data.internet_access_apps || []);

                const agentsContainer = document.getElementById('internet-agents-list');
                if (agentsContainer) {
                    agentsContainer.replaceChildren();
                    if (!data.available_agents || !data.available_agents.length) {
                        const empty = document.createElement('div');
                        empty.className = 'internet-empty';
                        empty.textContent = 'No agents available.';
                        agentsContainer.append(empty);
                    } else {
                        for (const agent of data.available_agents) {
                            const label = document.createElement('label');
                            label.className = 'internet-item';

                            const checkbox = document.createElement('input');
                            checkbox.type = 'checkbox';
                            checkbox.className = 'internet-agent-checkbox';
                            checkbox.value = agent.id;
                            checkbox.checked = allowedAgents.has(agent.id) || (allowedAgents.size === 0 && Boolean(data.internet_access || agent.id === 'general'));

                            const info = document.createElement('div');
                            info.className = 'internet-item-info';

                            const header = document.createElement('div');
                            header.className = 'internet-item-header';

                            const icon = document.createElement('span');
                            icon.className = 'internet-item-icon';
                            icon.textContent = agent.icon || '💬';

                            const name = document.createElement('strong');
                            name.className = 'internet-item-name';
                            name.textContent = agent.name || agent.id;

                            header.append(icon, name);
                            info.append(header);

                            if (agent.description) {
                                const desc = document.createElement('span');
                                desc.className = 'internet-item-desc';
                                desc.textContent = agent.description;
                                info.append(desc);
                            }

                            label.append(checkbox, info);
                            agentsContainer.append(label);
                        }
                    }
                }

                const pluginsContainer = document.getElementById('internet-plugins-list');
                if (pluginsContainer) {
                    pluginsContainer.replaceChildren();
                    if (!data.available_plugins || !data.available_plugins.length) {
                        const empty = document.createElement('div');
                        empty.className = 'internet-empty';
                        empty.textContent = 'No connectors configured yet. Add connectors in Connect apps.';
                        pluginsContainer.append(empty);
                    } else {
                        for (const plugin of data.available_plugins) {
                            const label = document.createElement('label');
                            label.className = 'internet-item';

                            const checkbox = document.createElement('input');
                            checkbox.type = 'checkbox';
                            checkbox.className = 'internet-plugin-checkbox';
                            checkbox.value = plugin.id;
                            checkbox.checked = allowedPlugins.has(plugin.id);

                            const info = document.createElement('div');
                            info.className = 'internet-item-info';

                            const header = document.createElement('div');
                            header.className = 'internet-item-header';

                            const icon = document.createElement('span');
                            icon.className = 'internet-item-icon';
                            icon.textContent = '🔌';

                            const name = document.createElement('strong');
                            name.className = 'internet-item-name';
                            name.textContent = plugin.name || plugin.id;

                            const status = document.createElement('span');
                            status.className = 'internet-item-desc';
                            status.textContent = plugin.connected ? '• Connected' : '• Not connected';
                            status.style.color = plugin.connected ? 'var(--color-success, #16a34a)' : 'var(--color-muted, #888)';

                            header.append(icon, name, status);
                            info.append(header);

                            if (plugin.description) {
                                const desc = document.createElement('span');
                                desc.className = 'internet-item-desc';
                                desc.textContent = plugin.description;
                                info.append(desc);
                            }

                            label.append(checkbox, info);
                            pluginsContainer.append(label);
                        }
                    }
                }

                const appsContainer = document.getElementById('internet-apps-list');
                if (appsContainer) {
                    appsContainer.replaceChildren();
                    if (!data.available_apps || !data.available_apps.length) {
                        const empty = document.createElement('div');
                        empty.className = 'internet-empty';
                        empty.textContent = 'No apps available.';
                        appsContainer.append(empty);
                    } else {
                        for (const app of data.available_apps) {
                            const label = document.createElement('label');
                            label.className = 'internet-item';

                            const checkbox = document.createElement('input');
                            checkbox.type = 'checkbox';
                            checkbox.className = 'internet-app-checkbox';
                            checkbox.value = app.id;
                            checkbox.checked = allowedApps.has(app.id);

                            const info = document.createElement('div');
                            info.className = 'internet-item-info';

                            const header = document.createElement('div');
                            header.className = 'internet-item-header';

                            const name = document.createElement('strong');
                            name.className = 'internet-item-name';
                            name.textContent = app.name || app.id;

                            header.append(name);
                            info.append(header);

                            if (app.description) {
                                const desc = document.createElement('span');
                                desc.className = 'internet-item-desc';
                                desc.textContent = app.description;
                                info.append(desc);
                            }

                            label.append(checkbox, info);
                            appsContainer.append(label);
                        }
                    }
                }
                if (notice) notice.textContent = '';
            } catch (error) {
                if (notice) notice.textContent = error.message || 'Could not load internet settings.';
            }
        }

        async function loadConnectionSettings(reveal = false) {
            const notice = document.getElementById('connection-notice');
            notice.textContent = 'Loading connection settings…';
            try {
                const response = await fetch(`/api/settings/connection?reveal=${reveal}`, { cache: 'no-store' });
                const data = await response.json();
                if (!response.ok) throw new Error(data.detail || 'Could not load connection settings');
                document.getElementById('connection-name').value = data.name;
                document.getElementById('connection-base-url').value = `${window.location.origin}/gaia/v1`;
                document.getElementById('connection-api-header').value = data.api_key_header;
                document.getElementById('connection-api-style').value = data.api_style;
                document.getElementById('connection-model').value = data.model;
                document.getElementById('connection-docker-url').value = data.docker_base_url;
                const key = document.getElementById('connection-api-key');
                if (reveal && data.api_key_configured) {
                    key.value = data.api_key;
                    key.type = 'text';
                    connectionKeyRevealed = true;
                    document.getElementById('connection-reveal-key').textContent = 'Hide';
                    notice.textContent = 'Keep this key private. Anyone with it can use this box’s GAIA API.';
                } else {
                    key.value = '';
                    key.type = 'password';
                    connectionKeyRevealed = false;
                    key.placeholder = data.api_key_configured ? 'Reveal to load the key' : 'No API key is configured';
                    document.getElementById('connection-reveal-key').textContent = 'Reveal';
                    notice.textContent = data.api_key_configured
                        ? 'The connection is ready. Reveal the key when you need to copy it.'
                        : 'GAIA_API_KEY is not configured for this box.';
                }
            } catch (error) {
                notice.textContent = error.message || 'Could not load connection settings.';
            }
        }

        let frontierKeyRevealed = false;

        async function loadFrontierSettings(reveal = false) {
            const notice = document.getElementById('frontier-notice');
            const statusInput = document.getElementById('frontier-status');
            const keyInput = document.getElementById('frontier-api-key');
            const defaultModelInput = document.getElementById('frontier-default-model');
            const revealBtn = document.getElementById('frontier-reveal-key');
            if (notice) notice.textContent = 'Loading frontier settings…';
            try {
                const response = await fetch(`/api/settings?reveal_openrouter=${reveal}`, { cache: 'no-store' });
                const data = await response.json();
                if (!response.ok) throw new Error(data.detail || 'Could not load frontier settings');
                if (data.openrouter_model && defaultModelInput) {
                    defaultModelInput.value = data.openrouter_model;
                }
                const hasKey = Boolean(data.openrouter_api_key_configured);
                if (window.updateAllFrontierModelSelects) {
                    window.updateAllFrontierModelSelects(hasKey);
                }
                if (reveal && hasKey && data.openrouter_api_key) {
                    keyInput.value = data.openrouter_api_key;
                    keyInput.type = 'text';
                    frontierKeyRevealed = true;
                    if (revealBtn) revealBtn.textContent = 'Hide';
                } else {
                    keyInput.value = hasKey ? '••••••••' : '';
                    keyInput.type = 'password';
                    frontierKeyRevealed = false;
                    keyInput.placeholder = hasKey ? '••••••••' : 'sk-or-v1-...';
                    if (revealBtn) revealBtn.textContent = 'Reveal';
                }
                if (statusInput) {
                    statusInput.value = hasKey
                        ? `Configured & Ready (${data.openrouter_model || 'anthropic/claude-3.5-sonnet'})`
                        : 'No API key configured (using Local AI)';
                }
                if (notice) {
                    notice.textContent = hasKey
                        ? 'OpenRouter conduit ready. Data is stripped of PII locally before dispatch.'
                        : 'Enter your OpenRouter API key above and click Save settings to enable frontier cloud models.';
                }
            } catch (error) {
                if (notice) notice.textContent = error.message || 'Could not load frontier settings.';
                if (statusInput) statusInput.value = 'Status unavailable';
            }
        }

        async function copyConnectionValue(inputId) {
            const input = document.getElementById(inputId);
            const notice = inputId.startsWith('searxng') ? document.getElementById('internet-notice') : document.getElementById('connection-notice');
            if (inputId === 'connection-api-key' && !connectionKeyRevealed) {
                if (notice) notice.textContent = 'Reveal the API key before copying it.';
                return;
            }
            if (!input || !input.value) {
                if (notice) notice.textContent = 'There is no value to copy.';
                return;
            }
            try {
                await navigator.clipboard.writeText(input.value);
                if (notice) notice.textContent = `${inputId.includes('key') ? 'API key' : 'URL'} copied.`;
            } catch {
                input.focus();
                input.select();
                if (notice) notice.textContent = 'Copy was blocked by the browser. Select and copy the value manually.';
            }
        }

        async function loadEnvironmentSettings() {
            const body = document.getElementById('env-table-body');
            body.innerHTML = '<tr><td colspan="2">Loading…</td></tr>';
            try {
                const response = await fetch(`/api/settings/environment?reveal=${environmentSecretsRevealed}`);
                const data = await response.json();
                if (!response.ok) throw new Error(data.detail || 'Could not load environment settings');
                body.replaceChildren();
                for (const item of data.items) {
                    const row = document.createElement('tr');
                    const name = document.createElement('td'); name.textContent = item.name;
                    const value = document.createElement('td'); value.textContent = item.value;
                    row.append(name, value); body.append(row);
                }
                if (!data.items.length) body.innerHTML = '<tr><td colspan="2">No variables are configured in .env.</td></tr>';
            } catch (error) {
                body.innerHTML = '';
                const row = document.createElement('tr'); const cell = document.createElement('td');
                cell.colSpan = 2; cell.textContent = error.message; row.append(cell); body.append(row);
            }
        }

        // --- Compute Share (IaaS) ---
        async function loadComputeSettings() {
            const notice = document.getElementById('iaas-notice');
            if (notice) notice.textContent = 'Loading compute share configuration…';
            try {
                const response = await fetch('/api/iaas/status', { cache: 'no-store' });
                if (!response.ok) throw new Error('Could not load compute share status');
                const data = await response.json();

                const nodeIdInput = document.getElementById('iaas-node-id');
                if (nodeIdInput) nodeIdInput.value = data.p2p_node_identity || 'Unavailable';

                const meshPill = document.getElementById('iaas-mesh-pill');
                if (meshPill) {
                    const isConn = data.mesh_network && data.mesh_network.status === 'connected';
                    meshPill.textContent = isConn ? 'Mesh Connected' : 'Standby';
                    meshPill.classList.toggle('active', isConn);
                }

                const proto = document.getElementById('iaas-protocol');
                if (proto && data.mesh_network) proto.textContent = data.mesh_network.protocol || 'libp2p DHT';

                const peers = document.getElementById('iaas-active-peers');
                if (peers && data.mesh_network) peers.textContent = `${data.mesh_network.active_peers} active`;

                const latency = document.getElementById('iaas-latency');
                if (latency && data.mesh_network) latency.textContent = `${data.mesh_network.latency_ms} ms`;

                const enableCb = document.getElementById('iaas-enable-sharing');
                if (enableCb) enableCb.checked = Boolean(data.enabled);

                const sys = data.system || {};
                const detCpu = document.getElementById('iaas-detected-cpu');
                if (detCpu) detCpu.textContent = `Detected: ${sys.system_cpu_cores || 4} cores`;

                const detRam = document.getElementById('iaas-detected-ram');
                if (detRam) detRam.textContent = `Detected: ${((sys.system_ram_mb || 4096) / 1024).toFixed(1)} GB`;

                const detGpu = document.getElementById('iaas-detected-gpu');
                if (detGpu) detGpu.textContent = sys.gpu_detected ? `GPU: ${sys.gpu_detected}` : 'GPU: Integrated';

                const detStorage = document.getElementById('iaas-detected-storage');
                if (detStorage) detStorage.textContent = `Available SSD: ${sys.system_storage_free_gb || 250} GB / ${sys.system_storage_total_gb || 500} GB`;

                const alloc = data.allocated || {};

                const coresSlider = document.getElementById('iaas-cores-slider');
                const coresVal = document.getElementById('iaas-cores-val');
                if (coresSlider) {
                    coresSlider.max = Math.max(1, sys.system_cpu_cores || 4);
                    coresSlider.value = alloc.cpu_cores || 2.0;
                    if (coresVal) coresVal.textContent = parseFloat(coresSlider.value).toFixed(1);
                }

                const ramSlider = document.getElementById('iaas-ram-slider');
                const ramVal = document.getElementById('iaas-ram-val');
                const ramGbVal = document.getElementById('iaas-ram-gb-val');
                if (ramSlider) {
                    ramSlider.max = Math.max(512, sys.system_ram_mb || 4096);
                    ramSlider.value = alloc.ram_mb || 2048;
                    if (ramVal) ramVal.textContent = ramSlider.value;
                    if (ramGbVal) ramGbVal.textContent = `${(ramSlider.value / 1024).toFixed(1)} GB`;
                }

                const gpuCheck = document.getElementById('iaas-share-gpu');
                if (gpuCheck) gpuCheck.checked = alloc.share_gpu !== false;

                const gpuSlider = document.getElementById('iaas-gpu-slider');
                const gpuVal = document.getElementById('iaas-gpu-val');
                if (gpuSlider) {
                    gpuSlider.max = Math.max(10, Math.round(sys.gpu_max_tops || 45));
                    gpuSlider.value = alloc.gpu_tops || 22.0;
                    if (gpuVal) gpuVal.textContent = gpuSlider.value;
                }

                const storageSlider = document.getElementById('iaas-storage-slider');
                const storageVal = document.getElementById('iaas-storage-val');
                if (storageSlider) {
                    storageSlider.max = Math.max(10, Math.round(sys.system_storage_free_gb || 250));
                    storageSlider.value = alloc.storage_gb || 50;
                    if (storageVal) storageVal.textContent = storageSlider.value;
                }

                if (notice) notice.textContent = '';
            } catch (err) {
                if (notice) notice.textContent = err.message || 'Could not load compute sharing status.';
            }
        }

        async function saveComputeSettings() {
            const notice = document.getElementById('iaas-notice');
            const saveBtn = document.getElementById('iaas-save-btn');
            if (saveBtn) saveBtn.disabled = true;
            if (notice) notice.textContent = 'Applying compute sharing configuration…';

            const allow_p2p_rentals = document.getElementById('iaas-enable-sharing').checked;
            const allocated_cores = parseFloat(document.getElementById('iaas-cores-slider').value);
            const allocated_ram_mb = parseInt(document.getElementById('iaas-ram-slider').value, 10);
            const share_gpu = document.getElementById('iaas-share-gpu').checked;
            const allocated_gpu_tops = parseFloat(document.getElementById('iaas-gpu-slider').value);
            const allocated_storage_gb = parseInt(document.getElementById('iaas-storage-slider').value, 10);

            try {
                const response = await fetch('/api/iaas/config', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        allow_p2p_rentals,
                        allocated_cores,
                        allocated_ram_mb,
                        share_gpu,
                        allocated_gpu_tops,
                        allocated_storage_gb
                    })
                });
                const result = await response.json();
                if (!response.ok) throw new Error(result.detail || 'Could not save compute sharing config');

                if (notice) {
                    notice.textContent = allow_p2p_rentals
                        ? 'Compute sharing active. Capacity announced to P2P mesh.'
                        : 'Compute sharing disabled. Unregistered from P2P mesh.';
                }
                await loadComputeSettings();
            } catch (err) {
                if (notice) notice.textContent = err.message || 'Could not update compute sharing.';
            } finally {
                if (saveBtn) saveBtn.disabled = false;
            }
        }

        // --- Backup & Restore ---
        let backupCreatePassRevealed = false;
        let backupRestorePassRevealed = false;
        let selectedBackupId = null;

        // --- Real-Time External Storage Mirror ---
        let selectedMirrorDevice = null;
        let detectedMirrorDevices = [];

        function escapeHtml(str) {
            if (!str) return '';
            return String(str)
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;')
                .replace(/'/g, '&#039;');
        }

        async function loadMirrorStatus() {
            const statusPill = document.getElementById('mirror-status-pill');
            const activeBanner = document.getElementById('mirror-active-banner');
            const setupSection = document.getElementById('mirror-setup-section');
            const devTitle = document.getElementById('mirror-active-device-title');
            const mountPath = document.getElementById('mirror-active-mount-path');
            const fileCount = document.getElementById('mirror-active-file-count');
            const lastTime = document.getElementById('mirror-active-last-time');

            try {
                const res = await fetch('/api/backup/mirror/status', { cache: 'no-store' });
                if (!res.ok) throw new Error('Could not fetch mirror status');
                const data = await res.json();

                if (statusPill) {
                    statusPill.className = 'mirror-pill';
                    if (!data.enabled) {
                        statusPill.textContent = 'Disabled';
                    } else if (data.status === 'in_sync') {
                        statusPill.textContent = 'Active & In Sync';
                        statusPill.classList.add('online');
                    } else if (data.status === 'syncing') {
                        statusPill.textContent = 'Syncing Changes...';
                        statusPill.classList.add('syncing');
                    } else if (data.status === 'drive_disconnected') {
                        statusPill.textContent = 'Drive Disconnected';
                        statusPill.classList.add('warn');
                    } else {
                        statusPill.textContent = data.status || 'Active';
                        statusPill.classList.add('online');
                    }
                }

                if (data.enabled) {
                    if (activeBanner) activeBanner.style.display = 'block';
                    if (setupSection) setupSection.style.display = 'none';
                    if (devTitle) devTitle.textContent = `Active Mirror: ${data.device_label || 'External Storage'}`;
                    if (mountPath) mountPath.textContent = `${data.mount_point || '--'} (${data.free_formatted || '0 GB'} free of ${data.total_formatted || '0 GB'})`;
                    if (fileCount) fileCount.textContent = data.files_synced || 0;
                    if (lastTime) lastTime.textContent = data.last_sync_iso || 'Just now';
                } else {
                    if (activeBanner) activeBanner.style.display = 'none';
                    if (setupSection) setupSection.style.display = 'block';
                }
                return data;
            } catch (err) {
                if (statusPill) {
                    statusPill.textContent = 'Standby';
                    statusPill.className = 'mirror-pill';
                }
                return null;
            }
        }

        async function loadMirrorDevices() {
            const container = document.getElementById('mirror-device-container');
            const reqLabel = document.getElementById('mirror-required-space-label');
            const enableBtn = document.getElementById('mirror-enable-btn');
            const spaceStatus = document.getElementById('mirror-space-status-msg');

            try {
                const res = await fetch('/api/backup/mirror/devices', { cache: 'no-store' });
                if (!res.ok) throw new Error('Could not scan external devices');
                const data = await res.json();
                detectedMirrorDevices = data.devices || [];

                if (reqLabel) reqLabel.textContent = data.required_formatted || 'Calculating...';

                if (!container) return;
                container.replaceChildren();

                if (detectedMirrorDevices.length === 0) {
                    const empty = document.createElement('div');
                    empty.style.cssText = 'padding: 16px; text-align: center; color: var(--muted); font-size: 12px; grid-column: 1 / -1; border: 1px dashed var(--line); border-radius: 8px;';
                    empty.innerHTML = '<strong>No external USB storage drives detected.</strong><br><small style="margin-top:4px; display:inline-block;">Connect an external USB drive or SSD to your Perfient Box and click "Scan Storage Devices".</small>';
                    container.append(empty);
                    if (enableBtn) enableBtn.disabled = true;
                    if (spaceStatus) spaceStatus.textContent = 'No external storage connected.';
                    return;
                }

                for (const dev of detectedMirrorDevices) {
                    const card = document.createElement('div');
                    card.className = 'mirror-device-card' + (selectedMirrorDevice && selectedMirrorDevice.uuid === dev.uuid ? ' selected' : '');
                    if (!dev.has_sufficient_space) card.classList.add('disabled');

                    const usedBytes = Math.max(0, dev.total_bytes - dev.free_bytes);
                    const pct = dev.total_bytes ? Math.min(100, Math.round((usedBytes / dev.total_bytes) * 100)) : 0;

                    card.innerHTML = `
                        <div class="mirror-device-header">
                            <span class="mirror-device-name">
                                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="vertical-align: middle;">
                                    <rect x="2" y="6" width="20" height="12" rx="2"></rect>
                                    <circle cx="12" cy="12" r="2"></circle>
                                    <path d="M6 12h.01M18 12h.01"></path>
                                </svg>
                                ${escapeHtml(dev.label || dev.model || dev.name)}
                            </span>
                            <span class="mirror-pill ${dev.has_sufficient_space ? 'online' : 'error'}">
                                ${dev.has_sufficient_space ? 'Sufficient Space' : 'Insufficient Space'}
                            </span>
                        </div>
                        <div class="mirror-device-meta">
                            Filesystem: <strong>${escapeHtml(dev.fstype || 'Storage')}</strong> &bull; Mount: <code>${escapeHtml(dev.mount_point || 'Auto-mount')}</code>
                        </div>
                        <div class="mirror-space-bar">
                            <div class="mirror-space-fill ${pct > 90 ? 'full' : ''}" style="width: ${pct}%;"></div>
                        </div>
                        <div class="mirror-space-text">
                            <span>Available: <strong>${escapeHtml(dev.free_formatted || '0 GB')}</strong> free</span>
                            <span>Total: ${escapeHtml(dev.total_formatted || '0 GB')}</span>
                        </div>
                    `;

                    card.addEventListener('click', () => {
                        selectedMirrorDevice = dev;
                        document.querySelectorAll('.mirror-device-card').forEach(c => c.classList.remove('selected'));
                        card.classList.add('selected');

                        if (enableBtn) {
                            enableBtn.disabled = !dev.has_sufficient_space;
                        }
                        if (spaceStatus) {
                            if (dev.has_sufficient_space) {
                                spaceStatus.innerHTML = `<span style="color:#137333;">&check; Selected <strong>${escapeHtml(dev.label)}</strong> has <strong>${escapeHtml(dev.free_formatted)}</strong> available (exceeds ${escapeHtml(data.required_formatted)} needed).</span>`;
                            } else {
                                spaceStatus.innerHTML = `<span style="color:#d93025;">&cross; Selected drive does not have enough free space (${escapeHtml(dev.free_formatted)} free < ${escapeHtml(data.required_formatted)} required).</span>`;
                            }
                        }
                    });

                    container.append(card);
                }

                // Auto-select first device with sufficient space if none selected
                if (!selectedMirrorDevice || !detectedMirrorDevices.some(d => d.uuid === selectedMirrorDevice.uuid)) {
                    const firstGood = detectedMirrorDevices.find(d => d.has_sufficient_space) || detectedMirrorDevices[0];
                    if (firstGood) {
                        const firstCard = container.querySelector('.mirror-device-card');
                        if (firstCard) firstCard.click();
                    }
                }
            } catch (err) {
                if (container) {
                    container.innerHTML = `<div style="padding: 12px; color: #d93025; font-size: 12px;">Could not scan external storage: ${escapeHtml(err.message)}</div>`;
                }
            }
        }

        async function triggerEnableMirror() {
            if (!selectedMirrorDevice) return;
            const enableBtn = document.getElementById('mirror-enable-btn');
            const notice = document.getElementById('backup-notice');
            if (enableBtn) enableBtn.disabled = true;

            if (notice) {
                notice.style.color = '';
                notice.textContent = `Initializing real-time mirror on ${selectedMirrorDevice.label}...`;
            }

            try {
                const res = await fetch('/api/backup/mirror/enable', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        device_uuid: selectedMirrorDevice.uuid,
                        device_path: selectedMirrorDevice.device_path,
                        mount_point: selectedMirrorDevice.mount_point,
                        device_label: selectedMirrorDevice.label,
                    })
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Could not enable real-time mirror');

                if (notice) {
                    notice.style.color = '#059669';
                    notice.textContent = `Real-time mirror activated! Now continuously synchronizing to ${selectedMirrorDevice.label}.`;
                }
                await loadMirrorStatus();
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Failed to enable mirror.';
                }
            } finally {
                if (enableBtn) enableBtn.disabled = false;
            }
        }

        async function triggerDisableMirror() {
            if (!confirm('Stop real-time mirroring to the external storage drive? Existing files on the drive will be preserved.')) return;
            const notice = document.getElementById('backup-notice');
            try {
                const res = await fetch('/api/backup/mirror/disable', { method: 'POST' });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Could not disable mirror');

                if (notice) {
                    notice.style.color = '';
                    notice.textContent = 'Real-time external mirror has been disabled.';
                }
                await loadMirrorStatus();
                await loadMirrorDevices();
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Could not disable mirror.';
                }
            }
        }

        async function triggerMirrorSyncNow() {
            const syncBtn = document.getElementById('mirror-sync-now-btn');
            const notice = document.getElementById('backup-notice');
            if (syncBtn) syncBtn.disabled = true;

            try {
                const res = await fetch('/api/backup/mirror/sync-now', { method: 'POST' });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Sync failed');

                if (notice) {
                    notice.style.color = '#059669';
                    notice.textContent = 'Incremental mirror synchronization triggered.';
                }
                setTimeout(() => loadMirrorStatus(), 2500);
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Could not trigger mirror sync.';
                }
            } finally {
                if (syncBtn) syncBtn.disabled = false;
            }
        }

        async function checkMirrorRestoreSource() {
            const label = document.getElementById('mirror-restore-source-label');
            const pill = document.getElementById('mirror-restore-detected-pill');
            const desc = document.getElementById('mirror-restore-meta-desc');
            const restoreBtn = document.getElementById('mirror-execute-restore-btn');

            if (label) label.textContent = 'Scanning connected drives...';
            if (pill) { pill.textContent = 'Checking'; pill.className = 'backup-pill'; }

            try {
                const res = await fetch('/api/backup/mirror/status', { cache: 'no-store' });
                const data = await res.json();

                if (data.mount_point) {
                    if (label) label.textContent = `Detected Mirror: ${data.device_label || 'External Storage'}`;
                    if (pill) { pill.textContent = 'Ready to Restore'; pill.className = 'backup-pill online'; }
                    if (desc) desc.textContent = `Mount: ${data.mount_point} • Mirrored Files: ${data.files_synced || 'Detected'} • Last Synchronized: ${data.last_sync_iso || 'Recent'}`;
                    if (restoreBtn) restoreBtn.disabled = false;
                } else {
                    if (label) label.textContent = 'No active mirror detected';
                    if (pill) { pill.textContent = 'Not Found'; pill.className = 'backup-pill'; }
                    if (desc) desc.textContent = 'Connect your external backup drive to the Perfient Box to restore your files and configuration.';
                    if (restoreBtn) restoreBtn.disabled = true;
                }
            } catch (err) {
                if (label) label.textContent = 'Could not inspect mirror';
                if (restoreBtn) restoreBtn.disabled = true;
            }
        }

        async function triggerExecuteMirrorRestore() {
            const restoreData = document.getElementById('mirror-restore-data-chk')?.checked ?? true;
            const restoreConfig = document.getElementById('mirror-restore-config-chk')?.checked ?? true;
            const notice = document.getElementById('backup-notice');
            const restoreBtn = document.getElementById('mirror-execute-restore-btn');

            if (!confirm('Are you sure you want to restore from the external mirror? Existing files and configurations will be overwritten.')) return;

            if (restoreBtn) restoreBtn.disabled = true;
            if (notice) {
                notice.style.color = '';
                notice.textContent = 'Restoring user files and configurations from external drive mirror...';
            }

            try {
                const res = await fetch('/api/backup/mirror/restore', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ restore_data: restoreData, restore_config: restoreConfig })
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Restore failed');

                if (notice) {
                    notice.style.color = '#059669';
                    notice.textContent = `Disaster recovery complete! ${data.restored_count || 0} files and configurations restored successfully.`;
                }
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Could not restore from external mirror.';
                }
            } finally {
                if (restoreBtn) restoreBtn.disabled = false;
            }
        }

        function formatBackupBytes(bytes) {
            if (!bytes || bytes === 0) return '0 B';
            const k = 1024;
            const sizes = ['B', 'KB', 'MB', 'GB'];
            const i = Math.floor(Math.log(bytes) / Math.log(k));
            return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i];
        }

        async function loadBackupSettings(preserveNotice = false) {
            const notice = document.getElementById('backup-notice');
            const tbody = document.getElementById('backup-table-body');
            if (notice && !preserveNotice) {
                notice.textContent = '';
                notice.style.color = '';
            }
            try {
                const response = await fetch('/api/backup/status', { cache: 'no-store' });
                if (!response.ok) throw new Error('Could not fetch backup status');
                const data = await response.json();

                const p2pPill = document.getElementById('backup-p2p-pill');
                const isP2pOnline = data.p2p_network_grid && data.p2p_network_grid.status === 'online';
                if (p2pPill) {
                    p2pPill.textContent = isP2pOnline ? 'P2P Grid Online' : 'Standby';
                    p2pPill.classList.toggle('online', isP2pOnline);
                }

                const tunnelEndpoint = (data.tunnel_server && data.tunnel_server.endpoint) ? data.tunnel_server.endpoint : '';
                const endpointEl = document.getElementById('backup-tunnel-endpoint');
                if (endpointEl) {
                    endpointEl.textContent = tunnelEndpoint || 'Not configured';
                }

                const routeEl = document.getElementById('backup-active-route');
                if (routeEl) {
                    if (isP2pOnline) {
                        routeEl.textContent = 'Peer-to-Peer (P2P) Mesh Network';
                    } else if (tunnelEndpoint) {
                        routeEl.textContent = `Perfient Tunnel Server (${tunnelEndpoint})`;
                    } else {
                        routeEl.textContent = 'Local Encrypted Vault (Tunnel not configured)';
                    }
                }

                if (tbody) {
                    tbody.replaceChildren();
                    const backups = data.backups || [];
                    if (backups.length === 0) {
                        const tr = document.createElement('tr');
                        tr.innerHTML = '<td colspan="4" style="text-align:center; color:var(--muted); padding:16px;">No backups created yet.</td>';
                        tbody.append(tr);
                    } else {
                        for (const b of backups) {
                            const tr = document.createElement('tr');

                            const tdDate = document.createElement('td');
                            tdDate.innerHTML = `<strong>${b.date || b.id}</strong><br><small style="color:var(--muted); font-family:monospace;">${b.id}</small>`;

                            const tdSize = document.createElement('td');
                            const size = b.size_bytes != null ? b.size_bytes : (b.encrypted_bytes != null ? b.encrypted_bytes : (b.original_bytes != null ? b.original_bytes : 0));
                            tdSize.textContent = formatBackupBytes(size);

                            const tdRoute = document.createElement('td');
                            const isMesh = (b.routing_target || '').includes('p2p');
                            tdRoute.innerHTML = `<span class="backup-pill ${isMesh ? 'online' : ''}">${isMesh ? 'P2P Grid' : 'Tunnel'}</span>`;

                            const tdActions = document.createElement('td');
                            tdActions.style.textAlign = 'right';

                            const selBtn = document.createElement('button');
                            selBtn.className = 'backup-btn-small';
                            selBtn.textContent = 'Select';
                            selBtn.title = 'Select this backup for restore';
                            selBtn.addEventListener('click', () => {
                                selectedBackupId = b.id;
                                switchBackupRestoreMode('local');
                                const label = document.getElementById('backup-restore-selected-label');
                                if (label) label.textContent = `${b.date || b.id} (${formatBackupBytes(size)})`;
                                if (notice) {
                                    notice.style.color = '';
                                    notice.textContent = `Selected backup ${b.id} for restore.`;
                                }
                            });

                            const dlBtn = document.createElement('button');
                            dlBtn.className = 'backup-btn-small';
                            dlBtn.textContent = 'Download';
                            dlBtn.title = 'Download backup snapshot as a standard ZIP file';
                            dlBtn.addEventListener('click', () => {
                                openBackupDownloadModal(b);
                            });

                            const delBtn = document.createElement('button');
                            delBtn.className = 'backup-btn-small backup-btn-delete';
                            delBtn.textContent = 'Delete';
                            delBtn.addEventListener('click', async () => {
                                if (!confirm(`Delete backup snapshot ${b.id}? This cannot be undone.`)) return;
                                try {
                                    const delResp = await fetch(`/api/backup/${encodeURIComponent(b.id)}`, { method: 'DELETE' });
                                    if (!delResp.ok) throw new Error('Could not delete backup');
                                    if (notice) {
                                        notice.style.color = '';
                                        notice.textContent = `Backup ${b.id} deleted.`;
                                    }
                                    await loadBackupSettings(true);
                                } catch (err) {
                                    if (notice) {
                                        notice.style.color = '#dc2626';
                                        notice.textContent = err.message || 'Failed to delete backup.';
                                    }
                                }
                            });

                            tdActions.append(selBtn, dlBtn, delBtn);
                            tr.append(tdDate, tdSize, tdRoute, tdActions);
                            tbody.append(tr);
                        }
                    }
                }
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Could not load backups.';
                }
            }

            // Load real-time external mirror status and connected storage devices
            try {
                await loadMirrorStatus();
                await loadMirrorDevices();
            } catch (_) {}
        }

        async function triggerCreateBackup() {
            const passInput = document.getElementById('backup-create-passphrase');
            const notice = document.getElementById('backup-notice');
            const triggerBtn = document.getElementById('backup-trigger-btn');
            const passphrase = (passInput ? passInput.value : '').trim();

            if (!passphrase || passphrase.length < 6) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Passphrase must be at least 6 characters long.';
                }
                return;
            }

            if (triggerBtn) triggerBtn.disabled = true;
            if (notice) {
                notice.style.color = '';
                notice.textContent = 'Compressing and encrypting box state (LZMA + AES-256-GCM)...';
            }

            try {
                const response = await fetch('/api/backup/run', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ user_passphrase: passphrase })
                });
                const data = await response.json();
                if (!response.ok) throw new Error(data.detail || 'Backup creation failed');

                if (notice) {
                    const byteVal = data.size_bytes != null ? data.size_bytes : (data.encrypted_bytes != null ? data.encrypted_bytes : 0);
                    const readableSize = formatBackupBytes(byteVal);
                    notice.style.color = '#059669';
                    notice.textContent = `Backup ${data.backup_id} (${readableSize}) created successfully! Routed to: ${data.destination || data.routing_target}.`;
                }
                if (passInput) passInput.value = '';
                await loadBackupSettings(true);
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Could not create encrypted backup.';
                }
            } finally {
                if (triggerBtn) triggerBtn.disabled = false;
            }
        }

        async function triggerRestoreBackup() {
            const passInput = document.getElementById('backup-restore-passphrase');
            const notice = document.getElementById('backup-notice');
            const restoreBtn = document.getElementById('backup-restore-btn');
            const passphrase = (passInput ? passInput.value : '').trim();

            if (!passphrase) {
                if (notice) notice.textContent = 'Please enter the passphrase for the selected backup.';
                return;
            }

            const confirmMsg = selectedBackupId
                ? `Are you sure you want to restore backup ${selectedBackupId}? Existing settings and data will be overwritten.`
                : 'Are you sure you want to restore the latest backup? Existing settings and data will be overwritten.';

            if (!confirm(confirmMsg)) return;

            if (restoreBtn) restoreBtn.disabled = true;
            if (notice) notice.textContent = 'Decrypting and restoring snapshot...';

            try {
                const payload = { user_passphrase: passphrase };
                if (selectedBackupId) payload.backup_id = selectedBackupId;

                const response = await fetch('/api/backup/restore', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
                const data = await response.json();
                if (!response.ok) throw new Error(data.detail || 'Restore failed');

                if (notice) {
                    notice.style.color = '#059669';
                    notice.textContent = `Restore complete: ${data.files_restored} files restored successfully.`;
                }
                if (passInput) passInput.value = '';
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Restore failed.';
                }
            } finally {
                if (restoreBtn) restoreBtn.disabled = false;
            }
        }

        // --- Backup Upload Restore Helpers ---
        let backupUploadRestorePassRevealed = false;

        function switchBackupRestoreMode(mode) {
            const localTab = document.getElementById('backup-restore-tab-local');
            const uploadTab = document.getElementById('backup-restore-tab-upload');
            const mirrorTab = document.getElementById('backup-restore-tab-mirror');
            const localView = document.getElementById('backup-restore-view-local');
            const uploadView = document.getElementById('backup-restore-view-upload');
            const mirrorView = document.getElementById('backup-restore-view-mirror');
            const notice = document.getElementById('backup-notice');
            if (notice) notice.textContent = '';

            if (localTab) localTab.classList.toggle('active', mode === 'local');
            if (uploadTab) uploadTab.classList.toggle('active', mode === 'upload');
            if (mirrorTab) mirrorTab.classList.toggle('active', mode === 'mirror');

            if (localView) localView.style.display = mode === 'local' ? 'block' : 'none';
            if (uploadView) uploadView.style.display = mode === 'upload' ? 'block' : 'none';
            if (mirrorView) mirrorView.style.display = mode === 'mirror' ? 'block' : 'none';

            if (mode === 'mirror') {
                checkMirrorRestoreSource();
            }
        }

        async function triggerUploadRestoreBackup() {
            const fileInput = document.getElementById('backup-restore-file-input');
            const passInput = document.getElementById('backup-restore-upload-passphrase');
            const notice = document.getElementById('backup-notice');
            const restoreBtn = document.getElementById('backup-restore-upload-btn');

            if (!fileInput || !fileInput.files || fileInput.files.length === 0) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Please select a .zip or .perfient backup file to restore.';
                }
                return;
            }

            const file = fileInput.files[0];
            const passphrase = (passInput ? passInput.value : '').trim();
            const isPerfient = file.name.toLowerCase().endsWith('.perfient');

            if (isPerfient && !passphrase) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Please enter the passphrase used to encrypt this .perfient backup.';
                }
                return;
            }

            if (!confirm(`Are you sure you want to restore from "${file.name}"? Existing files and box settings will be overwritten.`)) {
                return;
            }

            if (restoreBtn) restoreBtn.disabled = true;
            if (notice) {
                notice.style.color = 'var(--ink)';
                notice.textContent = `Uploading and restoring "${file.name}"...`;
            }

            try {
                const formData = new FormData();
                formData.append('file', file);
                if (passphrase) {
                    formData.append('passphrase', passphrase);
                }

                const response = await fetch('/api/backup/restore-upload', {
                    method: 'POST',
                    body: formData,
                });

                const data = await response.json();
                if (!response.ok) throw new Error(data.detail || 'Upload restore failed');

                if (notice) {
                    notice.style.color = '#059669';
                    notice.textContent = `Restore complete: ${data.files_restored} files restored successfully from ${file.name}.`;
                }
                if (passInput) passInput.value = '';
                if (fileInput) fileInput.value = '';

                // Reload backup list so any newly registered snapshot appears
                await loadBackupSettings(true);
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Failed to restore uploaded backup.';
                }
            } finally {
                if (restoreBtn) restoreBtn.disabled = false;
            }
        }

        // --- Backup Download Modal Helpers ---
        let backupDownloadPassRevealed = false;

        function openBackupDownloadModal(backup) {
            const modal = document.getElementById('backup-download-modal');
            const targetIdEl = document.getElementById('backup-download-target-id');
            const targetInput = document.getElementById('backup-download-target-id-input');
            const passInput = document.getElementById('backup-download-passphrase');
            const notice = document.getElementById('backup-download-notice');
            const submitBtn = document.getElementById('backup-download-submit-btn');

            if (targetIdEl) targetIdEl.textContent = `${backup.date || backup.id} (${backup.id})`;
            if (targetInput) targetInput.value = backup.id;

            // Pre-populate passphrase if user recently typed in restore/create input
            const restorePass = (document.getElementById('backup-restore-passphrase')?.value || '').trim();
            const createPass = (document.getElementById('backup-create-passphrase')?.value || '').trim();
            if (passInput) {
                passInput.value = restorePass || createPass || '';
                passInput.type = 'password';
                backupDownloadPassRevealed = false;
                const revealBtn = document.getElementById('backup-download-reveal-btn');
                if (revealBtn) revealBtn.textContent = 'Reveal';
                setTimeout(() => passInput.focus(), 50);
            }

            if (notice) {
                notice.textContent = '';
                notice.style.color = '';
            }
            if (submitBtn) submitBtn.disabled = false;

            if (modal) {
                if (typeof modal.showModal === 'function') {
                    modal.showModal();
                } else {
                    modal.setAttribute('open', '');
                }
            }
        }

        function closeBackupDownloadModal() {
            const modal = document.getElementById('backup-download-modal');
            const passInput = document.getElementById('backup-download-passphrase');
            const submitBtn = document.getElementById('backup-download-submit-btn');
            const notice = document.getElementById('backup-download-notice');
            if (passInput) passInput.value = '';
            if (submitBtn) submitBtn.disabled = false;
            if (notice) notice.textContent = '';
            if (modal) {
                if (typeof modal.close === 'function') {
                    modal.close();
                } else {
                    modal.removeAttribute('open');
                }
            }
        }

        async function submitBackupDownload(evt) {
            if (evt) evt.preventDefault();
            const targetInput = document.getElementById('backup-download-target-id-input');
            const passInput = document.getElementById('backup-download-passphrase');
            const notice = document.getElementById('backup-download-notice');
            const submitBtn = document.getElementById('backup-download-submit-btn');
            const mainNotice = document.getElementById('backup-notice');

            const backupId = (targetInput ? targetInput.value : '').trim();
            const passphrase = (passInput ? passInput.value : '').trim();

            if (!backupId) return;
            if (!passphrase) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Please enter your backup passphrase to decrypt the archive.';
                }
                return;
            }

            if (submitBtn) submitBtn.disabled = true;
            if (notice) {
                notice.style.color = 'var(--ink)';
                notice.textContent = 'Decrypting archive and generating ZIP package...';
            }

            try {
                const resp = await fetch(`/api/backup/download/${encodeURIComponent(backupId)}`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ user_passphrase: passphrase, format: 'zip' })
                });

                if (!resp.ok) {
                    let errMsg = 'Failed to download ZIP.';
                    try {
                        const data = await resp.json();
                        if (data.detail) errMsg = data.detail;
                    } catch (_) {}
                    throw new Error(errMsg);
                }

                const blob = await resp.blob();
                const downloadUrl = window.URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.style.display = 'none';
                a.href = downloadUrl;
                a.download = `perfient_${backupId}.zip`;
                document.body.appendChild(a);
                a.click();
                a.remove();
                window.URL.revokeObjectURL(downloadUrl);

                closeBackupDownloadModal();
                if (mainNotice) {
                    mainNotice.style.color = '#059669';
                    mainNotice.textContent = `Backup ${backupId} downloaded as ZIP. You can now extract it on any device.`;
                }
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Decryption failed. Please check your passphrase.';
                }
            } finally {
                if (submitBtn) submitBtn.disabled = false;
            }
        }

        function open2FADisableModal() {
            const modal = document.getElementById('tfa-disable-dialog');
            const passInput = document.getElementById('tfa-disable-password-input');
            const codeInput = document.getElementById('tfa-disable-code-input');
            const notice = document.getElementById('tfa-disable-notice');
            const submitBtn = document.getElementById('tfa-disable-confirm-btn');

            if (passInput) passInput.value = '';
            if (codeInput) codeInput.value = '';
            if (notice) notice.textContent = '';
            if (submitBtn) submitBtn.disabled = false;

            if (modal) {
                if (typeof modal.showModal === 'function') modal.showModal();
                else modal.setAttribute('open', '');
            }
        }

        function close2FADisableModal() {
            const modal = document.getElementById('tfa-disable-dialog');
            const passInput = document.getElementById('tfa-disable-password-input');
            const codeInput = document.getElementById('tfa-disable-code-input');
            const notice = document.getElementById('tfa-disable-notice');
            if (passInput) passInput.value = '';
            if (codeInput) codeInput.value = '';
            if (notice) notice.textContent = '';
            if (modal) {
                if (typeof modal.close === 'function') modal.close();
                else modal.removeAttribute('open');
            }
        }

        async function submit2FADisable(evt) {
            if (evt) evt.preventDefault();
            const passInput = document.getElementById('tfa-disable-password-input');
            const codeInput = document.getElementById('tfa-disable-code-input');
            const notice = document.getElementById('tfa-disable-notice');
            const submitBtn = document.getElementById('tfa-disable-confirm-btn');

            const password = passInput ? passInput.value : '';
            const token = codeInput ? codeInput.value.trim() : '';

            if (!password && !token) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Please enter your password or 6-digit code.';
                }
                return;
            }

            if (submitBtn) submitBtn.disabled = true;
            if (notice) {
                notice.style.color = 'var(--muted)';
                notice.textContent = 'Disabling 2FA…';
            }

            try {
                const payload = {};
                if (token) payload.token = token;
                if (password) payload.password = password;

                const res = await fetch('/api/tfa/disable', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Failed to disable 2FA.');

                close2FADisableModal();
                const mainNotice = document.getElementById('tfa-notice');
                if (mainNotice) {
                    mainNotice.style.color = '#059669';
                    mainNotice.textContent = 'Two-Factor Authentication has been disabled.';
                }
                await load2FAStatus();
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Failed to disable 2FA.';
                }
            } finally {
                if (submitBtn) submitBtn.disabled = false;
            }
        }

        // --- Users Management ---
        let currentAuthUser = null;
        let isCurrentAuthAdmin = false;

        async function loadUsersSettings() {
            const notice = document.getElementById('users-notice');
            const tbody = document.getElementById('users-table-body');
            if (notice) notice.textContent = '';
            if (tbody) {
                tbody.innerHTML = '<tr><td colspan="4" style="padding: 16px; color: var(--muted); text-align: center;">Loading users…</td></tr>';
            }

            try {
                const response = await fetch('/api/users', { cache: 'no-store' });
                if (!response.ok) {
                    if (response.status === 401) throw new Error('Authentication required to view users.');
                    if (response.status === 403) throw new Error('Administrative privileges required to manage accounts.');
                    throw new Error('Could not load user accounts.');
                }
                const data = await response.json();
                currentAuthUser = data.current_user;
                isCurrentAuthAdmin = data.is_admin;

                // Adjust UI based on admin status:
                // Only admin can see all users and add accounts. Other users only see their own account.
                const addCard = document.getElementById('users-add-card');
                const listTitle = document.getElementById('users-list-title');
                const listDesc = document.getElementById('users-list-desc');

                if (addCard) {
                    addCard.style.display = isCurrentAuthAdmin ? '' : 'none';
                }
                if (listTitle) {
                    listTitle.textContent = isCurrentAuthAdmin ? 'User Accounts' : 'Your Account';
                }
                if (listDesc) {
                    listDesc.textContent = isCurrentAuthAdmin
                        ? 'Manage local user profiles with sovereign access and isolated storage.'
                        : 'Manage your account credentials and personal preferences.';
                }

                renderUsersTable(data.users || [], isCurrentAuthAdmin);
                await load2FAStatus();
            } catch (err) {
                if (notice) notice.textContent = err.message || 'Could not load users.';
                if (tbody) {
                    tbody.innerHTML = `<tr><td colspan="4" style="padding: 16px; color: #dc2626; text-align: center;">${err.message || 'Failed to load user accounts.'}</td></tr>`;
                }
            }
        }

        function renderUsersTable(users, isAdmin) {
            const tbody = document.getElementById('users-table-body');
            if (!tbody) return;
            tbody.replaceChildren();

            if (!users || !users.length) {
                const tr = document.createElement('tr');
                const td = document.createElement('td');
                td.colSpan = 4;
                td.style.padding = '16px';
                td.style.color = 'var(--muted)';
                td.style.textAlign = 'center';
                td.textContent = 'No user accounts found.';
                tr.append(td);
                tbody.append(tr);
                return;
            }

            for (const u of users) {
                const tr = document.createElement('tr');
                tr.style.borderBottom = '1px solid var(--line)';

                // User / Username column
                const tdUser = document.createElement('td');
                tdUser.style.padding = '12px';
                tdUser.style.fontSize = '13px';
                tdUser.style.fontWeight = '600';
                tdUser.style.color = 'var(--ink)';

                const nameSpan = document.createElement('span');
                nameSpan.textContent = u.username;
                tdUser.append(nameSpan);

                if (u.is_current) {
                    const badge = document.createElement('span');
                    badge.textContent = 'You';
                    badge.style.cssText = 'margin-left: 8px; font-size: 11px; padding: 2px 7px; background: #e0f2fe; color: #0369a1; border-radius: 999px; font-weight: 500;';
                    tdUser.append(badge);
                }

                // Role column
                const tdRole = document.createElement('td');
                tdRole.style.padding = '12px';
                tdRole.style.fontSize = '12px';
                const roleBadge = document.createElement('span');
                if (u.is_owner) {
                    roleBadge.textContent = 'Owner (Admin)';
                    roleBadge.style.cssText = 'padding: 2px 8px; background: #fef3c7; color: #92400e; border-radius: 6px; font-weight: 600; font-size: 11px;';
                } else if (u.is_admin) {
                    roleBadge.textContent = 'Admin';
                    roleBadge.style.cssText = 'padding: 2px 8px; background: #ede9fe; color: #6d28d9; border-radius: 6px; font-weight: 600; font-size: 11px;';
                } else {
                    roleBadge.textContent = 'Standard';
                    roleBadge.style.cssText = 'padding: 2px 8px; background: #f1f5f9; color: #475569; border-radius: 6px; font-size: 11px;';
                }
                tdRole.append(roleBadge);

                // Created date column
                const tdCreated = document.createElement('td');
                tdCreated.style.padding = '12px';
                tdCreated.style.fontSize = '12px';
                tdCreated.style.color = 'var(--muted)';
                if (u.created_at) {
                    try {
                        const d = new Date(u.created_at * 1000);
                        tdCreated.textContent = d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
                    } catch {
                        tdCreated.textContent = '--';
                    }
                } else {
                    tdCreated.textContent = '--';
                }

                // Actions column
                const tdActions = document.createElement('td');
                tdActions.style.padding = '12px';
                tdActions.style.textAlign = 'right';
                tdActions.style.whiteSpace = 'nowrap';

                // Edit Username button
                if (u.username !== 'root' && (u.is_current || isAdmin)) {
                    const editBtn = document.createElement('button');
                    editBtn.type = 'button';
                    editBtn.className = 'internet-btn-link';
                    editBtn.style.fontSize = '12px';
                    editBtn.style.marginRight = '8px';
                    editBtn.textContent = 'Edit Username';
                    editBtn.addEventListener('click', () => openEditUsernameModal(u.username));
                    tdActions.append(editBtn);
                }

                // Change password button
                const pwdBtn = document.createElement('button');
                pwdBtn.type = 'button';
                pwdBtn.className = 'internet-btn-link';
                pwdBtn.style.fontSize = '12px';
                pwdBtn.style.marginRight = '8px';
                pwdBtn.textContent = 'Change Password';
                pwdBtn.addEventListener('click', () => openChangePasswordModal(u.username));
                tdActions.append(pwdBtn);

                // Delete button
                if (isAdmin && !u.is_current && !u.is_owner && u.username !== 'root' && u.username !== 'admin' && u.username !== 'perfientadmin') {
                    const delBtn = document.createElement('button');
                    delBtn.type = 'button';
                    delBtn.className = 'internet-btn-link';
                    delBtn.style.fontSize = '12px';
                    delBtn.style.color = '#dc2626';
                    delBtn.textContent = 'Delete';
                    delBtn.addEventListener('click', () => deleteUserAccount(u.username));
                    tdActions.append(delBtn);
                }

                tr.append(tdUser, tdRole, tdCreated, tdActions);
                tbody.append(tr);
            }
        }

        async function createUserAccount(evt) {
            if (evt) evt.preventDefault();
            const usernameInput = document.getElementById('users-new-username');
            const passInput = document.getElementById('users-new-password');
            const confirmInput = document.getElementById('users-new-confirm');
            const notice = document.getElementById('users-create-notice');
            const submitBtn = document.getElementById('users-create-btn');

            const username = (usernameInput ? usernameInput.value : '').trim().toLowerCase();
            const password = passInput ? passInput.value : '';
            const confirmPass = confirmInput ? confirmInput.value : '';

            if (notice) {
                notice.style.color = 'var(--muted)';
                notice.textContent = '';
            }

            if (!username) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Please enter a username.';
                }
                return;
            }
            if (!/^[a-z_][a-z0-9_-]{0,31}$/.test(username)) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Username must be 3-32 characters, start with a letter/underscore, and contain only lowercase letters, numbers, _, -';
                }
                return;
            }
            if (password.length < 8) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Password must be at least 8 characters long.';
                }
                return;
            }
            if (password !== confirmPass) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Passwords do not match.';
                }
                return;
            }

            if (submitBtn) submitBtn.disabled = true;
            if (notice) {
                notice.style.color = 'var(--muted)';
                notice.textContent = 'Creating user account…';
            }

            try {
                const response = await fetch('/api/users/create', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ username, password })
                });
                const data = await response.json();
                if (!response.ok) {
                    throw new Error(data.detail || 'Failed to create user account');
                }

                if (notice) {
                    notice.style.color = '#059669';
                    notice.textContent = `User "${username}" created successfully.`;
                }
                if (usernameInput) usernameInput.value = '';
                if (passInput) passInput.value = '';
                if (confirmInput) confirmInput.value = '';

                await loadUsersSettings();
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Failed to create user account.';
                }
            } finally {
                if (submitBtn) submitBtn.disabled = false;
            }
        }

        function open2FADisableModal() {
            const modal = document.getElementById('tfa-disable-dialog');
            const passInput = document.getElementById('tfa-disable-password-input');
            const codeInput = document.getElementById('tfa-disable-code-input');
            const notice = document.getElementById('tfa-disable-notice');
            const submitBtn = document.getElementById('tfa-disable-confirm-btn');

            if (passInput) passInput.value = '';
            if (codeInput) codeInput.value = '';
            if (notice) notice.textContent = '';
            if (submitBtn) submitBtn.disabled = false;

            if (modal) {
                if (typeof modal.showModal === 'function') modal.showModal();
                else modal.setAttribute('open', '');
            }
        }

        function close2FADisableModal() {
            const modal = document.getElementById('tfa-disable-dialog');
            const passInput = document.getElementById('tfa-disable-password-input');
            const codeInput = document.getElementById('tfa-disable-code-input');
            const notice = document.getElementById('tfa-disable-notice');
            if (passInput) passInput.value = '';
            if (codeInput) codeInput.value = '';
            if (notice) notice.textContent = '';
            if (modal) {
                if (typeof modal.close === 'function') modal.close();
                else modal.removeAttribute('open');
            }
        }

        async function submit2FADisable(evt) {
            if (evt) evt.preventDefault();
            const passInput = document.getElementById('tfa-disable-password-input');
            const codeInput = document.getElementById('tfa-disable-code-input');
            const notice = document.getElementById('tfa-disable-notice');
            const submitBtn = document.getElementById('tfa-disable-confirm-btn');

            const password = passInput ? passInput.value : '';
            const token = codeInput ? codeInput.value.trim() : '';

            if (!password && !token) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Please enter your password or 6-digit code.';
                }
                return;
            }

            if (submitBtn) submitBtn.disabled = true;
            if (notice) {
                notice.style.color = 'var(--muted)';
                notice.textContent = 'Disabling 2FA…';
            }

            try {
                const payload = {};
                if (token) payload.token = token;
                if (password) payload.password = password;

                const res = await fetch('/api/tfa/disable', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Failed to disable 2FA.');

                close2FADisableModal();
                const mainNotice = document.getElementById('tfa-notice');
                if (mainNotice) {
                    mainNotice.style.color = '#059669';
                    mainNotice.textContent = 'Two-Factor Authentication has been disabled.';
                }
                await load2FAStatus();
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Failed to disable 2FA.';
                }
            } finally {
                if (submitBtn) submitBtn.disabled = false;
            }
        }

        async function deleteUserAccount(username) {
            if (!confirm(`Are you sure you want to delete user account "${username}"? All user data and home files will be removed.`)) {
                return;
            }
            const notice = document.getElementById('users-notice');
            if (notice) {
                notice.style.color = 'var(--muted)';
                notice.textContent = `Deleting user "${username}"…`;
            }

            try {
                const response = await fetch(`/api/users/${encodeURIComponent(username)}`, {
                    method: 'DELETE'
                });
                const data = await response.json();
                if (!response.ok) {
                    throw new Error(data.detail || 'Failed to delete user');
                }
                if (notice) {
                    notice.style.color = '#059669';
                    notice.textContent = `User "${username}" deleted.`;
                }
                await loadUsersSettings();
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Failed to delete user.';
                }
            }
        }

        function openChangePasswordModal(username) {
            const modal = document.getElementById('user-password-modal');
            const targetName = document.getElementById('user-password-target-name');
            const targetInput = document.getElementById('user-password-target-user');
            const newPass = document.getElementById('user-password-new');
            const confirmPass = document.getElementById('user-password-confirm');
            const notice = document.getElementById('user-password-notice');
            const submitBtn = document.getElementById('user-password-submit-btn');

            if (targetName) targetName.textContent = username;
            if (targetInput) targetInput.value = username;
            if (newPass) newPass.value = '';
            if (confirmPass) confirmPass.value = '';
            if (submitBtn) submitBtn.disabled = false;
            if (notice) {
                notice.style.color = 'var(--muted)';
                notice.textContent = '';
            }

            if (modal) {
                if (typeof modal.showModal === 'function') {
                    modal.showModal();
                } else {
                    modal.setAttribute('open', '');
                }
            }
        }

        function closeChangePasswordModal() {
            const modal = document.getElementById('user-password-modal');
            const newPass = document.getElementById('user-password-new');
            const confirmPass = document.getElementById('user-password-confirm');
            const submitBtn = document.getElementById('user-password-submit-btn');
            if (newPass) newPass.value = '';
            if (confirmPass) confirmPass.value = '';
            if (submitBtn) submitBtn.disabled = false;
            if (modal) {
                if (typeof modal.close === 'function') {
                    modal.close();
                } else {
                    modal.removeAttribute('open');
                }
            }
        }

        async function submitChangePassword(evt) {
            if (evt) evt.preventDefault();
            const targetInput = document.getElementById('user-password-target-user');
            const newPass = document.getElementById('user-password-new');
            const confirmPass = document.getElementById('user-password-confirm');
            const notice = document.getElementById('user-password-notice');
            const submitBtn = document.getElementById('user-password-submit-btn');

            const username = targetInput ? targetInput.value : '';
            const password = newPass ? newPass.value : '';
            const confirm = confirmPass ? confirmPass.value : '';

            if (notice) {
                notice.style.color = 'var(--muted)';
                notice.textContent = '';
            }

            if (!username) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'No user selected.';
                }
                return;
            }
            if (password.length < 8) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Password must be at least 8 characters long.';
                }
                return;
            }
            if (password !== confirm) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Passwords do not match.';
                }
                return;
            }

            if (submitBtn) submitBtn.disabled = true;
            if (notice) {
                notice.style.color = 'var(--muted)';
                notice.textContent = 'Updating password…';
            }

            const controller = new AbortController();
            const timeoutId = setTimeout(() => controller.abort(), 12000);

            try {
                const response = await fetch(`/api/users/${encodeURIComponent(username)}/password`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ password }),
                    signal: controller.signal
                });
                clearTimeout(timeoutId);
                const data = await response.json();
                if (!response.ok) {
                    throw new Error(data.detail || 'Failed to update password');
                }
                closeChangePasswordModal();
                const globalNotice = document.getElementById('users-notice');
                if (globalNotice) {
                    globalNotice.style.color = '#059669';
                    globalNotice.textContent = `Password updated successfully for "${username}".`;
                }
            } catch (err) {
                clearTimeout(timeoutId);
                const isAbort = err.name === 'AbortError';
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = isAbort ? 'Password update timed out. Please try again.' : (err.message || 'Failed to update password.');
                }
            } finally {
                if (submitBtn) submitBtn.disabled = false;
            }
        }

        function open2FADisableModal() {
            const modal = document.getElementById('tfa-disable-dialog');
            const passInput = document.getElementById('tfa-disable-password-input');
            const codeInput = document.getElementById('tfa-disable-code-input');
            const notice = document.getElementById('tfa-disable-notice');
            const submitBtn = document.getElementById('tfa-disable-confirm-btn');

            if (passInput) passInput.value = '';
            if (codeInput) codeInput.value = '';
            if (notice) notice.textContent = '';
            if (submitBtn) submitBtn.disabled = false;

            if (modal) {
                if (typeof modal.showModal === 'function') modal.showModal();
                else modal.setAttribute('open', '');
            }
        }

        function close2FADisableModal() {
            const modal = document.getElementById('tfa-disable-dialog');
            const passInput = document.getElementById('tfa-disable-password-input');
            const codeInput = document.getElementById('tfa-disable-code-input');
            const notice = document.getElementById('tfa-disable-notice');
            if (passInput) passInput.value = '';
            if (codeInput) codeInput.value = '';
            if (notice) notice.textContent = '';
            if (modal) {
                if (typeof modal.close === 'function') modal.close();
                else modal.removeAttribute('open');
            }
        }

        async function submit2FADisable(evt) {
            if (evt) evt.preventDefault();
            const passInput = document.getElementById('tfa-disable-password-input');
            const codeInput = document.getElementById('tfa-disable-code-input');
            const notice = document.getElementById('tfa-disable-notice');
            const submitBtn = document.getElementById('tfa-disable-confirm-btn');

            const password = passInput ? passInput.value : '';
            const token = codeInput ? codeInput.value.trim() : '';

            if (!password && !token) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Please enter your password or 6-digit code.';
                }
                return;
            }

            if (submitBtn) submitBtn.disabled = true;
            if (notice) {
                notice.style.color = 'var(--muted)';
                notice.textContent = 'Disabling 2FA…';
            }

            try {
                const payload = {};
                if (token) payload.token = token;
                if (password) payload.password = password;

                const res = await fetch('/api/tfa/disable', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Failed to disable 2FA.');

                close2FADisableModal();
                const mainNotice = document.getElementById('tfa-notice');
                if (mainNotice) {
                    mainNotice.style.color = '#059669';
                    mainNotice.textContent = 'Two-Factor Authentication has been disabled.';
                }
                await load2FAStatus();
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Failed to disable 2FA.';
                }
            } finally {
                if (submitBtn) submitBtn.disabled = false;
            }
        }

        function openEditUsernameModal(username) {
            const modal = document.getElementById('user-username-modal');
            const targetName = document.getElementById('user-username-target-name');
            const targetInput = document.getElementById('user-username-target-user');
            const newUsernameInput = document.getElementById('user-username-new');
            const notice = document.getElementById('user-username-notice');
            const submitBtn = document.getElementById('user-username-submit-btn');

            if (targetName) targetName.textContent = username;
            if (targetInput) targetInput.value = username;
            if (newUsernameInput) {
                newUsernameInput.value = username;
                setTimeout(() => newUsernameInput.focus(), 50);
            }
            if (submitBtn) submitBtn.disabled = false;
            if (notice) {
                notice.style.color = 'var(--muted)';
                notice.textContent = '';
            }

            if (modal) {
                if (typeof modal.showModal === 'function') {
                    modal.showModal();
                } else {
                    modal.setAttribute('open', '');
                }
            }
        }

        function closeEditUsernameModal() {
            const modal = document.getElementById('user-username-modal');
            const newUsernameInput = document.getElementById('user-username-new');
            const submitBtn = document.getElementById('user-username-submit-btn');
            if (newUsernameInput) newUsernameInput.value = '';
            if (submitBtn) submitBtn.disabled = false;
            if (modal) {
                if (typeof modal.close === 'function') {
                    modal.close();
                } else {
                    modal.removeAttribute('open');
                }
            }
        }

        async function submitEditUsername(evt) {
            if (evt) evt.preventDefault();
            const targetInput = document.getElementById('user-username-target-user');
            const newUsernameInput = document.getElementById('user-username-new');
            const notice = document.getElementById('user-username-notice');
            const submitBtn = document.getElementById('user-username-submit-btn');

            const oldUsername = targetInput ? targetInput.value.trim().toLowerCase() : '';
            const newUsername = newUsernameInput ? newUsernameInput.value.trim().toLowerCase() : '';

            if (notice) {
                notice.style.color = 'var(--muted)';
                notice.textContent = '';
            }

            if (!oldUsername) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'No user selected.';
                }
                return;
            }

            if (!newUsername) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Please enter a new username.';
                }
                return;
            }

            if (!/^[a-z_][a-z0-9_-]{2,31}$/.test(newUsername)) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Username must be 3-32 characters, start with a letter/underscore, and contain only lowercase letters, numbers, _, -';
                }
                return;
            }

            if (oldUsername === newUsername) {
                closeEditUsernameModal();
                return;
            }

            if (submitBtn) submitBtn.disabled = true;
            if (notice) {
                notice.style.color = 'var(--muted)';
                notice.textContent = 'Updating username…';
            }

            const controller = new AbortController();
            const timeoutId = setTimeout(() => controller.abort(), 12000);

            try {
                const response = await fetch(`/api/users/${encodeURIComponent(oldUsername)}/username`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ new_username: newUsername }),
                    signal: controller.signal
                });
                clearTimeout(timeoutId);
                const data = await response.json();
                if (!response.ok) {
                    throw new Error(data.detail || 'Failed to update username');
                }
                closeEditUsernameModal();
                const globalNotice = document.getElementById('users-notice');
                if (globalNotice) {
                    globalNotice.style.color = '#059669';
                    globalNotice.textContent = `Username updated successfully to "${newUsername}".`;
                }
                await loadUsersSettings();
            } catch (err) {
                clearTimeout(timeoutId);
                const isAbort = err.name === 'AbortError';
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = isAbort ? 'Username update timed out. Please try again.' : (err.message || 'Failed to update username.');
                }
            } finally {
                if (submitBtn) submitBtn.disabled = false;
            }
        }

        // --- Sovereign 2FA Management ---
        async function load2FAStatus() {
            const pill = document.getElementById('tfa-status-pill');
            const disabledView = document.getElementById('tfa-disabled-view');
            const enabledView = document.getElementById('tfa-enabled-view');
            const currentUsernameEl = document.getElementById('tfa-current-username');
            const activeUsernameEl = document.getElementById('tfa-active-username');

            try {
                const res = await fetch('/api/tfa/status', { cache: 'no-store' });
                if (!res.ok) throw new Error('Could not fetch 2FA status');
                const data = await res.json();
                const enabled = !!data.tfa_enabled;

                if (currentUsernameEl) currentUsernameEl.textContent = data.username || currentAuthUser || 'your account';
                if (activeUsernameEl) activeUsernameEl.textContent = data.username || currentAuthUser || 'your account';

                if (pill) {
                    pill.textContent = enabled ? 'Enabled' : 'Disabled';
                    pill.style.background = enabled ? '#ecfdf5' : '#f3f4f6';
                    pill.style.color = enabled ? '#059669' : '#6b7280';
                    pill.style.borderColor = enabled ? '#a7f3d0' : '#e5e7eb';
                }

                if (disabledView) disabledView.classList.toggle('hidden', enabled);
                if (enabledView) enabledView.classList.toggle('hidden', !enabled);
            } catch (err) {
                if (pill) {
                    pill.textContent = 'Unavailable';
                    pill.style.background = '#fef2f2';
                    pill.style.color = '#dc2626';
                    pill.style.borderColor = '#fecaca';
                }
            }
        }

        async function open2FASetupModal() {
            const modal = document.getElementById('tfa-setup-dialog');
            const qrContainer = document.getElementById('tfa-qr-container');
            const qrImg = document.getElementById('tfa-qr-img');
            const secretCodeEl = document.getElementById('tfa-secret-code');
            const codeInput = document.getElementById('tfa-verify-code-input');
            const notice = document.getElementById('tfa-setup-notice');
            const submitBtn = document.getElementById('tfa-setup-confirm-btn');

            if (notice) notice.textContent = '';
            if (codeInput) codeInput.value = '';
            if (submitBtn) submitBtn.disabled = false;
            if (secretCodeEl) {
                secretCodeEl.textContent = 'Generating…';
                delete secretCodeEl.dataset.rawSecret;
            }
            if (qrImg) {
                qrImg.src = '/api/tfa/qr.svg?v=' + Date.now();
                qrImg.style.display = 'block';
            }

            if (modal) {
                if (typeof modal.showModal === 'function') modal.showModal();
                else modal.setAttribute('open', '');
            }

            try {
                const res = await fetch('/api/tfa/enroll', { method: 'POST' });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Failed to initiate 2FA setup.');

                if (secretCodeEl) {
                    secretCodeEl.textContent = data.formatted_secret || data.secret;
                    secretCodeEl.dataset.rawSecret = data.secret;
                }

                if (qrContainer && data.qr_svg) {
                    qrContainer.innerHTML = data.qr_svg;
                } else if (qrImg) {
                    qrImg.src = '/api/tfa/qr.svg?secret=' + encodeURIComponent(data.secret) + '&v=' + Date.now();
                }
                if (codeInput) setTimeout(() => codeInput.focus(), 150);
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Error generating 2FA credentials.';
                }
            }
        }

        function close2FASetupModal() {
            const modal = document.getElementById('tfa-setup-dialog');
            const codeInput = document.getElementById('tfa-verify-code-input');
            const notice = document.getElementById('tfa-setup-notice');
            const qrContainer = document.getElementById('tfa-qr-container');
            if (codeInput) codeInput.value = '';
            if (notice) notice.textContent = '';
            if (qrContainer) qrContainer.innerHTML = '';
            if (modal) {
                if (typeof modal.close === 'function') modal.close();
                else modal.removeAttribute('open');
            }
        }

        async function submit2FAVerify(evt) {
            if (evt) evt.preventDefault();
            const codeInput = document.getElementById('tfa-verify-code-input');
            const notice = document.getElementById('tfa-setup-notice');
            const submitBtn = document.getElementById('tfa-setup-confirm-btn');
            const code = codeInput ? codeInput.value.trim() : '';

            if (!code || code.length !== 6 || !/^\d{6}$/.test(code)) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Please enter a valid 6-digit code.';
                }
                return;
            }

            if (submitBtn) submitBtn.disabled = true;
            if (notice) {
                notice.style.color = 'var(--muted)';
                notice.textContent = 'Verifying and activating 2FA…';
            }

            try {
                const res = await fetch('/api/tfa/verify', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ token: code })
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Verification failed.');

                close2FASetupModal();
                const mainNotice = document.getElementById('tfa-notice');
                if (mainNotice) {
                    mainNotice.style.color = '#059669';
                    mainNotice.textContent = 'Two-Factor Authentication is now active on your account.';
                }
                await load2FAStatus();
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Verification failed. Please check the code.';
                }
            } finally {
                if (submitBtn) submitBtn.disabled = false;
            }
        }

        function open2FADisableModal() {
            const modal = document.getElementById('tfa-disable-dialog');
            const passInput = document.getElementById('tfa-disable-password-input');
            const codeInput = document.getElementById('tfa-disable-code-input');
            const notice = document.getElementById('tfa-disable-notice');
            const submitBtn = document.getElementById('tfa-disable-confirm-btn');

            if (passInput) passInput.value = '';
            if (codeInput) codeInput.value = '';
            if (notice) notice.textContent = '';
            if (submitBtn) submitBtn.disabled = false;

            if (modal) {
                if (typeof modal.showModal === 'function') modal.showModal();
                else modal.setAttribute('open', '');
            }
        }

        function close2FADisableModal() {
            const modal = document.getElementById('tfa-disable-dialog');
            const passInput = document.getElementById('tfa-disable-password-input');
            const codeInput = document.getElementById('tfa-disable-code-input');
            const notice = document.getElementById('tfa-disable-notice');
            if (passInput) passInput.value = '';
            if (codeInput) codeInput.value = '';
            if (notice) notice.textContent = '';
            if (modal) {
                if (typeof modal.close === 'function') modal.close();
                else modal.removeAttribute('open');
            }
        }

        async function submit2FADisable(evt) {
            if (evt) evt.preventDefault();
            const passInput = document.getElementById('tfa-disable-password-input');
            const codeInput = document.getElementById('tfa-disable-code-input');
            const notice = document.getElementById('tfa-disable-notice');
            const submitBtn = document.getElementById('tfa-disable-confirm-btn');

            const password = passInput ? passInput.value : '';
            const token = codeInput ? codeInput.value.trim() : '';

            if (!password && !token) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = 'Please enter your password or 6-digit code.';
                }
                return;
            }

            if (submitBtn) submitBtn.disabled = true;
            if (notice) {
                notice.style.color = 'var(--muted)';
                notice.textContent = 'Disabling 2FA…';
            }

            try {
                const payload = {};
                if (token) payload.token = token;
                if (password) payload.password = password;

                const res = await fetch('/api/tfa/disable', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Failed to disable 2FA.');

                close2FADisableModal();
                const mainNotice = document.getElementById('tfa-notice');
                if (mainNotice) {
                    mainNotice.style.color = '#059669';
                    mainNotice.textContent = 'Two-Factor Authentication has been disabled.';
                }
                await load2FAStatus();
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Failed to disable 2FA.';
                }
            } finally {
                if (submitBtn) submitBtn.disabled = false;
            }
        }

        // --- Device Controls ---
        let wifiPasswordRevealed = false;
        let selectedWifiSsid = '';
        let deviceHotspotActive = false;

        async function loadDeviceSettings() {
            await Promise.allSettled([
                loadDeviceNetwork(),
                loadDeviceTunnelAccess(),
                loadDeviceLanguage(),
                loadDeviceAbout(),
                loadDevicePowerStatus(),
            ]);
        }

        let powerPollInterval = null;

        function startPowerPolling() {
            if (powerPollInterval) return;
            powerPollInterval = setInterval(async () => {
                const panel = document.getElementById('settings-device-panel');
                if (panel && !panel.hidden) {
                    await loadDevicePowerStatus();
                } else {
                    stopPowerPolling();
                }
            }, 3000);
        }

        function stopPowerPolling() {
            if (powerPollInterval) {
                clearInterval(powerPollInterval);
                powerPollInterval = null;
            }
        }

        async function loadDevicePowerStatus() {
            try {
                const res = await fetch('/api/power/status', { cache: 'no-store' });
                if (!res.ok) return;
                const data = await res.json();
                updatePowerUI(data);
            } catch (_) {}
        }

        function updatePowerUI(data) {
            const pill = document.getElementById('power-mode-status-pill');
            const toggle = document.getElementById('auto-sleep-toggle');
            const detail = document.getElementById('power-status-detail');
            const badge = document.getElementById('power-watt-badge');
            const sleepNowBtn = document.getElementById('power-sleep-now-btn');
            const wakeNowBtn = document.getElementById('power-wake-now-btn');

            const isEco = data.current_mode === 'eco_sleep';
            const autoSleepActive = Boolean(data.auto_sleep_enabled);

            if (toggle) {
                toggle.checked = autoSleepActive;
            }

            // Disable manual Sleep Now & Performance buttons when Auto-Eco Sleep is selected
            if (sleepNowBtn) {
                sleepNowBtn.disabled = autoSleepActive;
                sleepNowBtn.style.opacity = autoSleepActive ? '0.45' : '1';
                sleepNowBtn.style.cursor = autoSleepActive ? 'not-allowed' : 'pointer';
                sleepNowBtn.title = autoSleepActive ? 'Manual sleep disabled while Auto Eco-Sleep is active' : 'Put appliance into eco-sleep mode now';
            }
            if (wakeNowBtn) {
                wakeNowBtn.disabled = autoSleepActive;
                wakeNowBtn.style.opacity = autoSleepActive ? '0.45' : '1';
                wakeNowBtn.style.cursor = autoSleepActive ? 'not-allowed' : 'pointer';
                wakeNowBtn.title = autoSleepActive ? 'Manual performance disabled while Auto Eco-Sleep is active' : 'Switch appliance to performance mode now';
            }

            // Real-time AMD RAPL sensor power draw
            const liveWatt = (typeof data.real_time_power_draw_watts === 'number' && data.real_time_power_draw_watts > 0)
                ? `${data.real_time_power_draw_watts.toFixed(1)}W`
                : null;
            const drawLabel = liveWatt || (isEco ? '~5W' : '~25-45W');

            if (pill) {
                pill.className = `status-pill ${isEco ? 'standby' : 'online'}`;
                pill.textContent = isEco ? `◐ Eco-Sleep (${drawLabel})` : `● Performance (${drawLabel})`;
            }
            if (badge) {
                badge.textContent = liveWatt ? `⚡ Real-time: ${liveWatt}` : `Est. Draw: ${drawLabel}`;
            }
            if (detail) {
                if (isEco) {
                    detail.textContent = 'Appliance is sleeping in low-power state (~5W). Instant wake on user activity.';
                } else if (autoSleepActive) {
                    const idleMins = Math.floor((data.idle_seconds || 0) / 60);
                    const remMins = Math.ceil((data.time_until_sleep_seconds || 0) / 60);
                    detail.textContent = `Inactivity Timer: ${idleMins}m idle (Sleeps in ~${remMins}m)`;
                } else {
                    detail.textContent = 'Manual mode: Auto Eco-Sleep is disabled. Running continuously.';
                }
            }
        }

        async function setPowerTier(mode) {
            const notice = document.getElementById('device-eco-power-notice');
            if (notice) notice.textContent = `Switching appliance power mode to ${mode}…`;
            try {
                const res = await fetch('/api/power/state', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ requested_mode: mode })
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Power switch failed');
                if (notice) notice.textContent = mode === 'eco_sleep' ? 'Appliance entered Eco-Sleep Mode (~5W).' : 'Appliance awakened to Performance Mode.';
                await loadDevicePowerStatus();
            } catch (err) {
                if (notice) notice.textContent = err.message || 'Power mode switch failed.';
            }
        }

        async function loadDeviceNetwork() {
            const netNotice = document.getElementById('device-network-notice');
            try {
                const res = await fetch('/api/device/network', { cache: 'no-store' });
                if (!res.ok) throw new Error('Could not load network info');
                const data = await res.json();

                const netType = document.getElementById('device-net-type');
                if (netType) {
                    const isOnline = data.status === 'online' && data.connection_type !== 'Disconnected';
                    const icon = isOnline ? '● Connected' : '○ Offline';
                    netType.innerHTML = `<span class="status-pill ${isOnline ? 'online' : ''}">${icon}</span> ${data.connection_type || 'Disconnected'}`;
                }

                // Setup Hotspot Row
                const hotspotPill = document.getElementById('device-hotspot-pill');
                const hotspotSsidEl = document.getElementById('device-hotspot-ssid');
                const hotspotToggleBtn = document.getElementById('device-hotspot-toggle-btn');
                const isHotspotActive = Boolean(data.hotspot_active);
                deviceHotspotActive = isHotspotActive;
                if (hotspotPill) {
                    hotspotPill.className = `status-pill ${isHotspotActive ? 'online' : ''}`;
                    if (isHotspotActive && typeof data.hotspot_remaining_seconds === 'number' && data.hotspot_remaining_seconds > 0) {
                        const mins = Math.floor(data.hotspot_remaining_seconds / 60);
                        const secs = data.hotspot_remaining_seconds % 60;
                        const countdown = `${mins}m ${String(secs).padStart(2, '0')}s`;
                        hotspotPill.textContent = `● Broadcasting (${countdown})`;
                        if (data.hotspot_fallback_ssid && netNotice && !netNotice.textContent) {
                            netNotice.style.color = '#0284c7';
                            netNotice.textContent = `Setup hotspot active — reverts to "${data.hotspot_fallback_ssid}" in ${countdown} if unused.`;
                        }
                    } else {
                        hotspotPill.textContent = isHotspotActive ? '● Broadcasting' : '○ Standby';
                    }
                    if (hotspotSsidEl) {
                        hotspotSsidEl.textContent = data.hotspot_ssid || '--';
                    }
                    if (hotspotToggleBtn) {
                        hotspotToggleBtn.textContent = isHotspotActive ? 'Stop Hotspot' : 'Start Hotspot';
                    }
                }

                const ssidEl = document.getElementById('device-net-ssid');
                const discBtn = document.getElementById('device-wifi-disconnect-btn');
                if (ssidEl) {
                    if (data.connected_ssid) {
                        ssidEl.innerHTML = `<span style="color:#059669; margin-right:4px;">●</span>${data.connected_ssid}`;
                        if (discBtn) {
                            discBtn.style.display = 'inline-block';
                            discBtn.onclick = () => disconnectWifiNetwork(data.connected_ssid);
                        }
                    } else {
                        ssidEl.textContent = 'Not Connected';
                        if (discBtn) discBtn.style.display = 'none';
                    }
                }

                const ipAddr = document.getElementById('device-ip-addr');
                if (ipAddr) ipAddr.textContent = data.ip_address || '127.0.0.1';

                const gateway = document.getElementById('device-net-gateway');
                if (gateway) gateway.textContent = data.gateway || '--';

                const iface = document.getElementById('device-net-interface');
                if (iface) iface.textContent = data.interface || 'eth0';

                const macEl = document.getElementById('device-net-mac');
                if (macEl) macEl.textContent = data.mac_address || '--';
                if (data.hotspot_error && !data.hotspot_active && netNotice) {
                    netNotice.style.color = '#dc2626';
                    netNotice.textContent = `⚠ Hotspot failed: ${data.hotspot_error}`;
                }
            } catch (err) {
                const netType = document.getElementById('device-net-type');
                if (netType) netType.innerHTML = '<span class="status-pill">○ Unavailable</span> Status check failed';
                const ipAddr = document.getElementById('device-ip-addr');
                if (ipAddr && ipAddr.textContent.includes('Loading')) ipAddr.textContent = '--';
                if (netNotice) {
                    netNotice.style.color = '#dc2626';
                    netNotice.textContent = err.message || 'Could not load network.';
                }
            }
        }

        async function scanWifiNetworks() {
            const wifiList = document.getElementById('device-wifi-list');
            const scanBtn = document.getElementById('device-wifi-scan-btn');
            const netNotice = document.getElementById('device-network-notice');
            if (scanBtn) {
                scanBtn.disabled = true;
                scanBtn.textContent = 'Scanning…';
            }
            if (wifiList) {
                wifiList.innerHTML = '<div style="padding:10px; color:var(--muted); font-size:12px;">Scanning 2.4GHz, 5GHz & 6GHz wireless spectrum…</div>';
            }
            if (netNotice) netNotice.textContent = '';
            try {
                const res = await fetch('/api/device/network/scan', { method: 'POST' });
                const data = await res.json().catch(() => ({}));
                if (!res.ok) throw new Error(data.detail || data.message || `Wi-Fi scan failed (${res.status})`);
                const networks = data.networks || [];
                if (!wifiList) return;
                wifiList.replaceChildren();

                if (networks.length === 0) {
                    if (data.errors && data.errors.length > 0) {
                        const errMsg = `⚠️ ${data.message || 'No networks detected.'}`;
                        wifiList.innerHTML = `<div style="padding:10px; color:#dc2626; font-size:12px;">${errMsg}</div>`;
                        if (netNotice) {
                            netNotice.style.color = '#dc2626';
                            netNotice.textContent = errMsg;
                        }
                    } else {
                        const msg = data.message || 'No wireless networks detected. Appliance is operating via physical Ethernet (LAN).';
                        wifiList.innerHTML = `<div style="padding:10px; color:var(--muted); font-size:12px;">${msg}</div>`;
                    }
                    return;
                }

                if (data.errors && data.errors.length > 0 && netNotice) {
                    netNotice.style.color = '#f59e0b';
                    netNotice.textContent = `Scan Notice: ${data.errors.join('; ')}`;
                }

                for (const net of networks) {
                    const row = document.createElement('div');
                    row.className = 'device-wifi-item';
                    
                    const left = document.createElement('div');
                    left.style.display = 'flex';
                    left.style.alignItems = 'center';
                    left.style.gap = '8px';

                    const icon = document.createElement('span');
                    icon.textContent = '📶';
                    const name = document.createElement('strong');
                    name.textContent = net.ssid;

                    left.append(icon, name);
                    if (net.connected) {
                        const badge = document.createElement('span');
                        badge.className = 'status-pill online';
                        badge.style.fontSize = '10px';
                        badge.textContent = 'Connected';
                        left.append(badge);

                        const listDiscBtn = document.createElement('button');
                        listDiscBtn.type = 'button';
                        listDiscBtn.className = 'backup-btn-small backup-btn-delete';
                        listDiscBtn.style.padding = '2px 8px';
                        listDiscBtn.style.fontSize = '10px';
                        listDiscBtn.style.marginLeft = '6px';
                        listDiscBtn.textContent = 'Disconnect';
                        listDiscBtn.addEventListener('click', (e) => {
                            e.stopPropagation();
                            disconnectWifiNetwork(net.ssid);
                        });
                        left.append(listDiscBtn);
                    }

                    const right = document.createElement('div');
                    right.style.display = 'flex';
                    right.style.alignItems = 'center';
                    right.style.gap = '10px';
                    right.style.color = 'var(--muted)';
                    right.style.fontSize = '11px';

                    const sec = document.createElement('span');
                    sec.textContent = net.security || 'Open';
                    const sig = document.createElement('span');
                    sig.textContent = `${net.signal}%`;

                    right.append(sec, sig);
                    row.append(left, right);

                    row.addEventListener('click', () => {
                        if (net.connected) return;
                        selectedWifiSsid = net.ssid;
                        const ssidLabel = document.getElementById('device-wifi-selected-ssid');
                        if (ssidLabel) ssidLabel.textContent = net.ssid;
                        const connectBox = document.getElementById('device-wifi-connect-box');
                        if (connectBox) connectBox.hidden = false;
                        const passInput = document.getElementById('device-wifi-password');
                        if (passInput) {
                            passInput.value = '';
                            passInput.focus();
                        }
                    });

                    wifiList.append(row);
                }
            } catch (err) {
                if (wifiList) wifiList.innerHTML = `<div style="padding:10px; color:#dc2626; font-size:12px;">❌ ${err.message || 'Scan error'}</div>`;
                if (netNotice) {
                    netNotice.style.color = '#dc2626';
                    netNotice.textContent = `❌ ${err.message || 'Could not scan Wi-Fi.'}`;
                }
            } finally {
                if (scanBtn) {
                    scanBtn.disabled = false;
                    scanBtn.textContent = 'Scan Wi-Fi';
                }
            }
        }

        async function connectWifiNetwork() {
            const passInput = document.getElementById('device-wifi-password');
            const netNotice = document.getElementById('device-network-notice');
            const connectBtn = document.getElementById('device-wifi-connect-btn');
            const manualInput = document.getElementById('device-wifi-manual-ssid-input');
            let targetSsid = selectedWifiSsid;
            if (manualInput && manualInput.value.trim()) {
                targetSsid = manualInput.value.trim();
            }
            if (!targetSsid) return;

            const password = (passInput ? passInput.value : '').trim();
            if (connectBtn) connectBtn.disabled = true;
            if (netNotice) netNotice.textContent = `Connecting to ${targetSsid}…`;

            try {
                const res = await fetch('/api/device/network/connect', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ ssid: targetSsid, password })
                });
                const data = await res.json().catch(() => ({}));
                if (!res.ok) throw new Error(data.detail || data.message || `Connection failed (${res.status})`);

                if (netNotice) {
                    netNotice.style.color = '#15803d';
                    netNotice.textContent = `✓ ${data.message || `Connected to ${targetSsid}!`}`;
                }
                const connectBox = document.getElementById('device-wifi-connect-box');
                if (connectBox) connectBox.hidden = true;
                await loadDeviceNetwork();
                await scanWifiNetworks();
            } catch (err) {
                if (netNotice) {
                    netNotice.style.color = '#dc2626';
                    netNotice.textContent = `❌ ${err.message || 'Could not connect to Wi-Fi.'}`;
                }
            } finally {
                if (connectBtn) connectBtn.disabled = false;
            }
        }

        async function disconnectWifiNetwork(targetSsid) {
            const netNotice = document.getElementById('device-network-notice');
            const discBtn = document.getElementById('device-wifi-disconnect-btn');
            if (discBtn) discBtn.disabled = true;
            if (netNotice) {
                netNotice.style.color = '#0284c7';
                netNotice.textContent = `Disconnecting from ${targetSsid || 'Wi-Fi'}…`;
            }

            try {
                const res = await fetch('/api/device/network/disconnect', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ ssid: targetSsid || '' })
                });
                const data = await res.json().catch(() => ({}));
                if (!res.ok) throw new Error(data.detail || data.message || `Disconnect failed (${res.status})`);

                if (netNotice) {
                    netNotice.style.color = '#15803d';
                    netNotice.textContent = `✓ ${data.message || `Disconnected from ${targetSsid || 'Wi-Fi'}.`}`;
                }
                await loadDeviceNetwork();
                await scanWifiNetworks();
            } catch (err) {
                if (netNotice) {
                    netNotice.style.color = '#dc2626';
                    netNotice.textContent = `❌ ${err.message || 'Could not disconnect from Wi-Fi.'}`;
                }
            } finally {
                if (discBtn) discBtn.disabled = false;
            }
        }

        async function startSetupHotspot() {
            const netNotice = document.getElementById('device-network-notice');
            const toggleBtn = document.getElementById('device-hotspot-toggle-btn');
            if (toggleBtn) toggleBtn.disabled = true;
            if (netNotice) {
                netNotice.style.color = '#0284c7';
                netNotice.textContent = 'Activating setup hotspot…';
            }
            try {
                const res = await fetch('/api/device/network/hotspot/start', { method: 'POST' });
                const data = await res.json().catch(() => ({}));
                if (!res.ok) throw new Error(data.detail || data.message || `Could not start hotspot (${res.status})`);
                deviceHotspotActive = true;
                if (netNotice) {
                    netNotice.style.color = '#15803d';
                    netNotice.textContent = `✓ ${data.message || 'Setup hotspot active.'}`;
                }
                await loadDeviceNetwork();
            } catch (err) {
                if (netNotice) {
                    netNotice.style.color = '#dc2626';
                    netNotice.textContent = `❌ ${err.message || 'Could not start hotspot.'}`;
                }
            } finally {
                if (toggleBtn) toggleBtn.disabled = false;
            }
        }

        async function stopSetupHotspot() {
            const netNotice = document.getElementById('device-network-notice');
            const toggleBtn = document.getElementById('device-hotspot-toggle-btn');
            if (toggleBtn) toggleBtn.disabled = true;
            if (netNotice) {
                netNotice.style.color = '#0284c7';
                netNotice.textContent = 'Stopping setup hotspot…';
            }
            try {
                const res = await fetch('/api/device/network/hotspot/stop', { method: 'POST' });
                const data = await res.json().catch(() => ({}));
                if (!res.ok) throw new Error(data.detail || data.message || `Could not stop hotspot (${res.status})`);
                deviceHotspotActive = false;
                if (netNotice) {
                    netNotice.style.color = '#15803d';
                    netNotice.textContent = `✓ ${data.message || 'Setup hotspot stopped.'}`;
                }
                await loadDeviceNetwork();
            } catch (err) {
                if (netNotice) {
                    netNotice.style.color = '#dc2626';
                    netNotice.textContent = `❌ ${err.message || 'Could not stop hotspot.'}`;
                }
            } finally {
                if (toggleBtn) toggleBtn.disabled = false;
            }
        }

        const TRANSLATIONS = {
            en: {
                nav_files: "File Manager",
                nav_chat: "Chat",
                nav_hub: "App Hub",
                nav_photos: "Photos",
                nav_settings: "Settings",
                recent_chats: "Recent chats",
                logout: "Log out",
                settings_title: "Settings",
                settings_desc: "Appliance preferences, compute sharing, backup, device controls, and connection parameters.",
                tab_device: "Device",
                tab_users: "Users",
                tab_general: "General",
                tab_compute: "Compute Share",
                tab_backup: "Backup & Restore",
                tab_network: "Network & Routing",
                tab_internet: "Internet access",
                tab_frontier: "Frontier models",
                tab_connection: "Connect apps",
                tab_environment: "Environment",
                users_list_title: "User Accounts",
                users_list_desc: "Manage local user profiles with sovereign access and isolated storage.",
                btn_refresh_users: "Refresh Users",
                users_add_title: "Add User Account",
                users_add_desc: "Create a new local OS user profile with isolated home directory.",
                btn_create_user: "Create User",
                power_title: "Power & System Control",
                power_desc: "Safely shut down or reboot your sovereign Perfient appliance.",
                btn_restart: "Restart Box",
                btn_poweroff: "Power Off",
                net_title: "Network & Connectivity",
                net_desc: "Current connection details and available local Wi-Fi networks.",
                btn_scan_wifi: "Scan Wi-Fi",
                btn_reset_wifi: "Reset Wi-Fi",
                net_connection: "Connection",
                net_ip: "IP Address",
                net_gateway: "Gateway",
                        net_interface: "Interface",
                net_mac: "MAC Address",
                net_ssid: "Wi-Fi SSID",
                net_join_other: "Join other network…",
                net_available: "Available Networks",
                lang_title: "Language & Region",
                lang_desc: "Select your preferred display language for the appliance.",
                about_title: "About Perfient Box",
                about_desc: "Hardware specs, sovereign firmware build, and update channels.",
                btn_check_updates: "Check for updates",
                about_model: "Appliance Model",
                about_os: "Operating System",
                about_kernel: "Kernel / Architecture",
                about_cpu: "Processor",
                about_ram: "Memory (RAM)",
                about_storage: "NVMe SSD Storage",
                about_uptime: "System Uptime",
                about_nodeid: "Node Identity",
                btn_save_settings: "Save settings",
                lang_notice_prefix: "Language set to ",
            },
            de: {
                nav_files: "Dateimanager",
                nav_chat: "Chat",
                nav_hub: "App Hub",
                nav_photos: "Fotos",
                nav_settings: "Einstellungen",
                recent_chats: "Letzte Chats",
                logout: "Abmelden",
                settings_title: "Einstellungen",
                settings_desc: "Geräteeinstellungen, Rechenleistung teilen, Datensicherung und Verbindungsparameter.",
                tab_device: "Gerät",
                tab_users: "Benutzer",
                tab_general: "Allgemein",
                tab_compute: "Rechenleistung teilen",
                tab_backup: "Sichern & Wiederherstellen",
                tab_network: "Netzwerk & Routing",
                tab_internet: "Internetzugang",
                tab_frontier: "Frontier-Modelle",
                tab_connection: "Apps verbinden",
                tab_environment: "Umgebung",
                users_list_title: "Benutzerkonten",
                users_list_desc: "Lokale Benutzerprofile mit sicherem Zugriff und isoliertem Speicher verwalten.",
                btn_refresh_users: "Benutzer aktualisieren",
                users_add_title: "Benutzerkonto hinzufügen",
                users_add_desc: "Neues lokales OS-Benutzerprofil mit isoliertem Home-Verzeichnis erstellen.",
                btn_create_user: "Benutzer erstellen",
                power_title: "Energie & Systemsteuerung",
                power_desc: "Ihre souveräne Perfient Box sicher herunterfahren oder neu starten.",
                btn_restart: "Box neustarten",
                btn_poweroff: "Ausschalten",
                net_title: "Netzwerk & Konnektivität",
                net_desc: "Aktuelle Verbindungsdetails und verfügbare lokale WLAN-Netzwerke.",
                btn_scan_wifi: "WLAN scannen",
                btn_reset_wifi: "WLAN zurücksetzen",
                net_connection: "Verbindung",
                net_ip: "IP-Adresse",
                net_gateway: "Gateway",
                net_interface: "Schnittstelle",
                net_mac: "MAC-Adresse",
                net_ssid: "WLAN-SSID",
                net_join_other: "Anderem Netzwerk beitreten…",
                net_available: "Verfügbare Netzwerke",
                lang_title: "Sprache & Region",
                lang_desc: "Wählen Sie Ihre bevorzugte Anzeigesprache für das Gerät.",
                about_title: "Über Perfient Box",
                about_desc: "Hardware-Spezifikationen, souveräne Firmware und Update-Kanäle.",
                btn_check_updates: "Nach Updates suchen",
                about_model: "Gerätemodell",
                about_os: "Betriebssystem",
                about_kernel: "Kernel / Architektur",
                about_cpu: "Prozessor",
                about_ram: "Arbeitsspeicher (RAM)",
                about_storage: "NVMe SSD-Speicher",
                about_uptime: "Systemlaufzeit",
                about_nodeid: "Knoten-Identität",
                btn_save_settings: "Einstellungen speichern",
                lang_notice_prefix: "Sprache eingestellt auf ",
            },
            fr: {
                nav_files: "Fichiers",
                nav_chat: "Chat",
                nav_hub: "App Hub",
                nav_photos: "Photos",
                nav_settings: "Paramètres",
                recent_chats: "Discussions récentes",
                logout: "Déconnexion",
                settings_title: "Paramètres",
                settings_desc: "Préférences de l'appareil, partage de calcul, sauvegarde et paramètres de connexion.",
                tab_device: "Appareil",
                tab_users: "Utilisateurs",
                tab_general: "Général",
                tab_compute: "Partage de calcul",
                tab_backup: "Sauvegarde & Restauration",
                tab_network: "Réseau & Routage",
                tab_internet: "Accès Internet",
                tab_frontier: "Modèles Frontier",
                tab_connection: "Connecter des apps",
                tab_environment: "Environnement",
                users_list_title: "Comptes d'utilisateurs",
                users_list_desc: "Gérer les profils utilisateurs avec un accès souverain et un stockage isolé.",
                btn_refresh_users: "Actualiser les utilisateurs",
                users_add_title: "Ajouter un compte",
                users_add_desc: "Créer un nouveau profil OS local avec répertoire personnel isolé.",
                btn_create_user: "Créer un utilisateur",
                power_title: "Alimentation & Système",
                power_desc: "Éteignez ou redémarrez votre appareil souverain Perfient en toute sécurité.",
                btn_restart: "Redémarrer la box",
                btn_poweroff: "Éteindre",
                net_title: "Réseau & Connectivité",
                net_desc: "Détails de connexion actuels et réseaux Wi-Fi locaux disponibles.",
                btn_scan_wifi: "Scanner le Wi-Fi",
                btn_reset_wifi: "Réinitialiser le Wi-Fi",
                net_connection: "Connexion",
                net_ip: "Adresse IP",
                net_gateway: "Passerelle",
                net_interface: "Interface",
                net_mac: "Adresse MAC",
                net_ssid: "SSID Wi-Fi",
                net_join_other: "Rejoindre un autre réseau…",
                net_available: "Réseaux disponibles",
                lang_title: "Langue & Région",
                lang_desc: "Sélectionnez votre langue d'affichage pour l'appareil.",
                about_title: "À propos de Perfient Box",
                about_desc: "Caractéristiques matérielles, version du micrologiciel souverain et canaux de mise à jour.",
                btn_check_updates: "Vérifier les mises à jour",
                about_model: "Modèle de l'appareil",
                about_os: "Système d'exploitation",
                about_kernel: "Noyau / Architecture",
                about_cpu: "Processeur",
                about_ram: "Mémoire (RAM)",
                about_storage: "Stockage SSD NVMe",
                about_uptime: "Temps de fonctionnement",
                about_nodeid: "Identité du nœud",
                btn_save_settings: "Enregistrer les paramètres",
                lang_notice_prefix: "Langue définie sur ",
            },
            es: {
                nav_files: "Archivos",
                nav_chat: "Chat",
                nav_hub: "App Hub",
                nav_photos: "Fotos",
                nav_settings: "Configuración",
                recent_chats: "Chats recientes",
                logout: "Cerrar sesión",
                settings_title: "Configuración",
                settings_desc: "Preferencias del dispositivo, compartir cómputo, copias de seguridad y parámetros de conexión.",
                tab_device: "Dispositivo",
                tab_users: "Usuarios",
                tab_general: "General",
                tab_compute: "Compartir cómputo",
                tab_backup: "Copia y restauración",
                tab_network: "Red y Enrutamiento",
                tab_internet: "Acceso a internet",
                tab_frontier: "Modelos Frontier",
                tab_connection: "Conectar apps",
                tab_environment: "Entorno",
                users_list_title: "Cuentas de usuario",
                users_list_desc: "Administrar perfiles de usuario locales con acceso soberano y almacenamiento aislado.",
                btn_refresh_users: "Actualizar usuarios",
                users_add_title: "Agregar cuenta",
                users_add_desc: "Crear un nuevo perfil de usuario de SO local con directorio de inicio aislado.",
                btn_create_user: "Crear usuario",
                power_title: "Control de energía y sistema",
                power_desc: "Apague o reinicie de forma segura su dispositivo soberano Perfient.",
                btn_restart: "Reiniciar box",
                btn_poweroff: "Apagar",
                net_title: "Red y conectividad",
                net_desc: "Detalles de la conexión actual y redes Wi-Fi locales disponibles.",
                btn_scan_wifi: "Escanear Wi-Fi",
                btn_reset_wifi: "Restablecer Wi-Fi",
                net_connection: "Conexión",
                net_ip: "Dirección IP",
                net_gateway: "Puerta de enlace",
                net_interface: "Interfaz",
                net_mac: "Dirección MAC",
                net_ssid: "SSID Wi-Fi",
                net_join_other: "Unirse a otra red…",
                net_available: "Redes disponibles",
                lang_title: "Idioma y región",
                lang_desc: "Seleccione el idioma de visualización del dispositivo.",
                about_title: "Acerca de Perfient Box",
                about_desc: "Especificaciones de hardware, firmware soberano y canales de actualización.",
                btn_check_updates: "Buscar actualizaciones",
                about_model: "Modelo del dispositivo",
                about_os: "Sistema operativo",
                about_kernel: "Núcleo / Arquitectura",
                about_cpu: "Procesador",
                about_ram: "Memoria (RAM)",
                about_storage: "Almacenamiento SSD NVMe",
                about_uptime: "Tiempo de actividad",
                about_nodeid: "Identidad del nodo",
                btn_save_settings: "Guardar configuración",
                lang_notice_prefix: "Idioma configurado en ",
            },
            it: {
                nav_files: "Gestione file",
                nav_chat: "Chat",
                nav_hub: "App Hub",
                nav_photos: "Foto",
                nav_settings: "Impostazioni",
                recent_chats: "Chat recenti",
                logout: "Disconnetti",
                settings_title: "Impostazioni",
                settings_desc: "Preferenze dispositivo, condivisione calcolo, backup e parametri di connessione.",
                tab_device: "Dispositivo",
                tab_users: "Utenti",
                tab_general: "Generale",
                tab_compute: "Condivisione calcolo",
                tab_backup: "Backup e ripristino",
                tab_network: "Rete e Routing",
                tab_internet: "Accesso a Internet",
                tab_frontier: "Modelli Frontier",
                tab_connection: "Connetti app",
                tab_environment: "Ambiente",
                users_list_title: "Account utente",
                users_list_desc: "Gestisci i profili utente locali con accesso sovrano e spazio isolato.",
                btn_refresh_users: "Aggiorna utenti",
                users_add_title: "Aggiungi account",
                users_add_desc: "Crea un nuovo profilo utente OS locale con directory home isolata.",
                btn_create_user: "Crea utente",
                power_title: "Alimentazione e sistema",
                power_desc: "Spegni o riavvia in sicurezza il tuo dispositivo sovrano Perfient.",
                btn_restart: "Riavvia box",
                btn_poweroff: "Spegni",
                net_title: "Rete e connettività",
                net_desc: "Dettagli connessione attiva e reti Wi-Fi locali disponibili.",
                btn_scan_wifi: "Scansiona Wi-Fi",
                btn_reset_wifi: "Ripristina Wi-Fi",
                net_connection: "Connessione",
                net_ip: "Indirizzo IP",
                net_gateway: "Gateway",
                net_interface: "Interfaccia",
                net_mac: "Indirizzo MAC",
                net_ssid: "SSID Wi-Fi",
                net_join_other: "Unisciti a un'altra rete…",
                net_available: "Reti disponibili",
                lang_title: "Lingua e regione",
                lang_desc: "Seleziona la lingua di visualizzazione del dispositivo.",
                about_title: "Informazioni su Perfient Box",
                about_desc: "Specifiche hardware, firmware sovrano e canali di aggiornamento.",
                btn_check_updates: "Controlla aggiornamenti",
                about_model: "Modello dispositivo",
                about_os: "Sistema operativo",
                about_kernel: "Kernel / Architettura",
                about_cpu: "Processore",
                about_ram: "Memoria (RAM)",
                about_storage: "Spazio SSD NVMe",
                about_uptime: "Tempo di attività",
                about_nodeid: "Identità del nodo",
                btn_save_settings: "Salva impostazioni",
                lang_notice_prefix: "Lingua impostata su ",
            },
            nl: {
                nav_files: "Bestandsbeheer",
                nav_chat: "Chat",
                nav_hub: "App Hub",
                nav_photos: "Foto's",
                nav_settings: "Instellingen",
                recent_chats: "Recente chats",
                logout: "Uitloggen",
                settings_title: "Instellingen",
                settings_desc: "Apparaatvoorkeuren, rekenkracht delen, back-up en verbindingsparameters.",
                tab_device: "Apparaat",
                tab_users: "Gebruikers",
                tab_general: "Algemeen",
                tab_compute: "Rekenkracht delen",
                tab_backup: "Back-up & Herstel",
                tab_network: "Netwerk & Routering",
                tab_internet: "Internettoegang",
                tab_frontier: "Frontier-modellen",
                tab_connection: "Apps verbinden",
                tab_environment: "Omgeving",
                users_list_title: "Gebruikersaccounts",
                users_list_desc: "Beheer lokale gebruikersprofielen met soevereine toegang en geïsoleerde opslag.",
                btn_refresh_users: "Gebruikers vernieuwen",
                users_add_title: "Gebruikersaccount toevoegen",
                users_add_desc: "Maak een nieuw lokaal OS-gebruikersprofiel met geïsoleerde homemap.",
                btn_create_user: "Gebruiker aanmaken",
                power_title: "Stroom & Systeembeheer",
                power_desc: "Schakel uw soevereine Perfient-apparaat veilig uit of start het opnieuw op.",
                btn_restart: "Box herstarten",
                btn_poweroff: "Uitschakelen",
                net_title: "Netwerk & Connectiviteit",
                net_desc: "Huidige verbindingsdetails en beschikbare lokale wifi-netwerken.",
                btn_scan_wifi: "Wifi scannen",
                btn_reset_wifi: "Wifi resetten",
                net_connection: "Verbinding",
                net_ip: "IP-adres",
                net_gateway: "Gateway",
                net_interface: "Interface",
                net_mac: "MAC-adres",
                net_ssid: "Wifi-SSID",
                net_join_other: "Verbinden met ander netwerk…",
                net_available: "Beschikbare netwerken",
                lang_title: "Taal & Regio",
                lang_desc: "Selecteer uw voorkeurstaal voor het apparaat.",
                about_title: "Over Perfient Box",
                about_desc: "Hardwarespecificaties, soevereine firmware en updatekanalen.",
                btn_check_updates: "Controleren op updates",
                about_model: "Apparaatmodel",
                about_os: "Besturingssysteem",
                about_kernel: "Kernel / Architectuur",
                about_cpu: "Processor",
                about_ram: "Werkgeheugen (RAM)",
                about_storage: "NVMe SSD-opslag",
                about_uptime: "Systeembeschikbaarheid",
                about_nodeid: "Node-identiteit",
                btn_save_settings: "Instellingen opslaan",
                lang_notice_prefix: "Taal ingesteld op ",
            }
        };

        function applyLanguage(lang) {
            const t = TRANSLATIONS[lang] || TRANSLATIONS.en;
            document.documentElement.lang = lang;
            localStorage.setItem('perfient_language', lang);

            const setText = (selector, text) => {
                const el = typeof selector === 'string' ? document.querySelector(selector) : selector;
                if (el && text) el.textContent = text;
            };

            // Sidebar labels
            setText('#file-manager-btn .nav-label', t.nav_files);
            setText('#chat-btn .nav-label', t.nav_chat);
            setText('#app-hub-btn .nav-label', t.nav_hub);
            setText('#photos-btn .nav-label', t.nav_photos);
            setText('#settings-btn .nav-label', t.nav_settings);
            setText('.history-heading > span', t.recent_chats);
            setText('.logout-label', t.logout);

            // Settings Header & Tabs
            setText('.settings-heading h1', t.settings_title);
            setText('.settings-heading p', t.settings_desc);
            setText('#settings-device-tab', t.tab_device);
            setText('#settings-users-tab', t.tab_users);
            setText('#settings-general-tab', t.tab_general);
            setText('#settings-compute-tab', t.tab_compute);
            setText('#settings-backup-tab', t.tab_backup);
            setText('#settings-network-tab', t.tab_network);
            setText('#settings-internet-tab', t.tab_internet);
            setText('#settings-frontier-tab', t.tab_frontier);
            setText('#settings-connection-tab', t.tab_connection);
            setText('#settings-environment-tab', t.tab_environment);

            // Users Cards
            setText('#users-list-title', t.users_list_title);
            setText('#users-list-desc', t.users_list_desc);
            setText('#users-refresh-btn', t.btn_refresh_users);
            setText('#users-add-title', t.users_add_title);
            setText('#users-add-desc', t.users_add_desc);
            setText('#users-create-btn', t.btn_create_user);

            // Device Cards
            setText('#device-power-title', t.power_title);
            setText('#device-power-desc', t.power_desc);
            setText('#device-restart-btn span', t.btn_restart);
            setText('#device-poweroff-btn span', t.btn_poweroff);

            setText('#device-net-title', t.net_title);
            setText('#device-net-desc', t.net_desc);
            setText('#device-wifi-scan-btn', t.btn_scan_wifi);
            setText('#device-wifi-reset-btn', t.btn_reset_wifi || 'Reset Wi-Fi');
            setText('.net-lbl-conn', t.net_connection);
            setText('.net-lbl-ssid', t.net_ssid);
            setText('#device-wifi-manual-btn', t.net_join_other);
            setText('.net-lbl-ip', t.net_ip);
            setText('.net-lbl-gw', t.net_gateway);
            setText('.net-lbl-iface', t.net_interface);
            setText('.net-lbl-mac', t.net_mac);
            setText('.net-lbl-ip', t.net_ip);
            setText('.net-lbl-gw', t.net_gateway);
            setText('.net-lbl-iface', t.net_interface);
            setText('.net-lbl-mac', t.net_mac);
            setText('#device-wifi-heading', t.net_available);

            setText('#device-lang-title', t.lang_title);
            setText('#device-lang-desc', t.lang_desc);

            setText('#device-about-title', t.about_title);
            setText('#device-about-desc', t.about_desc);
            setText('#device-check-updates-btn', t.btn_check_updates);

            // About Item Spans
            const aboutSpans = document.querySelectorAll('.device-about-item span');
            if (aboutSpans.length >= 8) {
                setText(aboutSpans[0], t.about_model);
                setText(aboutSpans[1], t.about_os);
                setText(aboutSpans[2], t.about_kernel);
                setText(aboutSpans[3], t.about_cpu);
                setText(aboutSpans[4], t.about_ram);
                setText(aboutSpans[5], t.about_storage);
                setText(aboutSpans[6], t.about_uptime);
                setText(aboutSpans[7], t.about_nodeid);
            }

            setText('#save-settings', t.btn_save_settings);

            const langSelect = document.getElementById('device-language-select');
            if (langSelect && langSelect.value !== lang) {
                langSelect.value = lang;
            }
        }
        window.applyLanguage = applyLanguage;

        // Auto-apply saved language immediately
        const savedLang = localStorage.getItem('perfient_language');
        if (savedLang) {
            applyLanguage(savedLang);
        }

        async function loadDeviceLanguage() {
            const localLang = localStorage.getItem('perfient_language');
            if (localLang) applyLanguage(localLang);
            try {
                const res = await fetch('/api/device/language', { cache: 'no-store' });
                if (!res.ok) return;
                const data = await res.json();
                if (data.language) {
                    applyLanguage(data.language);
                }
            } catch (_) {}
        }

        async function saveDeviceLanguage(newLang) {
            applyLanguage(newLang);
            const langNotice = document.getElementById('device-language-notice');
            const t = TRANSLATIONS[newLang] || TRANSLATIONS.en;
            if (langNotice) langNotice.textContent = (t.lang_notice_prefix || 'Language set to ') + newLang.toUpperCase() + '.';
            try {
                const res = await fetch('/api/device/language', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ language: newLang })
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Could not update language');
                if (langNotice) langNotice.textContent = `${t.lang_notice_prefix || 'Language set to '}${data.language_name}.`;
            } catch (err) {
                if (langNotice) langNotice.textContent = err.message || 'Language update failed.';
            }
        }

        async function loadDeviceAbout() {
            try {
                const res = await fetch('/api/device/about', { cache: 'no-store' });
                if (!res.ok) return;
                const data = await res.json();

                const elModel = document.getElementById('device-about-model');
                if (elModel) elModel.textContent = data.model || 'Perfient Box';

                const elOs = document.getElementById('device-about-os');
                if (elOs) elOs.textContent = `${data.os_name} ${data.os_version}`;

                const elKernel = document.getElementById('device-about-kernel');
                if (elKernel) elKernel.textContent = `${data.kernel} (${data.architecture})`;

                const elCpu = document.getElementById('device-about-cpu');
                if (elCpu) elCpu.textContent = `${data.processor} (${data.cpu_cores} cores)`;

                const elRam = document.getElementById('device-about-ram');
                if (elRam && data.ram) elRam.textContent = `${data.ram.total_gb} GB (${data.ram.used_gb} GB used)`;

                const elStorage = document.getElementById('device-about-storage');
                if (elStorage && data.storage) elStorage.textContent = `${data.storage.total_gb} GB (${data.storage.free_gb} GB free)`;

                const elUptime = document.getElementById('device-about-uptime');
                if (elUptime) elUptime.textContent = data.uptime || '--';

                const elNodeId = document.getElementById('device-about-nodeid');
                if (elNodeId) elNodeId.textContent = data.node_id || '--';

                const elVer = document.getElementById('device-about-version');
                if (elVer) elVer.textContent = `v${data.perfient_version || '1.0.0'}`;

                if (data.update_status) {
                    applyUpdateStatusData(data.update_status);
                }
            } catch (_) {}
        }

        function applyUpdateStatusData(status) {
            if (!status) return;
            const elBadge = document.getElementById('device-update-badge');
            const msg = document.getElementById('device-update-msg');
            const checkedAt = document.getElementById('device-update-checked-at');
            const actionBtn = document.getElementById('device-update-action-btn');
            const globalBanner = document.getElementById('global-update-banner');
            const globalBannerText = document.getElementById('global-update-banner-text');
            const globalBannerLink = document.getElementById('global-update-banner-link');

            if (checkedAt && status.checked_at) {
                checkedAt.textContent = `Checked ${status.checked_at}`;
            }

            if (status.status === 'update_failed' || status.update_error) {
                if (elBadge) {
                    elBadge.className = 'status-pill warning';
                    elBadge.style.background = 'rgba(239, 68, 68, 0.15)';
                    elBadge.style.color = '#ef4444';
                    elBadge.style.border = '1px solid rgba(239, 68, 68, 0.3)';
                    elBadge.textContent = `● Update Failed (Rolled Back)`;
                }
                if (msg) {
                    msg.innerHTML = `⚠️ <span style="color: #ef4444; font-weight: 600;">Update was interrupted or failed:</span> ${status.update_error || 'Installation error'}. <span style="color: var(--text-main); font-weight: 500;">Continuing safely on current version (v${status.current_version}).</span> <button type="button" id="dismiss-update-err-btn" style="background: none; border: none; color: var(--text-dim); text-decoration: underline; cursor: pointer; font-size: 11px; margin-left: 6px;">Dismiss</button>`;
                    const dismissBtn = document.getElementById('dismiss-update-err-btn');
                    if (dismissBtn) {
                        dismissBtn.onclick = async () => {
                            await fetch('/api/device/dismiss-update-error', { method: 'POST' });
                            loadDeviceAbout();
                        };
                    }
                }
                if (actionBtn) {
                    actionBtn.classList.remove('hidden');
                    actionBtn.textContent = `Retry Update to v${status.latest_version} →`;
                    actionBtn.onclick = async (e) => {
                        if (status.target_platform === 'box') {
                            e.preventDefault();
                            if (!confirm(`Retry installing Perfient Box firmware update v${status.latest_version}?\n\nThe box will attempt to download and deploy the containerized microservices again.`)) {
                                return;
                            }
                            actionBtn.style.pointerEvents = 'none';
                            actionBtn.textContent = 'Retrying update…';
                            try {
                                const res = await fetch('/api/device/apply-update', { method: 'POST' });
                                const data = await res.json();
                                alert(data.message || 'Update re-initiated. Services will reload shortly.');
                                let checks = 0;
                                const checkInterval = setInterval(async () => {
                                    checks++;
                                    try {
                                        const ping = await fetch('/api/auth/status', { cache: 'no-store' });
                                        if (ping.ok && checks > 4) {
                                            clearInterval(checkInterval);
                                            window.location.reload();
                                        }
                                    } catch (_) {}
                                    if (checks > 60) clearInterval(checkInterval);
                                }, 3000);
                            } catch (err) {
                                alert('Could not retry update: ' + err.message);
                                actionBtn.style.pointerEvents = 'auto';
                            }
                        }
                    };
                }
                if (globalBanner && !sessionStorage.getItem('dismiss_update_banner')) {
                    globalBanner.classList.remove('hidden');
                    globalBanner.style.background = 'linear-gradient(90deg, #dc2626, #b91c1c)';
                    if (globalBannerText) {
                        globalBannerText.textContent = `⚠️ Update to v${status.last_attempted_version || status.latest_version} failed (${status.update_error}). System safely restored to v${status.current_version}.`;
                    }
                    if (globalBannerLink) {
                        globalBannerLink.textContent = 'Retry Update →';
                        globalBannerLink.onclick = (e) => {
                            e.preventDefault();
                            if (actionBtn) actionBtn.click();
                        };
                    }
                }
                return;
            }

            if (!status.is_up_to_date) {
                if (elBadge) {
                    elBadge.className = 'status-pill warning';
                    elBadge.textContent = `● Update Available (v${status.latest_version})`;
                }
                if (msg) {
                    msg.textContent = status.message || `A new version (v${status.latest_version}) is available.`;
                }
                if (actionBtn) {
                    actionBtn.classList.remove('hidden');
                    actionBtn.href = status.download_url || 'https://perfient.com/#download';
                    actionBtn.textContent = status.target_platform === 'box' 
                        ? `Install Update v${status.latest_version} →` 
                        : `Update to v${status.latest_version} →`;
                    
                    actionBtn.onclick = async (e) => {
                        if (status.target_platform === 'box') {
                            e.preventDefault();
                            if (!confirm(`Install Perfient Box firmware update v${status.latest_version}?\n\nThe box will automatically update containers and reload services in ~60 seconds.`)) {
                                return;
                            }
                            actionBtn.style.pointerEvents = 'none';
                            actionBtn.textContent = 'Installing update…';
                            try {
                                const res = await fetch('/api/device/apply-update', { method: 'POST' });
                                const data = await res.json();
                                alert(data.message || 'Update initiated. Services will reload shortly.');
                                let checks = 0;
                                const checkInterval = setInterval(async () => {
                                    checks++;
                                    try {
                                        const ping = await fetch('/api/auth/status', { cache: 'no-store' });
                                        if (ping.ok && checks > 4) {
                                            clearInterval(checkInterval);
                                            window.location.reload();
                                        }
                                    } catch (_) {}
                                    if (checks > 60) clearInterval(checkInterval);
                                }, 3000);
                            } catch (err) {
                                alert('Could not start update: ' + err.message);
                                actionBtn.style.pointerEvents = 'auto';
                            }
                        }
                    };
                }
                if (globalBanner && !sessionStorage.getItem('dismiss_update_banner')) {
                    globalBanner.classList.remove('hidden');
                    if (globalBannerText) {
                        globalBannerText.textContent = `A new version of Perfient (v${status.latest_version}) is available!`;
                    }
                    if (globalBannerLink) {
                        globalBannerLink.href = status.download_url || 'https://perfient.com/#download';
                    }
                }
            } else {
                if (elBadge) {
                    elBadge.className = 'status-pill online';
                    elBadge.textContent = '● Up to date';
                }
                if (msg) {
                    msg.textContent = status.message || 'Your system is running the latest sovereign release.';
                }
                if (actionBtn) {
                    actionBtn.classList.add('hidden');
                }
            }
        }

        async function checkForUpdates() {
            const notice = document.getElementById('device-update-notice');
            const btn = document.getElementById('device-check-updates-btn');
            if (btn) btn.disabled = true;
            if (notice) notice.textContent = 'Checking perfient.com for newer releases…';

            try {
                const res = await fetch('/api/device/check-updates', { method: 'POST' });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Update check failed');

                applyUpdateStatusData(data);
                if (notice) {
                    notice.textContent = data.is_up_to_date 
                        ? 'Your system is running the latest sovereign release.' 
                        : `New version available: v${data.latest_version}. Click Update Now to download.`;
                }
            } catch (err) {
                if (notice) notice.textContent = err.message || 'Could not verify updates.';
            } finally {
                if (btn) btn.disabled = false;
            }
        }

        const globalBannerClose = document.getElementById('global-update-banner-close');
        if (globalBannerClose) {
            globalBannerClose.addEventListener('click', () => {
                const b = document.getElementById('global-update-banner');
                if (b) b.classList.add('hidden');
                sessionStorage.setItem('dismiss_update_banner', '1');
            });
        }

        async function triggerDeviceRestart() {
            const notice = document.getElementById('device-power-notice');
            if (!confirm('Are you sure you want to restart Perfient Box?\n\nThe box will reboot and be temporarily unavailable.')) {
                return;
            }
            if (notice) notice.textContent = 'Initiating box restart…';
            try {
                const res = await fetch('/api/device/restart', { method: 'POST' });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Reboot request failed');
                alert(data.message || 'Perfient Box is restarting.');
                if (notice) notice.textContent = data.message;
            } catch (err) {
                if (notice) notice.textContent = err.message || 'Reboot command failed.';
            }
        }

        async function triggerDevicePowerOff() {
            const notice = document.getElementById('device-power-notice');
            if (!confirm('Are you sure you want to shut down Perfient Box?\n\nThe box will power down completely. (To turn it back on later, press the physical power switch on the appliance.)')) {
                return;
            }
            if (notice) notice.textContent = 'Initiating remote box shutdown…';
            try {
                const res = await fetch('/api/device/poweroff', { method: 'POST' });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Shutdown request failed');
                alert(data.message || 'Perfient Box is shutting down.');
                if (notice) notice.textContent = data.message;
            } catch (err) {
                if (notice) notice.textContent = err.message || 'Shutdown command failed.';
            }
        }

        function openFactoryResetModal() {
            const modal = document.getElementById('factory-reset-modal');
            const notice = document.getElementById('factory-reset-notice');
            if (notice) notice.textContent = '';
            if (modal) {
                if (typeof modal.showModal === 'function') {
                    modal.showModal();
                } else {
                    modal.setAttribute('open', '');
                }
            }
        }

        function closeFactoryResetModal() {
            const modal = document.getElementById('factory-reset-modal');
            const notice = document.getElementById('factory-reset-notice');
            if (notice) notice.textContent = '';
            const confirmBtn = document.getElementById('factory-reset-confirm-btn');
            if (confirmBtn) confirmBtn.disabled = false;
            if (modal) {
                if (typeof modal.close === 'function') {
                    modal.close();
                } else {
                    modal.removeAttribute('open');
                }
            }
        }

        async function triggerFactoryReset() {
            const notice = document.getElementById('factory-reset-notice');
            const confirmBtn = document.getElementById('factory-reset-confirm-btn');
            const cancelBtn = document.getElementById('factory-reset-cancel-btn');
            if (confirmBtn) {
                confirmBtn.disabled = true;
                confirmBtn.textContent = 'Resetting Box…';
            }
            if (cancelBtn) cancelBtn.disabled = true;
            if (notice) {
                notice.style.color = '#dc2626';
                notice.textContent = 'Performing factory reset. Clearing all data, credentials and stopping cloud tunnel…';
            }
            try {
                const res = await fetch('/api/device/factory-reset', { method: 'POST' });
                const contentType = res.headers.get('content-type') || '';
                let data = null;
                if (contentType.includes('application/json')) {
                    try {
                        data = await res.json();
                    } catch (_) {}
                }

                if (!res.ok && data && data.detail) {
                    throw new Error(data.detail);
                }

                // Clear client cookies and local caches immediately
                try {
                    document.cookie = 'perfient_session=; Path=/; Expires=Thu, 01 Jan 1970 00:00:00 GMT; SameSite=Lax';
                    localStorage.clear();
                    sessionStorage.clear();
                } catch (_) {}

                // If response is OK or connection dropped due to tunnel teardown / box rebooting
                if (notice) {
                    notice.style.color = '#16a34a';
                    notice.textContent = (data && data.message) || 'Factory reset initiated. The appliance is restarting.';
                }
                setTimeout(() => {
                    alert('Factory reset initiated successfully!\n\n• Credentials: perfientadmin / perfientadmin\n• Access link: http://perfientbox.local/login.html\n\nThe box is restarting now.');
                    window.location.replace('/login.html');
                }, 1500);
            } catch (err) {
                // Clear client cookies and local caches immediately
                try {
                    document.cookie = 'perfient_session=; Path=/; Expires=Thu, 01 Jan 1970 00:00:00 GMT; SameSite=Lax';
                    localStorage.clear();
                    sessionStorage.clear();
                } catch (_) {}

                // If the tunnel dropped right away as part of reset, this can appear as a network error
                if (err && (err.name === 'TypeError' || err.message?.includes('fetch') || err.message?.includes('NetworkError'))) {
                    if (notice) {
                        notice.style.color = '#16a34a';
                        notice.textContent = 'Factory reset initiated. The box is restarting.';
                    }
                    setTimeout(() => {
                        alert('Factory reset initiated successfully!\n\n• Credentials: perfientadmin / perfientadmin\n• Access link: http://perfientbox.local/login.html\n\nThe box is restarting now.');
                        window.location.replace('/login.html');
                    }, 1500);
                    return;
                }

                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Factory reset failed.';
                }
                if (confirmBtn) {
                    confirmBtn.disabled = false;
                    confirmBtn.textContent = 'Confirm Factory Reset';
                }
                if (cancelBtn) cancelBtn.disabled = false;
            }
        }

        function openWifiResetModal() {
            const modal = document.getElementById('wifi-reset-modal');
            const notice = document.getElementById('wifi-reset-notice');
            if (notice) notice.textContent = '';
            if (modal) {
                if (typeof modal.showModal === 'function') {
                    modal.showModal();
                } else {
                    modal.setAttribute('open', '');
                }
            }
        }

        function closeWifiResetModal() {
            const modal = document.getElementById('wifi-reset-modal');
            const notice = document.getElementById('wifi-reset-notice');
            if (notice) notice.textContent = '';
            const confirmBtn = document.getElementById('wifi-reset-confirm-btn');
            if (confirmBtn) {
                confirmBtn.disabled = false;
                confirmBtn.textContent = 'Confirm Reset Wi-Fi';
            }
            if (modal) {
                if (typeof modal.close === 'function') {
                    modal.close();
                } else {
                    modal.removeAttribute('open');
                }
            }
        }

        async function triggerWifiReset() {
            const modalNotice = document.getElementById('wifi-reset-notice');
            const netNotice = document.getElementById('device-network-notice');
            const confirmBtn = document.getElementById('wifi-reset-confirm-btn');
            const cancelBtn = document.getElementById('wifi-reset-cancel-btn');

            if (confirmBtn) {
                confirmBtn.disabled = true;
                confirmBtn.textContent = 'Resetting Wi-Fi…';
            }
            if (cancelBtn) cancelBtn.disabled = true;

            if (modalNotice) {
                modalNotice.style.color = '#0284c7';
                modalNotice.textContent = 'Clearing all saved Wi-Fi networks and restarting network engine…';
            }
            if (netNotice) {
                netNotice.style.color = '#0284c7';
                netNotice.textContent = 'Clearing Wi-Fi networks and disconnecting…';
            }

            try {
                const res = await fetch('/api/device/network/reset', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' }
                });
                const data = await res.json().catch(() => ({}));
                if (!res.ok) throw new Error(data.detail || data.message || `Wi-Fi reset failed (${res.status})`);

                if (modalNotice) {
                    modalNotice.style.color = '#15803d';
                    modalNotice.textContent = `✓ ${data.message || 'Wi-Fi reset successfully.'}`;
                }
                if (netNotice) {
                    netNotice.style.color = '#15803d';
                    netNotice.textContent = `✓ ${data.message || 'Wi-Fi reset successfully.'}`;
                }

                setTimeout(() => {
                    closeWifiResetModal();
                }, 1500);

                await loadDeviceNetwork();
                await scanWifiNetworks();
            } catch (err) {
                const failText = `❌ ${err.message || 'Could not reset Wi-Fi.'}`;
                if (modalNotice) {
                    modalNotice.style.color = '#dc2626';
                    modalNotice.textContent = failText;
                }
                if (netNotice) {
                    netNotice.style.color = '#dc2626';
                    netNotice.textContent = failText;
                }
            } finally {
                if (confirmBtn) {
                    confirmBtn.disabled = false;
                    confirmBtn.textContent = 'Confirm Reset Wi-Fi';
                }
                if (cancelBtn) cancelBtn.disabled = false;
            }
        }

        function selectSettingsTab(tabName) {
            const device = tabName === 'device';
            const users = tabName === 'users';
            const general = tabName === 'general';
            const compute = tabName === 'compute';
            const backup = tabName === 'backup';
            const network = tabName === 'network';
            const internet = tabName === 'internet';
            const frontier = tabName === 'frontier';
            const connection = tabName === 'connection';
            const environment = tabName === 'environment';

            const updateTab = (id, active) => {
                const el = document.getElementById(id);
                if (el) {
                    el.classList.toggle('active', active);
                    el.setAttribute('aria-selected', String(active));
                }
            };
            const updatePanel = (id, visible) => {
                const el = document.getElementById(id);
                if (el) el.hidden = !visible;
            };

            updateTab('settings-device-tab', device);
            updateTab('settings-users-tab', users);
            updateTab('settings-general-tab', general);
            updateTab('settings-compute-tab', compute);
            updateTab('settings-backup-tab', backup);
            updateTab('settings-network-tab', network);
            updateTab('settings-internet-tab', internet);
            updateTab('settings-frontier-tab', frontier);
            updateTab('settings-connection-tab', connection);
            updateTab('settings-environment-tab', environment);

            updatePanel('settings-device-panel', device);
            updatePanel('settings-users-panel', users);
            updatePanel('settings-general-panel', general);
            updatePanel('settings-compute-panel', compute);
            updatePanel('settings-backup-panel', backup);
            updatePanel('settings-network-panel', network);
            updatePanel('settings-internet-panel', internet);
            updatePanel('settings-frontier-panel', frontier);
            updatePanel('settings-connection-panel', connection);
            updatePanel('settings-environment-panel', environment);

            const saveBtn = document.getElementById('save-settings');
            if (saveBtn) saveBtn.hidden = !(general || internet || frontier);

            if (device) {
                loadDeviceSettings();
                startPowerPolling();
            } else {
                stopPowerPolling();
            }
            if (users) loadUsersSettings();
            if (compute) loadComputeSettings();
            if (backup) loadBackupSettings();
            if (network) loadNetworkRoutingSettings();
            if (internet) loadInternetSettings();
            if (frontier) loadFrontierSettings(frontierKeyRevealed);
            if (connection) loadConnectionSettings(connectionKeyRevealed);
            if (environment) loadEnvironmentSettings();
        }

        function closeSettings() {
            stopPowerPolling();
            environmentSecretsRevealed = false;
            connectionKeyRevealed = false;
            frontierKeyRevealed = false;
            backupCreatePassRevealed = false;
            backupRestorePassRevealed = false;

            const connKey = document.getElementById('connection-api-key');
            if (connKey) {
                connKey.value = '';
                connKey.type = 'password';
                connKey.placeholder = 'Reveal to load the key';
            }
            const connRev = document.getElementById('connection-reveal-key');
            if (connRev) connRev.textContent = 'Reveal';

            const frontierKeyInput = document.getElementById('frontier-api-key');
            if (frontierKeyInput) {
                frontierKeyInput.type = 'password';
            }
            const frontierRevealBtn = document.getElementById('frontier-reveal-key');
            if (frontierRevealBtn) frontierRevealBtn.textContent = 'Reveal';

            const createPass = document.getElementById('backup-create-passphrase');
            if (createPass) { createPass.value = ''; createPass.type = 'password'; }
            const revealCreateBtn = document.getElementById('backup-reveal-create-btn');
            if (revealCreateBtn) revealCreateBtn.textContent = 'Reveal';

            const restorePass = document.getElementById('backup-restore-passphrase');
            if (restorePass) { restorePass.value = ''; restorePass.type = 'password'; }
            const revealRestoreBtn = document.getElementById('backup-reveal-restore-btn');
            if (revealRestoreBtn) revealRestoreBtn.textContent = 'Reveal';

            const envRev = document.getElementById('env-reveal-toggle');
            if (envRev) envRev.textContent = 'Show secrets';
            const internetNotice = document.getElementById('internet-notice');
            if (internetNotice) internetNotice.textContent = '';
            const frontierNotice = document.getElementById('frontier-notice');
            if (frontierNotice) frontierNotice.textContent = '';
            const iaasNotice = document.getElementById('iaas-notice');
            if (iaasNotice) iaasNotice.textContent = '';
            const backupNotice = document.getElementById('backup-notice');
            if (backupNotice) backupNotice.textContent = '';
            const netNotice = document.getElementById('network-routing-notice');
            if (netNotice) netNotice.textContent = '';

            const settingsModal = document.getElementById('settings-modal');
            if (settingsModal) {
                settingsModal.classList.remove('open');
            } else if (typeof setView === 'function') {
                setView('chat');
            }
        }

        async function saveSettingsFromForm() {
            const previous = getSettings();
            const syncChatsEl = document.getElementById('sync-chats');
            const syncChats = syncChatsEl ? syncChatsEl.checked : previous.syncChats;
            const writeAccessToggle = document.getElementById('ai-write-access');
            const saveButton = document.getElementById('save-settings');
            const notice = document.getElementById('sync-notice');
            if (saveButton) saveButton.disabled = true;
            if (notice) {
                notice.style.color = '';
                notice.textContent = '';
            }
            try {
                await chatSaveQueue;
                if (syncChats && !previous.syncChats) {
                    for (const chat of getLocalChats()) {
                        const response = await fetch(`/api/chats/${encodeURIComponent(chat.id)}`, {
                            method: 'PUT', headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ title: chat.title, messages: chat.messages })
                        });
                        const data = await response.json();
                        if (!response.ok) throw new Error(data.detail || 'Could not move chats to the box');
                    }
                    localStorage.removeItem(CHAT_STORE_KEY);
                } else if (!syncChats && previous.syncChats) {
                    const response = await fetch('/api/chats');
                    const data = await response.json();
                    if (!response.ok) throw new Error(data.detail || 'Could not download synced chats');
                    const chats = new Map(getLocalChats().map(chat => [chat.id, chat]));
                    for (const summary of data.chats || []) {
                        const detailResponse = await fetch(`/api/chats/${encodeURIComponent(summary.id)}`);
                        const chat = await detailResponse.json();
                        if (!detailResponse.ok) throw new Error(chat.detail || `Could not download ${summary.title}`);
                        chats.set(chat.id, chat);
                    }
                    saveLocalChats([...chats.values()]);
                }
                const updatePayload = {};
                const devAccessToggle = document.getElementById('device-access-toggle');
                if (devAccessToggle) {
                    updatePayload.device_access = devAccessToggle.checked;
                }
                if (writeAccessToggle) {
                    updatePayload.ai_write_access = writeAccessToggle.checked;
                }
                const agentCheckboxes = document.querySelectorAll('.internet-agent-checkbox');
                const pluginCheckboxes = document.querySelectorAll('.internet-plugin-checkbox');
                const appCheckboxes = document.querySelectorAll('.internet-app-checkbox');
                const relaxedToggle = document.getElementById('relaxed-web-query');
                if (relaxedToggle) {
                    updatePayload.relaxed_web_query = relaxedToggle.checked;
                }
                if (agentCheckboxes.length > 0 || appCheckboxes.length > 0 || pluginCheckboxes.length > 0) {
                    const selectedAgents = Array.from(document.querySelectorAll('.internet-agent-checkbox:checked')).map(cb => cb.value);
                    const selectedPlugins = Array.from(document.querySelectorAll('.internet-plugin-checkbox:checked')).map(cb => cb.value);
                    const selectedApps = Array.from(document.querySelectorAll('.internet-app-checkbox:checked')).map(cb => cb.value);
                    updatePayload.internet_access_agents = selectedAgents;
                    updatePayload.internet_access_plugins = selectedPlugins;
                    updatePayload.internet_access_apps = selectedApps;
                    updatePayload.internet_access = Boolean(selectedAgents.length > 0 || selectedApps.length > 0 || selectedPlugins.length > 0);
                }
                const frontierKeyInput = document.getElementById('frontier-api-key');
                if (frontierKeyInput && frontierKeyInput.value !== '••••••••') {
                    updatePayload.openrouter_api_key = frontierKeyInput.value.trim();
                }
                const frontierModelInput = document.getElementById('frontier-default-model');
                if (frontierModelInput && frontierModelInput.value.trim()) {
                    updatePayload.openrouter_model = frontierModelInput.value.trim();
                }
                const settingsResponse = await fetch('/api/settings', {
                    method: 'PUT', headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(updatePayload)
                });
                let settingsData = {};
                const cType = settingsResponse.headers.get('content-type') || '';
                if (cType.includes('application/json')) {
                    try {
                        settingsData = await settingsResponse.json();
                    } catch (_) {
                        settingsData = {};
                    }
                } else {
                    const text = await settingsResponse.text();
                    if (settingsResponse.status === 401 || text.includes('login.html') || text.includes('Sign in')) {
                        window.location.replace('/login.html');
                        return;
                    }
                    throw new Error(`Server returned error (${settingsResponse.status})`);
                }
                if (!settingsResponse.ok) {
                    if (settingsResponse.status === 401) {
                        window.location.replace('/login.html');
                        return;
                    }
                    throw new Error(settingsData.detail || 'Could not save box settings');
                }
                saveSettings({ ...previous, syncChats });
                await refreshHistory();
                const settingsModal = document.getElementById('settings-modal');
                if (settingsModal && settingsModal.classList.contains('open')) {
                    closeSettings();
                } else if (notice) {
                    notice.style.color = '#15803d';
                    notice.textContent = '✓ Settings saved successfully.';
                    setTimeout(() => {
                        if (notice.textContent === '✓ Settings saved successfully.') {
                            notice.textContent = '';
                            notice.style.color = '';
                        }
                    }, 4000);
                }
            } catch (error) {
                const sc = document.getElementById('sync-chats');
                if (sc) sc.checked = previous.syncChats;
                try {
                    const bRes = await fetch('/api/settings');
                    if (bRes.ok && (bRes.headers.get('content-type') || '').includes('application/json')) {
                        const boxSettings = await bRes.json();
                        if (writeAccessToggle) writeAccessToggle.checked = boxSettings.ai_write_access === true;
                    }
                } catch (_) {}
                if (notice) {
                    notice.style.color = '';
                    notice.textContent = error.message;
                }
            } finally {
                if (saveButton) saveButton.disabled = false;
            }
        }

        const deviceTabBtn = document.getElementById('settings-device-tab');
        if (deviceTabBtn) deviceTabBtn.addEventListener('click', () => selectSettingsTab('device'));
        const usersTabBtn = document.getElementById('settings-users-tab');
        if (usersTabBtn) usersTabBtn.addEventListener('click', () => selectSettingsTab('users'));
        const generalTabBtn = document.getElementById('settings-general-tab');
        if (generalTabBtn) generalTabBtn.addEventListener('click', () => selectSettingsTab('general'));
        const computeTabBtn = document.getElementById('settings-compute-tab');
        if (computeTabBtn) computeTabBtn.addEventListener('click', () => selectSettingsTab('compute'));
        const backupTabBtn = document.getElementById('settings-backup-tab');
        if (backupTabBtn) backupTabBtn.addEventListener('click', () => selectSettingsTab('backup'));
        const networkTabBtn = document.getElementById('settings-network-tab');
        if (networkTabBtn) networkTabBtn.addEventListener('click', () => selectSettingsTab('network'));
        const internetTabBtn = document.getElementById('settings-internet-tab');
        if (internetTabBtn) internetTabBtn.addEventListener('click', () => selectSettingsTab('internet'));
        const frontierTabBtn = document.getElementById('settings-frontier-tab');
        if (frontierTabBtn) frontierTabBtn.addEventListener('click', () => selectSettingsTab('frontier'));
        const connectionTabBtn = document.getElementById('settings-connection-tab');
        if (connectionTabBtn) connectionTabBtn.addEventListener('click', () => selectSettingsTab('connection'));
        const environmentTabBtn = document.getElementById('settings-environment-tab');
        if (environmentTabBtn) environmentTabBtn.addEventListener('click', () => selectSettingsTab('environment'));

        window.openTerminalSettings = () => {
            if (typeof setView === 'function') setView('hub');
            if (typeof setAppHubTab === 'function') setAppHubTab('apps');
            setTimeout(() => {
                const el = document.getElementById('hub-code-terminal-settings');
                if (el) {
                    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
                    el.classList.add('highlight-settings');
                    setTimeout(() => el.classList.remove('highlight-settings'), 2500);
                }
            }, 200);
        };

        const devAccessToggleEl = document.getElementById('device-access-toggle');
        if (devAccessToggleEl) {
            devAccessToggleEl.addEventListener('change', async () => {
                const isEnabled = devAccessToggleEl.checked;
                updateDeviceAccessUI(isEnabled, isEnabled);
                try {
                    const res = await fetch('/api/device/tunnel', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ enabled: isEnabled })
                    });
                    if (res.ok) {
                        const data = await res.json();
                        updateDeviceAccessUI(data.device_access !== false, data.tunnel_active !== false, data.remote_domain, data.local_domain);
                    }
                } catch (_) {}
            });
        }

        const selAllAgents = document.getElementById('select-all-agents');
        if (selAllAgents) {
            selAllAgents.addEventListener('click', () => {
                document.querySelectorAll('.internet-agent-checkbox').forEach(cb => { cb.checked = true; });
            });
        }
        const deselAllAgents = document.getElementById('deselect-all-agents');
        if (deselAllAgents) {
            deselAllAgents.addEventListener('click', () => {
                document.querySelectorAll('.internet-agent-checkbox').forEach(cb => { cb.checked = false; });
            });
        }
        const selAllPlugins = document.getElementById('select-all-plugins');
        if (selAllPlugins) {
            selAllPlugins.addEventListener('click', () => {
                document.querySelectorAll('.internet-plugin-checkbox').forEach(cb => { cb.checked = true; });
            });
        }
        const deselAllPlugins = document.getElementById('deselect-all-plugins');
        if (deselAllPlugins) {
            deselAllPlugins.addEventListener('click', () => {
                document.querySelectorAll('.internet-plugin-checkbox').forEach(cb => { cb.checked = false; });
            });
        }
        const selAllApps = document.getElementById('select-all-apps');
        if (selAllApps) {
            selAllApps.addEventListener('click', () => {
                document.querySelectorAll('.internet-app-checkbox').forEach(cb => { cb.checked = true; });
            });
        }
        const deselAllApps = document.getElementById('deselect-all-apps');
        if (deselAllApps) {
            deselAllApps.addEventListener('click', () => {
                document.querySelectorAll('.internet-app-checkbox').forEach(cb => { cb.checked = false; });
            });
        }
        const connRevealKey = document.getElementById('connection-reveal-key');
        if (connRevealKey) {
            connRevealKey.addEventListener('click', () => {
                if (connectionKeyRevealed) {
                    connectionKeyRevealed = false;
                    const key = document.getElementById('connection-api-key');
                    if (key) {
                        key.value = '';
                        key.type = 'password';
                        key.placeholder = 'Reveal to load the key';
                    }
                    connRevealKey.textContent = 'Reveal';
                    const notice = document.getElementById('connection-notice');
                    if (notice) notice.textContent = 'API key hidden.';
                } else {
                    loadConnectionSettings(true);
                }
            });
        }
        const frontierRevealBtn = document.getElementById('frontier-reveal-key');
        if (frontierRevealBtn) {
            frontierRevealBtn.addEventListener('click', () => {
                if (frontierKeyRevealed) {
                    loadFrontierSettings(false);
                } else {
                    loadFrontierSettings(true);
                }
            });
        }
        document.querySelectorAll('[data-copy-target]').forEach(button => {
            button.addEventListener('click', () => copyConnectionValue(button.dataset.copyTarget));
        });
        const envRevToggle = document.getElementById('env-reveal-toggle');
        if (envRevToggle) {
            envRevToggle.addEventListener('click', event => {
                environmentSecretsRevealed = !environmentSecretsRevealed;
                event.currentTarget.textContent = environmentSecretsRevealed ? 'Hide secrets' : 'Show secrets';
                loadEnvironmentSettings();
            });
        }
        const logoutBtn = document.getElementById('logout-btn');
        if (logoutBtn) {
            logoutBtn.addEventListener('click', async (event) => {
                const button = event.currentTarget;
                button.disabled = true;
                try {
                    const response = await fetch('/api/auth/logout', { method: 'POST' });
                    if (!response.ok) throw new Error('Logout failed. Please try again.');
                    window.location.replace('/login.html');
                } catch (error) {
                    button.disabled = false;
                    const rStat = document.getElementById('runtime-status');
                    if (rStat) rStat.textContent = error.message || 'Logout failed. Please try again.';
                }
            });
        }
        const closeSettingsBtn = document.getElementById('close-settings');
        if (closeSettingsBtn) closeSettingsBtn.addEventListener('click', closeSettings);
        const saveSettingsBtn = document.getElementById('save-settings');
        if (saveSettingsBtn) saveSettingsBtn.addEventListener('click', saveSettingsFromForm);
        const settingsModal = document.getElementById('settings-modal');
        if (settingsModal) {
            settingsModal.addEventListener('click', (event) => {
                if (event.target.id === 'settings-modal') closeSettings();
            });
        }

        // --- Compute Share Controls ---
        const iaasSaveBtn = document.getElementById('iaas-save-btn');
        if (iaasSaveBtn) iaasSaveBtn.addEventListener('click', saveComputeSettings);

        const coresSlider = document.getElementById('iaas-cores-slider');
        if (coresSlider) {
            coresSlider.addEventListener('input', () => {
                const val = document.getElementById('iaas-cores-val');
                if (val) val.textContent = parseFloat(coresSlider.value).toFixed(1);
            });
        }
        const ramSlider = document.getElementById('iaas-ram-slider');
        if (ramSlider) {
            ramSlider.addEventListener('input', () => {
                const val = document.getElementById('iaas-ram-val');
                const gbVal = document.getElementById('iaas-ram-gb-val');
                if (val) val.textContent = ramSlider.value;
                if (gbVal) gbVal.textContent = `${(ramSlider.value / 1024).toFixed(1)} GB`;
            });
        }
        const gpuSlider = document.getElementById('iaas-gpu-slider');
        if (gpuSlider) {
            gpuSlider.addEventListener('input', () => {
                const val = document.getElementById('iaas-gpu-val');
                if (val) val.textContent = gpuSlider.value;
            });
        }
        const gpuCheck = document.getElementById('iaas-share-gpu');
        if (gpuCheck) {
            gpuCheck.addEventListener('change', () => {
                const container = document.getElementById('iaas-gpu-slider-container');
                if (container) container.style.opacity = gpuCheck.checked ? '1' : '0.4';
            });
        }
        const storageSlider = document.getElementById('iaas-storage-slider');
        if (storageSlider) {
            storageSlider.addEventListener('input', () => {
                const val = document.getElementById('iaas-storage-val');
                if (val) val.textContent = storageSlider.value;
            });
        }

        // --- Backup & Restore Controls ---
        const backupRevealCreateBtn = document.getElementById('backup-reveal-create-btn');
        if (backupRevealCreateBtn) {
            backupRevealCreateBtn.addEventListener('click', () => {
                const inp = document.getElementById('backup-create-passphrase');
                if (!inp) return;
                backupCreatePassRevealed = !backupCreatePassRevealed;
                inp.type = backupCreatePassRevealed ? 'text' : 'password';
                backupRevealCreateBtn.textContent = backupCreatePassRevealed ? 'Hide' : 'Reveal';
            });
        }
        const backupRevealRestoreBtn = document.getElementById('backup-reveal-restore-btn');
        if (backupRevealRestoreBtn) {
            backupRevealRestoreBtn.addEventListener('click', () => {
                const inp = document.getElementById('backup-restore-passphrase');
                if (!inp) return;
                backupRestorePassRevealed = !backupRestorePassRevealed;
                inp.type = backupRestorePassRevealed ? 'text' : 'password';
                backupRevealRestoreBtn.textContent = backupRestorePassRevealed ? 'Hide' : 'Reveal';
            });
        }
        const backupTriggerBtn = document.getElementById('backup-trigger-btn');
        if (backupTriggerBtn) backupTriggerBtn.addEventListener('click', triggerCreateBackup);

        const backupRefreshBtn = document.getElementById('backup-refresh-btn');
        if (backupRefreshBtn) backupRefreshBtn.addEventListener('click', loadBackupSettings);

        const backupRestoreBtn = document.getElementById('backup-restore-btn');
        if (backupRestoreBtn) backupRestoreBtn.addEventListener('click', triggerRestoreBackup);

        // --- Backup Restore Mode & Upload Listeners ---
        const restoreTabLocal = document.getElementById('backup-restore-tab-local');
        if (restoreTabLocal) restoreTabLocal.addEventListener('click', () => switchBackupRestoreMode('local'));

        const restoreTabUpload = document.getElementById('backup-restore-tab-upload');
        if (restoreTabUpload) restoreTabUpload.addEventListener('click', () => switchBackupRestoreMode('upload'));

        const restoreTabMirror = document.getElementById('backup-restore-tab-mirror');
        if (restoreTabMirror) restoreTabMirror.addEventListener('click', () => switchBackupRestoreMode('mirror'));

        // --- Real-Time External Storage Mirror Listeners ---
        const mirrorRefreshBtn = document.getElementById('mirror-refresh-devices-btn');
        if (mirrorRefreshBtn) mirrorRefreshBtn.addEventListener('click', () => { loadMirrorStatus(); loadMirrorDevices(); });

        const mirrorEnableBtn = document.getElementById('mirror-enable-btn');
        if (mirrorEnableBtn) mirrorEnableBtn.addEventListener('click', triggerEnableMirror);

        const mirrorDisableBtn = document.getElementById('mirror-disable-btn');
        if (mirrorDisableBtn) mirrorDisableBtn.addEventListener('click', triggerDisableMirror);

        const mirrorSyncNowBtn = document.getElementById('mirror-sync-now-btn');
        if (mirrorSyncNowBtn) mirrorSyncNowBtn.addEventListener('click', triggerMirrorSyncNow);

        const mirrorExecRestoreBtn = document.getElementById('mirror-execute-restore-btn');
        if (mirrorExecRestoreBtn) mirrorExecRestoreBtn.addEventListener('click', triggerExecuteMirrorRestore);

        const restoreUploadBtn = document.getElementById('backup-restore-upload-btn');
        if (restoreUploadBtn) restoreUploadBtn.addEventListener('click', triggerUploadRestoreBackup);

        const restoreUploadRevealBtn = document.getElementById('backup-reveal-upload-restore-btn');
        if (restoreUploadRevealBtn) {
            restoreUploadRevealBtn.addEventListener('click', () => {
                const inp = document.getElementById('backup-restore-upload-passphrase');
                if (!inp) return;
                backupUploadRestorePassRevealed = !backupUploadRestorePassRevealed;
                inp.type = backupUploadRestorePassRevealed ? 'text' : 'password';
                restoreUploadRevealBtn.textContent = backupUploadRestorePassRevealed ? 'Hide' : 'Reveal';
            });
        }

        const restoreFileInput = document.getElementById('backup-restore-file-input');
        if (restoreFileInput) {
            restoreFileInput.addEventListener('change', () => {
                const passLabel = document.getElementById('backup-restore-upload-pass-label');
                if (!passLabel) return;
                const fname = (restoreFileInput.files[0]?.name || '').toLowerCase();
                if (fname.endsWith('.perfient')) {
                    passLabel.textContent = 'Passphrase for Decryption (Required for .perfient snapshot)';
                } else if (fname.endsWith('.zip')) {
                    passLabel.textContent = 'Passphrase (Optional - only needed if ZIP is password-protected)';
                } else {
                    passLabel.textContent = 'Passphrase (Required for .perfient, optional for standard .zip)';
                }
            });
        }

        // --- Backup Download Modal Listeners ---
        const backupDlForm = document.getElementById('backup-download-form');
        if (backupDlForm) backupDlForm.addEventListener('submit', submitBackupDownload);

        const backupDlCancelBtn = document.getElementById('backup-download-cancel-btn');
        if (backupDlCancelBtn) backupDlCancelBtn.addEventListener('click', closeBackupDownloadModal);

        const backupDlXBtn = document.getElementById('backup-download-x-btn');
        if (backupDlXBtn) backupDlXBtn.addEventListener('click', closeBackupDownloadModal);

        const backupDlRevealBtn = document.getElementById('backup-download-reveal-btn');
        if (backupDlRevealBtn) {
            backupDlRevealBtn.addEventListener('click', () => {
                const passInput = document.getElementById('backup-download-passphrase');
                if (!passInput) return;
                backupDownloadPassRevealed = !backupDownloadPassRevealed;
                passInput.type = backupDownloadPassRevealed ? 'text' : 'password';
                backupDlRevealBtn.textContent = backupDownloadPassRevealed ? 'Hide' : 'Reveal';
            });
        }

        const backupDlRawBtn = document.getElementById('backup-download-raw-btn');
        if (backupDlRawBtn) {
            backupDlRawBtn.addEventListener('click', () => {
                const targetInput = document.getElementById('backup-download-target-id-input');
                const backupId = (targetInput ? targetInput.value : '').trim();
                if (backupId) {
                    window.location.href = `/api/backup/download/${encodeURIComponent(backupId)}?format=perfient`;
                    closeBackupDownloadModal();
                }
            });
        }

        const backupDlModal = document.getElementById('backup-download-modal');
        if (backupDlModal) {
            backupDlModal.addEventListener('click', (e) => {
                if (e.target === backupDlModal) closeBackupDownloadModal();
            });
            backupDlModal.addEventListener('cancel', (e) => {
                e.preventDefault();
                closeBackupDownloadModal();
            });
        }

        // --- Device Controls Listeners ---
        const powerSleepNowBtn = document.getElementById('power-sleep-now-btn');
        if (powerSleepNowBtn) powerSleepNowBtn.addEventListener('click', () => setPowerTier('eco_sleep'));

        const powerWakeNowBtn = document.getElementById('power-wake-now-btn');
        if (powerWakeNowBtn) powerWakeNowBtn.addEventListener('click', () => setPowerTier('performance'));

        const autoSleepToggleEl = document.getElementById('auto-sleep-toggle');
        if (autoSleepToggleEl) {
            autoSleepToggleEl.addEventListener('change', async () => {
                const isEnabled = autoSleepToggleEl.checked;
                const sleepNowBtn = document.getElementById('power-sleep-now-btn');
                const wakeNowBtn = document.getElementById('power-wake-now-btn');
                if (sleepNowBtn) {
                    sleepNowBtn.disabled = isEnabled;
                    sleepNowBtn.style.opacity = isEnabled ? '0.45' : '1';
                    sleepNowBtn.style.cursor = isEnabled ? 'not-allowed' : 'pointer';
                    sleepNowBtn.title = isEnabled ? 'Manual sleep disabled while Auto Eco-Sleep is active' : 'Put appliance into eco-sleep mode now';
                }
                if (wakeNowBtn) {
                    wakeNowBtn.disabled = isEnabled;
                    wakeNowBtn.style.opacity = isEnabled ? '0.45' : '1';
                    wakeNowBtn.style.cursor = isEnabled ? 'not-allowed' : 'pointer';
                    wakeNowBtn.title = isEnabled ? 'Manual performance disabled while Auto Eco-Sleep is active' : 'Switch appliance to performance mode now';
                }
                try {
                    await fetch('/api/power/config', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ auto_sleep_enabled: isEnabled, idle_timeout_seconds: 900 })
                    });
                    await loadDevicePowerStatus();
                } catch (_) {}
            });
        }

        const devRestartBtn = document.getElementById('device-restart-btn');
        if (devRestartBtn) devRestartBtn.addEventListener('click', triggerDeviceRestart);

        const devPoweroffBtn = document.getElementById('device-poweroff-btn');
        if (devPoweroffBtn) devPoweroffBtn.addEventListener('click', triggerDevicePowerOff);

        const devFactoryResetBtn = document.getElementById('device-factory-reset-btn');
        if (devFactoryResetBtn) devFactoryResetBtn.addEventListener('click', openFactoryResetModal);

        const factoryResetCancelBtn = document.getElementById('factory-reset-cancel-btn');
        if (factoryResetCancelBtn) factoryResetCancelBtn.addEventListener('click', closeFactoryResetModal);

        const factoryResetXBtn = document.getElementById('factory-reset-x-btn');
        if (factoryResetXBtn) factoryResetXBtn.addEventListener('click', closeFactoryResetModal);

        const factoryResetConfirmBtn = document.getElementById('factory-reset-confirm-btn');
        if (factoryResetConfirmBtn) factoryResetConfirmBtn.addEventListener('click', triggerFactoryReset);

        const factoryResetModal = document.getElementById('factory-reset-modal');
        if (factoryResetModal) {
            factoryResetModal.addEventListener('click', (e) => {
                if (e.target === factoryResetModal) closeFactoryResetModal();
            });
            factoryResetModal.addEventListener('cancel', (e) => {
                e.preventDefault();
                closeFactoryResetModal();
            });
        }

        const wifiScanBtn = document.getElementById('device-wifi-scan-btn');
        if (wifiScanBtn) wifiScanBtn.addEventListener('click', scanWifiNetworks);

        const hotspotToggleBtnInit = document.getElementById('device-hotspot-toggle-btn');
        if (hotspotToggleBtnInit) {
            hotspotToggleBtnInit.addEventListener('click', () => {
                if (deviceHotspotActive) {
                    stopSetupHotspot();
                } else {
                    startSetupHotspot();
                }
            });
        }

        const wifiResetBtn = document.getElementById('device-wifi-reset-btn');
        if (wifiResetBtn) wifiResetBtn.addEventListener('click', openWifiResetModal);

        const wifiResetCancelBtn = document.getElementById('wifi-reset-cancel-btn');
        if (wifiResetCancelBtn) wifiResetCancelBtn.addEventListener('click', closeWifiResetModal);

        const wifiResetXBtn = document.getElementById('wifi-reset-x-btn');
        if (wifiResetXBtn) wifiResetXBtn.addEventListener('click', closeWifiResetModal);

        const wifiResetConfirmBtn = document.getElementById('wifi-reset-confirm-btn');
        if (wifiResetConfirmBtn) wifiResetConfirmBtn.addEventListener('click', triggerWifiReset);

        const wifiResetModal = document.getElementById('wifi-reset-modal');
        if (wifiResetModal) {
            wifiResetModal.addEventListener('click', (e) => {
                if (e.target === wifiResetModal) closeWifiResetModal();
            });
            wifiResetModal.addEventListener('cancel', (e) => {
                e.preventDefault();
                closeWifiResetModal();
            });
        }

        const wifiConnectBtn = document.getElementById('device-wifi-connect-btn');
        if (wifiConnectBtn) wifiConnectBtn.addEventListener('click', connectWifiNetwork);

        const wifiCancelBtn = document.getElementById('device-wifi-cancel-btn');
        if (wifiCancelBtn) {
            wifiCancelBtn.addEventListener('click', () => {
                const connectBox = document.getElementById('device-wifi-connect-box');
                if (connectBox) connectBox.hidden = true;
            });
        }

        const manualWifiBtn = document.getElementById('device-wifi-manual-btn');
        if (manualWifiBtn) {
            manualWifiBtn.addEventListener('click', () => {
                selectedWifiSsid = '';
                const ssidLabel = document.getElementById('device-wifi-selected-ssid');
                if (ssidLabel) {
                    ssidLabel.innerHTML = '<input type="text" id="device-wifi-manual-ssid-input" placeholder="Enter Wi-Fi network name..." style="padding:4px 8px; border:1px solid var(--line); border-radius:6px; font-size:12px; min-width:200px;" />';
                }
                const connectBox = document.getElementById('device-wifi-connect-box');
                if (connectBox) connectBox.hidden = false;
                const passInput = document.getElementById('device-wifi-password');
                if (passInput) passInput.value = '';
                setTimeout(() => {
                    const inp = document.getElementById('device-wifi-manual-ssid-input');
                    if (inp) inp.focus();
                }, 50);
            });
        }

        const wifiRevealBtn = document.getElementById('device-wifi-reveal-btn');
        if (wifiRevealBtn) {
            wifiRevealBtn.addEventListener('click', () => {
                const inp = document.getElementById('device-wifi-password');
                if (!inp) return;
                wifiPasswordRevealed = !wifiPasswordRevealed;
                inp.type = wifiPasswordRevealed ? 'text' : 'password';
                wifiRevealBtn.textContent = wifiPasswordRevealed ? 'Hide' : 'Reveal';
            });
        }

        const langSelect = document.getElementById('device-language-select');
        if (langSelect) {
            langSelect.addEventListener('change', () => {
                saveDeviceLanguage(langSelect.value);
            });
        }

        const checkUpdatesBtn = document.getElementById('device-check-updates-btn');
        if (checkUpdatesBtn) checkUpdatesBtn.addEventListener('click', checkForUpdates);

        window.updateAllFrontierModelSelects = function(hasKey) {
            const cloudModels = [
                { value: 'qwen/qwen-2.5-coder-32b-instruct', label: '🌐 Qwen 2.5 Coder 32B' },
                { value: 'anthropic/claude-3.5-sonnet', label: '🌐 Claude 3.5 Sonnet' },
                { value: 'openai/gpt-4o', label: '🌐 GPT-4o' },
                { value: 'deepseek/deepseek-chat', label: '🌐 DeepSeek V3' },
                { value: 'google/gemini-2.0-flash-001', label: '🌐 Gemini 2.0 Flash' },
                { value: 'meta-llama/llama-3.3-70b-instruct', label: '🌐 Llama 3.3 70B' }
            ];

            ['frontier-cloud-optgroup', 'code-frontier-cloud-optgroup'].forEach(groupId => {
                const group = document.getElementById(groupId);
                if (!group) return;
                group.innerHTML = '';
                if (hasKey) {
                    cloudModels.forEach(m => {
                        const opt = document.createElement('option');
                        opt.value = m.value;
                        opt.textContent = m.label;
                        group.appendChild(opt);
                    });
                } else {
                    const opt = document.createElement('option');
                    opt.value = '__configure_openrouter__';
                    opt.textContent = '⚙️ Configure OpenRouter in Settings to use frontier models…';
                    group.appendChild(opt);
                }
            });
        };

        function handleFrontierSelectChange(selectEl, fallbackDefault) {
            if (!selectEl) return;
            selectEl.addEventListener('change', () => {
                if (selectEl.value === '__configure_openrouter__') {
                    selectEl.value = fallbackDefault;
                    if (typeof window.setView === 'function') window.setView('settings');
                    const frontierTab = document.getElementById('settings-frontier-tab');
                    if (frontierTab) frontierTab.click();
                    return;
                }
                const isCloud = selectEl.value.includes('/');
                selectEl.classList.toggle('cloud-active', isCloud);
            });
        }

        const frontierSelect = document.getElementById('frontier-model-select');
        if (frontierSelect) {
            handleFrontierSelectChange(frontierSelect, 'user.my-local-agent-router');
        }
        const codeFrontierSelect = document.getElementById('code-frontier-model-select');
        if (codeFrontierSelect) {
            handleFrontierSelectChange(codeFrontierSelect, 'Qwen2.5-Coder-7B-Instruct-GGUF');
        }

        fetch('/api/settings', { cache: 'no-store' })
            .then(res => res.json())
            .then(data => {
                if (window.updateAllFrontierModelSelects) {
                    window.updateAllFrontierModelSelects(Boolean(data.openrouter_api_key_configured));
                }
            })
            .catch(() => {});

        // --- Users Management Listeners ---
        const usersRefreshBtn = document.getElementById('users-refresh-btn');
        if (usersRefreshBtn) usersRefreshBtn.addEventListener('click', loadUsersSettings);

        const usersCreateForm = document.getElementById('users-create-form');
        if (usersCreateForm) usersCreateForm.addEventListener('submit', createUserAccount);

        const userPassForm = document.getElementById('user-password-form');
        if (userPassForm) userPassForm.addEventListener('submit', submitChangePassword);

        const userPassCancelBtn = document.getElementById('user-password-cancel-btn');
        if (userPassCancelBtn) userPassCancelBtn.addEventListener('click', closeChangePasswordModal);

        const userPassXBtn = document.getElementById('user-password-x-btn');
        if (userPassXBtn) userPassXBtn.addEventListener('click', closeChangePasswordModal);

        const userPassModal = document.getElementById('user-password-modal');
        if (userPassModal) {
            userPassModal.addEventListener('click', (e) => {
                if (e.target === userPassModal) closeChangePasswordModal();
            });
            userPassModal.addEventListener('cancel', (e) => {
                e.preventDefault();
                closeChangePasswordModal();
            });
        }

        const userUsernameForm = document.getElementById('user-username-form');
        if (userUsernameForm) userUsernameForm.addEventListener('submit', submitEditUsername);

        const userUsernameCancelBtn = document.getElementById('user-username-cancel-btn');
        if (userUsernameCancelBtn) userUsernameCancelBtn.addEventListener('click', closeEditUsernameModal);

        const userUsernameXBtn = document.getElementById('user-username-x-btn');
        if (userUsernameXBtn) userUsernameXBtn.addEventListener('click', closeEditUsernameModal);

        const userUsernameModal = document.getElementById('user-username-modal');
        if (userUsernameModal) {
            userUsernameModal.addEventListener('click', (e) => {
                if (e.target === userUsernameModal) closeEditUsernameModal();
            });
            userUsernameModal.addEventListener('cancel', (e) => {
                e.preventDefault();
                closeEditUsernameModal();
            });
        }

        // --- 2FA Listeners ---
        const tfaEnableModalBtn = document.getElementById('tfa-enable-modal-btn');
        if (tfaEnableModalBtn) tfaEnableModalBtn.addEventListener('click', open2FASetupModal);

        const tfaDisableModalBtn = document.getElementById('tfa-disable-modal-btn');
        if (tfaDisableModalBtn) tfaDisableModalBtn.addEventListener('click', open2FADisableModal);

        const tfaSetupCloseBtn = document.getElementById('tfa-setup-close-btn');
        if (tfaSetupCloseBtn) tfaSetupCloseBtn.addEventListener('click', close2FASetupModal);

        const tfaSetupCancelBtn = document.getElementById('tfa-setup-cancel-btn');
        if (tfaSetupCancelBtn) tfaSetupCancelBtn.addEventListener('click', close2FASetupModal);

        const tfaVerifyForm = document.getElementById('tfa-verify-form');
        if (tfaVerifyForm) tfaVerifyForm.addEventListener('submit', submit2FAVerify);

        const tfaDisableCloseBtn = document.getElementById('tfa-disable-close-btn');
        if (tfaDisableCloseBtn) tfaDisableCloseBtn.addEventListener('click', close2FADisableModal);

        const tfaDisableCancelBtn = document.getElementById('tfa-disable-cancel-btn');
        if (tfaDisableCancelBtn) tfaDisableCancelBtn.addEventListener('click', close2FADisableModal);

        const tfaDisableForm = document.getElementById('tfa-disable-form');
        if (tfaDisableForm) tfaDisableForm.addEventListener('submit', submit2FADisable);

        const tfaCopySecretBtn = document.getElementById('tfa-copy-secret-btn');
        if (tfaCopySecretBtn) {
            tfaCopySecretBtn.addEventListener('click', () => {
                const secretCodeEl = document.getElementById('tfa-secret-code');
                const textToCopy = secretCodeEl ? (secretCodeEl.dataset.rawSecret || secretCodeEl.textContent.replace(/\s+/g, '')) : '';
                if (textToCopy) {
                    navigator.clipboard.writeText(textToCopy).then(() => {
                        const orig = tfaCopySecretBtn.textContent;
                        tfaCopySecretBtn.textContent = 'Copied!';
                        setTimeout(() => { tfaCopySecretBtn.textContent = orig; }, 2000);
                    });
                }
            });
        }

        const tfaSetupDialog = document.getElementById('tfa-setup-dialog');
        if (tfaSetupDialog) {
            tfaSetupDialog.addEventListener('click', (e) => {
                if (e.target === tfaSetupDialog) close2FASetupModal();
            });
            tfaSetupDialog.addEventListener('cancel', (e) => {
                e.preventDefault();
                close2FASetupModal();
            });
        }

        const tfaDisableDialog = document.getElementById('tfa-disable-dialog');
        if (tfaDisableDialog) {
            tfaDisableDialog.addEventListener('click', (e) => {
                if (e.target === tfaDisableDialog) close2FADisableModal();
            });
            tfaDisableDialog.addEventListener('cancel', (e) => {
                e.preventDefault();
                close2FADisableModal();
            });
        }

        // --- Network & OpenWrt Routing ---
        let currentRoutingConfig = null;
        let detectedPhysicalInterfaces = [];
        let gwWifiPwdRevealed = false;
        let repUpstreamPwdRevealed = false;
        let repBoostedPwdRevealed = false;

        function setNetworkModeUI(mode) {
            document.querySelectorAll('.network-mode-card').forEach(card => card.classList.remove('selected'));
            const radio = document.querySelector(`input[name="network_routing_mode"][value="${mode}"]`);
            if (radio) {
                radio.checked = true;
                const card = radio.closest('.network-mode-card');
                if (card) card.classList.add('selected');
            }

            const gwBox = document.getElementById('net-gateway-config-box');
            const repBox = document.getElementById('net-repeater-config-box');

            if (gwBox) gwBox.style.display = mode === 'gateway' ? 'block' : 'none';
            if (repBox) repBox.style.display = mode === 'repeater' ? 'block' : 'none';

            const activeModeLabel = document.getElementById('net-active-mode-label');
            if (activeModeLabel) {
                activeModeLabel.textContent = mode === 'gateway' ? 'Mode 1: Master Gateway' : (mode === 'repeater' ? 'Mode 2: Repeater' : 'Disabled');
            }
        }

        async function loadNetworkRoutingSettings() {
            const notice = document.getElementById('network-routing-notice');
            if (notice) notice.textContent = 'Loading network routing status…';

            try {
                const res = await fetch('/api/network/routing', { cache: 'no-store' });
                if (!res.ok) throw new Error('Could not load routing configuration');
                const data = await res.json();
                currentRoutingConfig = data.routing || {};
                detectedPhysicalInterfaces = data.interfaces || [];

                // 1. Update Core status pill
                const pill = document.getElementById('net-core-status-pill');
                const container = data.container || {};
                const mode = currentRoutingConfig.mode || 'disabled';
                if (pill) {
                    pill.className = 'network-status-pill';
                    if (mode === 'disabled') {
                        pill.classList.add('stopped');
                        pill.textContent = '● Disabled';
                    } else if (container.status === 'running') {
                        pill.classList.add('running');
                        pill.textContent = '● Active';
                    } else if (container.status === 'restarting' || container.status === 'created') {
                        pill.classList.add('ready');
                        pill.textContent = '● Initializing';
                    } else {
                        pill.classList.add('stopped');
                        pill.textContent = `● Inactive (${container.status || 'Stopped'})`;
                    }
                }

                // 2. Set active mode
                setNetworkModeUI(mode);

                // 3. Fill interface dropdowns
                const wanSelect = document.getElementById('net-gw-wan-iface');
                const lanSelect = document.getElementById('net-gw-lan-iface');
                if (wanSelect && lanSelect) {
                    wanSelect.innerHTML = '';
                    lanSelect.innerHTML = '';
                    const ethInterfaces = detectedPhysicalInterfaces.filter(i => !i.is_wifi);
                    const allInterfaces = ethInterfaces.length > 0 ? ethInterfaces : detectedPhysicalInterfaces;

                    allInterfaces.forEach(iface => {
                        const opt1 = document.createElement('option');
                        opt1.value = iface.name;
                        opt1.textContent = `${iface.name} (${iface.speed ? iface.speed + 'Mbps' : 'Ethernet'} - ${iface.operstate})`;
                        wanSelect.appendChild(opt1);

                        const opt2 = document.createElement('option');
                        opt2.value = iface.name;
                        opt2.textContent = `${iface.name} (${iface.speed ? iface.speed + 'Mbps' : 'Ethernet'} - ${iface.operstate})`;
                        lanSelect.appendChild(opt2);
                    });

                    const gw = currentRoutingConfig.gateway || {};
                    if (gw.wan_interface && [...wanSelect.options].some(o => o.value === gw.wan_interface)) {
                        wanSelect.value = gw.wan_interface;
                    }
                    if (gw.lan_interface && [...lanSelect.options].some(o => o.value === gw.lan_interface)) {
                        lanSelect.value = gw.lan_interface;
                    } else if (lanSelect.options.length > 1) {
                        lanSelect.selectedIndex = 1;
                    }
                }

                // 4. Fill Gateway fields
                const gw = currentRoutingConfig.gateway || {};
                if (document.getElementById('net-gw-lan-ip')) document.getElementById('net-gw-lan-ip').value = gw.lan_ip || '192.168.8.1';
                if (document.getElementById('net-gw-lan-mask')) document.getElementById('net-gw-lan-mask').value = gw.lan_netmask || '255.255.255.0';
                if (document.getElementById('net-gw-wifi-ssid')) document.getElementById('net-gw-wifi-ssid').value = gw.wifi_ssid || 'Perfient-Secure-6E';
                if (document.getElementById('net-gw-wifi-pwd')) document.getElementById('net-gw-wifi-pwd').value = gw.wifi_password || 'PerfientSecurePassword123!';
                if (document.getElementById('net-gw-wifi-band')) document.getElementById('net-gw-wifi-band').value = gw.wifi_band || '5g';
                if (document.getElementById('net-gw-dhcp-start')) document.getElementById('net-gw-dhcp-start').value = gw.dhcp_start || 100;
                if (document.getElementById('net-gw-dhcp-limit')) document.getElementById('net-gw-dhcp-limit').value = gw.dhcp_limit || 150;
                if (document.getElementById('net-gw-dhcp-lease')) document.getElementById('net-gw-dhcp-lease').value = gw.dhcp_lease || '12h';

                // 5. Fill Repeater fields
                const rep = currentRoutingConfig.repeater || {};
                if (document.getElementById('net-rep-upstream-ssid')) document.getElementById('net-rep-upstream-ssid').value = rep.upstream_ssid || '';
                if (document.getElementById('net-rep-upstream-pwd')) document.getElementById('net-rep-upstream-pwd').value = rep.upstream_password || '';
                if (document.getElementById('net-rep-boosted-ssid')) document.getElementById('net-rep-boosted-ssid').value = rep.boosted_ssid || 'Perfient-Boosted-WiFi';
                if (document.getElementById('net-rep-boosted-pwd')) document.getElementById('net-rep-boosted-pwd').value = rep.boosted_password || '';
                if (document.getElementById('net-rep-lan-ip')) document.getElementById('net-rep-lan-ip').value = rep.lan_ip || '192.168.18.1';

                if (notice) notice.textContent = '';
            } catch (err) {
                if (notice) notice.textContent = err.message || 'Could not load network settings.';
            }
        }

        async function saveNetworkRoutingSettings() {
            const notice = document.getElementById('network-routing-notice');
            const applyBtn = document.getElementById('net-apply-btn');
            if (applyBtn) applyBtn.disabled = true;
            if (notice) {
                notice.style.color = '';
                notice.textContent = 'Generating OpenWrt UCI configurations and updating router container…';
            }

            try {
                const selectedModeRadio = document.querySelector('input[name="network_routing_mode"]:checked');
                const mode = selectedModeRadio ? selectedModeRadio.value : 'disabled';

                const payload = {
                    mode: mode,
                    gateway: {
                        wan_interface: document.getElementById('net-gw-wan-iface')?.value || 'enp2s0',
                        lan_interface: document.getElementById('net-gw-lan-iface')?.value || 'enp3s0',
                        lan_ip: document.getElementById('net-gw-lan-ip')?.value || '192.168.8.1',
                        lan_netmask: document.getElementById('net-gw-lan-mask')?.value || '255.255.255.0',
                        wifi_ssid: document.getElementById('net-gw-wifi-ssid')?.value || 'Perfient-Secure-6E',
                        wifi_password: document.getElementById('net-gw-wifi-pwd')?.value || 'PerfientSecurePassword123!',
                        wifi_band: document.getElementById('net-gw-wifi-band')?.value || '5g',
                        wifi_channel: 'auto',
                        dhcp_enabled: true,
                        dhcp_start: parseInt(document.getElementById('net-gw-dhcp-start')?.value || '100', 10),
                        dhcp_limit: parseInt(document.getElementById('net-gw-dhcp-limit')?.value || '150', 10),
                        dhcp_lease: document.getElementById('net-gw-dhcp-lease')?.value || '12h',
                        nat_masquerade: true,
                        firewall_enabled: true
                    },
                    repeater: {
                        upstream_ssid: document.getElementById('net-rep-upstream-ssid')?.value || '',
                        upstream_password: document.getElementById('net-rep-upstream-pwd')?.value || '',
                        boosted_ssid: document.getElementById('net-rep-boosted-ssid')?.value || 'Perfient-Boosted-WiFi',
                        boosted_password: document.getElementById('net-rep-boosted-pwd')?.value || '',
                        lan_ip: document.getElementById('net-rep-lan-ip')?.value || '192.168.18.1',
                        lan_netmask: '255.255.255.0',
                        dhcp_enabled: true
                    }
                };

                const res = await fetch('/api/network/routing', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Could not apply routing settings');

                if (notice) {
                    notice.style.color = '#15803d';
                    notice.textContent = `✓ ${data.message || 'Routing configurations applied successfully.'}`;
                    setTimeout(() => {
                        if (notice && notice.textContent.startsWith('✓')) {
                            notice.textContent = '';
                            notice.style.color = '';
                        }
                    }, 5000);
                }
                await loadNetworkRoutingSettings();
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Failed to apply routing configurations.';
                }
            } finally {
                if (applyBtn) applyBtn.disabled = false;
            }
        }

        async function restartRouterCore() {
            const notice = document.getElementById('network-routing-notice');
            const restartBtn = document.getElementById('net-restart-btn');
            if (restartBtn) restartBtn.disabled = true;
            if (notice) {
                notice.style.color = '';
                notice.textContent = 'Restarting OpenWrt core container (perfient_router_core)...';
            }

            try {
                const res = await fetch('/api/network/routing/restart', { method: 'POST' });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Failed to restart router container');
                if (notice) {
                    notice.style.color = '#15803d';
                    notice.textContent = '✓ OpenWrt core container restarted successfully.';
                }
                await loadNetworkRoutingSettings();
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Restart failed.';
                }
            } finally {
                if (restartBtn) restartBtn.disabled = false;
            }
        }

        async function scanRepeaterWifi() {
            const btn = document.getElementById('net-rep-scan-btn');
            const resultsBox = document.getElementById('net-rep-scan-results');
            if (btn) btn.disabled = true;
            if (resultsBox) {
                resultsBox.style.display = 'block';
                resultsBox.innerHTML = '<div style="padding:10px 14px; color:var(--muted); font-size:12px;">Scanning 2.4GHz & 5GHz Wi-Fi spectrum for weak and distant networks…</div>';
            }

            try {
                const res = await fetch('/api/network/scan', { method: 'POST' });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Wi-Fi scan failed');

                const networks = data.networks || [];
                if (!networks.length) {
                    resultsBox.innerHTML = '<div style="padding:10px 14px; color:var(--muted); font-size:12px;">No wireless networks detected. Please check wireless antennas.</div>';
                } else {
                    resultsBox.innerHTML = '';
                    networks.forEach(net => {
                        const item = document.createElement('div');
                        item.className = 'network-scan-item';
                        item.innerHTML = `
                            <div>
                                <span class="network-scan-ssid">${net.ssid || 'Hidden Network'}</span>
                                <span style="font-size:11px; color:var(--muted); margin-left:6px;">${net.security || 'Open'}</span>
                            </div>
                            <div class="network-scan-signal">
                                <span>${net.signal_percent ? net.signal_percent + '%' : (net.signal_bars ? net.signal_bars + ' bars' : '--')}</span>
                                <span style="color:${net.signal_percent && net.signal_percent < 40 ? '#f59e0b' : '#16a34a'};">📶</span>
                            </div>
                        `;
                        item.addEventListener('click', () => {
                            const upSsid = document.getElementById('net-rep-upstream-ssid');
                            if (upSsid) upSsid.value = net.ssid || '';
                            const upPwd = document.getElementById('net-rep-upstream-pwd');
                            if (upPwd) upPwd.focus();
                            resultsBox.style.display = 'none';
                        });
                        resultsBox.appendChild(item);
                    });
                }
            } catch (err) {
                if (resultsBox) {
                    resultsBox.innerHTML = `<div style="padding:10px 14px; color:#dc2626; font-size:12px;">${err.message || 'Scan failed.'}</div>`;
                }
            } finally {
                if (btn) btn.disabled = false;
            }
        }

        async function toggleInterfacePromisc(ifaceName, enable) {
            const notice = document.getElementById('network-routing-notice');
            if (notice) {
                notice.style.color = '';
                notice.textContent = `Toggling promiscuous mode on ${ifaceName}...`;
            }
            try {
                const res = await fetch('/api/network/promisc', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ interface: ifaceName, enabled: enable })
                });
                const data = await res.json();
                if (notice) {
                    notice.style.color = data.direct_applied ? '#15803d' : '#0284c7';
                    notice.textContent = data.message;
                }
                await loadNetworkRoutingSettings();
            } catch (err) {
                if (notice) {
                    notice.style.color = '#dc2626';
                    notice.textContent = err.message || 'Failed to toggle promiscuous mode.';
                }
            }
        }
        window.toggleInterfacePromisc = toggleInterfacePromisc;

        // Wire Network & Routing event listeners
        document.querySelectorAll('input[name="network_routing_mode"]').forEach(radio => {
            radio.addEventListener('change', () => setNetworkModeUI(radio.value));
        });
        document.querySelectorAll('.network-mode-card').forEach(card => {
            card.addEventListener('click', (e) => {
                const radio = card.querySelector('input[type="radio"]');
                if (radio && e.target !== radio) {
                    radio.checked = true;
                    setNetworkModeUI(radio.value);
                }
            });
        });

        const gwWifiReveal = document.getElementById('net-gw-wifi-reveal-btn');
        if (gwWifiReveal) {
            gwWifiReveal.addEventListener('click', () => {
                const inp = document.getElementById('net-gw-wifi-pwd');
                if (inp) {
                    gwWifiPwdRevealed = !gwWifiPwdRevealed;
                    inp.type = gwWifiPwdRevealed ? 'text' : 'password';
                    gwWifiReveal.textContent = gwWifiPwdRevealed ? 'Hide' : 'Reveal';
                }
            });
        }

        const repUpReveal = document.getElementById('net-rep-up-reveal-btn');
        if (repUpReveal) {
            repUpReveal.addEventListener('click', () => {
                const inp = document.getElementById('net-rep-upstream-pwd');
                if (inp) {
                    repUpstreamPwdRevealed = !repUpstreamPwdRevealed;
                    inp.type = repUpstreamPwdRevealed ? 'text' : 'password';
                    repUpReveal.textContent = repUpstreamPwdRevealed ? 'Hide' : 'Reveal';
                }
            });
        }

        const repBoostReveal = document.getElementById('net-rep-boost-reveal-btn');
        if (repBoostReveal) {
            repBoostReveal.addEventListener('click', () => {
                const inp = document.getElementById('net-rep-boosted-pwd');
                if (inp) {
                    repBoostedPwdRevealed = !repBoostedPwdRevealed;
                    inp.type = repBoostedPwdRevealed ? 'text' : 'password';
                    repBoostReveal.textContent = repBoostedPwdRevealed ? 'Hide' : 'Reveal';
                }
            });
        }

        const repScanBtn = document.getElementById('net-rep-scan-btn');
        if (repScanBtn) repScanBtn.addEventListener('click', scanRepeaterWifi);

        const netApplyBtn = document.getElementById('net-apply-btn');
        if (netApplyBtn) netApplyBtn.addEventListener('click', saveNetworkRoutingSettings);

