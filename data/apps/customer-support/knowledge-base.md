# Perfient Customer Support Agent — Comprehensive Knowledge Base

> **Official Knowledge Base & Reference Documentation**  
> *Target System:* Perfient Website Embeddable Customer Support Agent  
> *Version:* 2.4 Enterprise Release  
> *Last Updated:* November 2026  
> *Classification:* Public / Customer-Facing Knowledge Document

---

## Table of Contents
1. [Company & Platform Overview](#1-company--platform-overview)
2. [Core Offerings: PerfientOS vs. Perfient Enterprise](#2-core-offerings-perfientos-vs-perfient-enterprise)
3. [The Private AI Advantage & Security Architecture](#3-the-private-ai-advantage--security-architecture)
4. [PerfientOS Built-in Applications & Capabilities](#4-perfientos-built-in-applications--capabilities)
   - [Chat & Local AI Engine](#41-chat--local-ai-engine)
   - [Code Studio](#42-code-studio)
   - [File Manager & Box Storage](#43-file-manager--box-storage)
   - [App Hub, Custom Skills & Sandboxing](#44-app-hub-custom-skills--sandboxing)
   - [Customer Support Application](#45-customer-support-application)
   - [Photos & Media Gallery](#46-photos--media-gallery)
5. [Hardware Specifications & Deployment Options](#5-hardware-specifications--deployment-options)
   - [Minimum & Recommended Specifications](#51-minimum--recommended-specifications)
   - [Recommended Turnkey Hardware: Mac Mini & GMKtec K8 Plus](#52-recommended-turnkey-hardware-mac-mini--gmktec-k8-plus)
   - [Deploying on Existing PCs and Laptops](#53-deploying-on-existing-pcs-and-laptops)
6. [Appliance Controls, Networking & Power Management](#6-appliance-controls-networking--power-management)
   - [Automated Eco-Sleep Power Management](#61-automated-eco-sleep-power-management)
   - [OpenWrt Routing, Wi-Fi 6E & Network Extender Modes](#62-openwrt-routing-wi-fi-6e--network-extender-modes)
   - [Zero-Port Remote Access & Local Access](#63-zero-port-remote-access--local-access)
   - [TOTP Two-Factor Authentication & User Accounts](#64-totp-two-factor-authentication--user-accounts)
7. [Backup, Disaster Recovery & P2P Compute Sharing](#7-backup-disaster-recovery--p2p-compute-sharing)
8. [Website Widget Integration Guide](#8-website-widget-integration-guide)
9. [Enterprise Consulting Services & Delivery Lifecycle](#9-enterprise-consulting-services--delivery-lifecycle)
10. [Frequently Asked Questions (FAQ) & Troubleshooting](#10-frequently-asked-questions-faq--troubleshooting)
11. [Company Contact & Support Channels](#11-company-contact--support-channels)

---

## 1. Company & Platform Overview

### What is Perfient?
**Perfient** is a Private AI Operating Platform—a unified platform for private artificial intelligence, secure autonomous agents, and intelligent business automation.

- **Tagline:** *"Private AI. Built for Business. — Your AI. Your Infrastructure. Your Control."*
- **Mission:** Empower organizations to deploy secure AI agents, automate business workflows, and unlock enterprise data value **without surrendering control to external cloud AI platforms**.
- **Foundational Principle:** **Zero Data Surrender**. Data sovereignty is treated as an absolute requirement, not an optional feature. Your models, embeddings, documents, prompts, and secrets remain 100% inside your security boundary.

### Who is Perfient for?
- **Enterprises with Strict Compliance Requirements:** Healthcare, financial services, legal practices, defense, government, and manufacturing companies bound by GDPR, HIPAA, CCPA, SOC 2, or defense air-gap mandates.
- **Cost-Conscious Organizations:** Businesses looking to eliminate uncapped, unpredictable monthly cloud token taxation (OpenAI, Anthropic, AWS Bedrock) in favor of fixed-capacity sovereign compute.
- **Privacy-Minded Teams:** Developers and business teams who need autonomous coding agents, customer support agents, and file analysis without feeding proprietary intellectual property into remote model training pipelines.

---

## 2. Core Offerings: PerfientOS vs. Perfient Enterprise

Perfient delivers value through two synergistic tiers: an in-house software platform and bespoke engineering services.

```
┌────────────────────────────────────────────────────────┐
│               PERFIENT ENTERPRISE SERVICES             │
│   Discover → Design → Develop → Integrate → Deploy     │
└───────────────────────────┬────────────────────────────┘
                            │ Deploys & Configures
┌───────────────────────────▼────────────────────────────┐
│                       PERFIENTOS                       │
│    In-House Private AI Software Platform & Middleware  │
│  [AI Core] [Security Engine] [Workflows] [App Hub]    │
└───────────────────────────┬────────────────────────────┘
                            │ Runs On
┌───────────────────────────▼────────────────────────────┐
│                 CUSTOMER INFRASTRUCTURE                │
│    Local Workstations · Mini PCs · Private Cloud VPC / VPS  │
└────────────────────────────────────────────────────────┘
```

### 1. PerfientOS (In-House Software Platform)
PerfientOS is a sovereign operating platform engineered to deploy, manage, and secure intelligent agents. It runs open-weights models natively on your existing computers, dedicated appliances, virtual private servers (VPS), or private cloud VPC instances, augmented by proprietary security and middleware modules:
- **AI & Agents Core:** Local execution of Apache-2.0 open-weight models (Qwen 2.5, Gemma 4, FLUX.1-schnell, Nomic Embed) with multi-agent orchestration.
- **Automated Workflows:** Built-in event triggers, webhook receivers, and API connectors.
- **Proprietary Security:** In-memory PII redaction, credential vault isolation, prompt injection defenses, and PAM / TOTP 2FA.
- **Turnkey OS Experience:** Web-based desktop interface running containerized applications with full hardware acceleration (CUDA, ROCm, Metal, NPU).

### 2. Perfient Enterprise (Bespoke Implementation Services)
Perfient provides hands-on systems engineering and consulting to design, build, and deploy custom end-to-end AI automations:
- **Full Delivery Lifecycle:** Discover · Design · Develop · Integrate · Deploy · Manage.
- **Turnaround:** Moves from business discovery to production SLA deployment in **4 weeks**.
- **Direct ERP/CRM Integration:** Connects agents directly into SAP, Salesforce, HubSpot, PostgreSQL, Oracle, internal APIs, and proprietary documentation.
- **Operational SLA:** Guaranteed enterprise data privacy, ongoing model tuning, uptime monitoring, and SLA management.

---

## 3. The Private AI Advantage & Security Architecture

### Absolute Data Sovereignty vs. Cloud AI Surrender

| Feature / Metric | Third-Party Cloud AI (OpenAI, Anthropic, SaaS) | Perfient Private AI Platform |
| :--- | :--- | :--- |
| **Data Perimeter** | Sent to remote multi-tenant cloud servers | 100% on-premises hardware or private VPC |
| **Data Privacy** | Ingested into remote vendor logging & retraining pipelines | Zero bytes leave your perimeter; zero model retraining |
| **Recurring Cost** | Uncapped, unpredictable per-token monthly billing | Predictable, fixed compute cost; **$0 token fees** |
| **Availability** | Subject to vendor outages and cloud downtime | Operates fully offline in **air-gapped environments** |
| **Code & IP Security** | Code snippets and documents transmitted externally | Processed locally in isolated sandbox containers |
| **PII & Credentials** | Relies on vendor compliance promises | Local in-memory scrubbing before any prompt reaches models |

### Proprietary Security & Runtime Isolation
- **Strict Air-Gap Policy:** PerfientOS can run entirely without internet access. Local models execute on local CPU/GPU/NPU hardware.
- **In-Memory PII Scrubber:** Automatically scrubs IBANs, bank accounts, customer names, emails, phone numbers, and social security numbers in RAM prior to model ingestion (`[SHA256]` token masking).
- **Outbound Web Gateway & DLP:** Outbound HTTP/HTTPS requests from third-party apps are inspected for confidential credentials or sensitive identifiers.
- **Credential Vault Isolation:** API keys, OAuth tokens, and database passwords are encrypted with AES-256-GCM and never exposed to the frontend browser.
- **Host Security:** PAM (Pluggable Authentication Modules) OS accounts paired with Time-based One-Time Password (TOTP) 2FA.

---

## 4. PerfientOS Built-in Applications & Capabilities

PerfientOS provides a comprehensive suite of native web-based applications accessible via any modern browser:

### 4.1 Chat & Local AI Engine
A private conversational intelligence environment with document RAG and multimodal vision.
- **Smart Router:** Dynamically routes user prompts between lightweight Small Language Models (SLMs) for instant entity extraction and heavy reasoning models for multi-step logic.
- **Built-in Local Models:**
  - 💻 **Qwen 2.5 Coder 7B (Local):** High-speed code generation, refactoring, and bug diagnosis.
  - 👁️ **Qwen 2.5 VL 7B (Local):** Multimodal vision model for analyzing screenshots, charts, diagrams, and invoices.
  - 🧠 **Gemma 4 E4B (Local):** General-purpose chat, document synthesis, and conversational reasoning.
  - 🎨 **FLUX.1-schnell (Local · Apache 2.0):** Fast local image generation running on-device.
  - 🔢 **Nomic Embed Text v1.5 (Local · Apache 2.0):** High-efficiency local vector embeddings for semantic document search.
  - *Additional Model Support:* Mistral NeMo (Apache 2.0), DeepSeek V3/R1 (MIT), and any OpenAI-compatible GGUF or vLLM local model.
- **Frontier Cloud Fallback (Optional via Perfient Router):**
  - Connect Claude 3.5 Sonnet, GPT-4o, or Gemini 2.0 Flash when extreme reasoning is required.
  - **Sovereign Privacy Guarantee:** Raw documents are chunked and analyzed locally; sensitive PII is redacted in memory before sanitized context is sent over TLS.
- **OpenAI-Compatible API:**
  - Exposes an OpenAI-compatible endpoint (`/v1/chat/completions`) with standard `Authorization: Bearer <API-Key>` headers.
  - Easily connects external tools like Cursor, Continue, LibreChat, and custom Python/Node scripts.

### 4.2 Code Studio
An autonomous programming environment powered by **Qwen 2.5 Coder**:
- **Native Terminal Sandbox:** Executes shell commands, compiles programs, and runs unit tests in an isolated, network-controlled container.
- **Multi-Language Compilers:** Pre-configured environments for Python, Node.js/TypeScript, Go, Rust, C/C++, and shell scripting.
- **SearXNG Documentation Research:** Integrates an unmodified upstream SearXNG (AGPL-3.0) container so coding agents can look up official documentation and API references without tracking or commercial profiling.
- **Auto-Fix with AI:** Automatically captures stack traces and compilation errors (exit code 1) and generates verified code patches.
- **Configurable Execution Policy:**
  - *Extended (Recommended):* Build tools, package managers (`poetry`, `uv`, `npm`, `pytest`), and standard file commands (`mkdir`, `touch`, `cp`, `mv`).
  - *Restricted:* Strict compilers only (`python`, `node`, `gcc`, `make`).
  - *Full Sandbox Shell:* Unrestricted terminal shell within container boundaries.

### 4.3 File Manager & Box Storage
- **Unified File Browser:** Inspect, upload, organize, and preview files stored on the Perfient appliance.
- **Project Indexing:** Pre-processes project file trees with clean syntax verification, line counts, and file-level security audits.
- **Granular AI Access Control:** Toggle AI autonomous write permissions on or off. When disabled, the AI can read and analyze files but cannot create, modify, or delete them.

### 4.4 App Hub, Custom Skills & Sandboxing
- **App Store:** Discover, install, and manage containerized microservices (e.g., internal APIs, custom analytics services, document pipelines) running inside isolated Docker networks.
- **Custom Skills & Agents:** Create, attach, and configure specialized agents with domain-specific system prompts, custom tools, and API connectors.
- **Egress Monitoring:** Set per-app internet permissions (fully offline vs. gateway-monitored DLP inspection).

### 4.5 Customer Support Application
A native, white-labelled customer support agent powered by RAG:
- **Multiple Website Management:** Create independent configurations for multiple client sites or internal portals.
- **Website Crawler:** Asynchronously crawls websites, discovers sitemaps, extracts clean page text, and updates search indexes.
- **Knowledge Base Ingestion:** Ingests documentation in PDF, DOCX, TXT, and Markdown formats, alongside curated Q&A pairs.
- **Embeddable JavaScript Widget:** White-labelled, customizable floating widget with primary color matching, position selection, and custom branding.
- **Live Human Handoff Queue:** Automatically escalates low-confidence queries or specific trigger keywords to a real-time human inbox with CSAT tracking.
- **Lead Capture:** Gathers visitor contact information (name, email, inquiry) with JSON export and webhook integration.

### 4.6 Photos & Media Gallery
- **Sovereign Photo & Video Storage:** Browse personal and organizational media directly from local NVMe storage.
- **Integrated Viewer:** Zoom, inspect metadata, play video recordings, and organize folders without cloud photo backup services.

---

## 5. Hardware Specifications & Deployment Options

PerfientOS is 100% software, offering complete freedom from proprietary hardware lock-in. It can be installed on existing PCs, virtual private servers (VPS), deployed in private cloud VPCs, or run on dedicated Mini PCs for whisper-quiet 24/7 automation.

### 5.1 Minimum & Recommended Specifications

| Component | Minimum Specification (Pre-Flight Verified) | Recommended Specification (Local AI & Vision) |
| :--- | :--- | :--- |
| **Processor (CPU)** | 4 Cores (x86_64 or Apple Silicon) | 8+ Cores (AMD Ryzen 7/9, Intel Core i7/i9, Apple M-Series) |
| **System Memory** | 8 GB RAM | 16 GB – 32 GB+ RAM (DDR5 or Unified Memory) |
| **Storage Space** | 20 GB free disk space | 40 GB+ free NVMe PCIe 4.0 SSD |
| **AI Acceleration** | CPU Multi-threading / Integrated GPU | Apple Silicon Metal, AMD Ryzen™ AI NPU (39+ TOPS), or NVIDIA CUDA (4GB+ VRAM) |
| **Operating System** | Windows 10/11, macOS 12+, or Linux | Dedicated Linux Server, macOS Sonoma/Sequoia, or Windows 11 |
| **Network** | 1 GbE Ethernet or Wi-Fi 5 | Dual 2.5 GbE Ethernet + Wi-Fi 6E |

### 5.2 Recommended Turnkey Hardware: Mac Mini & GMKtec K8 Plus

For dedicated 24/7 deployments without keeping a personal laptop running, Perfient recommends two ultra-efficient mini computers:

#### 1. Apple Mac Mini (M2 / M4)
- **Architecture:** Apple Silicon (8+ CPU Cores, 10-core GPU, 16-core Neural Engine).
- **Memory:** 16 GB or 24 GB Unified Memory with zero memory bandwidth bottleneck.
- **Power Efficiency:** Ultra-low draw (~5W idle, ~35W peak).
- **Acoustics:** Whisper-quiet thermal dissipation suitable for office desktops.
- **Acceleration:** Native Metal GPU acceleration for fast local LLM prompt evaluation.

#### 2. GMKtec K8 Plus Mini PC
- **Architecture:** AMD Ryzen™ 7 8845HS (8 Cores / 16 Threads, up to 5.1 GHz boost).
- **AI Acceleration:** Dedicated **39 TOPS Ryzen™ AI NPU** + Radeon™ 780M Graphics.
- **Memory & Storage:** Expandable up to 64 GB DDR5 5600 MHz; dual M.2 NVMe PCIe 4.0 slots.
- **Networking:** Dual 2.5 GbE Ethernet ports (ideal for Mode 1 Master Router/Gateway).
- **Extensibility:** Built-in **OCuLink** port for connecting external desktop GPUs (e.g. RTX 4090).

### 5.3 Deploying on Existing PCs and Laptops
- Any modern PC meeting the 4-core, 8 GB RAM specification can run PerfientOS immediately.
- The built-in setup wizard tests hardware capabilities and sets up containerized sandboxes in minutes.
- Cross-platform packages:
  - **Windows:** NSIS Installer (`.exe`) with automated Docker verification.
  - **macOS:** Native `.dmg` with Apple Silicon Metal acceleration.
  - **Linux:** Native `.tar.gz` package for Debian, Ubuntu, and RHEL.

---

## 6. Appliance Controls, Networking & Power Management

### 6.1 Automated Eco-Sleep Power Management
PerfientOS balances responsive AI inference with energy efficiency:
- **Performance Mode:** Draws 25–45W when executing local model training, code compilation, or multi-agent RAG.
- **Auto Eco-Sleep:** After 15 minutes of inactivity, PerfientOS throttles CPU clock frequency, unloads heavy model weights from graphics VRAM, and spins down storage drives to achieve **~5W idle power draw**.
- **Instant Wake:** Resumes full inference performance in sub-second time upon receiving user queries or webhook events.

### 6.2 OpenWrt Routing, Wi-Fi 6E & Network Extender Modes
When deployed on dual-NIC hardware (like the GMKtec K8 Plus), PerfientOS includes an integrated OpenWrt routing engine:
- **Mode 1: Master Router & Gateway:** Plug your incoming ISP connection into the 2.5GbE WAN port. Perfient handles NAT routing, stateful firewall policies, DHCP, and broadcasts an encrypted Wi-Fi 6E network (supporting 6GHz, 5GHz, and 2.4GHz bands).
- **Mode 2: Network Extender / Repeater (WISP Boost):** Locks onto a distant, weak Wi-Fi signal, cleans and boosts the signal locally, and rebroadcasts an amplified Wi-Fi footprint to eliminate dead zones.
- **Mode 3: Disabled (Standard LAN Client):** Functions as a standard client appliance on your existing office/home network without running routing services.

### 6.3 Zero-Port Remote Access & Local Access
- **Local Access:** Access your appliance on the local subnet at `http://perfientbox.local` or via assigned static LAN IP.
- **Encrypted Cloud Tunnel:** Enables remote access via `https://<box-id>.box.perfient.com` without port forwarding, dynamic DNS, or public firewall holes. Can be toggled on/off at any time.
- **Setup Hotspot:** Broadcasters an onboarding Wi-Fi hotspot for initial headless appliance setup.

### 6.4 TOTP Two-Factor Authentication & User Accounts
- **Multi-User Isolation:** Create isolated local user accounts with dedicated storage directories and permissions.
- **Two-Factor Authentication (TOTP):** Compatible with standard authenticator applications including Google Authenticator, Apple Passwords, 1Password, and Bitwarden.
- **Factory Reset Safety:** Resets the box to onboarding state (`perfientadmin` / `perfientadmin`) with mandatory multi-step confirmation.

---

## 7. Backup, Disaster Recovery & P2P Compute Sharing

### Local Encrypted Backups
- **Cryptographic Protection:** Backups are compressed with high-density LZMA and encrypted locally using **256-bit AES-GCM**.
- **Passphrase Sovereignty:** Without the user's master passphrase, recovery is cryptographically impossible.
- **Export Formats:** Download raw `.perfient` archives or standard extractable `.zip` files.

### Real-Time External Storage Mirroring
- Connect any external USB drive or SSD.
- Automatically mirrors changes to files, chat histories, and database records in real time.
- In the event of hardware damage, unplug the external drive and browse files on any standard computer or restore them to a new Perfient appliance.

### Decentralized P2P Compute Mesh
- Users can choose to share idle CPU cores, RAM, SSD capacity, or GPU acceleration with the decentralized Perfient peer-to-peer compute mesh using the `libp2p DHT` protocol.
- Enables distributed task execution across trusted sovereign nodes over encrypted connections.

---

## 8. Website Widget Integration Guide

Embedding the Perfient Customer Support Agent into any website requires adding a single lightweight script snippet before the closing `</body>` tag:

```html
<!-- Perfient Customer Support Widget -->
<script
  src="https://your-domain.box.perfient.com/api/customer-support/widget.js"
  data-site-id="YOUR_SITE_ID"
  data-api-url="https://your-domain.box.perfient.com"
  async>
</script>
```

### Integration Steps by Platform:
- **Plain HTML:** Paste directly before `</body>` in `index.html`.
- **WordPress:** Insert into `footer.php` before `</body>`, or use a *Header and Footer Scripts* plugin.
- **React / SPA:** Insert using a `useEffect` hook or dynamic DOM script insertion inside your root component.
- **Next.js (App or Pages Router):** Use the native `<Script>` component with `strategy="afterInteractive"`.

### Widget Security Features:
- **Strict Domain Validation:** Configure allowed domains (e.g., `*.yourcompany.com`) to prevent unauthorized hotlinking.
- **Rate Limiting:** Protects against abuse by capping requests per minute per IP address.
- **Subresource Integrity (SRI):** SHA-384 cryptographic digest guarantees script integrity.
- **Zero Secret Exposure:** The embed script contains only public website identifiers; backend keys and model tokens remain strictly hidden.

---

## 9. Enterprise Consulting Services & Delivery Lifecycle

For organizations requiring specialized business automation, **Perfient Enterprise** delivers a structured 6-stage lifecycle:

```
[1. Discover] ──▶ [2. Design] ──▶ [3. Develop] ──▶ [4. Integrate] ──▶ [5. Deploy] ──▶ [6. Manage]
```

1. **Discover (Week 1):** Security audits, data governance review, workflow discovery, and infrastructure assessment.
2. **Design (Week 2):** Architecture blueprints, model selection (open-weights vs. fine-tuned SLMs), prompt guardrails, and role-based permissions.
3. **Develop (Weeks 2–3):** Engineering custom autonomous agents, stateful memory orchestration, and data extraction pipelines.
4. **Integrate (Week 3):** Connecting agent endpoints directly into enterprise ERP (SAP, NetSuite), CRM (Salesforce, HubSpot), SQL databases, and internal APIs.
5. **Deploy (Week 4):** On-premises or private VPC rollout, air-gap verification, performance benchmarking, and staff training.
6. **Manage (Ongoing):** Enterprise SLA support, continuous model evaluation, security patching, and capacity scaling.

---

## 10. Frequently Asked Questions (FAQ) & Troubleshooting

### Q1: Does my data ever leave my computer or private cloud?
**No.** Perfient is architected around zero data surrender. When running local models (Qwen 2.5 Coder, Qwen 2.5 VL, Gemma 4), all inference, embeddings, and document parsing occur strictly in local RAM and GPU/CPU cores. External egress is 0.00 KB. Even when optional frontier cloud models are enabled, sensitive PII is redacted in memory before sanitized requests are transmitted.

### Q2: What are the recurring token costs when using PerfientOS?
**Zero.** Unlike cloud AI providers that charge per million tokens, running open-source models on PerfientOS incurs zero token fees. Your compute costs are fixed by your hardware or hosting infrastructure.

### Q3: Can Perfient run completely offline without an internet connection?
**Yes.** PerfientOS functions in air-gapped, offline environments. Document processing, local RAG vector search, AI chat, and Code Studio execution do not require an active internet connection once installed.

### Q4: Can I run PerfientOS in a VPS (Virtual Private Server) or Cloud VPC?
**Yes.** PerfientOS is 100% software and can be deployed on any virtual private server (VPS), virtual private cloud (VPC), cloud virtual machine (AWS EC2, Google Cloud Compute, Azure VM, DigitalOcean, Hetzner), on-premises bare-metal server, or local workstation running Linux, macOS, or Windows.

### Q5: Which operating systems are supported?
PerfientOS supports **Windows 10 and 11 (64-bit)**, **macOS 12+ (Apple Silicon M1–M4 & Intel)**, and **Linux (Ubuntu, Debian, RHEL x86_64)**.

### Q6: How does the AI Assistant access my local files?
The AI Assistant accesses files through sandboxed directory permissions. In Settings > General, administrators can toggle the **"Allow the AI to change files"** permission. When disabled, the AI can read and index files for answers but cannot modify, overwrite, or delete them.

### Q7: What should I do if the website widget shows "403 Forbidden / Origin Rejected"?
Verify that your website domain is listed under **Customer Support Settings > Security > Allowed Website Domains**. If Domain Validation is enabled, requests from unlisted origin headers are automatically blocked for security.

### Q8: What models power the Code Studio?
Code Studio is primarily powered by **Qwen 2.5 Coder 7B**, optimized for code generation, syntax debugging, refactoring, and automated bash/compiler command execution.

### Q9: What happens during a Factory Reset?
A Factory Reset permanently wipes custom settings, uploaded documents, chat histories, and added accounts, restoring the appliance to the initial onboarding state. The administrative credentials reset to `perfientadmin` / `perfientadmin`, and remote tunnel access is disabled until re-enabled by the administrator.

---

## 11. Company Contact & Support Channels

- **Founder & Enterprise Solutions:** Vignesh Selvaraj — `vignesh.selvaraj@perfient.com`
- **Technical Support & Inquiries:** `support@perfient.com`
- **Enterprise Consultation:** Book an architecture assessment via the Perfient website (`https://perfient.com`).
- **Headquarters & Engineering:** Perfient Software Systems — Private AI Operating Platform.
