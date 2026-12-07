#!/usr/bin/env bash
# Start the GAIA API server (via gaia_server.py, which grants the agent file
# access to the shared storage mount), then warm the chat model once so the
# first real user message doesn't wait on a cold GGUF load into Lemonade.
# GAIA_AUTO_APPROVE_TOOLS lets the agent work the storage without a prompt;
# the API key still authenticates every caller on the container network.
set -u

HOST="${GAIA_API_HOST:-0.0.0.0}"
PORT="${GAIA_API_PORT:-8080}"

python /usr/local/bin/gaia_server.py &
API_PID=$!

# Wait for the API to come up.
until curl -fsS "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1; do
    sleep 2
done

echo "Warming chat model '${LEMONADE_MODEL:-default}'..."
curl -fsS -X POST "http://127.0.0.1:${PORT}/v1/chat/completions" \
    -H "Content-Type: application/json" \
    -H "Authorization: Bearer ${GAIA_API_KEY}" \
    -d '{"model":"gaia","messages":[{"role":"user","content":"hi"}],"max_tokens":1,"stream":false}' \
    >/dev/null 2>&1 || true
echo "Warm-up done."

wait "$API_PID"
