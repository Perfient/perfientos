# Third-Party Notices and Licenses

PerfientOS (`Copyright (c) 2026 Perfient Technologies`) is licensed under the **Business Source License 1.1 (BSL 1.1)** (see [`LICENSE`](LICENSE)).

Third-party open-source dependencies, container images, optional external runtimes, and user-downloaded open-weight models retain their original licenses and copyrights listed below.

---

## 1. Core Python Dependencies (`requirements.txt`, `deployment/docker/core.Dockerfile`)

Installed dynamically inside the `perfient-core-os` container at image build time:

| Package | License | Project URL |
| :--- | :--- | :--- |
| FastAPI | MIT | https://github.com/fastapi/fastapi |
| Uvicorn | BSD-3-Clause | https://github.com/encode/uvicorn |
| Starlette | BSD-3-Clause | https://github.com/encode/starlette |
| Pydantic | MIT | https://github.com/pydantic/pydantic |
| Requests | Apache-2.0 | https://github.com/psf/requests |
| HTTPX | BSD-3-Clause | https://github.com/encode/httpx |
| PyYAML | MIT | https://github.com/yaml/pyyaml |
| pypdf | BSD-3-Clause | https://github.com/py-pdf/pypdf |
| pytesseract | Apache-2.0 | https://github.com/madmaze/pytesseract |
| Pillow | MIT-CMU / HPND | https://github.com/python-pillow/Pillow |
| python-pam | MIT | https://github.com/FirefighterBlu3/python-pam |
| docker (`docker-py`) | Apache-2.0 | https://github.com/docker/docker-py |
| cryptography | Apache-2.0 OR BSD-3-Clause | https://github.com/pyca/cryptography |
| passlib | BSD-3-Clause | https://foss.heptapod.net/python-libs/passlib |
| aiohttp | Apache-2.0 | https://github.com/aio-libs/aiohttp |
| BeautifulSoup4 | MIT | https://www.crummy.com/software/BeautifulSoup/ |
| python-multipart | Apache-2.0 | https://github.com/Kludex/python-multipart |

---

## 2. Bundled & Optional Container Infrastructure

### SearXNG (`ghcr.io/searxng/searxng`) — **AGPL-3.0-or-later**
- **Upstream Repository:** https://github.com/searxng/searxng
- **Container Configuration:** `data/plugins/searxng/settings.yml`
- **Notice:** PerfientOS runs the official upstream `ghcr.io/searxng/searxng` Docker image **strictly unmodified** as an isolated container (`perfient_searxng`), configured solely via YAML (`data/plugins/searxng/settings.yml`).
- **License Terms (GNU Affero General Public License v3.0):**
  SearXNG is free software: you can redistribute it and/or modify it under the terms of the GNU Affero General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version (<https://www.gnu.org/licenses/agpl-3.0.en.html>). Corresponding upstream source code for SearXNG is available at <https://github.com/searxng/searxng>. You may stop or disconnect SearXNG at any time via **App Hub → Plugins** or `docker compose stop perfient-searxng`.

### Nginx (`nginx:alpine`) — **BSD-2-Clause**
- **Upstream Repository:** https://github.com/nginx/nginx
- **Usage:** Reverse proxy portal (`perfient-portal`) configured via `deployment/nginx/nginx.conf`.

### frpc (`snowdreamtech/frpc`) — **Apache-2.0**
- **Upstream Repository:** https://github.com/fatedier/frp
- **Usage:** Optional reverse-proxy tunnel client (`--profile tunnel`), configured at runtime via `deployment/tunnel/frpc.toml` template.

### Debian System Packages & Optional Appliance Overlay (`core.Dockerfile`, `docker-compose.appliance.yml`)
- System networking/OCR utilities (`tesseract-ocr` Apache-2.0; `iproute2`, `hostapd`, `dnsmasq-base`, `network-manager`, `util-linux`, `procps`, `openwrt/rootfs` under GPL-2.0/BSD/LGPL) are executed solely as separate OS binaries/containers and are installed directly by Docker at build/pull time from upstream Debian and OpenWrt repositories.

---

## 3. Optional User-Installed Inference Engines & Agent Runtimes (`data/inference/`, `data/agents/`)

These external projects are **not part of PerfientOS** and are not started by default in the base `docker-compose.yml` stack. Users may optionally install and pair them via their respective overlays under `data/inference/` and `data/agents/`:

| Component | Category | License | Upstream URL |
| :--- | :--- | :--- | :--- |
| llama.cpp Server (`ghcr.io/ggml-org/llama.cpp`) | Inference Engine | MIT | https://github.com/ggml-org/llama.cpp |
| Lemonade Server (`ghcr.io/lemonade-sdk/lemonade-server`) | Inference Engine | Apache-2.0 | https://github.com/lemonade-sdk/lemonade |
| Ollama (`ollama/ollama`) | Inference Engine | MIT | https://github.com/ollama/ollama |
| vLLM (`vllm/vllm-openai`) | Inference Engine | Apache-2.0 | https://github.com/vllm-project/vllm |
| AMD GAIA (`amd/gaia`) | Agent Runtime | MIT | https://github.com/amd/gaia |
| Nous Research Hermes Agent (`nousresearch/hermes-agent`) | Agent Runtime | MIT | https://github.com/NousResearch/hermes-agent |
| OpenHands (`all-hands-ai/openhands`) | Agent Runtime | MIT | https://github.com/All-Hands-AI/OpenHands |

---

## 4. Default Open-Weight Models (User-Downloaded)

Model weights are not redistributed inside this repository; users download models directly via their chosen inference engine. All default model selections in PerfientOS target **Apache-2.0** licensed open weights:

| Model Identifier | Capability | License |
| :--- | :--- | :--- |
| `Qwen2.5-VL-7B-Instruct-GGUF` | Vision & Chat | Apache-2.0 |
| `Qwen2.5-Coder-7B-Instruct-GGUF` | Coding | Apache-2.0 |
| `Gemma-4-E4B-it-GGUF` | Reasoning & JSON Logic | Apache-2.0 |
| `FLUX.1-schnell` | Local Image Generation | Apache-2.0 |
| `nomic-embed-text-v1.5-GGUF` | Vector Embeddings / RAG | Apache-2.0 |

---

## 5. Standard Permissive License Texts

### MIT License

> Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

### BSD-3-Clause License

> Redistribution and use in source and binary forms, with or without modification, are permitted provided that the following conditions are met:
> 1. Redistributions of source code must retain the above copyright notice, this list of conditions and the following disclaimer.
> 2. Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following disclaimer in the documentation and/or other materials provided with the distribution.
> 3. Neither the name of the copyright holder nor the names of its contributors may be used to endorse or promote products derived from this software without specific prior written permission.
>
> THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES ARE DISCLAIMED.

### BSD-2-Clause License

> Redistribution and use in source and binary forms, with or without modification, are permitted provided that the following conditions are met:
> 1. Redistributions of source code must retain the above copyright notice, this list of conditions and the following disclaimer.
> 2. Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following disclaimer in the documentation and/or other materials provided with the distribution.
>
> THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, ARE DISCLAIMED.

### Apache License, Version 2.0

> Licensed under the Apache License, Version 2.0 (the "License"); you may not use these files except in compliance with the License. You may obtain a copy of the License at <https://www.apache.org/licenses/LICENSE-2.0>.
>
> Unless required by applicable law or agreed to in writing, software distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the License for the specific language governing permissions and limitations under the License.
