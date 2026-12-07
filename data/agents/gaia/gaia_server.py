"""Start GAIA's OpenAI-compatible API with the shared storage in file scope.

GAIA's file tools are sandboxed to ``allowed_paths``, which defaults to the
container home directory (/root) — so the agent refuses to touch the shared
storage mounted at /data. There is no env var for this (construction-time
setting only), so we patch the API registry's init_params before serving.
"""

import os

# GAIA's OpenAI-compatible API selects the agent with `model: "gaia"`; that
# agent otherwise falls back to GAIA's own Gemma default. Apply the configured
# Lemonade model before importing the agent registry so the agent's defaults
# and any imported model constants use the same model as the Lemonade service.
LEMONADE_MODEL = os.environ.get("LEMONADE_MODEL", "").strip()
if LEMONADE_MODEL:
    from gaia.llm import lemonade_client

    lemonade_client.DEFAULT_MODEL_NAME = LEMONADE_MODEL

from gaia.api import agent_registry

ALLOWED_PATHS = [
    path.strip()
    for path in os.environ.get("GAIA_ALLOWED_PATHS", "/data").split(os.pathsep)
    if path.strip()
]
agent_registry.AGENT_MODELS["gaia"]["init_params"]["allowed_paths"] = ALLOWED_PATHS

# Older GAIA releases pin the model in the agent registration instead of using
# Lemonade's module default. Override that pin when present as well.
if LEMONADE_MODEL:
    gaia_agent = agent_registry.AGENT_MODELS.get("gaia", {})
    init_params = gaia_agent.get("init_params", {})
    for model_key in ("model_id", "model", "model_name"):
        if model_key in init_params:
            init_params[model_key] = LEMONADE_MODEL
            break

print(f"[perfient] GAIA file-tool scope: {ALLOWED_PATHS}")
if LEMONADE_MODEL:
    print(f"[perfient] GAIA chat model: {LEMONADE_MODEL}")

if __name__ == "__main__":
    import uvicorn

    # Bind beyond loopback so the core container can reach this over the
    # container network. That is safe because GAIA_API_KEY is set — GAIA
    # refuses an unauthenticated network bind, and the key is enforced on
    # every request. GAIA_AUTO_APPROVE_TOOLS works independently of the bind.
    uvicorn.run(
        "gaia.api.openai_server:app",
        host=os.environ.get("GAIA_API_HOST", "0.0.0.0"),
        port=int(os.environ.get("GAIA_API_PORT", "8080")),
    )
