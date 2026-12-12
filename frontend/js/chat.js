        const TEXT_FILE_EXTENSIONS = new Set(['.txt', '.md', '.markdown', '.log', '.csv', '.json', '.xml', '.yaml', '.yml', '.ini', '.cfg', '.conf', '.py', '.js', '.ts', '.tsx', '.jsx', '.html', '.css', '.sql']);



        const DOCUMENT_FILE_EXTENSIONS = new Set(['.pdf', '.docx', '.xlsx', '.pptx']);



        const IMAGE_MIME_TYPES = new Set(['image/jpeg', 'image/png', 'image/webp']);



        const MAX_ATTACHMENTS = 5;



        const MAX_IMAGE_SIZE = 10 * 1024 * 1024;



        const MAX_DOCUMENT_SIZE = 10 * 1024 * 1024;



        const MAX_UPLOAD_FILE_SIZE = 1024 * 1024 * 1024;



        const MAX_UPLOAD_REQUEST_SIZE = 10 * 1024 * 1024 * 1024;



        const MAX_EDIT_IMAGE_DIMENSION = 2048;



        const MAX_TEXT_SIZE = 1024 * 1024;



        const CHAT_FILE_ACCEPT = 'image/jpeg,image/png,image/webp,.pdf,.docx,.xlsx,.pptx,.txt,.md,.markdown,.log,.csv,.json,.xml,.yaml,.yml,.ini,.cfg,.conf,.py,.js,.ts,.tsx,.jsx,.html,.css,.sql';



        const IMAGE_FILE_ACCEPT = 'image/jpeg,image/png,image/webp';



        const CHAT_STORE_KEY = 'perfient-chats-v1';



        let selectedAttachments = [];



        let selectedContextItems = [];



        let currentChat = null;



        let cachedChatsList = [];



        const BASE_DOCUMENT_TITLE = document.title || 'PerfientOS — Private AI Platform';



        function isChatViewActive() {
            return document.getElementById('chat-view')?.classList.contains('active') === true;
        }

        function updateUnreadNotificationUI(chats = cachedChatsList) {
            const list = Array.isArray(chats) ? chats : [];
            const totalUnread = list.reduce((sum, item) => sum + Math.max(0, Number(item?.unread_count || 0)), 0);
            const navBadge = document.getElementById('chat-unread-badge');
            if (navBadge) {
                navBadge.textContent = totalUnread > 99 ? '99+' : String(totalUnread);
                navBadge.hidden = totalUnread === 0;
            }
            const chatBtn = document.getElementById('chat-btn');
            if (chatBtn) {
                chatBtn.setAttribute(
                    'aria-label',
                    totalUnread > 0 ? `Chat (${totalUnread} unread)` : 'Chat',
                );
                chatBtn.title = totalUnread > 0 ? `Chat (${totalUnread} unread)` : 'Chat';
            }
            document.title = totalUnread > 0 ? `(${totalUnread}) ${BASE_DOCUMENT_TITLE}` : BASE_DOCUMENT_TITLE;
        }

        async function markChatRead(chatId) {
            if (!chatId) return;
            cachedChatsList = cachedChatsList.map((item) =>
                item?.id === chatId ? { ...item, unread_count: 0 } : item,
            );
            if (currentChat?.id === chatId) {
                currentChat.unread_count = 0;
            }
            const row = Array.from(document.querySelectorAll('#chat-history-list .history-item')).find((el) =>
                el.dataset.chatId === chatId,
            );
            if (row) {
                row.classList.remove('has-unread');
                row.querySelector('.history-unread-badge')?.remove();
            }
            updateUnreadNotificationUI(cachedChatsList);
            try {
                await fetch(`/api/chats/${encodeURIComponent(chatId)}/read`, { method: 'POST' });
            } catch (_) {
                // Non-fatal if offline or local-only chat
            }
        }



        let chatSaveQueue = Promise.resolve();



        let boxPickerPath = '.';



        let boxPickerFolderMode = false;



        let codeProject = null;



        let localProjectHandle = null;



        let pendingCodeProject = null;



        function openCodeProjectDb() {



            return new Promise((resolve, reject) => {



                const request = indexedDB.open('perfient-code-projects', 1);



                request.onupgradeneeded = () => request.result.createObjectStore('handles');



                request.onsuccess = () => resolve(request.result);



                request.onerror = () => reject(request.error);



            });



        }



        async function saveLocalProjectHandle(handle, name = null) {



            try {



                const db = await openCodeProjectDb();



                const key = name || handle.name;



                await new Promise((resolve, reject) => {



                    const tx = db.transaction('handles', 'readwrite');



                    tx.objectStore('handles').put(handle, key);



                    tx.objectStore('handles').put(handle, 'local-project');



                    tx.oncomplete = resolve;



                    tx.onerror = () => reject(tx.error);



                });



                db.close();



            } catch (error) { console.warn('Could not remember the local project folder:', error); }



        }



        async function clearLocalProjectHandle(name = null) {



            try {



                if (!name) return;



                const db = await openCodeProjectDb();



                await new Promise((resolve, reject) => {



                    const request = db.transaction('handles', 'readwrite').objectStore('handles').delete(name);



                    request.onsuccess = resolve;



                    request.onerror = () => reject(request.error);



                });



                db.close();



            } catch (error) { console.warn('Could not clear the remembered local project folder:', error); }



        }



        async function restoreLocalProjectHandle(name = null) {



            try {



                const db = await openCodeProjectDb();



                const handle = await new Promise((resolve, reject) => {



                    const tx = db.transaction('handles', 'readonly');



                    const store = tx.objectStore('handles');



                    const req = name ? store.get(name) : store.get('local-project');



                    req.onsuccess = () => {



                        if (req.result) {



                            resolve(req.result);



                        } else {



                            const fallback = store.get('local-project');



                            fallback.onsuccess = () => resolve(fallback.result || null);



                            fallback.onerror = () => resolve(null);



                        }



                    };



                    req.onerror = () => resolve(null);



                });



                db.close();



                if (handle) {



                    localProjectHandle = handle;



                    const savedProject = JSON.parse(localStorage.getItem('perfient-code-project') || 'null');



                    if (savedProject) {



                        codeProject = { ...savedProject, type: 'local', name: handle.name, permissions: savedProject.permissions || {} };



                    }



                }



                return handle;



            } catch (error) {



                console.warn('Could not restore the local project folder:', error);



                return null;



            }



        }



        const boxPickerSelection = new Map();



        function createChatId() {



            if (crypto.randomUUID) return crypto.randomUUID();



            return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, character => {



                const value = Math.floor(Math.random() * 16);



                return (character === 'x' ? value : (value & 0x3) | 0x8).toString(16);



            });



        }



        function getLocalChats() {



            try { return JSON.parse(localStorage.getItem(CHAT_STORE_KEY) || '[]'); }



            catch { return []; }



        }



        function saveLocalChats(chats) {



            localStorage.setItem(CHAT_STORE_KEY, JSON.stringify(chats));



        }



        let activeHistoryAgentFilter = '__all__';



        let cachedAgentsList = [];



        async function populateHistoryAgentFilter() {



            try {



                const res = await fetch('/api/agents');



                if (!res.ok) return;



                const data = await res.json();



                cachedAgentsList = data.agents || [];



                const filterSelect = document.getElementById('history-agent-filter');



                if (!filterSelect) return;



                const prev = activeHistoryAgentFilter;



                filterSelect.replaceChildren();



                const allOpt = document.createElement('option');



                allOpt.value = '__all__';



                allOpt.textContent = '👥 All Agents';



                filterSelect.appendChild(allOpt);



                for (const a of cachedAgentsList) {



                    const opt = document.createElement('option');



                    opt.value = a.id;



                    opt.textContent = `${a.icon || '🤖'} ${a.name || a.id}`;



                    filterSelect.appendChild(opt);



                }



                filterSelect.value = prev;



            } catch (err) {



                console.warn('Could not populate history agent filter:', err);



            }



        }



        function renderHistory(chats) {



            cachedChatsList = Array.isArray(chats) ? chats : [];
            updateUnreadNotificationUI(cachedChatsList);

            const list = document.getElementById('chat-history-list');



            list.replaceChildren();



            const sorted = [...cachedChatsList].sort((left, right) => right.updated_at - left.updated_at);



            if (!sorted.length) {



                const empty = document.createElement('div');



                empty.className = 'history-empty';



                empty.textContent = activeHistoryAgentFilter !== '__all__' ? 'No chats with this agent yet' : 'No chats yet';



                list.appendChild(empty);



                return;



            }



            for (const chat of sorted) {



                const item = document.createElement('div');



                const unreadCount = Math.max(0, Number(chat.unread_count || 0));



                item.className = `history-item${currentChat?.id === chat.id ? ' active' : ''}${unreadCount > 0 ? ' has-unread' : ''}`;



                item.dataset.chatId = chat.id;



                const open = document.createElement('button');



                open.type = 'button';



                open.className = 'history-open';



                const agentId = chat.agent_id || 'general';



                const agentObj = cachedAgentsList.find(a => a.id === agentId);



                const agentIcon = agentObj?.icon || (agentId === 'general' ? '⚡' : '🤖');



                const agentName = agentObj?.name || (agentId === 'general' ? 'GAIA' : agentId);



                const badge = document.createElement('span');



                badge.className = 'history-agent-badge';



                badge.textContent = agentIcon;



                badge.title = `Agent: ${agentName}`;



                badge.style.display = 'inline-flex';



                badge.style.alignItems = 'center';



                badge.style.marginRight = '6px';



                badge.style.fontSize = '12px';



                badge.style.flexShrink = '0';



                const titleSpan = document.createElement('span');



                titleSpan.className = 'history-title-text';



                titleSpan.textContent = chat.title || 'New chat';



                titleSpan.style.overflow = 'hidden';



                titleSpan.style.textOverflow = 'ellipsis';



                titleSpan.style.whiteSpace = 'nowrap';



                titleSpan.style.flex = '1';



                titleSpan.style.minWidth = '0';



                if (unreadCount > 0) {
                    const unreadPill = document.createElement('span');
                    unreadPill.className = 'history-unread-badge';
                    unreadPill.textContent = unreadCount > 99 ? '99+' : String(unreadCount);
                    unreadPill.title = `${unreadCount} unread message(s)`;
                    open.append(badge, titleSpan, unreadPill);
                } else {
                    open.append(badge, titleSpan);
                }



                open.title = `[${agentName}] ${chat.title || 'New chat'}`;



                open.addEventListener('click', async () => {



                    await loadChat(chat.id);



                    if (window.matchMedia('(max-width: 680px)').matches) {



                        document.getElementById('sidebar').classList.remove('history-open');



                        document.getElementById('history-toggle').setAttribute('aria-expanded', 'false');



                    }



                });



                const remove = document.createElement('button');



                remove.type = 'button';



                remove.className = 'history-delete';



                remove.setAttribute('aria-label', `Delete chat ${chat.title || 'New chat'}`);



                remove.title = 'Delete chat';



                remove.innerHTML = '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 6h12M8 6V4h4v2m2 0-.7 10H6.7L6 6m2.5 3v4m3-4v4"/></svg>';



                remove.addEventListener('click', () => deleteChat(chat.id, chat.title));



                item.append(open, remove);



                list.appendChild(item);



            }



        }



        async function fetchServerChats(agentFilter) {
            try {
                let url = '/api/chats';
                if (agentFilter && agentFilter !== '__all__') {
                    url += `?agent=${encodeURIComponent(agentFilter)}`;
                }
                const response = await fetch(url);
                if (!response.ok) return [];
                const data = await response.json();
                return Array.isArray(data.chats) ? data.chats : [];
            } catch (_) {
                return [];
            }
        }

        function mergeChatsById(localChats, serverChats) {
            const byId = new Map();
            for (const c of (localChats || [])) {
                if (c && c.id) byId.set(c.id, c);
            }
            for (const c of (serverChats || [])) {
                if (!c || !c.id) continue;
                const prev = byId.get(c.id);
                if (!prev || Number(c.updated_at || 0) >= Number(prev.updated_at || 0)) {
                    byId.set(c.id, prev ? { ...prev, ...c } : c);
                }
            }
            return Array.from(byId.values()).sort((a, b) => Number(b.updated_at || 0) - Number(a.updated_at || 0));
        }

        window.refreshChatHistory = refreshHistory;
        async function refreshHistory() {



            if (!cachedAgentsList.length) {



                populateHistoryAgentFilter().catch(() => {});



            }



            let url = '/api/chats';



            if (activeHistoryAgentFilter && activeHistoryAgentFilter !== '__all__') {



                url += `?agent=${encodeURIComponent(activeHistoryAgentFilter)}`;



            }



            if (!getSettings().syncChats) {



                let local = getLocalChats();



                if (activeHistoryAgentFilter && activeHistoryAgentFilter !== '__all__') {



                    local = local.filter(c => (c.agent_id || 'general') === activeHistoryAgentFilter);



                }



                const serverChats = await fetchServerChats(activeHistoryAgentFilter);
                renderHistory(mergeChatsById(local, serverChats));



                return;



            }



            const response = await fetch(url);



            const data = await response.json();



            if (!response.ok) throw new Error(data.detail || 'Could not load synced chats');



            renderHistory(data.chats || []);

            if (isChatViewActive() && currentChat?.id) {
                const activeMeta = (data.chats || []).find((c) => c.id === currentChat.id);
                if (activeMeta && Number(activeMeta.unread_count || 0) > 0) {
                    await loadChat(currentChat.id, { showView: false });
                    await markChatRead(currentChat.id);
                }
            }



        }



        function startNewChat({ showView = true, agentId = null, agentObj = null } = {}) {



            const targetAgentId = agentId || (activeHistoryAgentFilter !== '__all__' ? activeHistoryAgentFilter : (selectedContextItems.find(i => i.type === 'agent')?.id || 'general'));



            currentChat = {



                id: createChatId(),



                title: 'New chat',



                messages: [],



                updated_at: Date.now() / 1000,



                agent_id: targetAgentId



            };



            if (targetAgentId && targetAgentId !== 'general') {



                const foundAgent = agentObj || cachedAgentsList.find(a => a.id === targetAgentId) || {
                    id: targetAgentId,
                    name: targetAgentId.replace(/_/g, ' ').replace(/\b\w/g, l => l.toUpperCase()),
                    icon: '🤖'
                };



                if (foundAgent) {



                    selectedContextItems = selectedContextItems.filter(i => i.type !== 'agent');



                    selectedContextItems.push({



                        type: 'agent',



                        id: foundAgent.id,



                        name: foundAgent.name,



                        icon: foundAgent.icon || '🤖'



                    });



                    if (typeof renderAttachments === 'function') renderAttachments();



                }



            } else if (targetAgentId === 'general') {



                selectedContextItems = selectedContextItems.filter(i => i.type !== 'agent');



                if (typeof renderAttachments === 'function') renderAttachments();



            }



            renderConversation();



            if (window.matchMedia('(max-width: 680px)').matches) {



                document.getElementById('sidebar').classList.remove('history-open');



                document.getElementById('history-toggle').setAttribute('aria-expanded', 'false');



            }



            if (showView) {



                setView('chat');



                document.getElementById('chat-input').focus();



            }



        }



        function startChatWithAgent(agent) {
            const agentObj = (agent && typeof agent === 'object') ? agent : null;
            const agentId = typeof agent === 'string' ? agent : (agent?.id || 'general');
            activeHistoryAgentFilter = agentId;
            const filterSelect = document.getElementById('history-agent-filter');
            if (filterSelect) filterSelect.value = agentId;
            startNewChat({ showView: true, agentId: agentId, agentObj: agentObj });



            refreshHistory().catch(() => {});



        }



        window.startChatWithAgent = startChatWithAgent;



        function formatMessageTime(timestamp) {



            if (timestamp === false) return { text: '', full: '' };



            let date;



            if (!timestamp) {



                date = new Date();



            } else if (typeof timestamp === 'number') {



                date = new Date(timestamp < 1e11 ? timestamp * 1000 : timestamp);



            } else {



                date = new Date(timestamp);



            }



            if (isNaN(date.getTime())) return { text: '', full: '' };



            const now = new Date();



            const isToday = date.toDateString() === now.toDateString();



            const timeStr = date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', hour12: true });



            const dateStr = date.toLocaleDateString([], { month: 'short', day: 'numeric', year: date.getFullYear() !== now.getFullYear() ? 'numeric' : undefined });



            const text = isToday ? timeStr : `${dateStr}, ${timeStr}`;



            return { text, full: date.toLocaleString([], { dateStyle: 'full', timeStyle: 'long' }) };



        }



        function renderConversation() {



            const output = document.getElementById('chat-output');



            output.replaceChildren();



            const messages = currentChat?.messages || [];



            document.getElementById('chat-stage').classList.toggle('has-messages', messages.length > 0);



            for (const message of messages) {



                const attachments = message.attachments?.length ? `\n\nAttached: ${message.attachments.join(', ')}` : '';



                const content = `${message.content || ''}${attachments}`;



                if (message.role === 'assistant' && content.includes('PERFIENT_FILE:')) appendCodeResponse(content, message.created_at);



                else appendBubble(message.role, content, message.sources || [], message.resource_trace || null, message.created_at);



            }



            refreshHistory().catch(error => console.warn('Could not refresh chat history:', error));



        }



        window.openChatById = async function(chatId) {
            if (!chatId) return;
            await refreshHistory().catch(() => {});
            await loadChat(chatId, { showView: true });
        };

        async function loadChat(chatId, { showView = true } = {}) {

            try {

                if (getSettings().syncChats) {

                    const response = await fetch(`/api/chats/${encodeURIComponent(chatId)}`);

                    const data = await response.json();

                    if (!response.ok) throw new Error(data.detail || 'Could not load chat');

                    currentChat = data;

                } else {

                    currentChat = getLocalChats().find(chat => chat.id === chatId) || null;

                    if (!currentChat) {
                        const response = await fetch(`/api/chats/${encodeURIComponent(chatId)}`);
                        const data = await response.json();
                        if (!response.ok) throw new Error(data.detail || 'Chat not found on this device');
                        currentChat = data;
                    }

                }

                const chatAgentId = currentChat.agent_id || 'general';

                if (chatAgentId && chatAgentId !== 'general') {

                    const agentObj = cachedAgentsList.find(a => a.id === chatAgentId) || {
                        id: chatAgentId,
                        name: chatAgentId.replace(/_/g, ' ').replace(/\b\w/g, l => l.toUpperCase()),
                        icon: '🤖'
                    };

                    if (agentObj) {

                        selectedContextItems = selectedContextItems.filter(i => i.type !== 'agent');

                        selectedContextItems.push({

                            type: 'agent',

                            id: agentObj.id,

                            name: agentObj.name,

                            icon: agentObj.icon || '🤖'

                        });

                        if (typeof renderAttachments === 'function') renderAttachments();

                    }

                } else {

                    selectedContextItems = selectedContextItems.filter(i => i.type !== 'agent');

                    if (typeof renderAttachments === 'function') renderAttachments();

                }

                renderConversation();

                if (showView) setView('chat');

                if (showView && Number(currentChat?.unread_count || 0) > 0) {
                    await markChatRead(chatId);
                }

            } catch (error) {

                document.getElementById('sync-notice').textContent = error.message;

            }

        }



        window.initializeHistory = initializeHistory;
        async function initializeHistory() {

            const filterSelect = document.getElementById('history-agent-filter');

            if (filterSelect && !filterSelect._listenerBound) {

                filterSelect._listenerBound = true;

                filterSelect.addEventListener('change', () => {

                    activeHistoryAgentFilter = filterSelect.value;

                    refreshHistory().catch(() => {});

                });

            }

            await populateHistoryAgentFilter();

            try {

                let chats;

                if (getSettings().syncChats) {

                    const response = await fetch('/api/chats');

                    const data = await response.json();

                    if (!response.ok) throw new Error(data.detail || 'Could not load synced chats');

                    chats = data.chats || [];

                } else {

                    const serverChats = await fetchServerChats();
                    chats = mergeChatsById(getLocalChats(), serverChats);

                }

                if (chats.length) await loadChat(chats[0].id, { showView: false });

                else startNewChat({ showView: false });

            } catch (error) {

                const rStatus1 = document.getElementById('runtime-status'); if (rStatus1) rStatus1.textContent = 'Chat history unavailable';

                document.getElementById('sync-notice').textContent = error.message;

                startNewChat({ showView: false });

            }

        }



        window.onChatViewActivated = async function() {
            await refreshHistory().catch(() => {});
            if (currentChat?.id) {
                const activeMeta = cachedChatsList.find((c) => c.id === currentChat.id);
                if ((activeMeta && Number(activeMeta.unread_count || 0) > 0) || Number(currentChat.unread_count || 0) > 0) {
                    await loadChat(currentChat.id, { showView: false });
                    await markChatRead(currentChat.id);
                }
            }
        };

        async function saveCurrentChat(chat) {

            if (!chat?.messages.length) return;

            chat.updated_at = Date.now() / 1000;

            const currentAgentId = chat.agent_id || selectedContextItems.find(i => i.type === 'agent')?.id || 'general';

            chat.agent_id = currentAgentId;

            const lastMsg = chat.messages[chat.messages.length - 1];
            const isAwayUnread = lastMsg?.role === 'assistant' && (!isChatViewActive() || currentChat?.id !== chat.id);
            const unreadVal = isAwayUnread ? Math.max(1, Number(chat.unread_count || 0) + 1) : 0;
            chat.unread_count = unreadVal;

            if (getSettings().syncChats) {

                const response = await fetch(`/api/chats/${encodeURIComponent(chat.id)}`, {

                    method: 'PUT',

                    headers: { 'Content-Type': 'application/json' },

                    body: JSON.stringify({

                        title: chat.title,

                        messages: chat.messages,

                        project: chat.project || '',

                        agent_id: currentAgentId,

                        unread_count: unreadVal

                    })

                });

                const data = await response.json();

                if (!response.ok) throw new Error(data.detail || 'Could not sync chat');

                chat.updated_at = data.updated_at;

            } else {

                const chats = getLocalChats().filter(existing => existing.id !== chat.id);

                chats.push(chat);

                saveLocalChats(chats);

            }

            await refreshHistory();

        }



        function addMessage(role, content, attachments = [], sources = [], resourceTrace = null) {



            if (!currentChat) currentChat = { id: createChatId(), title: 'New chat', messages: [], updated_at: Date.now() / 1000 };



            currentChat.messages.push({ role, content, attachments, sources, resource_trace: resourceTrace, created_at: Date.now() / 1000 });



            if (role === 'user' && currentChat.title === 'New chat') {



                currentChat.title = (content || attachments[0] || 'New chat').trim().slice(0, 64);



            }



            const snapshot = JSON.parse(JSON.stringify(currentChat));



            chatSaveQueue = chatSaveQueue.catch(() => {}).then(() => saveCurrentChat(snapshot));



            chatSaveQueue.catch(error => {



                const rStatus2 = document.getElementById('runtime-status'); if (rStatus2) rStatus2.textContent = 'Chat sync failed';



                document.getElementById('sync-notice').textContent = error.message;



            });



        }



        async function deleteChat(chatId, title) {



            if (!confirm(`Delete chat “${title || 'New chat'}”?`)) return;



            try {



                if (getSettings().syncChats) {



                    const response = await fetch(`/api/chats/${encodeURIComponent(chatId)}`, { method: 'DELETE' });



                    const data = await response.json();



                    if (!response.ok) throw new Error(data.detail || 'Could not delete chat');



                } else {



                    saveLocalChats(getLocalChats().filter(chat => chat.id !== chatId));
                    await fetch(`/api/chats/${encodeURIComponent(chatId)}`, { method: 'DELETE' }).catch(() => {});



                }



                if (currentChat?.id === chatId) startNewChat();



                else await refreshHistory();



            } catch (error) {



                document.getElementById('sync-notice').textContent = error.message;



            }



        }



        function getAttachmentKind(file) {



            const extension = `.${file.name.split('.').pop().toLowerCase()}`;



            const mimeType = file.type.toLowerCase();



            if (IMAGE_MIME_TYPES.has(mimeType)) return { kind: 'image', mimeType };



            if (TEXT_FILE_EXTENSIONS.has(extension)) return { kind: 'text', mimeType: mimeType || 'text/plain' };



            if (DOCUMENT_FILE_EXTENSIONS.has(extension)) return { kind: 'document', mimeType: mimeType || 'application/octet-stream' };



            return null;



        }



        function renderAttachments() {



            const list = document.getElementById('attachment-list');



            list.replaceChildren();



            // 1. Render Context Pins (Folder, Skill, Agent, Plugin)



            selectedContextItems.forEach((ctx, index) => {



                const chip = document.createElement('span');



                chip.className = `attachment-chip context-chip context-chip-${ctx.type}`;



                const icon = document.createElement('span');



                icon.className = 'context-chip-icon';



                icon.textContent = ctx.icon || (ctx.type === 'folder' ? '📁' : ctx.type === 'skill' ? '⚡' : ctx.type === 'agent' ? '🤖' : '🧩');



                const name = document.createElement('span');



                name.className = 'attachment-chip-name';



                name.textContent = `${ctx.type.toUpperCase()}: ${ctx.name}`;



                if (ctx.path) name.title = ctx.path;



                const remove = document.createElement('button');



                remove.className = 'attachment-remove';



                remove.type = 'button';



                remove.setAttribute('aria-label', `Remove ${ctx.name}`);



                remove.innerHTML = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="m4 4 8 8M12 4l-8 8"/></svg>';



                remove.addEventListener('click', () => {



                    selectedContextItems.splice(index, 1);



                    renderAttachments();



                });



                chip.append(icon, name, remove);



                list.appendChild(chip);



            });



            // 2. Render File Attachments



            selectedAttachments.forEach((attachment, index) => {



                const chip = document.createElement('span');



                chip.className = 'attachment-chip';



                const name = document.createElement('span');



                name.className = 'attachment-chip-name';



                name.textContent = attachment.uploading



                    ? `${attachment.file.name} · saving ${Math.round((attachment.uploadProgress || 0) * 100)}%`



                    : attachment.uploadError ? `${attachment.file.name} · save failed`



                    : attachment.file.name;



                if (attachment.storagePath) name.title = `Saved to ${attachment.storagePath}`;



                const remove = document.createElement('button');



                remove.className = 'attachment-remove';



                remove.type = 'button';



                remove.setAttribute('aria-label', `Remove ${attachment.file.name}`);



                remove.innerHTML = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="m4 4 8 8M12 4l-8 8"/></svg>';



                remove.addEventListener('click', () => {



                    selectedAttachments.splice(index, 1);



                    renderAttachments();



                });



                chip.append(name, remove);



                list.appendChild(chip);

            });

            const pinnedAgent = selectedContextItems.find(i => i.type === 'agent');
            const chatInput = document.getElementById('chat-input');
            if (chatInput) {
                chatInput.placeholder = pinnedAgent ? ('Ask ' + pinnedAgent.name + '...') : 'Send a message';
            }
        }

        function renderPlanCard(plan) {



            if (!plan) return;



            let existing = document.getElementById('active-plan-card');



            if (!existing) {



                existing = document.createElement('div');



                existing.id = 'active-plan-card';



                existing.className = 'chat-plan-card';



                document.getElementById('chat-output').appendChild(existing);



            }



            const intentTitle = (plan.intent || 'Task').replace(/_/g, ' ').toUpperCase();



            const agentName = plan.agent ? `${plan.agent.icon || '🤖'} ${plan.agent.name}` : 'Gaia AI';



            const tasks = plan.tasks || [];



            



            existing.innerHTML = `



                <div class="chat-plan-header">



                    <span class="chat-plan-title">🎯 ${intentTitle}</span>



                    <span class="chat-plan-agent">${agentName}</span>



                </div>



                <div class="chat-plan-tasks">



                    ${tasks.map(t => `



                        <div class="chat-plan-task status-${t.status}">



                            <span class="chat-plan-task-icon">${t.status === 'done' ? '✓' : t.status === 'running' ? '⏳' : '○'}</span>



                            <span class="chat-plan-task-desc">${t.description}</span>



                        </div>



                    `).join('')}



                </div>



            `;



            const output = document.getElementById('chat-output');



            output.scrollTop = output.scrollHeight;



        }



        function renderFollowUpSuggestions(suggestions) {



            if (!Array.isArray(suggestions) || !suggestions.length) return;



            const container = document.createElement('div');



            container.className = 'chat-suggestions-container';



            const label = document.createElement('div');



            label.className = 'chat-suggestions-label';



            label.textContent = 'Suggested next steps';



            container.appendChild(label);



            const list = document.createElement('div');



            list.className = 'chat-suggestions-list';



            for (const item of suggestions) {



                const btn = document.createElement('button');



                btn.type = 'button';



                btn.className = 'chat-suggestion-chip';



                btn.innerHTML = `<span class="chat-suggestion-icon">${item.icon || '💡'}</span> <span class="chat-suggestion-title">${item.title}</span>`;



                btn.title = item.prompt || item.title;



                btn.addEventListener('click', () => {



                    if (item.action === 'open_app_hub') {



                        setView('hub');



                    } else if (item.action === 'open_code_app') {



                        setView('chat');



                        const input = document.getElementById('chat-input');



                        if (input) {



                            input.value = item.prompt;



                            input.focus();



                        }



                    } else if (item.action === 'open_media_app') {



                        setView('chat');



                        const input = document.getElementById('chat-input');



                        if (input) {



                            input.value = item.prompt;



                            input.focus();



                        }



                    } else {



                        const input = document.getElementById('chat-input');



                        if (input) {



                            input.value = item.prompt;



                            input.focus();



                        }



                    }



                });



                list.appendChild(btn);



            }



            container.appendChild(list);



            const output = document.getElementById('chat-output');



            output.appendChild(container);



            output.scrollTop = output.scrollHeight;



        }



        function handleFileSelection(event) {



            const added = addAttachmentFiles([...event.target.files]);



            persistLocalAttachments(added);



            event.target.value = '';



        }



        function addAttachmentFiles(files) {



            const notice = document.getElementById('attachment-notice');



            notice.textContent = '';



            const rejected = [];



            const addedAttachments = [];



            for (const candidate of files) {



                const attachment = candidate.file ? candidate : { file: candidate };



                const file = attachment.file;



                const type = attachment.kind



                    ? { kind: attachment.kind, mimeType: attachment.mimeType }



                    : getAttachmentKind(file);



                if (!type) {



                    rejected.push(`${file.name}: unsupported file type`);



                    continue;



                }



                if (document.getElementById('mode-select')?.value === 'image' && type.kind !== 'image') {



                    rejected.push(`${file.name}: image mode accepts image files only`);



                    continue;



                }



                const sizeLimit = type.kind === 'image' ? MAX_IMAGE_SIZE



                    : type.kind === 'document' ? MAX_DOCUMENT_SIZE : MAX_TEXT_SIZE;



                if (file.size > sizeLimit) {



                    rejected.push(`${file.name}: exceeds the ${type.kind === 'text' ? '1 MB' : '10 MB'} limit`);



                    continue;



                }



                if (selectedAttachments.length >= MAX_ATTACHMENTS) {



                    rejected.push(`Only ${MAX_ATTACHMENTS} files can be attached at once`);



                    break;



                }



                const duplicate = selectedAttachments.some(item => {



                    if (item.storagePath || attachment.storagePath) return item.storagePath === attachment.storagePath;



                    return item.file.name === file.name && item.file.size === file.size && item.file.lastModified === file.lastModified;



                });



                if (!duplicate) {



                    const added = { ...attachment, file, ...type };



                    selectedAttachments.push(added);



                    addedAttachments.push(added);



                }



            }



            renderAttachments();



            notice.textContent = rejected.join('. ');



            return selectedAttachments.filter(item => addedAttachments.includes(item));



        }



        async function persistLocalAttachments(attachments) {



            const local = attachments.filter(item => !item.storagePath);



            if (!local.length) return;



            const batches = [



                { path: 'Photos', files: local.filter(item => item.kind === 'image') },



                { path: 'Documents', files: local.filter(item => item.kind !== 'image') }



            ].filter(batch => batch.files.length);



            for (const batch of batches) {



                batch.files.forEach(item => { item.uploading = true; });



                renderAttachments();



                try {



                    const body = new FormData();



                    body.append('path', batch.path);



                    batch.files.forEach(item => body.append('files', item.file, item.file.name));



                    const data = await uploadFilesWithProgress(body, (_loaded, _total, fraction) => {



                        batch.files.forEach(item => { item.uploadProgress = fraction; });



                        renderAttachments();



                    });



                    const uploaded = data.uploaded || [];



                    batch.files.forEach((item, index) => {



                        const stored = uploaded[index];



                        if (!stored) throw new Error(`No saved file returned for ${item.file.name}`);



                        item.storagePath = stored.stored_at || stored.path;



                        item.uploading = false;



                        item.uploadProgress = 1;



                    });



                } catch (error) {



                    batch.files.forEach(item => {



                        item.uploading = false;



                        item.uploadError = true;



                    });



                    document.getElementById('attachment-notice').textContent =



                        `Could not save attachment to Perfient: ${error.message || 'upload failed'}. Remove it and choose it again to retry.`;



                }



                renderAttachments();



            }



        }



        function updateBoxPickerSelection() {



            const count = boxPickerSelection.size;



            const button = document.getElementById('box-picker-add');



            button.disabled = count === 0;



            button.textContent = count ? `Add ${count} selected` : 'Add selected';



        }



        function renderBoxPicker(data) {



            const path = data.path || '.';



            boxPickerPath = path;



            const pathBar = document.getElementById('box-picker-path');



            document.getElementById('box-picker-title').textContent = boxPickerFolderMode ? 'Choose a project folder in Perfient Storage' : 'Choose files from Perfient box';



            const useFolderButton = document.getElementById('box-picker-use-folder');



            useFolderButton.hidden = !boxPickerFolderMode;



            useFolderButton.disabled = path === '.';



            pathBar.replaceChildren();



            const crumbs = [{ label: 'Storage', path: '.' }];



            let current = '';



            for (const part of (path === '.' ? [] : path.split('/').filter(Boolean))) {



                current = current ? `${current}/${part}` : part;



                crumbs.push({ label: part, path: current });



            }



            crumbs.forEach((crumb, index) => {



                if (index) {



                    const separator = document.createElement('span');



                    separator.textContent = '/';



                    pathBar.appendChild(separator);



                }



                const button = document.createElement('button');



                button.type = 'button';



                button.textContent = crumb.label;



                button.addEventListener('click', () => loadBoxPicker(crumb.path));



                pathBar.appendChild(button);



            });



            const list = document.getElementById('box-picker-list');



            list.replaceChildren();



            const items = data.items || [];



            const supported = items.filter(item => {



                if (boxPickerFolderMode) return item.kind === 'folder';



                if (item.kind === 'folder') return true;



                const kind = getAttachmentKind({ name: item.name, type: item.mime_type || '' });



                return kind && (!document.getElementById('mode-select') || document.getElementById('mode-select').value !== 'image' || kind.kind === 'image');



            });



            if (!supported.length) {



                const empty = document.createElement('div');



                empty.className = 'box-picker-empty';



                empty.textContent = 'No supported documents or images in this folder.';



                list.appendChild(empty);



            }



            for (const item of supported) {



                const row = document.createElement(item.kind === 'folder' ? 'button' : 'div');



                row.className = 'box-picker-row';



                if (item.kind === 'folder') {



                    row.type = 'button';



                    row.innerHTML = '<span aria-hidden="true">📁</span>';



                    const name = document.createElement('span');



                    name.className = 'box-picker-name';



                    name.textContent = item.name;



                    row.appendChild(name);



                    row.addEventListener('click', () => loadBoxPicker(item.path));



                } else {



                    const checkbox = document.createElement('input');



                    checkbox.type = 'checkbox';



                    checkbox.checked = boxPickerSelection.has(item.path);



                    checkbox.setAttribute('aria-label', `Select ${item.name}`);



                    const name = document.createElement('span');



                    name.className = 'box-picker-name';



                    name.textContent = item.name;



                    const kind = document.createElement('span');



                    kind.className = 'box-picker-kind';



                    kind.textContent = item.mime_type || 'File';



                    const toggle = () => {



                        if (checkbox.checked) boxPickerSelection.set(item.path, item);



                        else boxPickerSelection.delete(item.path);



                        updateBoxPickerSelection();



                    };



                    checkbox.addEventListener('change', toggle);



                    row.append(checkbox, name, kind);



                    row.addEventListener('click', event => {



                        if (event.target === checkbox) return;



                        checkbox.checked = !checkbox.checked;



                        toggle();



                    });



                }



                list.appendChild(row);



            }



            document.getElementById('box-picker-status').textContent = boxPickerFolderMode ? 'Select a folder, then choose it as your project.' : `${supported.filter(item => item.kind === 'file').length} supported file(s)`;



        }



        async function loadBoxPicker(path) {



            const list = document.getElementById('box-picker-list');



            list.replaceChildren();



            const loading = document.createElement('div');



            loading.className = 'box-picker-empty';



            loading.textContent = 'Loading…';



            list.appendChild(loading);



            document.getElementById('box-picker-status').textContent = '';



            try {



                const response = await fetch(`/api/files?path=${encodeURIComponent(path)}`);



                const data = await response.json();



                if (!response.ok) throw new Error(data.detail || 'Could not read Perfient storage');



                renderBoxPicker(data);



            } catch (error) {



                list.replaceChildren();



                const message = document.createElement('div');



                message.className = 'box-picker-empty';



                message.textContent = error.message;



                list.appendChild(message);



            }



        }



        async function addSelectedBoxFiles() {



            const button = document.getElementById('box-picker-add');



            const status = document.getElementById('box-picker-status');



            button.disabled = true;



            status.textContent = 'Loading selected files…';



            const attachments = [];



            try {



                for (const item of boxPickerSelection.values()) {



                    const response = await fetch(`/api/files/download?path=${encodeURIComponent(item.path)}`);



                    if (!response.ok) throw new Error(`Could not load ${item.name}`);



                    const blob = await response.blob();



                    const file = new File([blob], item.name, {



                        type: item.mime_type || blob.type || 'application/octet-stream',



                        lastModified: Math.round((item.modified_at || Date.now() / 1000) * 1000)



                    });



                    attachments.push({ file, storagePath: item.path });



                }



                if (typeof window._codeBoxPickerCallback === 'function') {



                    const cb = window._codeBoxPickerCallback;



                    window._codeBoxPickerCallback = null;



                    cb(attachments);



                } else {



                    addAttachmentFiles(attachments);



                }



                boxPickerSelection.clear();



                document.getElementById('box-file-picker').close();



            } catch (error) {



                status.textContent = error.message;



                updateBoxPickerSelection();



            }



        }



        function readFileAsDataUrl(file) {



            return new Promise((resolve, reject) => {



                const reader = new FileReader();



                reader.onload = () => resolve(reader.result);



                reader.onerror = () => reject(new Error(`Could not read ${file.name}`));



                reader.readAsDataURL(file);



            });



        }



        async function convertImageToPng(file) {



            const image = new Image();



            const loaded = new Promise((resolve, reject) => {



                image.onload = resolve;



                image.onerror = () => reject(new Error(`Could not decode ${file.name}`));



            });



            image.src = await readFileAsDataUrl(file);



            await loaded;



            const canvas = document.createElement('canvas');



            const context = canvas.getContext('2d');



            if (!context) throw new Error('Image conversion is unavailable in this browser');



            let scale = Math.min(1, MAX_EDIT_IMAGE_DIMENSION / Math.max(image.naturalWidth, image.naturalHeight));



            for (let attempt = 0; attempt < 8; attempt += 1) {



                canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));



                canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));



                context.drawImage(image, 0, 0, canvas.width, canvas.height);



                const png = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));



                if (!png) throw new Error(`Could not convert ${file.name} to PNG`);



                if (png.size <= MAX_IMAGE_SIZE) return png;



                scale *= 0.8;



            }



            throw new Error(`Could not reduce ${file.name} below the 10 MB edit limit`);



        }



        const PROJECT_TEXT_EXTENSIONS = new Set([



            ...TEXT_FILE_EXTENSIONS, '.go', '.rs', '.java', '.kt', '.c', '.h', '.cpp', '.hpp', '.cs',



            '.sh', '.bash', '.zsh', '.ps1', '.toml', '.vue', '.svelte', '.php', '.rb', '.swift',



            '.dart', '.ex', '.exs', '.tf', '.gradle'



        ]);



        const PROJECT_IGNORED_DIRS = new Set(['.git', 'node_modules', 'vendor', 'dist', 'build', '.venv', 'venv', '__pycache__', 'target']);



        const PROJECT_IGNORED_FILES = new Set(['.env', '.env.local', 'id_rsa', 'id_ed25519', 'credentials', 'secrets.json']);



        async function readLocalProjectSnapshot(requestText = '') {



            if (!localProjectHandle) throw new Error('Choose a local project folder again before sending.');



            let permission = await localProjectHandle.queryPermission({ mode: 'read' });



            if (permission === 'prompt') {



                try { permission = await localProjectHandle.requestPermission({ mode: 'read' }); } catch (_) {}



            }



            if (permission !== 'granted') throw new Error('Folder access expired. Reattach the project folder to restore its saved access.');



            if (permission !== 'granted') throw new Error('Folder access expired. Reattach the project folder to restore its saved access.');



            const candidates = [];



            const maxFiles = 80;



            const maxBytes = 256 * 1024;



            async function visit(directory, relative = '') {



                for await (const [name, handle] of directory.entries()) {



                    if (handle.kind === 'directory') {



                        if (!PROJECT_IGNORED_DIRS.has(name)) await visit(handle, relative ? `${relative}/${name}` : name);



                        continue;



                    }



                    const extension = name.includes('.') ? `.${name.split('.').pop().toLowerCase()}` : '';



                    if (!PROJECT_TEXT_EXTENSIONS.has(extension) || PROJECT_IGNORED_FILES.has(name.toLowerCase()) || name.toLowerCase().includes('secret')) continue;



                    candidates.push({ name, path: relative ? `${relative}/${name}` : name, handle });



                }



            }



            await visit(localProjectHandle);



            const STOP_WORDS = new Set([



                'the', 'a', 'an', 'is', 'in', 'to', 'for', 'of', 'and', 'or', 'it', 'this', 'that',



                'file', 'files', 'format', 'similar', 'existing', 'please', 'create', 'make', 'write',



                'new', 'code', 'want', 'need', 'like', 'with', 'from', 'into'



            ]);



            const requestedExtensions = new Set([...requestText.matchAll(/\.([a-zA-Z0-9_-]+)/g)].map(m => '.' + m[1].toLowerCase()));



            const rawWords = [...requestText.matchAll(/[a-zA-Z0-9_-]+/g)]



                .map(m => m[0].toLowerCase())



                .filter(w => w.length > 1 && !STOP_WORDS.has(w));



            const stems = new Set(rawWords);



            for (const w of rawWords) {



                if (w.endsWith('ing') && w.length > 4) stems.add(w.slice(0, -3));



                if (w.endsWith('ed') && w.length > 4) stems.add(w.slice(0, -2));



                if (w.endsWith('s') && w.length > 3) stems.add(w.slice(0, -1));



                if (w.includes('-') || w.includes('_')) {



                    w.split(/[-_]/).filter(p => p.length > 1 && !STOP_WORDS.has(p)).forEach(p => stems.add(p));



                }



            }



            function scoreCandidate(candidate) {



                let score = 0;



                const nameLower = candidate.name.toLowerCase();



                const pathLower = candidate.path.toLowerCase();



                const ext = candidate.name.includes('.') ? `.${candidate.name.split('.').pop().toLowerCase()}` : '';



                if (ext && requestedExtensions.has(ext)) score += 25;



                let matchedStems = 0;



                for (const stem of stems) {



                    if (stem === nameLower) {



                        score += 100;



                        matchedStems++;



                    } else if (nameLower.includes(stem)) {



                        score += 50;



                        matchedStems++;



                    } else if (pathLower.includes(stem)) {



                        score += 25;



                        matchedStems++;



                    }



                }



                if (matchedStems > 1) score += matchedStems * 20;



                return score;



            }



            candidates.sort((a, b) => (scoreCandidate(b) - scoreCandidate(a)) || a.path.localeCompare(b.path));



            const files = [];



            let totalBytes = 0;



            const requestedMatches = candidates.filter(item => scoreCandidate(item) > 0).map(item => item.path);



            const sourceFiles = candidates.map(item => item.path);



            for (const candidate of candidates) {



                    if (files.length >= maxFiles || totalBytes >= maxBytes) break;



                    const file = await candidate.handle.getFile();



                    const remaining = maxBytes - totalBytes;



                    const includeFullFile = scoreCandidate(candidate) > 0;



                    const readSize = Math.min(file.size, includeFullFile ? remaining : 32 * 1024);



                    if (!readSize) continue;



                    const content = await file.slice(0, readSize).text();



                    if (content.includes('\u0000')) continue;



                    const truncated = file.size > readSize ? `\n[Snapshot truncated after ${readSize} bytes of this ${file.size}-byte file.]` : '';



                    files.push(`--- ${candidate.path} ---\n${content}${truncated}`);



                    totalBytes += readSize;



            }



            if (!files.length) return `Project: ${localProjectHandle.name}\nThis folder is currently empty or has no supported text source files. It is a valid new-project starting point.`;



            const matches = requestedMatches.length ? `Requested relevant files matching your query: ${requestedMatches.slice(0, 10).join(', ')}\n` : '';



            const sourceInventory = `Project source files (paths relative to the attached project root): ${sourceFiles.slice(0, 150).join(', ')}${sourceFiles.length > 150 ? `, and ${sourceFiles.length - 150} more` : ''}.\n`;



            return `Project: ${localProjectHandle.name}\n${matches}${sourceInventory}Files included: ${files.length} (up to 256 KiB of text; prioritized relevant matches)\n\n${files.join('\n\n')}`;



        }



        async function serializeAttachment(attachment, mode) {



            const { file, kind, mimeType, storagePath } = attachment;



            if (kind === 'document') {



                return {



                    name: file.name,



                    kind,



                    mime_type: mimeType,



                    content: await readFileAsDataUrl(file),



                    path: storagePath || null



                };



            }



            if (kind === 'image' && mode === 'image' && mimeType !== 'image/png') {



                const png = await convertImageToPng(file);



                return {



                    name: file.name.replace(/\.[^.]+$/, '.png'),



                    kind,



                    mime_type: 'image/png',



                    content: await readFileAsDataUrl(png),



                    path: storagePath || null



                };



            }



            return {



                name: file.name,



                kind,



                mime_type: mimeType,



                content: kind === 'image' ? await readFileAsDataUrl(file) : await file.text(),



                path: storagePath || null



            };



        }



        function _escapeChatHtml(str) {
            return String(str)
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;')
                .replace(/'/g, '&#39;');
        }

        function _formatInlineMarkdown(escapedLine) {
            const inlineCodes = [];
            let out = escapedLine.replace(/`([^`\n]+)`/g, (_m, code) => {
                const idx = inlineCodes.length;
                inlineCodes.push(`<code>${code}</code>`);
                return `\u0001IC${idx}\u0001`;
            });
            out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_m, label, url) => {
                return `<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`;
            });
            out = out.replace(/\*\*([^\*\n]+?)\*\*/g, '<strong>$1</strong>');
            out = out.replace(/__([^_\n]+?)__/g, '<strong>$1</strong>');
            out = out.replace(/(^|[\s(>])\*([^\*\s][^\*\n]*?[^\*\s]|[^\*\s])\*(?=[\s.,;:!?)]|$)/g, '$1<em>$2</em>');
            out = out.replace(/\u0001IC(\d+)\u0001/g, (_m, idx) => inlineCodes[Number(idx)] || '');
            return out;
        }

        function renderChatMarkdown(rawText) {
            const normalized = String(rawText || '').replace(/\r\n/g, '\n');
            if (!normalized.trim()) return '';

            const codeBlocks = [];
            const escapedWithPlaceholders = _escapeChatHtml(normalized).replace(
                /```([a-zA-Z0-9_+-]*)\n([\s\S]*?)```/g,
                (_m, lang, code) => {
                    const idx = codeBlocks.length;
                    const langAttr = lang ? ` class="language-${lang}"` : '';
                    codeBlocks.push(`<pre class="chat-md-pre"><code${langAttr}>${code.replace(/\n$/, '')}</code></pre>`);
                    return `\n\u0000CB${idx}\u0000\n`;
                }
            );

            const lines = escapedWithPlaceholders.split('\n');
            const htmlParts = [];
            let paragraphLines = [];
            let listType = null;
            let listItems = [];

            const flushParagraph = () => {
                if (!paragraphLines.length) return;
                const joined = paragraphLines.map(_formatInlineMarkdown).join('<br>');
                htmlParts.push(`<p>${joined}</p>`);
                paragraphLines = [];
            };

            const flushList = () => {
                if (!listType || !listItems.length) {
                    listType = null;
                    listItems = [];
                    return;
                }
                const itemsHtml = listItems.map(item => `<li>${_formatInlineMarkdown(item)}</li>`).join('');
                htmlParts.push(`<${listType}>${itemsHtml}</${listType}>`);
                listType = null;
                listItems = [];
            };

            for (const line of lines) {
                const trimmed = line.trim();
                const cbMatch = trimmed.match(/^\u0000CB(\d+)\u0000$/);
                if (cbMatch) {
                    flushParagraph();
                    flushList();
                    htmlParts.push(codeBlocks[Number(cbMatch[1])] || '');
                    continue;
                }
                if (!trimmed) {
                    flushParagraph();
                    flushList();
                    continue;
                }
                if (/^(?:---|\*\*\*|___)$/.test(trimmed)) {
                    flushParagraph();
                    flushList();
                    htmlParts.push('<hr>');
                    continue;
                }
                const headingMatch = line.match(/^\s{0,3}(#{1,6})\s+(.*)$/);
                if (headingMatch) {
                    flushParagraph();
                    flushList();
                    const level = Math.min(6, headingMatch[1].length);
                    htmlParts.push(`<h${level}>${_formatInlineMarkdown(headingMatch[2].trim())}</h${level}>`);
                    continue;
                }
                const ulMatch = line.match(/^\s*[-*+]\s+(.*)$/);
                if (ulMatch) {
                    flushParagraph();
                    if (listType && listType !== 'ul') flushList();
                    listType = 'ul';
                    listItems.push(ulMatch[1]);
                    continue;
                }
                const olMatch = line.match(/^\s*\d+\.\s+(.*)$/);
                if (olMatch) {
                    flushParagraph();
                    if (listType && listType !== 'ol') flushList();
                    listType = 'ol';
                    listItems.push(olMatch[1]);
                    continue;
                }
                const quoteMatch = line.match(/^\s*&gt;\s?(.*)$/);
                if (quoteMatch) {
                    flushParagraph();
                    flushList();
                    htmlParts.push(`<blockquote>${_formatInlineMarkdown(quoteMatch[1])}</blockquote>`);
                    continue;
                }
                if (listType && /^\s{2,}\S/.test(line) && listItems.length) {
                    listItems[listItems.length - 1] += ' ' + trimmed;
                    continue;
                }
                flushList();
                paragraphLines.push(line);
            }
            flushParagraph();
            flushList();
            return htmlParts.join('\n');
        }

        function setAssistantBubbleContent(container, text) {
            if (!container) return;
            let mdHost = container.querySelector(':scope > .chat-markdown');
            if (!mdHost) {
                mdHost = document.createElement('div');
                mdHost.className = 'chat-markdown';
                container.textContent = '';
                container.appendChild(mdHost);
            }
            mdHost.innerHTML = renderChatMarkdown(text);
        }

        function appendBubble(role, text, sources = [], resourceTrace = null, timestamp = null) {



            document.getElementById('chat-stage').classList.add('has-messages');



            const output = document.getElementById('chat-output');



            const bubble = document.createElement('div');



            bubble.className = `chat-bubble ${role}`;



            if (role === 'assistant') {
                setAssistantBubbleContent(bubble, text);
            } else {
                bubble.textContent = text;
            }



            if (role === 'assistant' && Array.isArray(sources)) {



                const safeSources = sources.filter(source => {



                    if (!source || typeof source.title !== 'string' || typeof source.url !== 'string') return false;



                    try { return new URL(source.url).protocol === 'https:'; } catch (_) { return false; }



                });



                if (safeSources.length) {



                    const section = document.createElement('section');



                    section.className = 'chat-sources';



                    const heading = document.createElement('div');



                    heading.className = 'chat-sources-title';



                    heading.textContent = 'Sources';



                    section.appendChild(heading);



                    for (const source of safeSources) {



                        const link = document.createElement('a');



                        link.className = 'chat-source-link';



                        link.href = source.url;



                        link.target = '_blank';



                        link.rel = 'noopener noreferrer';



                        link.textContent = source.title;



                        section.appendChild(link);



                    }



                    bubble.appendChild(section);



                }



            }



            if (role === 'assistant' && resourceTrace && typeof resourceTrace === 'object') {



                const details = document.createElement('details');



                details.className = 'chat-resource-trace';



                const summary = document.createElement('summary');



                const ready = (resourceTrace.agent_plugin_access || []).filter(plugin => plugin.ready);



                summary.textContent = ready.length



                    ? `Agent access: ${ready.length} plugin${ready.length === 1 ? '' : 's'} ready`



                    : 'Agent access: no plugins ready';



                const lines = [];



                for (const plugin of resourceTrace.agent_plugin_access || []) {



                    lines.push(`${plugin.ready ? 'Ready' : 'Not ready'} — ${plugin.name}${plugin.capabilities?.length ? ` (${plugin.capabilities.join(', ')})` : ''}${plugin.reason ? `: ${plugin.reason}` : ''}`);



                }



                for (const capability of resourceTrace.selected_plugin_capabilities || []) {



                    lines.push(`Selected for this turn — ${capability.name} / ${capability.action}`);



                }



                for (const call of resourceTrace.plugin_calls || []) {



                    const label = (resourceTrace.agent_plugin_access || []).find(plugin => plugin.plugin_id === call.plugin_id)?.name || call.plugin_id;



                    const callError = call.error_type



                        ? `${call.error_type}${call.error ? `: ${call.error}` : ''}`



                        : call.error;



                    lines.push(`Call ${label} / ${call.action}: ${call.status}${callError ? ` (${callError})` : ''}`);



                }



                if (resourceTrace.selected_skills?.length) lines.push(`Skills — ${resourceTrace.selected_skills.join(', ')}`);



                if (resourceTrace.local_tools_discovered?.length) lines.push(`Local tools discovered — ${resourceTrace.local_tools_discovered.join(', ')}`);



                const output = document.createElement('pre');



                output.textContent = lines.length ? lines.join('\n') : 'No connected plugins are configured for this box.';



                details.append(summary, output);



                bubble.appendChild(details);



            }



            if (timestamp !== false) {



                const { text: timeText, full: fullTime } = formatMessageTime(timestamp);



                if (timeText) {



                    const timeEl = document.createElement('div');



                    timeEl.className = 'chat-timestamp';



                    timeEl.textContent = timeText;



                    if (fullTime) timeEl.title = fullTime;



                    bubble.appendChild(timeEl);



                }



            }



            output.appendChild(bubble);



            output.scrollTop = output.scrollHeight;



            return bubble;



        }



        function parseCodeResponse(text) {



            const pattern = /(?:^|\n)(?:\*\*|##\s*)?PERFIENT_FILE:?\*?\*?\s*`?([^\r\n`]+)`?\r?\n```[^\r\n]*\r?\n([\s\S]*?)\r?\n```/g;



            const edits = [...text.matchAll(pattern)].map(match => ({ path: match[1].trim(), content: match[2] }));



            return { edits, prose: text.replace(pattern, '').trim() };



        }



        function appendCodeResponse(content, timestamp = null) {



            const { edits, prose } = parseCodeResponse(content);



            const output = document.getElementById('chat-output');



            const bubble = document.createElement('div');



            bubble.className = 'chat-bubble assistant';



            if (prose) {



                const text = document.createElement('div');



                text.className = 'code-response-text';



                setAssistantBubbleContent(text, prose);



                bubble.appendChild(text);



            }



            if (edits.length) {



                const changes = document.createElement('details');



                changes.className = 'code-changes';



                changes.open = true;



                const summary = document.createElement('summary');



                summary.textContent = `File modifications (${edits.length})`;



                changes.appendChild(summary);



                for (const edit of edits) {



                    const file = document.createElement('details');



                    file.className = 'code-file-change';



                    file.open = true;



                    const fileSummary = document.createElement('summary');



                    fileSummary.textContent = edit.path;



                    const code = document.createElement('pre');



                    code.textContent = edit.content;



                    file.append(fileSummary, code);



                    changes.appendChild(file);



                }



                bubble.appendChild(changes);



            } else if (!prose) {



                setAssistantBubbleContent(bubble, content);



            }



            if (timestamp !== false) {



                const { text: timeText, full: fullTime } = formatMessageTime(timestamp);



                if (timeText) {



                    const timeEl = document.createElement('div');



                    timeEl.className = 'chat-timestamp';



                    timeEl.textContent = timeText;



                    if (fullTime) timeEl.title = fullTime;



                    bubble.appendChild(timeEl);



                }



            }



            output.appendChild(bubble);



            output.scrollTop = output.scrollHeight;



            return { bubble, edits };



        }



        function extractProjectCommands(text) {



            const pattern = /(?:^|\n)(?:\*\*|##\s*)?PERFIENT_COMMAND:?\*?\*?\s*`?([^\r\n`]+)`?/g;



            return [...text.matchAll(pattern)].map(match => match[1].trim()).filter(Boolean);



        }



        async function applyLocalProjectEdits(edits) {



            if (!localProjectHandle || codeProject?.type !== 'local') throw new Error('The local project folder is no longer connected. Choose it again.');



            let permission = await localProjectHandle.queryPermission({ mode: 'readwrite' });



            if (permission === 'prompt') {



                try { permission = await localProjectHandle.requestPermission({ mode: 'readwrite' }); } catch (_) {}



            }



            if (permission !== 'granted') throw new Error('Write access expired. Reattach the project folder to restore its saved access.');



            for (const edit of edits) {



                const parts = edit.path.replaceAll('\\', '/').split('/').filter(Boolean);



                if (!parts.length || parts.some(part => part === '.' || part === '..' || ['.git', '.perfient-trash'].includes(part) || part.toLowerCase().startsWith('.env'))) throw new Error(`Unsafe project path: ${edit.path}`);



                let directory = localProjectHandle;



                for (const part of parts.slice(0, -1)) directory = await directory.getDirectoryHandle(part, { create: true });



                const fileHandle = await directory.getFileHandle(parts[parts.length - 1], { create: true });



                const writable = await fileHandle.createWritable();



                await writable.write(edit.content);



                await writable.close();



            }



        }



        async function attachCodeActions(bubble, content, allowWrite, allowExecute, edits) {



            if (edits.length) {



                if (allowWrite && codeProject) {



                    const notice = document.createElement('div');



                    notice.className = 'attachment-notice';



                    notice.textContent = `Applying ${edits.length} approved project file change${edits.length === 1 ? '' : 's'}…`;



                    bubble.appendChild(notice);



                    try {



                        if (codeProject.type === 'local') {



                            await applyLocalProjectEdits(edits);



                        } else {



                            const response = await fetch('/api/code/apply', {



                                method: 'POST', headers: { 'Content-Type': 'application/json' },



                                body: JSON.stringify({ project_path: codeProject.path, files: edits, user_approved: true })



                            });



                            const data = await response.json();



                            if (!response.ok) throw new Error(data.detail || 'Could not apply project changes');



                        }



                        notice.textContent = `✓ Applied ${edits.length} approved project file change${edits.length === 1 ? '' : 's'}.`;



                    } catch (error) {



                        notice.textContent = `Could not apply project changes: ${error.message}`;



                    }



                } else if (codeProject) {



                    const actionBar = document.createElement('div');



                    actionBar.className = 'code-action-bar';



                    const applyBtn = document.createElement('button');



                    applyBtn.type = 'button';



                    applyBtn.className = 'code-apply-btn';



                    applyBtn.innerHTML = `<span>Apply ${edits.length} file change${edits.length === 1 ? '' : 's'} to ${codeProject.name}</span>`;



                    const notice = document.createElement('div');



                    notice.className = 'attachment-notice';



                    applyBtn.addEventListener('click', async () => {



                        applyBtn.disabled = true;



                        notice.textContent = `Applying ${edits.length} change${edits.length === 1 ? '' : 's'}…`;



                        try {



                            if (codeProject.type === 'local') {



                                await applyLocalProjectEdits(edits);



                            } else {



                                const response = await fetch('/api/code/apply', {



                                    method: 'POST', headers: { 'Content-Type': 'application/json' },



                                    body: JSON.stringify({ project_path: codeProject.path, files: edits, user_approved: true })



                                });



                                const data = await response.json();



                                if (!response.ok) throw new Error(data.detail || 'Could not apply project changes');



                            }



                            applyBtn.remove();



                            notice.textContent = `✓ Successfully applied ${edits.length} change${edits.length === 1 ? '' : 's'} to ${codeProject.name}.`;



                        } catch (err) {



                            applyBtn.disabled = false;



                            notice.textContent = `Could not apply changes: ${err.message}`;



                        }



                    });



                    actionBar.append(applyBtn, notice);



                    bubble.appendChild(actionBar);



                } else {



                    const notice = document.createElement('div');



                    notice.className = 'attachment-notice code-tip';



                    notice.textContent = '💡 Tip: Choose a project folder in the top right to apply these changes directly to your files.';



                    bubble.appendChild(notice);



                }



            }



            const commands = extractProjectCommands(content);



            if (commands.length) {



                for (const command of commands) {



                    if (allowExecute && codeProject?.type === 'box') {



                        const notice = document.createElement('div');



                        notice.className = 'attachment-notice';



                        notice.textContent = `Running approved command in ${codeProject.path}: ${command}`;



                        bubble.appendChild(notice);



                        try {



                            const response = await fetch('/api/code/execute', {



                                method: 'POST', headers: { 'Content-Type': 'application/json' },



                                body: JSON.stringify({ project_path: codeProject.path, command, user_approved: true })



                            });



                            const data = await response.json();



                            if (!response.ok) throw new Error(data.detail || 'Could not run command');



                            const output = document.createElement('pre');



                            output.className = 'code-command-output';



                            output.textContent = `Exit code: ${data.return_code ?? 'timed out'}\n${data.stdout || ''}${data.stderr ? `\n${data.stderr}` : ''}`;



                            bubble.appendChild(output);



                            notice.textContent = data.timed_out ? 'Command stopped after the 120-second limit.' : `Command finished with exit code ${data.return_code}.`;



                        } catch (error) {



                            notice.textContent = `Could not run command: ${error.message}`;



                        }



                    } else {



                        const cmdBar = document.createElement('div');



                        cmdBar.className = 'code-action-bar';



                        const runBtn = document.createElement('button');



                        runBtn.type = 'button';



                        runBtn.className = 'code-run-btn';



                        runBtn.innerHTML = `<span>▶ Run: <code>${command}</code></span>`;



                        const notice = document.createElement('div');



                        notice.className = 'attachment-notice';



                        runBtn.addEventListener('click', async () => {



                            if (!codeProject) {



                                notice.textContent = 'Choose a project in Perfient Storage to execute commands.';



                                return;



                            }



                            if (codeProject.type === 'local') {



                                notice.textContent = 'Browser security prevents running commands on your local machine. Run this command in your local terminal, or use a Perfient Storage project.';



                                return;



                            }



                            runBtn.disabled = true;



                            notice.textContent = `Running ${command}…`;



                            try {



                                const response = await fetch('/api/code/execute', {



                                    method: 'POST', headers: { 'Content-Type': 'application/json' },



                                    body: JSON.stringify({ project_path: codeProject.path, command, user_approved: true })



                                });



                                const data = await response.json();



                                if (!response.ok) throw new Error(data.detail || 'Could not run command');



                                const output = document.createElement('pre');



                                output.className = 'code-command-output';



                                output.textContent = `Exit code: ${data.return_code ?? 'timed out'}\n${data.stdout || ''}${data.stderr ? `\n${data.stderr}` : ''}`;



                                cmdBar.appendChild(output);



                                notice.textContent = data.timed_out ? 'Command stopped after the 120-second limit.' : `Command finished with exit code ${data.return_code}.`;



                            } catch (err) {



                                runBtn.disabled = false;



                                notice.textContent = `Could not run command: ${err.message}`;



                            }



                        });



                        cmdBar.append(runBtn, notice);



                        bubble.appendChild(cmdBar);



                    }



                }



            }



        }



        function appendImage(src, timestamp = null) {



            document.getElementById('chat-stage').classList.add('has-messages');



            const output = document.getElementById('chat-output');



            const bubble = document.createElement('div');



            bubble.className = 'chat-bubble assistant';



            const image = document.createElement('img');



            image.src = src;



            image.alt = 'Generated output';



            image.style.maxWidth = '100%';



            image.style.borderRadius = '12px';



            image.style.border = '1px solid rgba(148,163,184,0.2)';



            bubble.appendChild(image);



            if (timestamp !== false) {



                const { text: timeText, full: fullTime } = formatMessageTime(timestamp);



                if (timeText) {



                    const timeEl = document.createElement('div');



                    timeEl.className = 'chat-timestamp';



                    timeEl.textContent = timeText;



                    if (fullTime) timeEl.title = fullTime;



                    bubble.appendChild(timeEl);



                }



            }



            output.appendChild(bubble);



            output.scrollTop = output.scrollHeight;



        }



        function appendStatus(text) {



            document.getElementById('chat-stage').classList.add('has-messages');



            const output = document.getElementById('chat-output');



            let bubble = document.getElementById('active-status-bubble');



            if (!bubble) {



                bubble = document.createElement('div');



                bubble.id = 'active-status-bubble';



                bubble.className = 'chat-bubble status';



                output.appendChild(bubble);



            }



            bubble.textContent = text;



            output.scrollTop = output.scrollHeight;



        }



        function removeStatus() {



            document.getElementById('active-status-bubble')?.remove();



        }



        async function sendChat() {



            const input = document.getElementById('chat-input');



            const value = (input.value || '').trim();



            const sendButton = document.getElementById('chat-send');



            if (!value && !selectedAttachments.length) return;



            const noticeEl = document.getElementById('attachment-notice');



            if (noticeEl) noticeEl.textContent = '';



            if (selectedAttachments.some(item => item.uploading || item.uploadError || !item.storagePath)) {



                document.getElementById('attachment-notice').textContent =



                    'Wait for files to finish saving to Perfient before sending.';



                return;



            }



            const settings = getSettings();



            const targetFolder = selectedContextItems.find(i => i.type === 'folder')?.path || null;



            const targetSkill = selectedContextItems.find(i => i.type === 'skill')?.id || null;



            const targetAgent = selectedContextItems.find(i => i.type === 'agent')?.id || null;



            const targetPlugin = selectedContextItems.find(i => i.type === 'plugin')?.id || null;



            const mode = document.getElementById('mode-select')?.value || (targetFolder ? 'code' : 'chat');



            let codeAllowWrite = false;



            let codeAllowExecute = false;



            if (targetFolder && codeProject) {



                codeAllowWrite = codeProject.permissions?.write === true;



                codeAllowExecute = codeProject.permissions?.execute === true;



            }



            if (mode === 'image' && selectedAttachments.some(item => item.kind !== 'image')) {



                document.getElementById('attachment-notice').textContent = 'Remove text files before generating or editing an image.';



                return;



            }



            if (mode === 'image' && selectedAttachments.length && !value) {



                document.getElementById('attachment-notice').textContent = 'Describe how you want to edit the attached image.';



                input.focus();



                return;



            }



            const filesToSend = [...selectedAttachments];



            const prompt = value || 'Please analyze the attached file(s).';



            let projectContext = null;



            if (targetFolder && codeProject?.type === 'local') {



                try { projectContext = await readLocalProjectSnapshot(prompt); }



                catch (error) {



                    console.warn('Could not read local project snapshot:', error);



                }



            }



            const attachmentNames = filesToSend.map(item => item.storagePath



                ? `${item.file.name} (saved at ${item.storagePath})` : item.file.name);



            const contextNames = selectedContextItems.map(item => `[${item.type.toUpperCase()}: ${item.name}]`);



            const allAttachments = [...contextNames, ...attachmentNames];



            const localHistory = (currentChat?.messages || []).map(message => ({



                role: message.role,



                content: `${message.content || ''}${message.attachments?.length ? `\n\nAttached: ${message.attachments.join(', ')}` : ''}`



            }));



            settings.mode = mode;



            saveSettings(settings);



            const userContent = value || (mode === 'image' ? 'Edit the attached image' : 'Analyze the attached files');



            appendBubble('user', `${userContent}${allAttachments.length ? `${value ? '\n\n' : ''}Context: ${allAttachments.join(', ')}` : ''}`, [], null, Date.now());



            addMessage('user', userContent, allAttachments);



            input.value = '';



            sendButton.disabled = true;



            const initialStatus = 'Analyzing query, context & reasoning next step…';



            appendStatus(initialStatus);



            try {



                const selectedModelChoice = document.getElementById('frontier-model-select')?.value || 'local';
                const payload = {



                    prompt,



                    mode,



                    target_folder: targetFolder,



                    target_skill: targetSkill,



                    target_agent: targetAgent,



                    target_plugin: targetPlugin,



                    project_path: targetFolder || (mode === 'code' && codeProject?.type === 'box' ? codeProject.path : null),



                    project_context: projectContext,



                    code_allow_write: codeAllowWrite,



                    code_allow_execute: codeAllowExecute,



                    agent: targetAgent || (document.getElementById('agent-select')?.value || 'general'),



                    model: selectedModelChoice,



                    frontier_model: selectedModelChoice,



                    history: localHistory,



                    image_prompt: prompt,



                    attachments: await Promise.all(filesToSend.map(attachment => serializeAttachment(attachment, mode))),

                    client_timezone: (() => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || null; } catch (_) { return null; } })(),

                    client_utc_offset_minutes: -new Date().getTimezoneOffset()

                };



                const response = await fetch('/api/chat/stream', {



                    method: 'POST',



                    headers: { 'Content-Type': 'application/json', 'Accept': 'text/event-stream' },



                    body: JSON.stringify(payload)



                });



                if (!response.ok || !response.body) {



                    let message = 'Request failed';



                    try { message = (await response.json()).detail || message; } catch (_) {}



                    throw new Error(message);



                }



                const reader = response.body.getReader();



                const decoder = new TextDecoder();



                let buffer = '';



                let finished = false;



                let streamBubble = null;



                let streamedText = '';



                while (!finished) {



                    const { value: chunk, done } = await reader.read();



                    if (done) break;



                    buffer += decoder.decode(chunk, { stream: true });



                    const frames = buffer.split('\n\n');



                    buffer = frames.pop() || '';



                    for (const frame of frames) {



                        const line = frame.split('\n').find(l => l.startsWith('data: '));



                        if (!line) continue;



                        const event = JSON.parse(line.slice(6));



                        if (event.type === 'plan') {



                            renderPlanCard(event.plan);



                        } else if (event.type === 'status') {



                            appendStatus(event.message || 'Working…');



                        } else if (event.type === 'chunk') {



                            removeStatus();



                            streamedText += event.text || '';



                            if (!streamBubble) {



                                streamBubble = appendBubble('assistant', streamedText, [], null, false);



                            } else {



                                setAssistantBubbleContent(streamBubble, streamedText);



                                const output = document.getElementById('chat-output');



                                output.scrollTop = output.scrollHeight;



                            }



                        } else if (event.type === 'error') {



                            if (streamBubble) {



                                streamBubble.remove();



                                streamBubble = null;



                            }



                            throw new Error(event.message || 'Request failed');



                        } else if (event.type === 'result') {



                            removeStatus();



                            const data = event.data || {};
                        if (data.credits_used !== undefined && window.refreshCreditBalance) { window.refreshCreditBalance(); }



                            if (data.plan) {



                                renderPlanCard(data.plan);



                            }



                            let bubbleElement = null;



                            if (data.mode === 'image' && (data.image_data_url || data.image_url)) {



                                if (streamBubble) { streamBubble.remove(); streamBubble = null; }



                                bubbleElement = appendImage(data.image_data_url || data.image_url, data.timestamp || Date.now());



                                addMessage('assistant', 'Image generated.');



                            } else {



                                const content = data.content || streamedText || 'No response returned.';



                                if (streamBubble) {



                                    streamBubble.remove();



                                    streamBubble = null;



                                }



                                if (data.mode === 'code' || mode === 'code') {



                                    const codeResponse = appendCodeResponse(content, data.timestamp || Date.now());



                                    bubbleElement = codeResponse.bubble;



                                    await attachCodeActions(codeResponse.bubble, content, codeAllowWrite, codeAllowExecute, codeResponse.edits);



                                } else {



                                    bubbleElement = appendBubble('assistant', content, data.sources || [], data.resource_trace || null, data.timestamp || Date.now());



                                }



                                addMessage('assistant', content, [], data.sources || [], data.resource_trace || null);



                            }



                            if (data.duration_formatted && bubbleElement) {



                                const timeEl = bubbleElement.querySelector('.chat-timestamp');



                                if (timeEl) {



                                    const durationBadge = document.createElement('span');



                                    durationBadge.className = 'chat-duration-badge';



                                    durationBadge.textContent = `⏱️ ${data.duration_formatted}`;



                                    timeEl.prepend(durationBadge);



                                }



                            }



                            if (data.follow_up_suggestions) {



                                renderFollowUpSuggestions(data.follow_up_suggestions);



                            }



                            selectedAttachments = selectedAttachments.filter(attachment => !filesToSend.includes(attachment));



                            renderAttachments();



                            finished = true;



                        }



                    }



                }



            } catch (error) {



                removeStatus();



                input.value = value;



                appendBubble('assistant', `Unable to complete the request. ${error.message || ''}`, [], null, Date.now());



            } finally {



                removeStatus();



                sendButton.disabled = false;



            }



        }



        document.getElementById('chat-send').addEventListener('click', sendChat);



        document.getElementById('chat-input').addEventListener('keydown', (event) => {



            if (event.key === 'Enter' && !event.shiftKey) {



                event.preventDefault();



                sendChat();



            }



        });



        document.getElementById('mode-select')?.addEventListener('change', event => setMode(event.target.value));



        const attachButton = document.getElementById('attach-btn');



        const attachmentSourceMenu = document.getElementById('attachment-source-menu');



        function toggleAttachmentSourceMenu(force) {



            const open = force !== undefined ? force : attachmentSourceMenu.classList.contains('hidden');



            if (open) {



                attachmentSourceMenu.classList.remove('hidden');



                const rect = attachButton.getBoundingClientRect();



                attachmentSourceMenu.style.left = `${rect.left}px`;



                attachmentSourceMenu.style.top = `${Math.max(8, rect.top - attachmentSourceMenu.offsetHeight - 8)}px`;



                attachmentSourceMenu.style.bottom = 'auto';



            } else {



                attachmentSourceMenu.classList.add('hidden');



            }



        }



        attachButton.addEventListener('click', event => {



            event.stopPropagation();



            toggleAttachmentSourceMenu();



        });



        document.addEventListener('click', event => {



            if (!attachmentSourceMenu.contains(event.target) && event.target !== attachButton) toggleAttachmentSourceMenu(false);



        });



        document.getElementById('attach-folder-opt')?.addEventListener('click', () => {



            toggleAttachmentSourceMenu(false);



            boxPickerSelection.clear();



            boxPickerFolderMode = true;



            document.getElementById('box-file-picker').showModal();



            loadBoxPicker('.');



        });



        document.getElementById('attach-skill-opt')?.addEventListener('click', async () => {



            toggleAttachmentSourceMenu(false);



            const picker = document.getElementById('chat-skill-picker');



            const list = document.getElementById('chat-skill-list');



            picker.showModal();



            list.innerHTML = '<div class="box-picker-empty">Loading skills…</div>';



            try {



                const res = await fetch('/api/agents');



                const data = await res.json();



                const skills = [];



                const seen = new Set();



                for (const a of (data.agents || [])) {



                    for (const s of (a.skills || [])) {



                        if (!seen.has(s.name)) {



                            seen.add(s.name);



                            skills.push({ ...s, agentName: a.name });



                        }



                    }



                }



                list.replaceChildren();



                if (!skills.length) {



                    list.innerHTML = '<div class="box-picker-empty">No skills registered yet. Create one in App Hub!</div>';



                }



                for (const s of skills) {



                    const row = document.createElement('button');



                    row.type = 'button';



                    row.className = 'box-picker-row';



                    row.innerHTML = `<span aria-hidden="true">⚡</span> <span class="box-picker-name"><strong>${s.title || s.name}</strong> <small style="color:var(--text-muted, #777); margin-left: 8px;">(${s.agentName})</small></span>`;



                    row.addEventListener('click', () => {



                        selectedContextItems = selectedContextItems.filter(i => i.type !== 'skill');



                        selectedContextItems.push({



                            type: 'skill',



                            id: s.name,



                            name: s.title || s.name,



                            icon: '⚡'



                        });



                        picker.close();



                        renderAttachments();



                    });



                    list.appendChild(row);



                }



            } catch (err) {



                list.innerHTML = `<div class="box-picker-empty">Error loading skills: ${err.message}</div>`;



            }



        });



        document.getElementById('chat-skill-close')?.addEventListener('click', () => document.getElementById('chat-skill-picker').close());



        document.getElementById('chat-skill-cancel')?.addEventListener('click', () => document.getElementById('chat-skill-picker').close());



        document.getElementById('attach-agent-opt')?.addEventListener('click', async () => {



            toggleAttachmentSourceMenu(false);



            const picker = document.getElementById('chat-agent-picker');



            const list = document.getElementById('chat-agent-list');



            picker.showModal();



            list.innerHTML = '<div class="box-picker-empty">Loading agents…</div>';



            try {



                const res = await fetch('/api/agents');



                const data = await res.json();



                list.replaceChildren();



                const agents = data.agents || [];



                if (!agents.length) {



                    list.innerHTML = '<div class="box-picker-empty">No agents found.</div>';



                }



                for (const a of agents) {
                    if (a.enabled === false) continue;
                    if (a.requires_service && !a.service_running) continue;

                    const row = document.createElement('button');



                    row.type = 'button';



                    row.className = 'box-picker-row';



                    row.innerHTML = `<span aria-hidden="true">${a.icon || '🤖'}</span> <span class="box-picker-name"><strong>${a.name}</strong> <small style="color:var(--text-muted, #777); margin-left: 8px;">${a.description || ''}</small></span>`;



                    row.addEventListener('click', () => {



                        selectedContextItems = selectedContextItems.filter(i => i.type !== 'agent');



                        selectedContextItems.push({



                            type: 'agent',



                            id: a.id,



                            name: a.name,



                            icon: a.icon || '🤖'



                        });



                        picker.close();



                        renderAttachments();



                    });



                    list.appendChild(row);



                }



            } catch (err) {



                list.innerHTML = `<div class="box-picker-empty">Error loading agents: ${err.message}</div>`;



            }



        });



        document.getElementById('chat-agent-close')?.addEventListener('click', () => document.getElementById('chat-agent-picker').close());



        document.getElementById('chat-agent-cancel')?.addEventListener('click', () => document.getElementById('chat-agent-picker').close());



        document.getElementById('attach-plugin-opt')?.addEventListener('click', async () => {



            toggleAttachmentSourceMenu(false);



            const picker = document.getElementById('chat-plugin-picker');



            const list = document.getElementById('chat-plugin-list');



            picker.showModal();



            list.innerHTML = '<div class="box-picker-empty">Loading plugins…</div>';



            try {



                const res = await fetch('/api/extensions');



                const data = await res.json();



                list.replaceChildren();



                const plugins = data.plugins || [];



                if (!plugins.length) {



                    list.innerHTML = '<div class="box-picker-empty">No plugins available. Install plugins in App Hub!</div>';



                }



                for (const p of plugins) {



                    const row = document.createElement('button');



                    row.type = 'button';



                    row.className = 'box-picker-row';



                    row.innerHTML = `<span aria-hidden="true">🧩</span> <span class="box-picker-name"><strong>${p.name || p.id}</strong> <small style="color:var(--text-muted, #777); margin-left: 8px;">${p.connected ? 'Connected' : 'Configured'}</small></span>`;



                    row.addEventListener('click', () => {



                        selectedContextItems = selectedContextItems.filter(i => i.type !== 'plugin');



                        selectedContextItems.push({



                            type: 'plugin',



                            id: p.id,



                            name: p.name || p.id,



                            icon: '🧩'



                        });



                        picker.close();



                        renderAttachments();



                    });



                    list.appendChild(row);



                }



            } catch (err) {



                list.innerHTML = `<div class="box-picker-empty">Error loading plugins: ${err.message}</div>`;



            }



        });



        document.getElementById('chat-plugin-close')?.addEventListener('click', () => document.getElementById('chat-plugin-picker').close());



        document.getElementById('chat-plugin-cancel')?.addEventListener('click', () => document.getElementById('chat-plugin-picker').close());



        document.getElementById('attach-from-device').addEventListener('click', () => {



            toggleAttachmentSourceMenu(false);



            const input = document.getElementById('file-input');



            input.value = '';



            input.click();



        });



        document.getElementById('attach-from-box').addEventListener('click', () => {



            toggleAttachmentSourceMenu(false);



            boxPickerSelection.clear();



            boxPickerFolderMode = false;



            updateBoxPickerSelection();



            document.getElementById('box-file-picker').showModal();



            loadBoxPicker('.');



        });



        document.getElementById('box-picker-add').addEventListener('click', addSelectedBoxFiles);



        document.getElementById('box-picker-use-folder').addEventListener('click', () => {



            if (!boxPickerPath || boxPickerPath === '.') return;



            const name = boxPickerPath.split('/').filter(Boolean).pop() || 'Project';



            if (typeof window._codeBoxPickerFolderCallback === 'function') {



                const cb = window._codeBoxPickerFolderCallback;



                window._codeBoxPickerFolderCallback = null;



                document.getElementById('box-file-picker').close();



                cb(boxPickerPath, name);



                return;



            }



            selectedContextItems = selectedContextItems.filter(i => i.type !== 'folder');



            selectedContextItems.push({



                type: 'folder',



                path: boxPickerPath,



                name: name,



                icon: '📁'



            });



            codeProject = {



                id: boxPickerPath,



                type: 'box',



                name: name,



                path: boxPickerPath,



                permissions: { write: true, execute: true }



            };



            localStorage.setItem('perfient-code-project', JSON.stringify(codeProject));



            localStorage.setItem('perfient-code-studio-project', JSON.stringify(codeProject));



            if (typeof window.onCodeProjectUpdated === 'function') {



                window.onCodeProjectUpdated(codeProject, null);



            }



            pendingCodeProject = { type: 'box', path: boxPickerPath, name };



            document.getElementById('box-file-picker').close();



            document.getElementById('code-project-picker')?.close();



            renderAttachments();



        });



        document.getElementById('box-picker-close').addEventListener('click', () => document.getElementById('box-file-picker').close());



        document.getElementById('box-picker-cancel').addEventListener('click', () => document.getElementById('box-file-picker').close());



        document.getElementById('box-file-picker').addEventListener('click', event => {



            if (event.target === event.currentTarget) event.currentTarget.close();



        });



        document.getElementById('file-input').addEventListener('change', handleFileSelection);



        document.getElementById('code-project')?.addEventListener('click', () => {



            document.getElementById('code-project-save-permissions').disabled = !codeProject;



            document.getElementById('code-project-picker').showModal();



        });



        document.getElementById('code-project-close').addEventListener('click', () => document.getElementById('code-project-picker').close());



        document.getElementById('code-project-save-permissions').addEventListener('click', async () => {



            if (!codeProject) return;



            document.getElementById('code-project-picker').close();



            pendingCodeProject = { ...codeProject, handle: localProjectHandle };



            showCodeProjectPermissions(pendingCodeProject);



        });



        document.getElementById('code-project-local').addEventListener('click', async () => {



            const status = document.getElementById('code-project-status');



            if (!window.showDirectoryPicker) {



                status.textContent = 'This browser does not support live folder access. Use a current Chrome or Edge browser over HTTPS.';



                return;



            }



            try {



                const handle = await window.showDirectoryPicker({ mode: 'read' });



                pendingCodeProject = { type: 'local', name: handle.name, handle };



                document.getElementById('code-project-picker').close();



                await showCodeProjectPermissions(pendingCodeProject);



            } catch (error) {



                if (error.name !== 'AbortError') status.textContent = `Could not access that folder: ${error.message}`;



            }



        });



        document.getElementById('code-project-box').addEventListener('click', () => {



            boxPickerFolderMode = true;



            boxPickerSelection.clear();



            updateBoxPickerSelection();



            document.getElementById('code-project-picker').close();



            document.getElementById('box-file-picker').showModal();



            loadBoxPicker('.');



        });



        async function showCodeProjectPermissions(project) {



            const isSame = project.type === codeProject?.type && (project.type === 'box'



                ? project.path === codeProject.path



                : project.handle && localProjectHandle && await project.handle.isSameEntry(localProjectHandle));



            const permissions = isSame ? (codeProject.permissions || {}) : {};



            document.getElementById('code-project-permissions-name').textContent =



                `Choose the one-time permissions for “${project.name}”. You can change these later.`;



            document.getElementById('code-project-grant-write').checked = permissions.write === true;



            const execute = document.getElementById('code-project-grant-execute');



            execute.checked = project.type === 'box' && permissions.execute === true;



            execute.disabled = project.type !== 'box';



            document.getElementById('code-project-permissions-save').textContent = isSame ? 'Save permissions' : 'Attach project';



            document.getElementById('code-project-permissions').showModal();



        }



        document.getElementById('code-project-permissions-close').addEventListener('click', () => {



            pendingCodeProject = null;



            document.getElementById('code-project-permissions').close();



        });



        document.getElementById('code-project-permissions-cancel').addEventListener('click', () => {



            pendingCodeProject = null;



            document.getElementById('code-project-permissions').close();



        });



        document.getElementById('code-project-permissions-save').addEventListener('click', async () => {



            if (!pendingCodeProject) return;



            const project = pendingCodeProject;



            const permissions = {



                write: document.getElementById('code-project-grant-write').checked,



                execute: project.type === 'box' && document.getElementById('code-project-grant-execute').checked



            };



            if (project.type === 'local' && permissions.write) {



                const result = await project.handle.requestPermission({ mode: 'readwrite' });



                if (result !== 'granted') {



                    document.getElementById('code-project-permissions-name').textContent = 'The browser did not grant write access. Choose the folder again and allow access to continue.';



                }



            }



            const projId = project.type === 'box' ? (project.path || project.name) : (project.path || ('local:' + project.name));



            codeProject = { id: projId, type: project.type, name: project.name, ...(project.type === 'box' ? { path: project.path } : {}), permissions };



            if (project.type === 'local') {



                localProjectHandle = project.handle;



                await saveLocalProjectHandle(localProjectHandle, projId);



            } else {



                localProjectHandle = null;



            }



            localStorage.setItem('perfient-code-project', JSON.stringify(codeProject));



            localStorage.setItem('perfient-code-studio-project', JSON.stringify(codeProject));



            pendingCodeProject = null;



            document.getElementById('code-project-permissions').close();



            if (typeof window.onCodeProjectUpdated === 'function') {



                window.onCodeProjectUpdated(codeProject, localProjectHandle);



            }



            const attachNotice = document.getElementById('attachment-notice');



            if (attachNotice) {



                attachNotice.textContent = `Project attached: ${codeProject.name}. Your permissions are saved for this project in this browser.`;



            }



        });



        document.getElementById('new-chat-btn').addEventListener('click', startNewChat);

        window.updateUnreadNotificationUI = updateUnreadNotificationUI;
        window.markChatRead = markChatRead;

        setInterval(() => {
            if (!document.hidden && getSettings().syncChats) {
                refreshHistory().catch(() => {});
            }
        }, 15000);

        document.addEventListener('visibilitychange', () => {
            if (!document.hidden && getSettings().syncChats) {
                refreshHistory().catch(() => {});
            }
        });



        window.PerfientProjects = {



            get codeProject() { return codeProject; },



            get localProjectHandle() { return localProjectHandle; },



            setLocalProject(project, handle) {



                codeProject = project;



                localProjectHandle = handle;



            },



            openCodeProjectDb,



            saveLocalProjectHandle,



            clearLocalProjectHandle,



            restoreLocalProjectHandle,



            readLocalProjectSnapshot,



            applyLocalProjectEdits,



            showCodeProjectPermissions,



        };



