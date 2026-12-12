        const defaultState = {

            mode: 'chat',

            syncChats: false,

            frontierModel: 'local'

        };



        function getSettings() {

            const raw = localStorage.getItem('perfient-settings');

            const stored = raw ? JSON.parse(raw) : {};

            return {

                ...defaultState,

                mode: ['image', 'code'].includes(stored.mode) ? stored.mode : 'chat',

                syncChats: stored.syncChats === true,

                frontierModel: typeof stored.frontierModel === 'string' ? stored.frontierModel : 'local'

            };

        }



        function saveSettings(next) {

            localStorage.setItem('perfient-settings', JSON.stringify({

                mode: ['image', 'code'].includes(next.mode) ? next.mode : 'chat',

                syncChats: next.syncChats === true,

                frontierModel: typeof next.frontierModel === 'string' ? next.frontierModel : 'local'

            }));

        }



        function setMode(mode) {

            const settings = getSettings();

            settings.mode = ['image', 'code'].includes(mode) ? mode : 'chat';

            saveSettings(settings);

            const modeSelect = document.getElementById('mode-select');

            if (modeSelect) modeSelect.value = settings.mode;

            const chatInput = document.getElementById('chat-input');

            if (chatInput) chatInput.placeholder = 'Send a message, ask a question, request code, or describe an image…';

            const attachButton = document.getElementById('attach-btn');

            if (attachButton) {

                attachButton.disabled = false;

                attachButton.title = 'Point to folder, skill, agent, plugin, or files';

            }

            const fileInput = document.getElementById('file-input');

            if (fileInput) fileInput.accept = CHAT_FILE_ACCEPT;

            const projectButton = document.getElementById('code-project');

            if (projectButton) {

                projectButton.classList.toggle('visible', settings.mode === 'code');

                projectButton.textContent = codeProject?.name || 'Choose project';

            }

        }



        function loadAppScript(appId, scriptPath) {
            if (document.querySelector('script[data-app-id="' + appId + '"]')) {
                return Promise.resolve();
            }
            const cleanTargetName = String(scriptPath || '').split('?')[0].split('/').pop();
            if (cleanTargetName) {
                const alreadyLoaded = Array.from(document.querySelectorAll('script[src]')).some((el) => {
                    const srcName = (el.getAttribute('src') || '').split('?')[0].split('/').pop();
                    return srcName && srcName === cleanTargetName;
                });
                if (alreadyLoaded) {
                    return Promise.resolve();
                }
            }
            return new Promise((resolve) => {
                const script = document.createElement('script');
                script.dataset.appId = appId;
                script.src = scriptPath;
                script.onload = () => resolve();
                script.onerror = () => {
                    console.warn('Could not load package script ' + scriptPath + ', falling back...');
                    const fallback = document.createElement('script');
                    fallback.dataset.appId = appId;
                    fallback.src = '/js/' + appId.replace('-', '_') + '.js';
                    fallback.onload = () => resolve();
                    fallback.onerror = () => resolve();
                    document.body.appendChild(fallback);
                };
                document.body.appendChild(script);
            });
        }
        window.loadAppScript = loadAppScript;

        let coreAppStates = { files: true, chat: true, photos: true, code: true, media: true, 'customer-support': true };

        async function syncAppSidelinkVisibility() {
            try {
                // Primary authority: query /api/apps for currently installed & active packages
                const appsRes = await fetch('/api/apps');
                if (appsRes.ok) {
                    const installedApps = await appsRes.json();
                    const packageMap = new Map();
                    for (const a of installedApps) {
                        const aid = a.manifest?.id || a.id;
                        packageMap.set(aid, a.enabled !== false);
                    }

                    coreAppStates['customer-support'] = packageMap.get('customer-support') === true;
                    coreAppStates.chat = packageMap.get('chat') === true;
                    coreAppStates.code = packageMap.get('code') === true;
                    coreAppStates.files = packageMap.get('files') === true;
                    coreAppStates.photos = packageMap.get('photos') === true;
                    coreAppStates.media = packageMap.get('media') === true;
                }
            } catch (err) {
                console.warn('Could not query /api/apps for sidelink state:', err);
            }

            const filesBtn = document.getElementById('file-manager-btn');
            const chatBtn = document.getElementById('chat-btn');
            const photosBtn = document.getElementById('photos-btn');
            const codeBtn = document.getElementById('code-studio-btn');
            const csBtn = document.getElementById('customer-support-btn');

            function setNavBtnVisibility(btn, isVisible) {
                if (!btn) return;
                if (isVisible) {
                    btn.removeAttribute('hidden');
                    btn.style.removeProperty('display');
                } else {
                    btn.setAttribute('hidden', '');
                    btn.style.display = 'none';
                }
            }

            setNavBtnVisibility(filesBtn, coreAppStates.files === true);
            setNavBtnVisibility(chatBtn, coreAppStates.chat === true);
            setNavBtnVisibility(photosBtn, coreAppStates.photos === true);
            setNavBtnVisibility(codeBtn, coreAppStates.code === true);
            setNavBtnVisibility(csBtn, coreAppStates['customer-support'] === true);

            // If active view is uninstalled, redirect to Hub
            const activeFiles = document.getElementById('file-manager-view')?.classList.contains('active');
            const activeChat = document.getElementById('chat-view')?.classList.contains('active');
            const activePhotos = document.getElementById('photos-view')?.classList.contains('active');
            const activeCode = document.getElementById('code-studio-view')?.classList.contains('active');
            const activeCs = document.getElementById('customer-support-view')?.classList.contains('active');

            if (activeCs && coreAppStates['customer-support'] !== true) {
                setView('hub');
            } else if (activeChat && coreAppStates.chat !== true) {
                setView('hub');
            } else if (activeFiles && coreAppStates.files !== true) {
                setView('hub');
            } else if (activeCode && coreAppStates.code !== true) {
                setView('hub');
            } else if (activePhotos && coreAppStates.photos !== true) {
                setView('hub');
            }
        }

        function setView(view) {
            if (view === 'chat' && coreAppStates.chat !== true) {
                const gotoHub = window.confirm(
                    "⚠️ The Chat App is not installed.\n\n" +
                    "To chat, please install or import the 'Chat & AI' app package from App Hub.\n\n" +
                    "Would you like to go to App Hub now?"
                );
                if (gotoHub) {
                    setView('hub');
                    if (typeof setAppHubTab === 'function') setAppHubTab('apps');
                }
                return;
            }
            if ((view === 'customer-support' || view === 'support') && coreAppStates['customer-support'] !== true) {
                const gotoHub = window.confirm(
                    "⚠️ Customer Support app is not installed.\n\n" +
                    "Please import or enable the Customer Support app package from App Hub.\n\n" +
                    "Would you like to go to App Hub now?"
                );
                if (gotoHub) {
                    setView('hub');
                    if (typeof setAppHubTab === 'function') setAppHubTab('apps');
                }
                return;
            }
            if (view === 'files' && coreAppStates.files !== true) return;
            if (view === 'photos' && coreAppStates.photos !== true) return;
            if ((view === 'code-studio' || view === 'code') && coreAppStates.code !== true) return;

            const showDash = view === 'dashboard';
            const showFiles = view === 'files';
            const showHub = view === 'hub';
            const showChat = view === 'chat';
            const showPhotos = view === 'photos';
            const showSettings = view === 'settings';
            const showCode = view === 'code-studio' || view === 'code';
            const showCs = view === 'customer-support';
            const showWorkflows = view === 'workflows';
            const showWatchdog = view === 'watchdog';

            document.getElementById('chat-view')?.classList.toggle('active', showChat);
            if (showChat && typeof window.loadAppScript === 'function') {
                window.loadAppScript('chat', '/apps/chat/chat.js');
            }
            if (showChat && typeof window.onChatViewActivated === 'function') {
                window.onChatViewActivated();
            }
            document.getElementById('dashboard-view')?.classList.toggle('active', showDash);
            if (showDash && typeof window.loadDashboardData === 'function') {
                window.loadDashboardData();
            }
            document.getElementById('file-manager-view')?.classList.toggle('active', showFiles);
            if (showFiles && typeof window.loadAppScript === 'function') {
                window.loadAppScript('files', '/apps/files/files.js');
            }
            document.getElementById('app-hub-view')?.classList.toggle('active', showHub);
            if (showHub) {
                if (typeof window.loadAgents === 'function') window.loadAgents();
                else if (typeof loadAgents === 'function') loadAgents();
                if (typeof window.loadHubExtensions === 'function') window.loadHubExtensions();
                else if (typeof loadHubExtensions === 'function') loadHubExtensions();
            }
            document.getElementById('photos-view')?.classList.toggle('active', showPhotos);
            if (showPhotos) {
                if (typeof window.loadPhotos === 'function') {
                    window.loadPhotos({ reset: true });
                } else if (typeof window.loadAppScript === 'function') {
                    window.loadAppScript('photos', '/apps/photos/photos.js').then(() => {
                        if (typeof window.loadPhotos === 'function') window.loadPhotos({ reset: true });
                    });
                }
            }
            document.getElementById('code-studio-view')?.classList.toggle('active', showCode);
            if (showCode && typeof window.loadAppScript === 'function') {
                window.loadAppScript('code', '/apps/code/code_studio.js');
            }
            document.getElementById('customer-support-view')?.classList.toggle('active', showCs);
            if (showCs) {
                if (typeof window.loadAppScript === 'function') {
                    window.loadAppScript('customer-support', '/apps/customer-support/customer_support.js').then(() => {
                        if (typeof window.loadWorkspaceData === 'function') {
                            window.loadWorkspaceData();
                        }
                    });
                } else if (typeof window.loadWorkspaceData === 'function') {
                    window.loadWorkspaceData();
                }
            }
            document.getElementById('workflows-view')?.classList.toggle('active', showWorkflows);
            if (showWorkflows && typeof window.loadWorkflowsData === 'function') {
                window.loadWorkflowsData();
            }

            document.getElementById('watchdog-view')?.classList.toggle('active', showWatchdog);
            if (showWatchdog && typeof window.initWatchdog === 'function') {
                window.initWatchdog();
            }

            const settingsView = document.getElementById('settings-view');
            if (settingsView) {
                settingsView.classList.toggle('active', showSettings);
                if (showSettings) settingsView.removeAttribute('hidden');
            }

            document.getElementById('chat-btn')?.classList.toggle('active', showChat);
            document.getElementById('dashboard-btn')?.classList.toggle('active', showDash);
            document.getElementById('dashboard-btn')?.setAttribute('aria-pressed', String(showDash));
            document.getElementById('file-manager-btn')?.classList.toggle('active', showFiles);
            document.getElementById('app-hub-btn')?.classList.toggle('active', showHub);
            document.getElementById('photos-btn')?.classList.toggle('active', showPhotos);
            document.getElementById('code-studio-btn')?.classList.toggle('active', showCode);
            document.getElementById('workflows-btn')?.classList.toggle('active', showWorkflows);
            document.getElementById('workflows-btn')?.setAttribute('aria-pressed', String(showWorkflows));
            document.getElementById('watchdog-btn')?.classList.toggle('active', showWatchdog);
            document.getElementById('watchdog-btn')?.setAttribute('aria-pressed', String(showWatchdog));
            const csBtnEl = document.getElementById('customer-support-btn');
            if (csBtnEl) {
                csBtnEl.classList.toggle('active', showCs);
                csBtnEl.setAttribute('aria-pressed', String(showCs));
            }

            const settingsBtn = document.getElementById('settings-btn');
            if (settingsBtn) settingsBtn.classList.toggle('active', showSettings);

            document.getElementById('chat-btn')?.setAttribute('aria-pressed', String(showChat));
            document.getElementById('file-manager-btn')?.setAttribute('aria-pressed', String(showFiles));
            document.getElementById('app-hub-btn')?.setAttribute('aria-pressed', String(showHub));
            document.getElementById('photos-btn')?.setAttribute('aria-pressed', String(showPhotos));
            document.getElementById('code-studio-btn')?.setAttribute('aria-pressed', String(showCode));
            if (settingsBtn) settingsBtn.setAttribute('aria-pressed', String(showSettings));

            const chatHistoryContainer = document.getElementById('chat-history-container');
            const codeProjectsContainer = document.getElementById('code-projects-container');
            if (showCode) {
                if (chatHistoryContainer) chatHistoryContainer.classList.add('hidden');
                if (codeProjectsContainer) codeProjectsContainer.classList.remove('hidden');
                if (window.loadCodeProjects) window.loadCodeProjects();
            } else {
                if (chatHistoryContainer) chatHistoryContainer.classList.remove('hidden');
                if (codeProjectsContainer) codeProjectsContainer.classList.add('hidden');
            }

            const frame = document.getElementById('file-manager-frame');
            if (showFiles && (!frame.src || frame.src === 'about:blank' || frame.src.endsWith('/about:blank'))) {
                frame.src = '/browse/';
            }
        }

        document.getElementById('code-studio-btn')?.addEventListener('click', () => {
            if (window.matchMedia('(max-width: 680px)').matches) {
                document.getElementById('sidebar').classList.remove('history-open');
                document.getElementById('history-toggle').setAttribute('aria-expanded', 'false');
            }
            setView('code-studio');
        });

        document.getElementById('chat-btn').addEventListener('click', () => {

            if (window.matchMedia('(max-width: 680px)').matches) {

                document.getElementById('sidebar').classList.remove('history-open');

                document.getElementById('history-toggle').setAttribute('aria-expanded', 'false');

            }

            setView('chat');

        });

        document.getElementById('file-manager-btn').addEventListener('click', () => {

            const frame = document.getElementById('file-manager-frame');

            if (frame && (!frame.src || frame.src === 'about:blank' || frame.src.endsWith('/about:blank'))) {

                frame.src = '/browse/';

            }

            setView('files');

        });

        document.getElementById('app-hub-btn').addEventListener('click', () => {

            document.getElementById('sidebar').classList.remove('history-open');

            document.getElementById('history-toggle').setAttribute('aria-expanded', 'false');

            setView('hub');

        });

        document.getElementById('photos-btn').addEventListener('click', () => {

            document.getElementById('sidebar').classList.remove('history-open');

            setView('photos');

            if (typeof window.loadPhotos === 'function') {
                window.loadPhotos({ reset: true });
            }

        });

        document.getElementById('watchdog-btn')?.addEventListener('click', () => {
            if (window.matchMedia('(max-width: 680px)').matches) {
                document.getElementById('sidebar').classList.remove('history-open');
                document.getElementById('history-toggle')?.setAttribute('aria-expanded', 'false');
            }
            setView('watchdog');
        });

        document.getElementById('settings-btn').addEventListener('click', () => {

            if (window.matchMedia('(max-width: 680px)').matches) {

                document.getElementById('sidebar').classList.remove('history-open');

                document.getElementById('history-toggle').setAttribute('aria-expanded', 'false');

            }

            setView('settings');

            if (typeof openSettings === 'function') openSettings();

        });

        document.getElementById('history-toggle').addEventListener('click', () => {

            const sidebar = document.getElementById('sidebar');

            const mobile = window.matchMedia('(max-width: 680px)').matches;

            const open = mobile

                ? sidebar.classList.toggle('history-open')

                : sidebar.classList.toggle('history-closed') === false;

            document.getElementById('history-toggle').setAttribute('aria-expanded', String(open));

        });

        window.matchMedia('(max-width: 680px)').addEventListener('change', event => {

            const sidebar = document.getElementById('sidebar');

            sidebar.classList.remove('history-open', 'history-closed');

            document.getElementById('history-toggle').setAttribute('aria-expanded', String(!event.matches));

        });

        const docMenu = document.getElementById('doc-menu');

        const docToast = document.getElementById('doc-toast');

        const docUploadInput = document.getElementById('doc-upload-input');

        const docCameraInput = document.getElementById('doc-camera-input');



        // Show "Take a photo" only on devices that likely have a camera (mobile).

        const hasCamera = /Android|webOS|iPhone|iPad|iPod|BlackBerry|IEMobile|Opera Mini/i.test(navigator.userAgent)

            || (navigator.mediaDevices && navigator.mediaDevices.enumerateDevices && false);

        if (!hasCamera) document.getElementById('doc-camera-opt').style.display = 'none';



        function positionDocMenu() {

            const btn = document.getElementById('add-doc-btn');

            const rect = btn.getBoundingClientRect();

            docMenu.style.left = `${rect.right + 8}px`;

            docMenu.style.top = `${rect.top}px`;

            docMenu.style.bottom = 'auto';

        }

        function toggleDocMenu(force) {

            const open = force !== undefined ? force : docMenu.classList.contains('hidden');

            if (open) positionDocMenu();

            docMenu.classList.toggle('hidden', !open);

        }

        document.getElementById('add-doc-btn').addEventListener('click', (event) => {

            event.stopPropagation(); toggleDocMenu();

        });

        document.addEventListener('click', (event) => {

            if (!docMenu.contains(event.target) && event.target.id !== 'add-doc-btn') toggleDocMenu(false);

        });

        document.getElementById('doc-upload-opt').addEventListener('click', (event) => { event.stopPropagation(); toggleDocMenu(false); docUploadInput.value = ''; docUploadInput.click(); });

        document.getElementById('doc-camera-opt').addEventListener('click', (event) => { event.stopPropagation(); toggleDocMenu(false); docCameraInput.value = ''; docCameraInput.click(); });

        docUploadInput.addEventListener('change', event => handleDocFiles(event.target));

        docCameraInput.addEventListener('change', event => handleDocFiles(event.target));



        function showDocToast(title, body, path, isError, docPath, progressState, progressValue = 0) {

            docToast.classList.toggle('error', !!isError);

            docToast.classList.toggle('success', progressState === 'success');

            docToast.innerHTML = '';

            docToast.dataset.filePath = path || '';

            const close = document.createElement('button');

            close.type = 'button'; close.className = 'doc-toast-close'; close.textContent = '×'; close.setAttribute('aria-label', 'Dismiss');

            close.addEventListener('click', () => docToast.classList.add('hidden'));

            const titleEl = document.createElement('div'); titleEl.className = 'doc-toast-title'; titleEl.textContent = title;

            const bodyEl = document.createElement('div'); bodyEl.className = 'doc-toast-body'; bodyEl.textContent = body;

            docToast.append(close, titleEl, bodyEl);

            if (progressState || title === 'Uploading…') {

                const progress = document.createElement('progress');

                progress.className = 'doc-toast-progress'; progress.max = 100;

                progress.value = progressValue;

                docToast.appendChild(progress);

            }

            if (path) { const pathEl = document.createElement('div'); pathEl.className = 'doc-toast-path'; pathEl.textContent = `Stored at: ${path}`; docToast.appendChild(pathEl); }

            if (docPath) {

                const understandBtn = document.createElement('button');

                understandBtn.className = 'doc-toast-understand'; understandBtn.textContent = 'What did the agent understand?';

                understandBtn.addEventListener('click', async () => {

                    clearTimeout(docToast._timer);

                    docToast._timer = null;

                    understandBtn.disabled = true; understandBtn.textContent = 'Reading…';

                    bodyEl.textContent = 'Reading the indexed document…';

                    try {

                        const res = await fetch('/api/documents/understand', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path: docPath }) });

                        const responseText = await res.text();

                        let data;

                        try { data = JSON.parse(responseText); }

                        catch (_) { throw new Error(`Could not read document (HTTP ${res.status}): ${responseText.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 240)}`); }

                        if (!res.ok) throw new Error(data.detail || 'Could not read document');

                        bodyEl.textContent = `${data.summary || 'Indexed, but no readable text was found.'}${data.warning ? `\n\nNote: ${data.warning}` : ''}`;

                        if (data.warning) {

                            docToast.classList.remove('success');

                            docToast.classList.add('error');

                        }

                        understandBtn.remove();

                    } catch (error) {

                        understandBtn.disabled = false; understandBtn.textContent = 'What did the agent understand?';

                        bodyEl.textContent = error.message;

                    }

                });

                docToast.appendChild(understandBtn);

            }

            docToast.classList.remove('hidden');

            clearTimeout(docToast._timer);

            if (title !== 'Uploading…') docToast._timer = setTimeout(() => docToast.classList.add('hidden'), 12000);

            return bodyEl;

        }



        function uploadFilesWithProgress(body, onProgress) {

            return new Promise((resolve, reject) => {

                const request = new XMLHttpRequest();

                request.open('POST', '/api/files/upload');

                request.timeout = 30 * 60 * 1000;

                request.upload.addEventListener('progress', event => {

                    if (event.lengthComputable && onProgress) onProgress(event.loaded, event.total, event.loaded / event.total);

                });

                request.upload.addEventListener('load', event => {

                    if (onProgress) onProgress(event.loaded || 0, event.total || 0, 1, 'processing');

                });

                request.addEventListener('load', () => {

                    let data;

                    try { data = JSON.parse(request.responseText); }

                    catch (_) {

                        if (request.status === 413) {

                            reject(new Error('The total upload request exceeds the server limit (10 GB). Each individual file must be 1 GB or smaller.'));

                            return;

                        }

                        const detail = (request.responseText || '').replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();

                        reject(new Error(detail

                            ? `Upload server returned HTTP ${request.status}: ${detail.slice(0, 240)}`

                            : `Upload server returned HTTP ${request.status} without details.`));

                        return;

                    }

                    if (request.status < 200 || request.status >= 300) {

                        reject(new Error(data.detail || `Upload failed (HTTP ${request.status}).`));

                        return;

                    }

                    resolve(data);

                });

                request.addEventListener('error', () => reject(new Error('Network error while uploading. Check the connection and try again.')));

                request.addEventListener('abort', () => reject(new Error('Upload was cancelled.')));

                request.addEventListener('timeout', () => reject(new Error('Upload timed out. Check the connection and try again.')));

                request.send(body);

            });

        }



        async function watchDocIndex(path, bodyEl) {

            for (let attempt = 0; attempt < 300; attempt++) {

                try {

                    const response = await fetch(`/api/files/index-status?path=${encodeURIComponent(path)}`);

                    const data = await response.json();

                    if (data.status === 'indexed') {

                        if (docToast.dataset.filePath === path && docToast.contains(bodyEl)) bodyEl.textContent = data.error ? `Indexed metadata only: ${data.error}` : 'Indexed and searchable.';

                        return;

                    }

                    if (data.status === 'error') {

                        if (docToast.dataset.filePath === path && docToast.contains(bodyEl)) {

                            docToast.classList.remove('success');

                            docToast.classList.add('error');

                            bodyEl.textContent = `Saved, but indexing failed: ${data.error || 'Unknown error'}`;

                        }

                        return;

                    }

                } catch (_) {}

                await new Promise(resolve => setTimeout(resolve, 2000));

            }

        }



        async function handleDocFiles(input) {

            if (!input.files.length) return;

            const files = [...input.files];

            const cameraCapture = input.id === 'doc-camera-input';

            input.value = '';

            const oversized = files.filter(file => file.size > MAX_UPLOAD_FILE_SIZE);

            if (oversized.length) {

                const names = oversized.map(file => file.name).join(', ');

                showDocToast('Upload failed', `Each file must be 1 GB or smaller. Too large: ${names}`, '', true, null, 'error', 0);

                return;

            }

            if (files.reduce((total, file) => total + file.size, 0) > MAX_UPLOAD_REQUEST_SIZE - 1024 * 1024) {

                showDocToast('Upload failed', 'The selected files exceed the 10 GB total upload limit. Upload them in smaller groups.', '', true, null, 'error', 0);

                return;

            }

            const isImage = file => cameraCapture || file.type.startsWith('image/')

                || /\.(avif|bmp|gif|heic|heif|jpe?g|png|tiff?|webp)$/i.test(file.name);

            const batches = [

                { path: 'Photos', files: files.filter(isImage), kind: 'photo' },

                { path: 'Documents', files: files.filter(file => !isImage(file)), kind: 'document' }

            ].filter(batch => batch.files.length);

            showDocToast('Uploading…', `Preparing ${files.length} file(s)…`, '');

            try {

                for (const batch of batches) {

                    const body = new FormData();

                    body.append('path', batch.path);

                    const autoNamePhoto = cameraCapture && batch.kind === 'photo';

                    if (autoNamePhoto) body.append('auto_name_images', 'true');

                    for (const file of batch.files) body.append('files', file, file.name);

                    showDocToast('Uploading…', `Uploading ${batch.files.length} ${batch.kind === 'photo' ? 'photo(s)' : 'document(s)'}…`, '');

                    const data = await uploadFilesWithProgress(body, (loaded, total, fraction, phase) => {

                        const percent = Math.round(fraction * 100);

                        const progress = docToast.querySelector('.doc-toast-progress');

                        if (progress) progress.value = percent;

                        const title = docToast.querySelector('.doc-toast-title');

                        const bodyEl = docToast.querySelector('.doc-toast-body');

                        if (phase === 'processing') {

                            if (title) title.textContent = autoNamePhoto ? 'Analyzing photo…' : 'Saving to Perfient…';

                            if (bodyEl) bodyEl.textContent = autoNamePhoto

                                ? 'Choosing a descriptive filename from the image analysis.'

                                : 'Upload sent. Waiting for Perfient to finish saving the files.';

                        } else {

                            if (title) title.textContent = `Uploading… ${percent}%`;

                            if (bodyEl) bodyEl.textContent = `${batch.files.length} ${batch.kind === 'photo' ? 'photo(s)' : 'document(s)'} · ${formatUploadBytes(loaded)} of ${formatUploadBytes(total)} sent`;

                        }

                    });



                    for (const item of data.uploaded || []) {

                        const storedPath = item.stored_at || item.path;

                        if (batch.kind === 'photo') {

                            const bodyEl = showDocToast(`Photo saved: ${item.name}`, 'Saved to Photos. Indexing image content in the background…', storedPath, false, null, 'success', 100);

                            watchDocIndex(storedPath, bodyEl);

                        } else {

                            const bodyEl = showDocToast(`Added: ${item.name}`, 'Saved to Documents. Indexing content in the background…', storedPath, false, storedPath, 'success', 100);

                            watchDocIndex(storedPath, bodyEl);

                        }

                    }

                }

                const frame = document.getElementById('file-manager-frame');

                if (frame && frame.contentWindow) { try { frame.contentWindow.postMessage('refresh', '*'); } catch (_) {} }

            } catch (error) {

                const progressValue = Number(docToast.querySelector('.doc-toast-progress')?.value || 0);

                showDocToast('Upload failed', error.message, '', true, null, 'error', progressValue);

            }

        }



        function formatUploadBytes(bytes) {

            if (!Number.isFinite(bytes) || bytes < 0) return '0 B';

            if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;

            return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;

        }



