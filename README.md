# PerfientOS

[![License: BSL 1.1](https://img.shields.io/badge/License-BSL_1.1-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12%20%7C%203.13-blue.svg)](https://python.org)
[![Docker](https://img.shields.io/badge/Deployment-Docker_Compose-2496ED.svg)](docker-compose.yml)
[![Tests](https://img.shields.io/badge/Tests-Passing-brightgreen.svg)](tests/)

> **Private AI. Built for Business.**  
> *Your AI. Your Infrastructure. Your Control.*

PerfientOS is a source-available, self-hostable enterprise AI platform for deploying and controlling private AI agents, automated business workflows, App Hub extensions, and organizational knowledge bases across **Windows, macOS, and Linux** via Docker Compose.

---

## Licensing & Commercial Terms

- **Source-Available Core ([LICENSE](LICENSE)):** Licensed under **Business Source License 1.1 (BSL 1.1)** (`Copyright 2026 Perfient Technologies`), converting to **Apache 2.0** four (4) years after each release's publication date.
- **Non-Production / Evaluation Use:** Free for testing, development, academic research, and personal non-commercial use.
- **Commercial / Organization Production Use:** **€99 / month per organization**. Contact **[vignesh.selvaraj@perfient.com](mailto:vignesh.selvaraj@perfient.com)** or visit **[perfient.com](https://perfient.com)** for your organization subscription.
- **Third-Party Components ([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)):**
  - Bundled search service **SearXNG** runs strictly unmodified from `ghcr.io/searxng/searxng` under **AGPL-3.0-or-later** (<https://github.com/searxng/searxng>).
  - External inference engines (`llama.cpp`, `Lemonade Server`, `Ollama`, `vLLM`) and external Apache/MIT agent runtimes (`AMD GAIA`, `Nous Research Hermes Agent`, `OpenHands`, `Ollama`, or custom OpenAI-compatible agents) are **not part of PerfientOS** and live as optional user-installable packages under [`data/inference/`](data/inference/README.md) and [`data/agents/`](data/agents/README.md).
  - All default open-weight model recommendations (`Qwen2.5-VL-7B-Instruct-GGUF`, `Qwen2.5-Coder-7B-Instruct-GGUF`, `Gemma-4-E4B-it-GGUF`, `FLUX.1-schnell`, `nomic-embed-text-v1.5-GGUF`) are **Apache 2.0**.

---

## Key Capabilities

1. **Modular User-Installable Agents (`data/agents/`)**
   - Ships built-in engine-agnostic profiles (`Perfient Assistant`, `research-analyst`, `devops-assistant`) plus optional user-installable external Apache/MIT runtimes (`AMD GAIA`, `Hermes Agent`, `OpenHands`, `Ollama`, or any OpenAI-compatible agent endpoint).
   - Enforces least-privilege tool execution and isolated workspaces.
   - Grounds responses using local full-text search (FTS5) and Apache-2.0 document embeddings.

2. **Native Workflow Orchestrator (`data/workflows/`)**
   - Sequential, conditional, and multi-step agent execution with mandatory human-in-the-loop approval checkpoints and audit logs.

3. **Pluggable Local & Cloud Inference Layer (`data/inference/`, `src/ai/`)**
   - Engine-agnostic OpenAI-compatible routing across user-installed local servers (**llama.cpp**, **Lemonade Server**, **Ollama**, **vLLM**, LM Studio) and optional cloud fallback via Perfient Router.

4. **App Hub, Skills & Plugins (`data/apps/`, `data/skills/`, `data/plugins/`)**
   - Manifest-based application packaging, reusable agent skills, and isolated per-app Docker networks.
   - Included applications & gateways: Chat, Code Studio, Communication Hub, Customer Support, Files, Media, Photos, and Web Research Gateway / SearXNG (unmodified AGPL-3.0 container).

5. **Enterprise Security & Data Sovereignty**
   - Multi-user Role-Based Access Control (RBAC) with TOTP Two-Factor Authentication (`src/routers/qr_engine.py` zero-dependency SVG QR generator), command whitelisting, and encrypted backup vaults.

---

## Quick Start (Windows, macOS, Linux via Docker Compose)

### Prerequisites

- [Docker Engine](https://docs.docker.com/engine/install/) 24.0+ (or **Docker Desktop** on Windows / macOS) with **Docker Compose v2+**
- Python 3.12+ (for `.env` setup, packaging utilities, or running tests locally)

### 1. Clone the Repository

```bash
git clone https://github.com/perfient/perfientos.git
cd perfientos
```

### 2. Configure Environment (`.env`)

Run the cross-platform setup wizard to select your preferred AI agent runtime (`perfient`, `gaia`, `hermes`, or `openhands`), choose your local inference engine, auto-generate optional service secrets (such as `SEARXNG_SECRET`, which can also be viewed or configured in **App Hub → Plugins → SearXNG**), and write `.env` (runtime keys such as `GAIA_API_KEY` or `HERMES_API_KEY` are only requested if you select that agent):

```bash
# Interactive setup wizard (recommended)
python scripts/setup.py

# Or non-interactive quick defaults
python scripts/setup.py --defaults
```

### 3. Start PerfientOS Core (plus Optional Inference Engine / Agent Runtime)

**Core Platform Only** (uses `Perfient Assistant` / native agents with an external OpenAI-compatible endpoint or Perfient Router):
```bash
docker compose up -d --build
```

**Core + User-Installed `llama.cpp` Inference Server (MIT):**
```bash
docker compose -f docker-compose.yml -f data/inference/llama-cpp/docker-compose.yml up -d --build
```

**Other Optional Inference Engines & External Apache/MIT Agent Runtimes:**
- **Ollama (MIT):** `docker compose -f docker-compose.yml -f data/inference/ollama/docker-compose.yml up -d`
- **Lemonade Server (Apache-2.0):** `docker compose -f docker-compose.yml -f data/inference/lemonade/docker-compose.yml up -d`
- **vLLM (Apache-2.0 GPU):** `docker compose -f docker-compose.yml -f data/inference/vllm/docker-compose.yml up -d`
- **Nous Research Hermes Agent (MIT):** append `-f data/agents/hermes/docker-compose.yml`
- **AMD GAIA Agent Runtime (MIT):** append `-f data/agents/gaia/docker-compose.yml`
- **OpenHands Agent Runtime (MIT):** append `-f data/agents/openhands/docker-compose.yml`

Access PerfientOS in your browser at **`http://localhost`** (backend API at `http://localhost:8081`).

> **Linux Perfient Box Appliance Hardware Overlay:**  
> Combine with [docker-compose.appliance.yml](docker-compose.appliance.yml) (and `data/inference/lemonade/docker-compose.amd-gpu.yml` when using Lemonade on AMD hardware):
> ```bash
> docker compose -f docker-compose.yml -f docker-compose.appliance.yml up -d --build
> ```

---

## Utility Scripts & Automated Tests

- Helper scripts for setup, packaging, and doc generation are listed in [`scripts/README.md`](scripts/README.md).
- Run the test suite locally:
  ```bash
  pip install -r requirements-dev.txt
  python -m pytest tests/ -v
  ```

---

## Commercial Subscriptions & Enterprise Support

- **PerfientOS Commercial Organization License:** **€99 / month per organization** for production or commercial deployments (see [`LICENSE`](LICENSE)).
- **Perfient Enterprise Custom Engineering & Managed Operations:** Contact **[vignesh.selvaraj@perfient.com](mailto:vignesh.selvaraj@perfient.com)** or visit **[perfient.com](https://perfient.com)**.
