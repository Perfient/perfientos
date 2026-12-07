# User-Installable Inference Engines (`data/inference/`)

PerfientOS does **not** bundle or lock you into any single AI inference server. The core stack connects cleanly to any OpenAI-compatible inference engine that you choose to install here (or run externally on your workstation/server).

## Available Engines

| Engine | Directory | License | Hardware Focus | Compose Command |
| :--- | :--- | :--- | :--- | :--- |
| **llama.cpp Server** | `data/inference/llama-cpp/` | MIT | CPU, Vulkan, Metal, CUDA | `docker compose -f docker-compose.yml -f data/inference/llama-cpp/docker-compose.yml up -d` |
| **Lemonade Server** | `data/inference/lemonade/` | Apache-2.0 | AMD NPU / ROCm / Vulkan | `docker compose -f docker-compose.yml -f data/inference/lemonade/docker-compose.yml up -d` |
| **Ollama** | `data/inference/ollama/` | MIT | Easy GGUF model pulls (CPU/GPU) | `docker compose -f docker-compose.yml -f data/inference/ollama/docker-compose.yml up -d` |
| **vLLM** | `data/inference/vllm/` | Apache-2.0 | High-throughput NVIDIA/AMD GPUs | `docker compose -f docker-compose.yml -f data/inference/vllm/docker-compose.yml up -d` |

> **AMD Ryzen AI / ROCm GPU Passthrough (Linux Perfient Box):**
> Use `-f data/inference/lemonade/docker-compose.amd-gpu.yml` (instead of `data/inference/lemonade/docker-compose.yml`) when starting Lemonade on Linux with `/dev/kfd` and `/dev/dri`.

## Configuration in `.env`

Set `INFERENCE_ENGINE` in `.env` (`auto`, `llama-cpp`, `lemonade`, `ollama`, or `vllm`), or point `INFERENCE_BASE_URL` directly to any existing OpenAI-compatible endpoint (`http://host.docker.internal:11434/v1/chat/completions`, LM Studio, remote cluster, etc.).

Overlay host ports bind to `127.0.0.1` and can be overridden in `.env` (`LLAMA_CPP_HOST_PORT`, default `8082` to avoid host port `8080` conflicts; `OLLAMA_HOST_PORT`, default `11434`; `VLLM_HOST_PORT`, default `8000`; `LEMONADE_HOST_PORT`, default `13305`). Container-to-container URLs keep their standard internal ports (e.g., `http://llama-cpp:8080`).

Default recommended open-weight models (**all Apache-2.0**):
- Chat / Vision: `Qwen2.5-VL-7B-Instruct-GGUF`
- Coding: `Qwen2.5-Coder-7B-Instruct-GGUF`
- Reasoning: `Gemma-4-E4B-it-GGUF`
- Embeddings: `nomic-embed-text-v1.5-GGUF`
- Image Generation: `FLUX.1-schnell`
