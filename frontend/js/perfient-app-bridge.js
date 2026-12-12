/**
 * Perfient Zero-Trust App Runtime Bridge
 *
 * Injected automatically into Sandboxed App HTML responses by SecurityGatewayMiddleware.
 * - Redirects standard AI SDK requests (Gemini, OpenAI, Anthropic) transparently
 *   through Perfient's session-authenticated broker (/api/apps-ai/*) so apps built
 *   with external AI coding tools work out-of-the-box without raw API keys in the browser.
 * - Exposes window.Perfient.ai and window.Perfient.storage SDK helpers scoped to this app.
 */
(function () {
    'use strict';

    if (window.__perfientBridgeInitialized) {
        return;
    }
    window.__perfientBridgeInitialized = true;

    function resolveBridgeMeta() {
        var id = '';
        var tier = '';
        try {
            var tag = document.currentScript || document.querySelector('script[src*="perfient-app-bridge.js"][data-app-id]');
            if (tag) {
                id = (tag.getAttribute('data-app-id') || '').trim();
                tier = (tag.getAttribute('data-trust-tier') || '').trim();
            }
            if (!id) {
                var m = window.location.pathname.match(/^\/apps\/([a-zA-Z0-9_-]+)/);
                if (m && m[1]) id = m[1];
            }
        } catch (_) {
            // ignore
        }
        return { id: id, tier: tier };
    }

    var _meta = resolveBridgeMeta();
    var APP_ID = _meta.id;
    var TRUST_TIER = _meta.tier;
    var nativeFetch = window.fetch.bind(window);

    function rewriteContainerRootPath(rawUrl) {
        if (TRUST_TIER !== 'isolated_container' || !APP_ID || !rawUrl || typeof rawUrl !== 'string') {
            return null;
        }
        try {
            var parsed = new URL(rawUrl, window.location.origin);
            if (parsed.origin !== window.location.origin) {
                return null;
            }
            var p = parsed.pathname || '';
            if (
                p.indexOf('/apps/') === 0 ||
                p.indexOf('/api/apps/') === 0 ||
                p.indexOf('/api/apps-ai/') === 0 ||
                p.indexOf('/js/perfient-app-bridge.js') === 0
            ) {
                return null;
            }
            return '/apps/' + APP_ID + p + parsed.search;
        } catch (_) {
            return null;
        }
    }

    function rewriteAiUrl(rawUrl) {
        if (!rawUrl || typeof rawUrl !== 'string') return null;

        // Already targeting Perfient AI bridge
        if (rawUrl.indexOf('/api/apps-ai/') === 0) {
            return rawUrl;
        }
        try {
            var parsed = new URL(rawUrl, window.location.origin);
            if (parsed.origin === window.location.origin && parsed.pathname.indexOf('/api/apps-ai/') === 0) {
                return parsed.pathname + parsed.search;
            }

            // Google Gemini SDK / REST calls
            if (parsed.hostname === 'generativelanguage.googleapis.com') {
                var gPath = parsed.pathname.replace(/^\/v1(beta)?\//, '/v1beta/');
                if (gPath.indexOf('/v1beta/') !== 0) {
                    gPath = '/v1beta' + (gPath.charAt(0) === '/' ? gPath : '/' + gPath);
                }
                parsed.searchParams.delete('key');
                var gSearch = parsed.searchParams.toString();
                return '/api/apps-ai' + gPath + (gSearch ? '?' + gSearch : '');
            }

            // OpenAI SDK / REST calls
            if (parsed.hostname === 'api.openai.com') {
                var oPath = parsed.pathname.indexOf('/v1/') === 0 ? parsed.pathname : '/v1' + parsed.pathname;
                return '/api/apps-ai' + oPath + parsed.search;
            }

            // Anthropic SDK / REST calls
            if (parsed.hostname === 'api.anthropic.com') {
                var aPath = parsed.pathname.indexOf('/v1/') === 0 ? parsed.pathname : '/v1' + parsed.pathname;
                return '/api/apps-ai' + aPath + parsed.search;
            }

            // OpenAI-compatible cloud hosts (OpenRouter, Groq, Mistral, DeepSeek)
            if (parsed.hostname === 'openrouter.ai') {
                var orPath = parsed.pathname.indexOf('/api/v1/') === 0
                    ? parsed.pathname.replace(/^\/api\/v1\//, '/v1/')
                    : (parsed.pathname.indexOf('/v1/') === 0 ? parsed.pathname : '/v1' + parsed.pathname);
                return '/api/apps-ai' + orPath + parsed.search;
            }
            if (parsed.hostname === 'api.groq.com') {
                var grPath = parsed.pathname.indexOf('/openai/v1/') === 0
                    ? parsed.pathname.replace(/^\/openai\/v1\//, '/v1/')
                    : (parsed.pathname.indexOf('/v1/') === 0 ? parsed.pathname : '/v1' + parsed.pathname);
                return '/api/apps-ai' + grPath + parsed.search;
            }
            if (parsed.hostname === 'api.mistral.ai' || parsed.hostname === 'api.deepseek.com') {
                var mdPath = parsed.pathname.indexOf('/v1/') === 0 ? parsed.pathname : '/v1' + parsed.pathname;
                return '/api/apps-ai' + mdPath + parsed.search;
            }

            // Local Ollama endpoint attempts inside web SPAs
            if ((parsed.hostname === 'localhost' || parsed.hostname === '127.0.0.1') && parsed.port === '11434') {
                return '/api/apps-ai' + parsed.pathname + parsed.search;
            }
        } catch (_) {
            return null;
        }
        return null;
    }

    window.fetch = async function perfientFetch(input, init) {
        var rawUrl = '';
        if (typeof input === 'string') {
            rawUrl = input;
        } else if (typeof URL !== 'undefined' && input instanceof URL) {
            rawUrl = input.toString();
        } else if (input && typeof input.url === 'string') {
            rawUrl = input.url;
        }

        var rewritten = rewriteAiUrl(rawUrl);
        if (!rewritten) {
            var containerTarget = rewriteContainerRootPath(rawUrl);
            if (containerTarget) {
                if (typeof Request !== 'undefined' && input instanceof Request) {
                    return nativeFetch(containerTarget, Object.assign({}, init || {}, {
                        method: (init && init.method) || input.method,
                        headers: (init && init.headers) || input.headers,
                        body: (init && init.body !== undefined) ? init.body : (
                            input.method !== 'GET' && input.method !== 'HEAD' ? await input.clone().arrayBuffer() : undefined
                        ),
                        credentials: 'same-origin'
                    }));
                }
                return nativeFetch(containerTarget, Object.assign({}, init || {}, { credentials: 'same-origin' }));
            }
            return nativeFetch(input, init);
        }

        var headers = new Headers(
            (init && init.headers) ||
            (typeof Request !== 'undefined' && input instanceof Request ? input.headers : undefined) ||
            {}
        );

        // Strip sentinel / client API keys so server broker uses Perfient-managed credentials
        headers.delete('x-api-key');
        headers.delete('x-goog-api-key');
        headers.delete('authorization');
        if (APP_ID && !headers.has('X-Perfient-App-Id')) {
            headers.set('X-Perfient-App-Id', APP_ID);
        }

        var nextInit = Object.assign({}, init || {}, {
            headers: headers,
            credentials: 'same-origin'
        });

        if (typeof Request !== 'undefined' && input instanceof Request) {
            if (!nextInit.method) nextInit.method = input.method;
            if (nextInit.body === undefined && input.method !== 'GET' && input.method !== 'HEAD') {
                try {
                    nextInit.body = await input.clone().arrayBuffer();
                } catch (_) {
                    // fall back if body already consumed
                }
            }
        }

        return nativeFetch(rewritten, nextInit);
    };

    if (TRUST_TIER === 'isolated_container' && APP_ID && typeof XMLHttpRequest !== 'undefined') {
        var origXhrOpen = XMLHttpRequest.prototype.open;
        XMLHttpRequest.prototype.open = function perfientXhrOpen(method, url) {
            var args = Array.prototype.slice.call(arguments);
            if (typeof url === 'string') {
                var rewrittenXhrUrl = rewriteContainerRootPath(url);
                if (rewrittenXhrUrl) {
                    args[1] = rewrittenXhrUrl;
                }
            }
            return origXhrOpen.apply(this, args);
        };
    }

    function ensureAppId() {
        if (!APP_ID) {
            throw new Error('Perfient app context unavailable (missing app id)');
        }
        return APP_ID;
    }

    async function parseJsonOrThrow(resp) {
        var data = null;
        try {
            data = await resp.json();
        } catch (_) {
            data = null;
        }
        if (!resp.ok) {
            var msg = (data && (data.detail || data.error?.message || data.message)) || ('HTTP ' + resp.status);
            var err = new Error(msg);
            err.status = resp.status;
            err.payload = data;
            throw err;
        }
        return data;
    }

    function storageUrl(subpath, params) {
        var id = encodeURIComponent(ensureAppId());
        var qs = new URLSearchParams();
        Object.keys(params || {}).forEach(function (k) {
            if (params[k] !== undefined && params[k] !== null && params[k] !== '') {
                qs.set(k, String(params[k]));
            }
        });
        var query = qs.toString();
        return '/api/apps/' + id + '/files' + (subpath || '') + (query ? '?' + query : '');
    }

    window.Perfient = Object.assign(window.Perfient || {}, {
        appId: APP_ID,
        ai: {
            models: async function () {
                var resp = await nativeFetch('/api/apps-ai/v1/models', {
                    method: 'GET',
                    credentials: 'same-origin',
                    headers: APP_ID ? { 'X-Perfient-App-Id': APP_ID } : {}
                });
                return parseJsonOrThrow(resp);
            },
            chat: async function (messages, options) {
                var opts = options || {};
                var payload = {
                    model: opts.model || 'perfient-default',
                    messages: Array.isArray(messages) ? messages : [{ role: 'user', content: String(messages || '') }],
                    temperature: typeof opts.temperature === 'number' ? opts.temperature : 0.2,
                    max_tokens: typeof opts.max_tokens === 'number' ? opts.max_tokens : 1024
                };
                var headers = { 'Content-Type': 'application/json' };
                if (APP_ID) headers['X-Perfient-App-Id'] = APP_ID;
                var resp = await nativeFetch('/api/apps-ai/v1/chat/completions', {
                    method: 'POST',
                    credentials: 'same-origin',
                    headers: headers,
                    body: JSON.stringify(payload)
                });
                return parseJsonOrThrow(resp);
            }
        },
        storage: {
            list: async function (path, scope) {
                var resp = await nativeFetch(storageUrl('', { path: path || '', scope: scope || 'private' }), {
                    method: 'GET',
                    credentials: 'same-origin'
                });
                return parseJsonOrThrow(resp);
            },
            read: async function (path, scope) {
                var resp = await nativeFetch(storageUrl('/read', { path: path, scope: scope || 'private' }), {
                    method: 'GET',
                    credentials: 'same-origin'
                });
                return parseJsonOrThrow(resp);
            },
            write: async function (path, content, options) {
                var opts = options || {};
                var resp = await nativeFetch(storageUrl('/write', {}), {
                    method: 'PUT',
                    credentials: 'same-origin',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        path: path,
                        content: content,
                        scope: opts.scope || 'private',
                        encoding: opts.encoding || 'utf-8'
                    })
                });
                return parseJsonOrThrow(resp);
            },
            remove: async function (path, scope) {
                var resp = await nativeFetch(storageUrl('', { path: path, scope: scope || 'private' }), {
                    method: 'DELETE',
                    credentials: 'same-origin'
                });
                return parseJsonOrThrow(resp);
            }
        }
    });
})();
