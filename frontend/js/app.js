function initApp() {
    document.getElementById('history-toggle')?.setAttribute(
        'aria-expanded', String(!window.matchMedia('(max-width: 680px)').matches)
    );
    if (typeof syncAppSidelinkVisibility === 'function') syncAppSidelinkVisibility();
    const params = new URLSearchParams(window.location.search);
    if (params.get('view') === 'settings') {
        if (typeof setView === 'function') setView('settings');
        if (typeof openSettings === 'function') openSettings();
    } else {
        if (typeof setView === 'function') setView('dashboard');
    }
    if (typeof getSettings === 'function') getSettings();
    if (typeof setMode === 'function') setMode('chat');
    if (typeof loadGaiaStatus === 'function') loadGaiaStatus();
    if (typeof loadAgents === 'function') loadAgents();
    if (typeof loadHubExtensions === 'function') loadHubExtensions();
    if (typeof initializeHistory === 'function') initializeHistory();
}

if (document.readyState === 'loading') {
    window.addEventListener('DOMContentLoaded', initApp);
} else {
    initApp();
}
