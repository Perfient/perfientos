(() => {
    'use strict';

    let allProjects = [];
    let activeProject = null;
    let localProjectHandle = null;
    let currentChatId = null;
    let expandedProjects = new Set();
    let currentConversation = [];
    let selectedAttachments = [];
    let selectedContextItems = [];
    let isStreaming = false;
    let currentProjectAnalysis = null;
    let isTerminalAutoRun = false;
    let currentUserRole = { username: 'admin', is_admin: true };
    let activeTerminalTab = 'output';

    // Cache of chats per project: project_id -> Array of chats
    const projectChatsCache = new Map();

    // Standard GitHub Language Colors
    const GITHUB_LANG_COLORS = {
        'Python': '#3572A5',
        'JavaScript': '#f1e05a',
        'TypeScript': '#3178c6',
        'HTML': '#e34c26',
        'CSS': '#563d7c',
        'JSON': '#292929',
        'YAML': '#cb171e',
        'Markdown': '#083fa1',
        'Rust': '#dea584',
        'Go': '#00ADD8',
        'C': '#555555',
        'C++': '#f34b7d',
        'Java': '#b07219',
        'Shell': '#89e051',
        'PowerShell': '#012456',
        'SQL': '#e38c00',
        'TOML': '#9c4221',
        'Vue': '#41b883',
        'Svelte': '#ff3e00',
        'PHP': '#4F5D95',
        'Other': '#8b949e'
    };

    function createChatId() {
        if (typeof crypto !== 'undefined' && crypto.randomUUID) return crypto.randomUUID();
        return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, c => {
            const r = Math.random() * 16 | 0;
            const v = c === 'x' ? r : (r & 0x3 | 0x8);
            return v.toString(16);
        });
    }

    function getProjectId(proj) {
        if (!proj) return '';
        return (proj.path || proj.id || proj.name || '').trim();
    }

    // --- User Projects Management (Identified by Whole Path) ---
    function getLocalUserProjects() {
        try {
            return JSON.parse(localStorage.getItem('perfient-user-code-projects') || '[]');
        } catch (_) {
            return [];
        }
    }

    function setLocalUserProjects(list) {
        try {
            localStorage.setItem('perfient-user-code-projects', JSON.stringify(list));
        } catch (_) {}
    }

    async function fetchAllProjects() {
        let projects = [];
        try {
            const res = await fetch('/api/code/projects');
            if (res.ok) {
                const data = await res.json();
                projects = data.projects || [];
            }
        } catch (_) {}

        const localList = getLocalUserProjects();
        if (!projects.length && localList.length) {
            projects = localList;
        } else {
            // merge in local-only projects without duplicates (matching by whole path / id)
            for (const loc of localList) {
                const locId = getProjectId(loc);
                if (!projects.some(p => getProjectId(p) === locId)) {
                    projects.push(loc);
                }
            }
        }
        allProjects = projects;
        setLocalUserProjects(allProjects);
        updateAllProjectsDropdown();
        await renderRecentProjectsTree();
        return allProjects;
    }

    async function saveUserProject(proj, handle = null) {
        if (!proj) return;
        const projId = getProjectId(proj);
        if (!projId) return;

        // Never overwrite different projects with same name! Deduplicate by whole path / id
        const existingIdx = allProjects.findIndex(p => getProjectId(p) === projId);
        const item = {
            id: projId,
            name: proj.name,
            path: proj.path || projId,
            type: proj.type || 'box',
            permissions: proj.permissions || { write: true, execute: true },
            file_count: proj.file_count || 0,
            languages: proj.languages || [],
            modified_at: Date.now() / 1000
        };

        if (existingIdx >= 0) {
            allProjects[existingIdx] = item;
        } else {
            allProjects.unshift(item);
        }
        allProjects = allProjects.slice(0, 50);
        setLocalUserProjects(allProjects);

        // Store handle in IndexedDB keyed by project whole path / id
        if (proj.type === 'local' && handle && window.PerfientProjects) {
            localProjectHandle = handle;
            window.PerfientProjects.setLocalProject(item, handle);
            await window.PerfientProjects.saveLocalProjectHandle(handle, projId);
        }

        try {
            await fetch('/api/code/projects', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(item)
            });
        } catch (_) {}

        expandedProjects.add(projId);
        updateAllProjectsDropdown();
        await renderRecentProjectsTree();
    }

    async function removeUserProject(projId) {
        if (!projId) return;
        allProjects = allProjects.filter(p => getProjectId(p) !== projId);
        setLocalUserProjects(allProjects);
        expandedProjects.delete(projId);
        projectChatsCache.delete(projId);

        if (window.PerfientProjects?.clearLocalProjectHandle) {
            try { await window.PerfientProjects.clearLocalProjectHandle(projId); } catch (_) {}
        }

        try {
            await fetch(`/api/code/projects/${encodeURIComponent(projId)}`, { method: 'DELETE' });
        } catch (_) {}

        if (activeProject && getProjectId(activeProject) === projId) {
            activeProject = null;
            localProjectHandle = null;
            localStorage.removeItem('perfient-code-studio-project');
            document.getElementById('code-project-overview')?.classList.add('hidden');
            if (allProjects.length > 0) {
                await switchActiveProject(allProjects[0]);
            } else {
                updateAllProjectsDropdown();
                await renderRecentProjectsTree();
                startNewCodeChat(false);
            }
        } else {
            updateAllProjectsDropdown();
            await renderRecentProjectsTree();
        }
    }

    function updateAllProjectsDropdown() {
        const select = document.getElementById('code-all-projects-select');
        if (!select) return;
        select.replaceChildren();

        if (!allProjects.length) {
            const opt = document.createElement('option');
            opt.value = '';
            opt.disabled = true;
            opt.selected = true;
            opt.textContent = 'No projects created yet';
            select.appendChild(opt);
        } else {
            for (const p of allProjects) {
                const opt = document.createElement('option');
                const pId = getProjectId(p);
                opt.value = pId;
                const icon = p.type === 'local' ? '💻' : '📁';
                const displayPath = p.path ? ` — ${p.path}` : '';
                opt.textContent = `${icon} ${p.name}${displayPath}`;
                if (activeProject && getProjectId(activeProject) === pId) {
                    opt.selected = true;
                }
                select.appendChild(opt);
            }
        }

        const newOpt = document.createElement('option');
        newOpt.value = '__new__';
        newOpt.textContent = '➕ Add / Attach New Project…';
        select.appendChild(newOpt);

        if (activeProject) {
            select.value = getProjectId(activeProject);
        }
    }

    async function switchActiveProject(proj, handle = null, targetChatId = null) {
        if (!proj) return;
        activeProject = proj;
        const pId = getProjectId(proj);

        expandedProjects.add(pId);

        try {
            localStorage.setItem('perfient-code-studio-project', JSON.stringify({
                id: pId,
                type: proj.type,
                name: proj.name,
                path: proj.path || pId,
                permissions: proj.permissions || { write: true, execute: true }
            }));
            localStorage.setItem('perfient-code-project', JSON.stringify({
                id: pId,
                type: proj.type,
                name: proj.name,
                path: proj.path || pId,
                permissions: proj.permissions || { write: true, execute: true }
            }));
        } catch (_) {}

        updateAllProjectsDropdown();

        // Restore handle if local
        if (proj.type === 'local') {
            if (handle) {
                localProjectHandle = handle;
            } else if (window.PerfientProjects) {
                localProjectHandle = await window.PerfientProjects.restoreLocalProjectHandle(pId)
                    || await window.PerfientProjects.restoreLocalProjectHandle(proj.name);
            }
            if (localProjectHandle) {
                activeProject.handle = localProjectHandle;
                try {
                    let perm = await localProjectHandle.queryPermission({ mode: 'read' });
                    if (perm !== 'granted') {
                        perm = await localProjectHandle.requestPermission({ mode: 'readwrite' });
                    }
                } catch (_) {}
            }
        } else {
            localProjectHandle = null;
        }

        // Load cached overview or trigger pre-processing
        const savedOverview = localStorage.getItem(`perfient-project-analysis-${pId}`);
        if (savedOverview) {
            try {
                currentProjectAnalysis = JSON.parse(savedOverview);
                renderProjectOverview(currentProjectAnalysis);
            } catch (_) {}
        } else {
            triggerProjectPreProcessing(activeProject, localProjectHandle);
        }

        // Render hierarchical tree in sidebar & IDE workspace explorer
        await renderRecentProjectsTree();
        if (typeof refreshWorkspaceTree === 'function') {
            await refreshWorkspaceTree();
        }

        // Open chat if requested or open first chat
        if (targetChatId) {
            await openCodeChat(targetChatId);
        } else {
            const chats = projectChatsCache.get(pId) || [];
            if (chats.length > 0) {
                await openCodeChat(chats[0].id);
            } else {
                startNewCodeChat(false);
            }
        }
    }

    window.onCodeProjectUpdated = async (proj, handle) => {
        await saveUserProject(proj, handle);
        await switchActiveProject(proj, handle);
    };

    // --- Recent Projects -> Project Name -> Chats Tree (Requirement 3) ---
    async function fetchProjectChats(projectId) {
        if (!projectId) return [];
        try {
            const res = await fetch(`/api/chats?project=${encodeURIComponent(projectId)}`);
            if (res.ok) {
                const data = await res.json();
                const chats = data.chats || [];
                projectChatsCache.set(projectId, chats);
                return chats;
            }
        } catch (_) {}
        return [];
    }

    async function renderRecentProjectsTree() {
        const treeContainer = document.getElementById('code-projects-tree');
        if (!treeContainer) return;
        treeContainer.replaceChildren();

        if (!allProjects.length) {
            treeContainer.innerHTML = '<div class="history-empty">No projects yet.<br><small style="color:var(--text-muted, #888);">Click + to attach a project folder.</small></div>';
            return;
        }

        // Ensure active project is expanded by default
        if (activeProject) {
            expandedProjects.add(getProjectId(activeProject));
        }

        for (const proj of allProjects) {
            const pId = getProjectId(proj);
            const isActive = activeProject && getProjectId(activeProject) === pId;
            const isExpanded = expandedProjects.has(pId);

            const item = document.createElement('div');
            item.className = `proj-tree-item${isActive ? ' active' : ''}${isExpanded ? ' expanded' : ''}`;
            item.setAttribute('data-project-id', pId);

            // Project Row Header
            const row = document.createElement('div');
            row.className = 'proj-tree-row';

            // Toggle Chevron button
            const toggleBtn = document.createElement('button');
            toggleBtn.type = 'button';
            toggleBtn.className = 'proj-tree-toggle';
            toggleBtn.title = isExpanded ? 'Collapse chats' : 'Expand chats';
            toggleBtn.innerHTML = '<svg class="chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg>';
            toggleBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                if (expandedProjects.has(pId)) {
                    expandedProjects.delete(pId);
                } else {
                    expandedProjects.add(pId);
                }
                renderRecentProjectsTree();
            });

            // Select project button
            const selectBtn = document.createElement('button');
            selectBtn.type = 'button';
            selectBtn.className = 'proj-tree-select';
            const icon = proj.type === 'local' ? '💻' : '📁';
            selectBtn.innerHTML = `
                <span class="proj-icon">${icon}</span>
                <div class="proj-info">
                    <strong class="proj-name">${escapeHtml(proj.name)}</strong>
                    <span class="proj-path" title="${escapeHtml(proj.path || pId)}">${escapeHtml(proj.path || pId)}</span>
                </div>
            `;
            selectBtn.addEventListener('click', () => {
                switchActiveProject(proj);
            });

            // Action buttons: New Chat and Delete Project
            const actions = document.createElement('div');
            actions.className = 'proj-actions';

            const newChatBtn = document.createElement('button');
            newChatBtn.type = 'button';
            newChatBtn.className = 'proj-btn proj-new-chat-btn';
            newChatBtn.title = `New chat in ${proj.name}`;
            newChatBtn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>';
            newChatBtn.addEventListener('click', async (e) => {
                e.stopPropagation();
                await switchActiveProject(proj);
                startNewCodeChat(true);
            });

            const delProjBtn = document.createElement('button');
            delProjBtn.type = 'button';
            delProjBtn.className = 'proj-btn proj-del-btn';
            delProjBtn.title = `Remove project "${proj.name}"`;
            delProjBtn.textContent = '×';
            delProjBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                if (confirm(`Remove project "${proj.name}" from recent projects?`)) {
                    removeUserProject(pId);
                }
            });

            actions.append(newChatBtn, delProjBtn);
            row.append(toggleBtn, selectBtn, actions);
            item.appendChild(row);

            // Nested Chats Container
            const chatsContainer = document.createElement('div');
            chatsContainer.className = 'proj-tree-chats';

            // Fetch and render chats for this project
            const chats = await fetchProjectChats(pId);
            if (!chats.length) {
                const empty = document.createElement('div');
                empty.className = 'proj-chat-empty';
                empty.innerHTML = `No chats yet. <button type="button" class="proj-inline-new-chat">+ New chat</button>`;
                empty.querySelector('.proj-inline-new-chat')?.addEventListener('click', async (e) => {
                    e.stopPropagation();
                    await switchActiveProject(proj);
                    startNewCodeChat(true);
                });
                chatsContainer.appendChild(empty);
            } else {
                for (const chat of chats) {
                    const leaf = document.createElement('div');
                    const isChatActive = isActive && currentChatId === chat.id;
                    leaf.className = `proj-chat-leaf${isChatActive ? ' active' : ''}`;
                    leaf.setAttribute('data-chat-id', chat.id);
                    leaf.innerHTML = `
                        <span class="proj-chat-icon">💬</span>
                        <span class="proj-chat-title" title="${escapeHtml(chat.title || 'Untitled chat')}">${escapeHtml(chat.title || 'Untitled chat')}</span>
                        <button type="button" class="proj-chat-del" title="Delete chat">×</button>
                    `;

                    leaf.addEventListener('click', async (e) => {
                        e.stopPropagation();
                        if (!isActive) {
                            await switchActiveProject(proj, null, chat.id);
                        } else {
                            await openCodeChat(chat.id);
                        }
                    });

                    leaf.querySelector('.proj-chat-del')?.addEventListener('click', async (e) => {
                        e.stopPropagation();
                        await deleteCodeChat(chat.id, pId);
                    });

                    chatsContainer.appendChild(leaf);
                }
            }

            item.appendChild(chatsContainer);
            treeContainer.appendChild(item);
        }
    }

    function startNewCodeChat(focus = true) {
        currentChatId = null;
        currentConversation = [];
        selectedAttachments = [];
        selectedContextItems = [];
        renderCodeAttachments();

        const output = document.getElementById('code-output');
        if (output) output.replaceChildren();

        const welcome = document.getElementById('code-welcome');
        if (welcome) welcome.style.display = '';

        // Unselect active chat in tree
        document.querySelectorAll('.proj-chat-leaf').forEach(el => el.classList.remove('active'));

        const input = document.getElementById('code-input');
        if (input && focus) input.focus();
    }

    async function openCodeChat(chatId) {
        if (!chatId) return;
        currentChatId = chatId;

        // Highlight in tree
        document.querySelectorAll('.proj-chat-leaf').forEach(el => {
            el.classList.toggle('active', el.getAttribute('data-chat-id') === chatId);
        });

        try {
            const res = await fetch(`/api/chats/${encodeURIComponent(chatId)}`);
            if (!res.ok) throw new Error('Chat not found');
            const data = await res.json();
            currentConversation = data.messages || [];

            const output = document.getElementById('code-output');
            if (output) output.replaceChildren();

            const welcome = document.getElementById('code-welcome');
            if (currentConversation.length > 0) {
                if (welcome) welcome.style.display = 'none';
                for (const msg of currentConversation) {
                    appendCodeBubble(msg.role, msg.content, msg.sources || [], null, msg.timestamp || false);
                }
            } else {
                if (welcome) welcome.style.display = '';
            }
        } catch (err) {
            console.warn('Could not open chat:', err);
        }
    }

    async function deleteCodeChat(chatId, projectId = null) {
        try {
            await fetch(`/api/chats/${encodeURIComponent(chatId)}`, { method: 'DELETE' });
        } catch (_) {}

        if (currentChatId === chatId) {
            startNewCodeChat(false);
        }
        await renderRecentProjectsTree();
    }

    async function saveCurrentChat(title = null) {
        if (!currentChatId) {
            currentChatId = createChatId();
        }
        if (!title) {
            const firstUser = currentConversation.find(m => m.role === 'user');
            title = firstUser ? firstUser.content.slice(0, 45).trim() : 'Code task';
        }

        const pId = getProjectId(activeProject);
        try {
            await fetch(`/api/chats/${encodeURIComponent(currentChatId)}`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    title: title || 'New chat',
                    messages: currentConversation,
                    project: pId
                })
            });
            await renderRecentProjectsTree();
        } catch (err) {
            console.warn('Could not save chat:', err);
        }
    }

    // --- Pre-Processing & Indexing Progress Banner ---
    function setIndexingProgress(percent, statusText, stepText) {
        const banner = document.getElementById('code-indexing-banner');
        const fill = document.getElementById('code-indexing-progress-fill');
        const pctEl = document.getElementById('code-indexing-percent');
        const statusEl = document.getElementById('code-indexing-status-text');
        const stepEl = document.getElementById('code-indexing-step-label');

        if (!banner) return;
        banner.classList.remove('hidden');

        if (fill) fill.style.width = `${percent}%`;
        if (pctEl) pctEl.textContent = `${Math.round(percent)}%`;
        if (statusEl && statusText) statusEl.textContent = statusText;
        if (stepEl && stepText) stepEl.textContent = stepText;
    }

    function hideIndexingProgress() {
        const banner = document.getElementById('code-indexing-banner');
        if (banner) banner.classList.add('hidden');
    }

    async function triggerProjectPreProcessing(proj, handle = null) {
        if (!proj) return;
        const pId = getProjectId(proj);

        setIndexingProgress(10, `Indexing ${proj.name}…`, 'Scanning workspace files & directory tree…');

        try {
            let filesMap = {};

            if (proj.type === 'local' && handle) {
                setIndexingProgress(25, `Reading files from ${proj.name}…`, 'Traversing local folder and loading files into memory cache…');
                filesMap = await readAllLocalFiles(handle);
                setIndexingProgress(60, `Analyzing syntax and languages…`, `Validating ${Object.keys(filesMap).length} file(s) for syntax errors and AST health…`);

                const res = await fetch('/api/code/analyze', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        project_name: proj.name,
                        files: filesMap
                    })
                });

                if (!res.ok) throw new Error('Analysis request failed');
                const analysis = await res.json();
                setIndexingProgress(100, `Project index complete!`, `⚡ All ${analysis.total_files} files cached in memory for zero-latency retrieval.`);

                currentProjectAnalysis = analysis;
                localStorage.setItem(`perfient-project-analysis-${pId}`, JSON.stringify(analysis));
                setTimeout(() => {
                    hideIndexingProgress();
                    renderProjectOverview(analysis);
                }, 700);

            } else if (proj.type === 'box') {
                setIndexingProgress(40, `Scanning storage files in ${proj.name}…`, 'Reading files from Perfient Storage and building in-memory cache…');

                const res = await fetch('/api/code/analyze', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        project_path: proj.path || pId,
                        project_name: proj.name
                    })
                });

                if (!res.ok) throw new Error('Analysis request failed');
                const analysis = await res.json();
                setIndexingProgress(100, `Project index complete!`, `⚡ All ${analysis.total_files} files cached in memory for zero-latency retrieval.`);

                currentProjectAnalysis = analysis;
                localStorage.setItem(`perfient-project-analysis-${pId}`, JSON.stringify(analysis));
                setTimeout(() => {
                    hideIndexingProgress();
                    renderProjectOverview(analysis);
                }, 700);
            }
        } catch (err) {
            console.warn('Pre-processing warning:', err);
            hideIndexingProgress();
        }
    }

    async function readAllLocalFiles(dirHandle) {
        const filesMap = {};
        const ignoredDirs = new Set(['.git', 'node_modules', 'vendor', 'dist', 'build', '.venv', 'venv', '__pycache__', 'target']);
        const codeExtensions = new Set([
            '.py', '.js', '.ts', '.jsx', '.tsx', '.html', '.css', '.scss', '.json', '.yaml', '.yml',
            '.md', '.rs', '.go', '.c', '.cpp', '.h', '.hpp', '.java', '.sh', '.bash', '.ps1', '.sql', '.toml'
        ]);

        async function walk(directory, relPath = '') {
            for await (const [name, entry] of directory.entries()) {
                if (entry.kind === 'directory') {
                    if (!ignoredDirs.has(name) && !name.startsWith('.')) {
                        await walk(entry, relPath ? `${relPath}/${name}` : name);
                    }
                    continue;
                }
                const ext = name.includes('.') ? `.${name.split('.').pop().toLowerCase()}` : '';
                if (!codeExtensions.has(ext)) continue;

                try {
                    const file = await entry.getFile();
                    if (file.size > 500 * 1024) continue;
                    const content = await file.text();
                    const pathKey = relPath ? `${relPath}/${name}` : name;
                    filesMap[pathKey] = content;
                    if (Object.keys(filesMap).length >= 500) break;
                } catch (_) {}
            }
        }

        await walk(dirHandle);
        return filesMap;
    }

    // --- GitHub-Style Project Overview Component ---
    function renderProjectOverview(analysis) {
        if (!analysis || !activeProject) return;

        const overview = document.getElementById('code-project-overview');
        if (!overview) return;
        overview.classList.remove('hidden');

        document.getElementById('code-overview-icon').textContent = activeProject.type === 'local' ? '💻' : '📁';
        document.getElementById('code-overview-title').textContent = activeProject.name;
        document.getElementById('code-overview-type-badge').textContent = activeProject.type === 'local' ? 'Local device' : 'Perfient Storage';

        const langBar = document.getElementById('code-language-bar');
        const langLegend = document.getElementById('code-language-legend');
        langBar.replaceChildren();
        langLegend.replaceChildren();

        const languages = analysis.languages || [];
        if (!languages.length) {
            langBar.innerHTML = '<span class="language-bar-seg" style="width: 100%; background: #94a3b8;" title="Text 100%"></span>';
            langLegend.innerHTML = '<span class="language-legend-item"><span class="lang-dot" style="background:#94a3b8;"></span> Workspace text files</span>';
        } else {
            languages.forEach(l => {
                const color = l.color || GITHUB_LANG_COLORS[l.name] || '#8b949e';
                const seg = document.createElement('span');
                seg.className = 'language-bar-seg';
                seg.style.width = `${l.percentage}%`;
                seg.style.background = color;
                seg.title = `${l.name} ${l.percentage}% (${l.lines} lines)`;
                langBar.appendChild(seg);

                const item = document.createElement('span');
                item.className = 'language-legend-item';
                item.innerHTML = `<span class="lang-dot" style="background:${color};"></span> ${escapeHtml(l.name)} <strong>${l.percentage}%</strong>`;
                langLegend.appendChild(item);
            });
        }

        document.getElementById('code-stat-files').textContent = (analysis.total_files || 0).toLocaleString();
        document.getElementById('code-stat-lines').textContent = (analysis.total_lines || 0).toLocaleString();

        const bytes = analysis.total_bytes || 0;
        const sizeStr = bytes > 1024 * 1024
            ? `${(bytes / (1024 * 1024)).toFixed(1)} MB`
            : `${Math.round(bytes / 1024)} KB`;
        document.getElementById('code-stat-size').textContent = sizeStr;

        const healthCard = document.getElementById('code-stat-health-card');
        const healthVal = document.getElementById('code-stat-health');
        const errors = analysis.syntax_errors || [];
        const warnings = analysis.warnings || [];
        const totalIssues = errors.length + warnings.length;

        healthCard.className = 'overview-stat-card stat-health';
        if (totalIssues === 0) {
            healthCard.classList.add('clean');
            healthVal.textContent = '✓ 0 errors';
            document.getElementById('code-overview-diagnostics')?.classList.add('hidden');
        } else {
            healthCard.classList.add('warning');
            healthVal.textContent = errors.length ? `⚠️ ${errors.length} error(s)` : `⚠️ ${warnings.length} warning(s)`;

            const diagList = document.getElementById('code-diagnostics-list');
            const diagCount = document.getElementById('code-diagnostics-count');
            if (diagCount) diagCount.textContent = totalIssues;
            if (diagList) {
                diagList.replaceChildren();
                [...errors, ...warnings].forEach(issue => {
                    const row = document.createElement('div');
                    row.className = 'diagnostic-row';
                    const isErr = issue.severity === 'error';
                    row.innerHTML = `
                        <span class="diag-badge ${isErr ? 'error' : 'warning'}">${isErr ? 'Error' : 'Warning'}</span>
                        <span><strong>${escapeHtml(issue.file)}</strong>:${issue.line} — ${escapeHtml(issue.message)}</span>
                    `;
                    diagList.appendChild(row);
                });
            }
        }
    }

    // --- Attachment Handling & Plus Menu (Requirement 4) ---
    function toggleCodeAttachmentMenu(force) {
        const menu = document.getElementById('code-attachment-source-menu');
        const btn = document.getElementById('code-attach-btn');
        if (!menu || !btn) return;

        const isOpen = force !== undefined ? force : menu.classList.contains('hidden');
        if (isOpen) {
            menu.classList.remove('hidden');
            const rect = btn.getBoundingClientRect();
            menu.style.left = `${rect.left}px`;
            menu.style.top = `${Math.max(8, rect.top - menu.offsetHeight - 8)}px`;
            menu.style.bottom = 'auto';
        } else {
            menu.classList.add('hidden');
        }
    }

    function renderCodeAttachments() {
        const list = document.getElementById('code-attachment-list');
        if (!list) return;
        list.replaceChildren();

        const all = [
            ...selectedContextItems.map(c => ({ kind: 'context', item: c })),
            ...selectedAttachments.map(a => ({ kind: 'file', item: a }))
        ];

        for (let i = 0; i < all.length; i++) {
            const entry = all[i];
            const chip = document.createElement('div');
            chip.className = 'attachment-chip';

            const name = document.createElement('span');
            name.className = 'attachment-chip-name';
            name.textContent = entry.kind === 'context' ? entry.item.label : (entry.item.file?.name || entry.item.name || 'File');

            const remove = document.createElement('button');
            remove.type = 'button';
            remove.className = 'attachment-chip-remove';
            remove.setAttribute('aria-label', 'Remove attachment');
            remove.textContent = '×';
            remove.addEventListener('click', () => {
                if (entry.kind === 'context') {
                    selectedContextItems = selectedContextItems.filter(x => x !== entry.item);
                } else {
                    selectedAttachments = selectedAttachments.filter(x => x !== entry.item);
                }
                renderCodeAttachments();
            });

            chip.append(name, remove);
            list.appendChild(chip);
        }
    }

    function formatMarkdownSafe(md) {
        if (!md) return '';
        if (typeof window.marked !== 'undefined' && typeof window.marked.parse === 'function') {
            try { return window.marked.parse(md); } catch (_) {}
        }
        let html = escapeHtml(md);
        // Code blocks with syntax or language
        html = html.replace(/```([a-zA-Z0-9_\-\.]*)\r?\n([\s\S]*?)```/g, (m, lang, code) => {
            return `<pre class="code-block"><code class="language-${lang || 'text'}">${code}</code></pre>`;
        });
        // Inline code
        html = html.replace(/`([^`\r\n]+)`/g, '<code class="inline-code">$1</code>');
        // Bold
        html = html.replace(/\*\*([^*\r\n]+)\*\*/g, '<strong>$1</strong>');
        // Italic
        html = html.replace(/(?:^|[^*])\*([^*\r\n]+)\*/g, (m, c) => m.startsWith('*') ? `<em>${c}</em>` : `${m[0]}<em>${c}</em>`);
        // Blockquotes
        html = html.replace(/(?:^|\n)&gt;\s*([^\n]+)/g, '\n<blockquote>$1</blockquote>');
        // Unordered lists
        html = html.replace(/(?:^|\n)[ \t]*[•\*\-][ \t]+([^\n]+)/g, '\n<li>$1</li>');
        html = html.replace(/(<li>[\s\S]*?<\/li>)/g, '<ul>$1</ul>');
        html = html.replace(/<\/ul>\s*<ul>/g, '');
        // Line breaks outside <pre>
        const parts = html.split(/(<pre[\s\S]*?<\/pre>)/g);
        for (let i = 0; i < parts.length; i += 2) {
            parts[i] = parts[i].replace(/\r?\n/g, '<br>');
        }
        return parts.join('');
    }

    function appendCodeBubble(role, text, sources = [], resourceTrace = null, timestamp = null) {
        const output = document.getElementById('code-output');
        const welcome = document.getElementById('code-welcome');
        if (welcome) welcome.style.display = 'none';

        const bubble = document.createElement('div');
        bubble.className = `chat-bubble ${role}`;

        if (role === 'user') {
            const proseEl = document.createElement('div');
            proseEl.className = 'chat-prose';
            proseEl.textContent = text || '';
            bubble.appendChild(proseEl);
        } else {
            const parsed = parseCodeResponse(text || '');

            if (parsed.prose) {
                const proseEl = document.createElement('div');
                proseEl.className = 'chat-prose';
                proseEl.innerHTML = formatMarkdownSafe(parsed.prose);
                bubble.appendChild(proseEl);
            }

            if (parsed.edits.length) {
                const filesBox = document.createElement('div');
                filesBox.className = 'code-modifications-box';
                filesBox.innerHTML = `
                    <div class="code-mods-header">
                        <span>📝 Proposed File Modifications (${parsed.edits.length})</span>
                        <button type="button" class="primary-btn apply-all-btn">Apply All Files to Disk</button>
                    </div>
                `;
                filesBox.querySelector('.apply-all-btn').addEventListener('click', () => applyCodeFiles(parsed.edits));

                parsed.edits.forEach(edit => {
                    const card = document.createElement('div');
                    card.className = 'code-file-card';
                    card.innerHTML = `
                        <div class="code-file-card-header">
                            <code>📄 ${escapeHtml(edit.path)}</code>
                            <button type="button" class="secondary-btn apply-single-btn">Apply File</button>
                        </div>
                        <pre class="code-file-preview"><code>${escapeHtml(edit.content)}</code></pre>
                    `;
                    card.querySelector('.apply-single-btn').addEventListener('click', () => applyCodeFiles([edit]));
                    filesBox.appendChild(card);
                });
                bubble.appendChild(filesBox);
            }

            if (parsed.commands.length) {
                const cmdsBox = document.createElement('div');
                cmdsBox.className = 'code-commands-box';
                cmdsBox.innerHTML = '<div class="code-cmds-header">⚡ Suggested Sandbox Commands</div>';

                parsed.commands.forEach(cmd => {
                    const row = document.createElement('div');
                    row.className = 'code-cmd-row';
                    row.innerHTML = `
                        <code>$ ${escapeHtml(cmd)}</code>
                        <button type="button" class="primary-btn run-cmd-btn">Run in Sandbox</button>
                    `;
                    row.querySelector('.run-cmd-btn').addEventListener('click', () => executeTerminalCommand(cmd));
                    cmdsBox.appendChild(row);
                });
                bubble.appendChild(cmdsBox);

                if (role === 'assistant' && isTerminalAutoRun && parsed.commands.length > 0) {
                    setTimeout(() => {
                        executeTerminalCommand(parsed.commands[0]);
                    }, 500);
                }
            }
        }

        if (timestamp !== false) {
            const timeEl = document.createElement('div');
            timeEl.className = 'chat-timestamp';
            timeEl.textContent = new Date(timestamp || Date.now()).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
            bubble.appendChild(timeEl);
        }

        if (output) {
            output.appendChild(bubble);
            output.scrollTop = output.scrollHeight;
        }
        return bubble;
    }

    function cleanParsedPathOrCmd(raw) {
        return (raw || '').trim().replace(/^[*_`'"\s]+|[*_`'"\s]+$/g, '').trim();
    }

    function parseCodeResponse(text) {
        const filePattern = /(?:^|\n)(?:\*\*|##\s*)?PERFIENT_FILE:?\*?\*?\s*`?([^\r\n`]+)`?\r?\n```[^\r\n]*\r?\n([\s\S]*?)\r?\n```/g;
        const edits = [...text.matchAll(filePattern)]
            .map(m => ({ path: cleanParsedPathOrCmd(m[1]).replace(/\\/g, '/'), content: m[2] }))
            .filter(e => e.path);

        const cmdPattern = /(?:^|\n)(?:\*\*|##\s*)?PERFIENT_COMMAND:?\*?\*?\s*`?([^\r\n`]+)`?/g;
        const commands = [...text.matchAll(cmdPattern)].map(m => cleanParsedPathOrCmd(m[1])).filter(Boolean);

        let prose = text.replace(filePattern, '').replace(cmdPattern, '').trim();
        return { edits, commands, prose };
    }

    function escapeHtml(str) {
        return (str || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    }

    async function applyCodeFiles(files) {
        if (!activeProject) {
            alert('Please select an active project folder before applying modifications.');
            return;
        }
        try {
            const pId = getProjectId(activeProject);
            if (activeProject.type === 'local') {
                if (!window.PerfientProjects || !window.PerfientProjects.localProjectHandle) {
                    await window.PerfientProjects?.restoreLocalProjectHandle(pId);
                }
                if (!window.PerfientProjects?.applyLocalProjectEdits) {
                    throw new Error('Local file editor is unavailable. Please reattach folder.');
                }
                await window.PerfientProjects.applyLocalProjectEdits(files);
                appendCodeBubble('assistant', `✅ Applied ${files.length} file change(s) directly to local device project **${activeProject.name}**:\n${files.map(p => `• \`${p.path}\``).join('\n')}`, [], null, Date.now());
            } else {
                const res = await fetch('/api/code/apply', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        project_path: activeProject.path || pId,
                        files,
                        user_approved: true
                    })
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Could not apply file changes');
                appendCodeBubble('assistant', `✅ Applied ${data.written.length} file change(s) directly to Storage project **${activeProject.name}**:\n${data.written.map(p => `• \`${p}\``).join('\n')}`, [], null, Date.now());
                if (typeof refreshWorkspaceTree === 'function') {
                    await refreshWorkspaceTree();
                }
                if (typeof reloadOpenTabsAfterApply === 'function') {
                    await reloadOpenTabsAfterApply(data.written);
                }
            }
        } catch (err) {
            alert(`File apply error: ${err.message}`);
        }
    }

    async function executeTerminalCommand(command) {
        const drawer = document.getElementById('code-terminal-drawer');
        const body = document.getElementById('code-terminal-body');
        const footer = document.getElementById('code-terminal-footer');
        const restrictedBanner = document.getElementById('code-terminal-restricted-banner');
        const fixBtn = document.getElementById('code-terminal-fix-btn');
        const errCodeEl = document.getElementById('code-terminal-err-code');
        const autoFixToggle = document.getElementById('code-terminal-autofix-toggle');

        if (drawer) drawer.classList.remove('hidden');
        if (footer) footer.classList.add('hidden');
        if (restrictedBanner) restrictedBanner.classList.add('hidden');
        if (body) body.textContent = `$ ${command}\n\nExecuting in sandbox container…\n`;

        const projectPath = activeProject ? (activeProject.path || getProjectId(activeProject) || '.') : '.';

        try {
            const res = await fetch('/api/code/execute', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    project_path: projectPath,
                    command,
                    user_approved: true
                })
            });
            let data = {};
            try {
                data = await res.json();
            } catch (_) {}

            if (!res.ok) {
                const isRestricted = res.status === 400 && (
                    res.headers.get('X-Restricted-Command') ||
                    (data.detail && /restricted|not permitted/i.test(data.detail))
                );

                if (isRestricted) {
                    const restrictedCmd = res.headers.get('X-Restricted-Command') || (command.trim().split(/\s+/)[0] || 'command');
                    if (body) {
                        body.textContent = `$ ${command}\n\n⚠️ Security Restriction: ${data.detail || `Command '${restrictedCmd}' is restricted by terminal security policy.`}\n\nYou can click below to allow this command immediately, or configure execution permissions in App Hub > Code Studio.`;
                    }
                    if (restrictedBanner) {
                        const cmdNameEl = document.getElementById('restricted-command-name');
                        if (cmdNameEl) cmdNameEl.textContent = restrictedCmd;
                        restrictedBanner.classList.remove('hidden');

                        const allowBtn = document.getElementById('terminal-allow-btn');
                        if (allowBtn) {
                            allowBtn.disabled = false;
                            allowBtn.textContent = '🔓 Remove Restriction & Run';
                            allowBtn.onclick = async () => {
                                allowBtn.disabled = true;
                                allowBtn.textContent = 'Unblocking…';
                                try {
                                    const allowRes = await fetch('/api/code/allow-command', {
                                        method: 'POST',
                                        headers: { 'Content-Type': 'application/json' },
                                        body: JSON.stringify({ command: restrictedCmd })
                                    });
                                    const allowData = await allowRes.json().catch(() => ({}));
                                    if (!allowRes.ok) throw new Error(allowData.detail || 'Failed to unblock command');
                                    restrictedBanner.classList.add('hidden');
                                    if (body) body.textContent = `$ ${command}\n\n✅ '${restrictedCmd}' added to allowed commands. Re-executing now…\n`;
                                    await executeTerminalCommand(command);
                                } catch (allowErr) {
                                    alert(`Could not unblock command: ${allowErr.message}`);
                                    allowBtn.disabled = false;
                                    allowBtn.textContent = '🔓 Remove Restriction & Run';
                                }
                            };
                        }

                        const cfgBtn = document.getElementById('terminal-cfg-btn');
                        if (cfgBtn) {
                            cfgBtn.onclick = () => {
                                if (typeof window.openTerminalSettings === 'function') {
                                    window.openTerminalSettings();
                                } else {
                                    if (typeof setView === 'function') setView('hub');
                                    if (typeof setAppHubTab === 'function') setAppHubTab('apps');
                                }
                            };
                        }
                    }
                    return;
                }

                throw new Error(data.detail || 'Command execution failed');
            }

            const code = data.exit_code ?? data.return_code ?? 0;
            const dur = data.duration_seconds ? ` in ${data.duration_seconds}s` : '';

            if (body) {
                let out = `$ ${command}\n\n`;
                if (data.stdout) out += `[stdout]\n${data.stdout}\n`;
                if (data.stderr) out += `[stderr]\n${data.stderr}\n`;
                out += `\n[Exited with code ${code}${dur}]`;
                body.textContent = out;
            }

            const isError = (code !== 0) || (data.stderr && (data.stderr.includes('ERROR') || data.stderr.includes('Error') || data.stderr.includes('FAILED') || data.stderr.includes('Traceback')));
            if (isError) {
                if (errCodeEl) errCodeEl.textContent = `exit code ${code}`;
                if (footer) footer.classList.remove('hidden');

                if (fixBtn) {
                    fixBtn.onclick = () => triggerAutoFixError(command, code, data.stdout, data.stderr);
                }

                // If Auto-fix toggle is enabled, automatically trigger the AI fix in Code Studio
                if (autoFixToggle?.checked) {
                    setTimeout(() => {
                        triggerAutoFixError(command, code, data.stdout, data.stderr);
                    }, 600);
                }
            }
        } catch (err) {
            if (body) body.textContent += `\n⚠️ Error: ${err.message}`;
            if (footer) footer.classList.remove('hidden');
            if (errCodeEl) errCodeEl.textContent = 'error';
            if (fixBtn) {
                fixBtn.onclick = () => triggerAutoFixError(command, -1, '', err.message);
            }
        }
    }

    function updateTerminalUserRoleUI() {
        const badge = document.getElementById('terminal-user-role-badge');
        const roleLabel = document.getElementById('terminal-interactive-role-name');
        const prefix = document.getElementById('terminal-prompt-prefix');

        const roleText = currentUserRole.is_admin ? 'Admin' : 'Standard';
        const userText = currentUserRole.username || (currentUserRole.is_admin ? 'admin' : 'user');

        if (badge) {
            badge.textContent = roleText;
            badge.className = `terminal-role-badge ${currentUserRole.is_admin ? 'admin' : 'standard'}`;
        }
        if (roleLabel) {
            roleLabel.textContent = `${userText} (${roleText})`;
        }
        if (prefix) {
            prefix.textContent = `${userText}:${currentUserRole.is_admin ? '~#' : '~$'} `;
            prefix.className = `terminal-prompt-prefix ${currentUserRole.is_admin ? 'admin' : 'standard'}`;
        }
    }

    function switchTerminalTab(tab) {
        activeTerminalTab = tab;
        const outTab = document.getElementById('terminal-tab-output');
        const interTab = document.getElementById('terminal-tab-interactive');
        const outPanel = document.getElementById('terminal-panel-output');
        const interPanel = document.getElementById('terminal-panel-interactive');

        if (tab === 'interactive') {
            outTab?.classList.remove('active');
            interTab?.classList.add('active');
            outPanel?.classList.add('hidden');
            interPanel?.classList.remove('hidden');
            document.getElementById('terminal-cli-input')?.focus();
        } else {
            interTab?.classList.remove('active');
            outTab?.classList.add('active');
            interPanel?.classList.add('hidden');
            outPanel?.classList.remove('hidden');
        }
    }

    async function runInteractiveTerminalCommand(command) {
        const log = document.getElementById('terminal-interactive-body');
        const promptSymbol = currentUserRole.is_admin ? '#' : '$';
        const userPrompt = `${currentUserRole.username || 'user'}:~${promptSymbol} ${command}`;

        if (log) {
            log.textContent += `\n\n${userPrompt}\nExecuting…`;
            log.scrollTop = log.scrollHeight;
        }

        const projectPath = activeProject ? (activeProject.path || getProjectId(activeProject) || '.') : '.';

        try {
            const res = await fetch('/api/code/execute', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    project_path: projectPath,
                    command,
                    user_approved: true
                })
            });
            let data = {};
            try {
                data = await res.json();
            } catch (_) {}

            if (!res.ok) {
                const isRestricted = (res.status === 400 || res.status === 403) && (
                    res.headers.get('X-Restricted-Command') ||
                    (data.detail && /restricted|not permitted|requires Administrator/i.test(data.detail))
                );

                if (log) {
                    if (isRestricted) {
                        const restrictedCmd = res.headers.get('X-Restricted-Command') || (command.trim().split(/\s+/)[0] || 'command');
                        log.textContent += `\n⚠️ Security Policy: ${data.detail || `Command '${restrictedCmd}' is restricted.`}`;
                        if (!currentUserRole.is_admin) {
                            log.textContent += `\nℹ️ Note: You are logged in with a Standard account. Privileged commands (sudo, user management, system reboot) require an Admin account.`;
                        }
                    } else {
                        log.textContent += `\n⚠️ Error: ${data.detail || 'Execution failed'}`;
                    }
                    log.scrollTop = log.scrollHeight;
                }
                return;
            }

            const code = data.exit_code ?? data.return_code ?? 0;
            const dur = data.duration_seconds ? ` in ${data.duration_seconds}s` : '';

            if (log) {
                let out = '';
                if (data.stdout) out += `\n${data.stdout.trimEnd()}`;
                if (data.stderr) out += `\n[stderr]\n${data.stderr.trimEnd()}`;
                out += `\n[Exited with code ${code}${dur}]`;
                log.textContent += out;
                log.scrollTop = log.scrollHeight;
            }
        } catch (err) {
            if (log) {
                log.textContent += `\n⚠️ Error: ${err.message}`;
                log.scrollTop = log.scrollHeight;
            }
        }
    }

    function triggerAutoFixError(command, exitCode, stdout, stderr) {
        const errorDetails = (stderr || stdout || '').trim();
        const fixPrompt = `The previous terminal sandbox command failed (exit code ${exitCode}):\n` +
            `\`$ ${command}\`\n\n` +
            (errorDetails ? `[Sandbox Output]\n\`\`\`\n${errorDetails}\n\`\`\`\n\n` : '') +
            `Please automatically fix this error: diagnose what went wrong, create or modify any required files using PERFIENT_FILE, and give the corrected command using PERFIENT_COMMAND.`;

        const input = document.getElementById('code-input');
        if (input) {
            input.value = fixPrompt;
            sendCodeMessage();
        }
    }

    async function sendCodeMessage() {
        if (isStreaming) return;
        const input = document.getElementById('code-input');
        const prompt = (input?.value || '').trim();
        if (!prompt && !selectedAttachments.length && !selectedContextItems.length) return;

        input.value = '';
        input.style.height = 'auto';

        const sendBtn = document.getElementById('code-send');
        if (sendBtn) sendBtn.disabled = true;
        isStreaming = true;

        appendCodeBubble('user', prompt, [], null, Date.now());

        const modelChoice = document.getElementById('code-frontier-model-select')?.value || 'Qwen2.5-Coder-7B-Instruct-GGUF';
        const modelLabel = modelChoice.includes('/') ? modelChoice : (modelChoice.includes('router') ? 'Smart Router' : (modelChoice.includes('Coder') ? 'Qwen 2.5 Coder' : 'Local model'));

        const statusEl = document.createElement('div');
        statusEl.className = 'chat-bubble status';
        statusEl.textContent = `Connecting to ${modelLabel} & inspecting project…`;
        document.getElementById('code-output').appendChild(statusEl);

        try {
            let projectSnapshot = null;
            if (activeProject?.type === 'local') {
                if (window.PerfientProjects) {
                    try {
                        projectSnapshot = await window.PerfientProjects.readLocalProjectSnapshot(prompt);
                    } catch (snapErr) {
                        console.warn('Could not read local project snapshot:', snapErr);
                    }
                }
            }

            // Prepare attached files payload
            const rawAttachments = [];
            for (const att of selectedAttachments) {
                if (att.file) {
                    try {
                        const content = await att.file.text();
                        rawAttachments.push({ name: att.file.name, content });
                    } catch (_) {}
                }
            }

            // Prepare attached folder contents payload
            for (const ctx of selectedContextItems) {
                if (ctx.type === 'folder' && ctx.files) {
                    for (const [p, c] of Object.entries(ctx.files)) {
                        rawAttachments.push({ name: `${ctx.name}/${p}`, content: c });
                    }
                }
            }

            const pId = getProjectId(activeProject);
            const payload = {
                prompt,
                mode: 'code',
                agent: 'coding',
                model: modelChoice,
                frontier_model: modelChoice,
                project_path: activeProject?.type === 'box' ? activeProject.path : null,
                project_context: projectSnapshot,
                code_allow_write: true,
                code_allow_execute: true,
                history: currentConversation.slice(-6),
                attachments: rawAttachments,
                client_timezone: (() => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || null; } catch (_) { return null; } })(),
                client_utc_offset_minutes: -new Date().getTimezoneOffset()
            };

            // Clear attachments once sent
            selectedAttachments = [];
            selectedContextItems = [];
            renderCodeAttachments();

            const response = await fetch('/api/chat/stream', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'Accept': 'text/event-stream' },
                body: JSON.stringify(payload)
            });

            if (!response.ok) {
                const err = await response.json();
                throw new Error(err.detail || 'Streaming request failed');
            }

            const reader = response.body.getReader();
            const decoder = new TextDecoder();
            let buffer = '';
            let streamBubble = null;
            let streamedText = '';

            while (true) {
                const { value: chunk, done } = await reader.read();
                if (done) break;
                buffer += decoder.decode(chunk, { stream: true });
                const frames = buffer.split('\n\n');
                buffer = frames.pop() || '';

                for (const frame of frames) {
                    const line = frame.split('\n').find(l => l.startsWith('data: '));
                    if (!line) continue;
                    let event = null;
                    try {
                        event = JSON.parse(line.slice(6));
                    } catch (_) {
                        continue;
                    }

                    if (event.type === 'plan' && event.plan) {
                        renderAgentPlanBanner(event.plan);
                    } else if (event.type === 'error') {
                        statusEl?.remove();
                        if (streamBubble) streamBubble.remove();
                        appendCodeBubble('assistant', event.message || 'An error occurred during code generation.', [], null, Date.now());
                    } else if (event.type === 'status') {
                        if (statusEl) {
                            statusEl.textContent = `⚡ ${event.message}`;
                        } else if (!streamBubble) {
                            streamBubble = appendCodeBubble('assistant', `*${event.message}*`, [], null, false);
                        } else {
                            const proseEl = streamBubble.querySelector('.chat-prose');
                            if (proseEl) proseEl.innerHTML = formatMarkdownSafe(`*${event.message}*`);
                        }
                    } else if (event.type === 'chunk') {
                        statusEl?.remove();
                        streamedText += event.text || '';
                        if (!streamBubble) {
                            streamBubble = appendCodeBubble('assistant', streamedText, [], null, false);
                        } else {
                            const proseEl = streamBubble.querySelector('.chat-prose');
                            if (proseEl) proseEl.innerHTML = formatMarkdownSafe(streamedText);
                        }
                    } else if (event.type === 'result') {
                        statusEl?.remove();
                        const data = event.data || {};
                        if (data.credits_used !== undefined && window.refreshCreditBalance) { window.refreshCreditBalance(); }
                        const content = data.content || streamedText;
                        if (streamBubble) streamBubble.remove();
                        const finalBubble = appendCodeBubble('assistant', content, data.sources || [], data.resource_trace, data.timestamp || Date.now());

                        if (data.duration_formatted) {
                            const timeEl = finalBubble.querySelector('.chat-timestamp');
                            if (timeEl) {
                                const badge = document.createElement('span');
                                badge.className = 'chat-duration-badge';
                                badge.textContent = `⏱️ ${data.duration_formatted}`;
                                timeEl.prepend(badge);
                            }
                        }

                        currentConversation.push({ role: 'user', content: prompt });
                        currentConversation.push({ role: 'assistant', content });

                        // Persist to database under active project
                        await saveCurrentChat();
                    }
                }
            }
        } catch (error) {
            statusEl?.remove();
            const errDetail = error.message === 'Load failed'
                ? 'Network connection closed or timed out. Please check that Lemonade / Qwen Coder is running.'
                : error.message;
            appendCodeBubble('assistant', `⚠️ Could not complete code request: ${errDetail}`, [], null, Date.now());
        } finally {
            if (sendBtn) sendBtn.disabled = false;
            isStreaming = false;
        }
    }

    // Initialize Event Listeners
    async function initCodeStudio() {
        try {
            const sRes = await fetch('/api/settings', { cache: 'no-store' });
            if (sRes.ok) {
                const sData = await sRes.json();
                isTerminalAutoRun = Boolean(sData.terminal_auto_run);
            }
        } catch (_) {}

        try {
            const uRes = await fetch('/api/users', { cache: 'no-store' });
            if (uRes.ok) {
                const uData = await uRes.json();
                currentUserRole = {
                    username: uData.current_user || 'admin',
                    is_admin: Boolean(uData.is_admin)
                };
                updateTerminalUserRoleUI();
            }
        } catch (_) {}

        await fetchAllProjects();

        // Restore active project
        let restored = null;
        try {
            const raw = localStorage.getItem('perfient-code-studio-project') || localStorage.getItem('perfient-code-project');
            if (raw) restored = JSON.parse(raw);
        } catch (_) {}

        if (restored && allProjects.some(p => getProjectId(p) === getProjectId(restored))) {
            const matched = allProjects.find(p => getProjectId(p) === getProjectId(restored));
            await switchActiveProject(matched);
        } else if (allProjects.length > 0) {
            await switchActiveProject(allProjects[0]);
        } else {
            updateAllProjectsDropdown();
            await renderRecentProjectsTree();
            startNewCodeChat(false);
        }

        // All Projects Dropdown change
        document.getElementById('code-all-projects-select')?.addEventListener('change', async (e) => {
            const val = e.target.value;
            if (val === '__new__') {
                document.getElementById('code-project-picker')?.showModal();
                if (activeProject) e.target.value = getProjectId(activeProject);
            } else {
                const target = allProjects.find(p => getProjectId(p) === val);
                if (target) await switchActiveProject(target);
            }
        });

        // Add project button in top bar
        document.getElementById('code-add-project-top-btn')?.addEventListener('click', () => {
            document.getElementById('code-project-picker')?.showModal();
        });

        // Add project button in sidebar
        document.getElementById('code-add-project-sidebar-btn')?.addEventListener('click', () => {
            document.getElementById('code-project-picker')?.showModal();
        });

        // Re-index button
        document.getElementById('code-reindex-btn')?.addEventListener('click', () => {
            if (activeProject) {
                triggerProjectPreProcessing(activeProject, localProjectHandle);
            }
        });

        // Overview collapse / expand toggle
        document.getElementById('code-overview-toggle-btn')?.addEventListener('click', () => {
            const body = document.getElementById('code-overview-body');
            const btn = document.getElementById('code-overview-toggle-btn');
            if (body) {
                const isCollapsed = body.classList.toggle('collapsed');
                if (btn) btn.textContent = isCollapsed ? '▸' : '▾';
            }
        });

        // Health card: click to toggle syntax diagnostics
        document.getElementById('code-stat-health-card')?.addEventListener('click', () => {
            const diag = document.getElementById('code-overview-diagnostics');
            if (diag) diag.classList.toggle('hidden');
        });

        // Quick action chips
        document.querySelectorAll('.code-quick-chip').forEach(chip => {
            chip.addEventListener('click', () => {
                const prompt = chip.getAttribute('data-code-prompt');
                const input = document.getElementById('code-input');
                if (input && prompt) {
                    input.value = prompt;
                    sendCodeMessage();
                }
            });
        });

        // Terminal Drawer
        document.getElementById('code-terminal-toggle-btn')?.addEventListener('click', () => {
            const drawer = document.getElementById('code-terminal-drawer');
            if (drawer) {
                drawer.classList.toggle('hidden');
                if (!drawer.classList.contains('hidden')) {
                    if (activeTerminalTab === 'interactive') {
                        document.getElementById('terminal-cli-input')?.focus();
                    }
                }
            }
        });
        document.getElementById('code-terminal-close')?.addEventListener('click', () => {
            document.getElementById('code-terminal-drawer')?.classList.add('hidden');
            document.getElementById('code-terminal-footer')?.classList.add('hidden');
            document.getElementById('code-terminal-restricted-banner')?.classList.add('hidden');
        });

        // Terminal Tabs (Output & Logs vs Interactive Shell)
        document.getElementById('terminal-tab-output')?.addEventListener('click', () => switchTerminalTab('output'));
        document.getElementById('terminal-tab-interactive')?.addEventListener('click', () => switchTerminalTab('interactive'));

        // Interactive Terminal Command Execution
        document.getElementById('terminal-input-form')?.addEventListener('submit', async (e) => {
            e.preventDefault();
            const cliInput = document.getElementById('terminal-cli-input');
            const runBtn = document.getElementById('terminal-run-btn');
            const command = (cliInput?.value || '').trim();
            if (!command) return;

            cliInput.value = '';
            if (runBtn) runBtn.disabled = true;

            await runInteractiveTerminalCommand(command);

            if (runBtn) runBtn.disabled = false;
            cliInput.focus();
        });

        // Send message
        document.getElementById('code-send')?.addEventListener('click', sendCodeMessage);
        document.getElementById('code-input')?.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                sendCodeMessage();
            }
        });

        // Plus Button: Toggles Attachment Source Menu (Requirement 4)
        document.getElementById('code-attach-btn')?.addEventListener('click', (e) => {
            e.stopPropagation();
            toggleCodeAttachmentMenu();
        });

        // Option 1: Upload files from device
        document.getElementById('code-attach-device-files-opt')?.addEventListener('click', () => {
            toggleCodeAttachmentMenu(false);
            const fi = document.getElementById('code-file-input');
            if (fi) {
                fi.value = '';
                fi.click();
            }
        });

        // Option 2: Attach folder from device
        document.getElementById('code-attach-device-folder-opt')?.addEventListener('click', async () => {
            toggleCodeAttachmentMenu(false);
            if (window.showDirectoryPicker) {
                try {
                    const handle = await window.showDirectoryPicker({ mode: 'read' });
                    const files = await readAllLocalFiles(handle);
                    selectedContextItems.push({
                        type: 'folder',
                        name: handle.name,
                        label: `📁 ${handle.name} (${Object.keys(files).length} files)`,
                        files
                    });
                    renderCodeAttachments();
                } catch (err) {
                    if (err.name !== 'AbortError') console.warn('Folder picker cancelled:', err);
                }
            } else {
                const fldr = document.getElementById('code-folder-input');
                if (fldr) {
                    fldr.value = '';
                    fldr.click();
                }
            }
        });

        // Option 3: Choose files from Storage
        document.getElementById('code-attach-box-files-opt')?.addEventListener('click', () => {
            toggleCodeAttachmentMenu(false);
            window._codeBoxPickerCallback = (files) => {
                for (const f of files) {
                    selectedAttachments.push(f);
                }
                renderCodeAttachments();
            };
            const picker = document.getElementById('box-file-picker');
            if (picker) {
                const useFldr = document.getElementById('box-picker-use-folder');
                if (useFldr) useFldr.hidden = true;
                picker.showModal();
                if (typeof window.loadBoxPicker === 'function') window.loadBoxPicker('.');
            }
        });

        // Option 4: Point to Storage folder
        document.getElementById('code-attach-box-folder-opt')?.addEventListener('click', () => {
            toggleCodeAttachmentMenu(false);
            window._codeBoxPickerFolderCallback = (path, name) => {
                selectedContextItems.push({
                    type: 'folder',
                    path,
                    name,
                    label: `📁 Storage: ${name}`
                });
                renderCodeAttachments();
            };
            const picker = document.getElementById('box-file-picker');
            if (picker) {
                const useFldr = document.getElementById('box-picker-use-folder');
                if (useFldr) useFldr.hidden = false;
                picker.showModal();
                if (typeof window.loadBoxPicker === 'function') window.loadBoxPicker('.');
            }
        });

        // File input change
        document.getElementById('code-file-input')?.addEventListener('change', (e) => {
            for (const file of e.target.files) {
                selectedAttachments.push({ file });
            }
            renderCodeAttachments();
            e.target.value = '';
        });

        // Folder input fallback change
        document.getElementById('code-folder-input')?.addEventListener('change', async (e) => {
            const files = {};
            let folderName = 'Folder';
            for (const file of e.target.files) {
                const path = file.webkitRelativePath || file.name;
                const rootName = path.split('/')[0];
                if (rootName) folderName = rootName;
                try {
                    files[path] = await file.text();
                } catch (_) {}
            }
            if (Object.keys(files).length > 0) {
                selectedContextItems.push({
                    type: 'folder',
                    name: folderName,
                    label: `📁 ${folderName} (${Object.keys(files).length} files)`,
                    files
                });
                renderCodeAttachments();
            }
            e.target.value = '';
        });

        // Close attachment menu on outside click
        document.addEventListener('click', (e) => {
            const menu = document.getElementById('code-attachment-source-menu');
            const btn = document.getElementById('code-attach-btn');
            if (menu && !menu.classList.contains('hidden') && !menu.contains(e.target) && !btn?.contains(e.target)) {
                menu.classList.add('hidden');
            }
        });

        initAntigravityIdeWorkbench();
    }

    // =========================================================================
    // Antigravity-Style IDE Workbench: Explorer, Editor, Preview, & Builder
    // =========================================================================
    const openEditorTabs = new Map(); // path -> { path, content, savedContent, language, dirty }
    let activeEditorTabPath = null;
    const expandedExplorerDirs = new Set();

    function getActiveBoxWorkspacePath() {
        if (!activeProject) return 'apps';
        if (activeProject.type === 'local') return null;
        return activeProject.path || getProjectId(activeProject) || '.';
    }

    function renderAgentPlanBanner(plan) {
        const banner = document.getElementById('code-agent-plan-banner');
        const stepsEl = document.getElementById('code-agent-plan-steps');
        const statusEl = document.getElementById('code-agent-plan-status');
        if (!banner || !stepsEl) return;
        const tasks = Array.isArray(plan?.tasks) ? plan.tasks : [];
        if (!tasks.length) {
            banner.classList.add('hidden');
            return;
        }
        banner.classList.remove('hidden');
        stepsEl.replaceChildren();
        let allDone = true;
        for (const t of tasks) {
            const li = document.createElement('li');
            const st = t.status || 'pending';
            li.className = st;
            const icon = st === 'done' ? '✓' : (st === 'running' ? '⏳' : '○');
            li.textContent = `${icon} ${t.label || t.title || t.stage || 'Step'}`;
            stepsEl.appendChild(li);
            if (st !== 'done') allDone = false;
        }
        if (statusEl) {
            statusEl.textContent = allDone ? 'Complete' : (plan.intent_label || 'Running…');
        }
    }

    function updateRootPillsUI(projectPath) {
        const pills = document.querySelectorAll('#code-root-pills .code-root-pill');
        const norm = (projectPath || '.').replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
        pills.forEach(btn => {
            const root = btn.getAttribute('data-root');
            const isMatch = root === '.' ? (norm === '.' || norm === '' || norm === 'data') : (norm === root || norm.startsWith(`${root}/`));
            btn.classList.toggle('active', isMatch);
        });
    }

    async function openPerfientRootFolder(rootPath, displayName) {
        const clean = (rootPath || '.').trim();
        const label = displayName || (clean === '.' ? 'PerfientOS data/' : `data/${clean}`);
        const proj = {
            id: clean,
            name: label,
            path: clean,
            type: 'box',
            permissions: { write: true, execute: true }
        };
        await saveUserProject(proj);
        await switchActiveProject(proj);
        await refreshWorkspaceTree();
    }

    async function refreshWorkspaceTree(searchQuery = '') {
        const treeEl = document.getElementById('code-file-tree');
        const rootLabel = document.getElementById('code-explorer-root-label');
        if (!treeEl) return;

        const wsPath = getActiveBoxWorkspacePath();
        if (wsPath === null) {
            if (rootLabel) rootLabel.textContent = `LOCAL: ${activeProject?.name || ''}`;
            treeEl.innerHTML = '<div class="code-tree-empty">Local device folder attached. Use AI chat or + to attach files, or click a PerfientOS folder above (Apps, Agents, Workflows, Skills) to browse <code>data/</code>.</div>';
            return;
        }

        if (rootLabel) rootLabel.textContent = wsPath === '.' ? 'DATA/' : wsPath.toUpperCase();
        updateRootPillsUI(wsPath);

        if (searchQuery && searchQuery.trim()) {
            try {
                const res = await fetch(`/api/code/workspace/search?project_path=${encodeURIComponent(wsPath)}&query=${encodeURIComponent(searchQuery.trim())}`);
                const data = await res.json();
                treeEl.replaceChildren();
                const matches = data.matches || [];
                if (!matches.length) {
                    treeEl.innerHTML = '<div class="code-tree-empty">No matching files or symbols.</div>';
                    return;
                }
                for (const m of matches) {
                    const row = document.createElement('div');
                    row.className = 'code-tree-row';
                    row.title = `${m.path}:${m.line}`;
                    row.innerHTML = `<span>🔎</span><span class="code-tree-row-name">${escapeHtml(m.path)}</span><small style="opacity:0.65">:${m.line}</small>`;
                    row.addEventListener('click', () => openWorkspaceFile(m.path));
                    treeEl.appendChild(row);
                }
            } catch (err) {
                treeEl.innerHTML = `<div class="code-tree-empty">Search error: ${escapeHtml(err.message)}</div>`;
            }
            return;
        }

        try {
            const res = await fetch(`/api/code/workspace/tree?project_path=${encodeURIComponent(wsPath)}&depth=4`);
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || 'Could not load directory tree');
            treeEl.replaceChildren();
            const entries = data.entries || [];
            if (!entries.length) {
                treeEl.innerHTML = '<div class="code-tree-empty">Empty folder. Click +📄 or ✨ New… to create files.</div>';
                return;
            }
            renderTreeNodes(treeEl, entries, 0, wsPath);
        } catch (err) {
            treeEl.innerHTML = `<div class="code-tree-empty">Explorer error: ${escapeHtml(err.message)}</div>`;
        }
    }

    function renderTreeNodes(container, nodes, depth, wsPath) {
        for (const node of nodes) {
            const row = document.createElement('div');
            row.className = `code-tree-row${activeEditorTabPath === node.path ? ' active' : ''}`;
            row.style.paddingLeft = `${8 + depth * 14}px`;
            row.title = node.path;

            if (node.kind === 'dir') {
                const isOpen = expandedExplorerDirs.has(node.path) || depth === 0;
                const chevron = isOpen ? '▾' : '▸';
                row.innerHTML = `<span>${chevron} 📁</span><span class="code-tree-row-name">${escapeHtml(node.name)}</span>`;
                row.addEventListener('click', () => {
                    if (expandedExplorerDirs.has(node.path)) {
                        expandedExplorerDirs.delete(node.path);
                    } else {
                        expandedExplorerDirs.add(node.path);
                    }
                    refreshWorkspaceTree();
                });
                container.appendChild(row);
                if (isOpen && Array.isArray(node.children) && node.children.length) {
                    renderTreeNodes(container, node.children, depth + 1, wsPath);
                }
            } else {
                const icon = node.name.endsWith('.py') ? '🐍' : (node.name.endsWith('.html') ? '🌐' : (node.name.endsWith('.yaml') || node.name.endsWith('.yml') ? '⚙️' : (node.name.endsWith('.md') ? '📝' : '📄')));
                row.innerHTML = `<span>${icon}</span><span class="code-tree-row-name">${escapeHtml(node.name)}</span><button type="button" class="code-tree-del-btn" title="Delete ${escapeHtml(node.path)}">×</button>`;
                row.querySelector('.code-tree-del-btn').addEventListener('click', async (e) => {
                    e.stopPropagation();
                    if (!confirm(`Delete ${node.path}?`)) return;
                    const delRes = await fetch(`/api/code/workspace/item?project_path=${encodeURIComponent(wsPath)}&path=${encodeURIComponent(node.path)}`, { method: 'DELETE' });
                    if (delRes.ok) {
                        openEditorTabs.delete(node.path);
                        if (activeEditorTabPath === node.path) {
                            activeEditorTabPath = openEditorTabs.keys().next().value || null;
                        }
                        renderEditorTabs();
                        await refreshWorkspaceTree();
                    }
                });
                row.addEventListener('click', () => openWorkspaceFile(node.path));
                container.appendChild(row);
            }
        }
    }

    async function openWorkspaceFile(relPath) {
        const wsPath = getActiveBoxWorkspacePath();
        if (wsPath === null) return;
        try {
            const res = await fetch(`/api/code/workspace/file?project_path=${encodeURIComponent(wsPath)}&path=${encodeURIComponent(relPath)}`);
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || 'Could not open file');
            openEditorTabs.set(relPath, {
                path: relPath,
                content: data.content || '',
                savedContent: data.content || '',
                language: data.language || 'Text',
                dirty: false
            });
            activeEditorTabPath = relPath;
            hideAppPreviewSurface();
            renderEditorTabs();
            refreshWorkspaceTree(document.getElementById('code-explorer-search')?.value || '');
        } catch (err) {
            alert(`Open file failed: ${err.message}`);
        }
    }

    async function reloadOpenTabsAfterApply(writtenPaths) {
        if (!Array.isArray(writtenPaths) || !writtenPaths.length) return;
        for (const p of writtenPaths) {
            if (openEditorTabs.has(p)) {
                await openWorkspaceFile(p);
            }
        }
        if (!activeEditorTabPath) {
            await openWorkspaceFile(writtenPaths[0]);
        }
    }

    function updateEditorGutter(text) {
        const gutter = document.getElementById('code-editor-gutter');
        if (!gutter) return;
        const lines = Math.max(1, (text || '').split('\n').length);
        let nums = '';
        for (let i = 1; i <= lines; i++) nums += (i === lines ? `${i}` : `${i}\n`);
        gutter.textContent = nums;
    }

    function renderEditorTabs() {
        const tabsEl = document.getElementById('code-editor-tabs');
        const emptyEl = document.getElementById('code-editor-empty');
        const surfaceEl = document.getElementById('code-editor-surface');
        const textarea = document.getElementById('code-editor-textarea');
        const breadcrumb = document.getElementById('code-editor-breadcrumb');
        const saveBtn = document.getElementById('code-save-file-btn');
        const statusEl = document.getElementById('code-editor-status');
        if (!tabsEl) return;

        tabsEl.replaceChildren();
        for (const [p, tab] of openEditorTabs.entries()) {
            const btn = document.createElement('div');
            btn.className = `code-editor-tab${p === activeEditorTabPath ? ' active' : ''}`;
            const label = p.split('/').pop();
            btn.innerHTML = `<span>${escapeHtml(label)}${tab.dirty ? ' •' : ''}</span><button type="button" class="code-editor-tab-close" title="Close">×</button>`;
            btn.addEventListener('click', () => {
                activeEditorTabPath = p;
                hideAppPreviewSurface();
                renderEditorTabs();
            });
            btn.querySelector('.code-editor-tab-close').addEventListener('click', (e) => {
                e.stopPropagation();
                openEditorTabs.delete(p);
                if (activeEditorTabPath === p) {
                    activeEditorTabPath = openEditorTabs.keys().next().value || null;
                }
                renderEditorTabs();
            });
            tabsEl.appendChild(btn);
        }

        const activeTab = activeEditorTabPath ? openEditorTabs.get(activeEditorTabPath) : null;
        if (!activeTab) {
            emptyEl?.classList.remove('hidden');
            surfaceEl?.classList.add('hidden');
            if (breadcrumb) breadcrumb.textContent = 'No file open — click a file in Explorer or scaffold a new PerfientOS App, Agent, or Workflow';
            if (saveBtn) saveBtn.disabled = true;
            if (statusEl) statusEl.textContent = '';
            return;
        }

        emptyEl?.classList.add('hidden');
        surfaceEl?.classList.remove('hidden');
        if (textarea && textarea.value !== activeTab.content) {
            textarea.value = activeTab.content;
        }
        updateEditorGutter(activeTab.content);
        const wsPath = getActiveBoxWorkspacePath() || '.';
        if (breadcrumb) breadcrumb.textContent = `${wsPath}/${activeTab.path}  •  ${activeTab.language}  •  ${activeTab.content.split('\n').length} lines`;
        if (saveBtn) saveBtn.disabled = !activeTab.dirty;
        if (statusEl) statusEl.textContent = activeTab.dirty ? 'Unsaved' : 'Saved';
    }

    async function saveActiveEditorFile() {
        const activeTab = activeEditorTabPath ? openEditorTabs.get(activeEditorTabPath) : null;
        const wsPath = getActiveBoxWorkspacePath();
        if (!activeTab || wsPath === null) return;
        const saveBtn = document.getElementById('code-save-file-btn');
        const statusEl = document.getElementById('code-editor-status');
        if (statusEl) statusEl.textContent = 'Saving…';
        try {
            const res = await fetch('/api/code/workspace/file', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    project_path: wsPath,
                    path: activeTab.path,
                    content: activeTab.content
                })
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || 'Save failed');
            activeTab.savedContent = activeTab.content;
            activeTab.dirty = false;
            if (saveBtn) saveBtn.disabled = true;
            if (statusEl) statusEl.textContent = 'Saved';
            renderEditorTabs();
            await refreshWorkspaceTree();
        } catch (err) {
            if (statusEl) statusEl.textContent = 'Save error';
            alert(`Could not save file: ${err.message}`);
        }
    }

    function hideAppPreviewSurface() {
        document.getElementById('code-preview-surface')?.classList.add('hidden');
    }

    async function toggleAppPreview() {
        const previewSurface = document.getElementById('code-preview-surface');
        const iframe = document.getElementById('code-preview-iframe');
        const urlLabel = document.getElementById('code-preview-url-label');
        if (!previewSurface || !iframe) return;

        if (!previewSurface.classList.contains('hidden')) {
            previewSurface.classList.add('hidden');
            renderEditorTabs();
            return;
        }

        const wsPath = getActiveBoxWorkspacePath() || '';
        const norm = wsPath.replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
        let previewPath = null;
        let appId = null;

        if (norm.startsWith('apps/')) {
            appId = norm.split('/')[1];
        } else if (activeEditorTabPath && activeEditorTabPath.endsWith('.html')) {
            previewPath = activeEditorTabPath;
        }

        document.getElementById('code-editor-empty')?.classList.add('hidden');
        document.getElementById('code-editor-surface')?.classList.add('hidden');
        previewSurface.classList.remove('hidden');

        if (appId) {
            // Try reading frontend/index.html directly into srcdoc first so unmounted drafts also preview live
            try {
                const fileRes = await fetch(`/api/code/workspace/file?project_path=${encodeURIComponent(wsPath)}&path=${encodeURIComponent('frontend/index.html')}`);
                if (fileRes.ok) {
                    const fileData = await fileRes.json();
                    iframe.removeAttribute('src');
                    iframe.srcdoc = fileData.content || '';
                    if (urlLabel) urlLabel.textContent = `Live Preview: data/apps/${appId}/frontend/index.html`;
                    return;
                }
            } catch (_) {}
            iframe.removeAttribute('srcdoc');
            iframe.src = `/apps/${encodeURIComponent(appId)}/`;
            if (urlLabel) urlLabel.textContent = `Mounted Preview: /apps/${appId}/`;
        } else if (previewPath) {
            const fileRes = await fetch(`/api/code/workspace/file?project_path=${encodeURIComponent(wsPath)}&path=${encodeURIComponent(previewPath)}`);
            const fileData = await fileRes.json();
            iframe.removeAttribute('src');
            iframe.srcdoc = fileData.content || '';
            if (urlLabel) urlLabel.textContent = `Live Preview: ${previewPath}`;
        } else {
            iframe.removeAttribute('src');
            iframe.srcdoc = '<div style="font-family:sans-serif;padding:24px;color:#334155;"><h3>No HTML App selected</h3><p>Open a PerfientOS App under <code>data/apps/&lt;id&gt;</code> or an <code>.html</code> file to preview it live.</p></div>';
            if (urlLabel) urlLabel.textContent = 'Preview';
        }
    }

    async function validateOrRegisterCurrentArtifact(registerToo = false) {
        const wsPath = getActiveBoxWorkspacePath();
        if (!wsPath) {
            alert('Select a PerfientOS folder in data/ (Apps, Agents, Workflows, or Skills) first.');
            return;
        }
        const endpoint = registerToo ? '/api/code/perfient/register' : '/api/code/perfient/validate';
        try {
            const res = await fetch(endpoint, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ project_path: wsPath })
            });
            const data = await res.json();
            if (!res.ok) {
                const detail = data.detail;
                const checks = detail?.checks || [];
                const lines = checks.map(c => `• [${c.status.toUpperCase()}] ${c.message}`).join('\n');
                appendCodeBubble('assistant', `❌ **Validation failed for \`${wsPath}\`**\n${lines || (detail?.message || detail || 'Error')}`, [], null, Date.now());
                return;
            }
            const checks = (data.checks || []).map(c => `• ${c.status === 'pass' ? '✅' : (c.status === 'warn' ? '⚠️' : '❌')} ${c.message}`).join('\n');
            const header = registerToo ? `🚀 **Registered in PerfientOS (${data.kind})**\n${data.message}` : `✅ **Validation (${data.kind})**: ${data.ready ? 'Ready' : 'Issues found'}`;
            appendCodeBubble('assistant', `${header}\n\n${checks}`, [], null, Date.now());
        } catch (err) {
            alert(`PerfientOS action failed: ${err.message}`);
        }
    }

    function initAntigravityIdeWorkbench() {
        // Root pills
        document.querySelectorAll('#code-root-pills .code-root-pill').forEach(btn => {
            btn.addEventListener('click', () => {
                const root = btn.getAttribute('data-root') || '.';
                openPerfientRootFolder(root);
            });
        });

        // Empty-state shortcuts
        document.getElementById('code-empty-new-btn')?.addEventListener('click', () => {
            document.getElementById('code-scaffold-dialog')?.showModal();
        });
        document.getElementById('code-empty-browse-apps-btn')?.addEventListener('click', () => {
            openPerfientRootFolder('apps', 'PerfientOS Apps');
        });

        // Explorer actions
        document.getElementById('code-refresh-tree-btn')?.addEventListener('click', () => {
            refreshWorkspaceTree(document.getElementById('code-explorer-search')?.value || '');
        });
        document.getElementById('code-explorer-search')?.addEventListener('input', (e) => {
            refreshWorkspaceTree(e.target.value);
        });
        document.getElementById('code-new-file-btn')?.addEventListener('click', async () => {
            const wsPath = getActiveBoxWorkspacePath();
            if (wsPath === null) return alert('Select a PerfientOS data/ workspace first.');
            const rel = prompt('New file path (relative to workspace):', 'new_file.py');
            if (!rel || !rel.trim()) return;
            const res = await fetch('/api/code/workspace/file', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ project_path: wsPath, path: rel.trim(), content: '' })
            });
            if (res.ok) {
                await refreshWorkspaceTree();
                await openWorkspaceFile(rel.trim());
            } else {
                const d = await res.json().catch(() => ({}));
                alert(d.detail || 'Could not create file');
            }
        });
        document.getElementById('code-new-folder-btn')?.addEventListener('click', async () => {
            const wsPath = getActiveBoxWorkspacePath();
            if (wsPath === null) return alert('Select a PerfientOS data/ workspace first.');
            const rel = prompt('New folder path (relative to workspace):', 'new-folder');
            if (!rel || !rel.trim()) return;
            const res = await fetch('/api/code/workspace/mkdir', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ project_path: wsPath, path: rel.trim() })
            });
            if (res.ok) {
                expandedExplorerDirs.add(rel.trim());
                await refreshWorkspaceTree();
            }
        });

        // Editor events
        const textarea = document.getElementById('code-editor-textarea');
        const gutter = document.getElementById('code-editor-gutter');
        textarea?.addEventListener('input', () => {
            const tab = activeEditorTabPath ? openEditorTabs.get(activeEditorTabPath) : null;
            if (!tab) return;
            tab.content = textarea.value;
            tab.dirty = tab.content !== tab.savedContent;
            updateEditorGutter(tab.content);
            const saveBtn = document.getElementById('code-save-file-btn');
            const statusEl = document.getElementById('code-editor-status');
            if (saveBtn) saveBtn.disabled = !tab.dirty;
            if (statusEl) statusEl.textContent = tab.dirty ? 'Unsaved' : 'Saved';
        });
        textarea?.addEventListener('scroll', () => {
            if (gutter) gutter.scrollTop = textarea.scrollTop;
        });
        textarea?.addEventListener('keydown', (e) => {
            if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
                e.preventDefault();
                saveActiveEditorFile();
            } else if (e.key === 'Tab') {
                e.preventDefault();
                const start = textarea.selectionStart;
                const end = textarea.selectionEnd;
                textarea.value = textarea.value.substring(0, start) + '    ' + textarea.value.substring(end);
                textarea.selectionStart = textarea.selectionEnd = start + 4;
                textarea.dispatchEvent(new Event('input'));
            }
        });
        document.getElementById('code-save-file-btn')?.addEventListener('click', saveActiveEditorFile);

        // Preview & Validate & Register
        document.getElementById('code-preview-app-btn')?.addEventListener('click', toggleAppPreview);
        document.getElementById('code-preview-close-btn')?.addEventListener('click', () => {
            hideAppPreviewSurface();
            renderEditorTabs();
        });
        document.getElementById('code-preview-reload-btn')?.addEventListener('click', () => {
            hideAppPreviewSurface();
            toggleAppPreview();
        });
        document.getElementById('code-validate-artifact-btn')?.addEventListener('click', () => validateOrRegisterCurrentArtifact(false));
        document.getElementById('code-register-artifact-btn')?.addEventListener('click', () => validateOrRegisterCurrentArtifact(true));

        // Interactive terminal bar
        const termInput = document.getElementById('code-terminal-cmd-input');
        const runTermInput = () => {
            const cmd = (termInput?.value || '').trim();
            if (!cmd) return;
            termInput.value = '';
            executeTerminalCommand(cmd);
        };
        document.getElementById('code-terminal-run-btn')?.addEventListener('click', runTermInput);
        termInput?.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
                e.preventDefault();
                runTermInput();
            }
        });

        // Scaffold Dialog
        const scaffoldDialog = document.getElementById('code-scaffold-dialog');
        document.getElementById('code-new-artifact-btn')?.addEventListener('click', () => scaffoldDialog?.showModal());
        document.getElementById('code-scaffold-close-btn')?.addEventListener('click', () => scaffoldDialog?.close());
        document.getElementById('code-scaffold-cancel-btn')?.addEventListener('click', () => scaffoldDialog?.close());
        document.getElementById('code-scaffold-form')?.addEventListener('submit', async (e) => {
            e.preventDefault();
            const rawKind = document.getElementById('code-scaffold-kind')?.value || 'app';
            const kind = rawKind.startsWith('workflow') ? 'workflow' : rawKind;
            const workflow_format = rawKind === 'workflow-yaml' ? 'yaml' : 'python';
            const payload = {
                kind,
                workflow_format,
                id: document.getElementById('code-scaffold-id')?.value?.trim(),
                name: document.getElementById('code-scaffold-name')?.value?.trim(),
                description: document.getElementById('code-scaffold-desc')?.value?.trim() || '',
                icon: document.getElementById('code-scaffold-icon')?.value?.trim() || '🚀',
                category: document.getElementById('code-scaffold-category')?.value?.trim() || 'Productivity',
                include_backend: true
            };
            const res = await fetch('/api/code/perfient/scaffold', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });
            const data = await res.json();
            if (!res.ok) {
                alert(data.detail || 'Could not scaffold artifact');
                return;
            }
            scaffoldDialog?.close();
            await openPerfientRootFolder(data.project_path, `${payload.icon} ${payload.name}`);
            if (Array.isArray(data.files) && data.files.length) {
                const preferred = data.files.find(f => f.endsWith('index.html') || f.endsWith('.py') || f.endsWith('.yaml') || f.endsWith('.md')) || data.files[0];
                await openWorkspaceFile(preferred);
            }
            appendCodeBubble('assistant', `✨ Scaffolded PerfientOS **${data.kind}** \`${data.id}\` in \`data/${data.project_path}\`:\n${data.files.map(f => `• \`${f}\``).join('\n')}\n\nYou can edit files in the center Editor, click **👁️ Preview**, or click **🚀 Register** to mount it live in PerfientOS!`, [], null, Date.now());
        });

        // Initial workspace tree load (default to data/apps if no box project active)
        if (!activeProject || activeProject.type !== 'box') {
            openPerfientRootFolder('apps', 'PerfientOS Apps');
        } else {
            refreshWorkspaceTree();
        }
    }

    window.PerfientCodeStudio = window.PerfientCodeStudio || {};
    window.PerfientCodeStudio.setAutoRun = (val) => { isTerminalAutoRun = Boolean(val); };
    window.PerfientCodeStudio.executeTerminalCommand = executeTerminalCommand;

    window.loadCodeProjects = async () => {
        await fetchAllProjects();
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initCodeStudio);
    } else {
        initCodeStudio();
    }
})();
