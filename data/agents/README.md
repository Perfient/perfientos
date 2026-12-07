# User-Installable Agents & Runtimes (`data/agents/`)

PerfientOS ships engine-agnostic agent profiles (`Perfient Assistant`, `research-analyst`, `devops-assistant`) that work directly with any configured inference engine (`llama.cpp`, Lemonade, Ollama, vLLM, or OpenRouter).

External autonomous agent runtimes such as **AMD GAIA** (`MIT`), **Nous Research Hermes Agent** (`MIT`), **OpenHands** (`MIT`), **Ollama tool-calling agents** (`MIT`), or any **Apache-2.0 / MIT** OpenAI-compatible open-source agent framework are **not part of PerfientOS** and are not started by default. You can optionally install and run them from the subdirectories below:

## Agent Catalog

| ID | Type | License | Compose Overlay | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `research-analyst` | Native PerfientOS Agent | Included | Built-in (`data/agents/research-analyst/`) | Structured technical research, literature synthesis, and web verification using SearXNG + your chosen inference engine |
| `devops-assistant` | Native PerfientOS Agent | Included | Built-in (`data/agents/devops-assistant/`) | Infrastructure diagnostics, Docker Compose inspection, Linux networking, and CI/CD automation |
| `gaia` | External Agent Runtime (Optional) | MIT | `data/agents/gaia/docker-compose.yml` | AMD GAIA autonomous agent with browser automation, RAG, and `/v1/chat/completions` endpoint |
| `hermes` | External Agent Runtime (Optional) | MIT | `data/agents/hermes/docker-compose.yml` | Nous Research Hermes Agent with persistent memory, dynamic skill creation, and OpenAI-compatible HTTP gateway |
| `openhands` | External Agent Runtime (Optional) | MIT | `data/agents/openhands/docker-compose.yml` | OpenHands autonomous software engineering agent |

## Launching Optional External Agent Runtimes

```bash
# Example A: PerfientOS + llama.cpp + optional Hermes Agent runtime (MIT)
docker compose \
  -f docker-compose.yml \
  -f data/inference/llama-cpp/docker-compose.yml \
  -f data/agents/hermes/docker-compose.yml \
  up -d --build

# Example B: PerfientOS + Lemonade + optional AMD GAIA runtime (MIT)
docker compose \
  -f docker-compose.yml \
  -f data/inference/lemonade/docker-compose.yml \
  -f data/agents/gaia/docker-compose.yml \
  up -d --build
```
