# Communication Hub — PerfientOS App

Private on-premise multi-account Email (SMTP/IMAP) and WhatsApp messaging gateway for AI agents running on PerfientOS.

## Features
- **Multi-Account Email (SMTP & IMAP)**:
  - Configure unlimited email accounts (Gmail, Microsoft 365 / Outlook, Local Postfix, Custom relays) with independent SMTP/IMAP credentials and default account selection.
  - **Unified & Per-Account Inbox**: Filter incoming mail by account, search keywords, toggle unread status, and quick-reply from the receiving account.
- **Two-Way WhatsApp Connectivity**:
  - **Self-Hosted Private Bridges (WAHA & Evolution API)**: Connect personal or team WhatsApp accounts locally over Docker/LAN using one-click **QR Code pairing** without sharing message history with third-party SaaS aggregators.
  - **Official Meta WhatsApp Business Cloud API**: Direct Graph API integration (`phone_number_id` + access token + webhook verification).
  - **Multi-Account Support**: Manage multiple WhatsApp numbers with default selection, live status checks, and trusted-contact allowlists.
- **Human-in-the-Loop Verification & PII Protection**:
  - Outbound emails to external domains and outbound WhatsApp messages to untrusted contacts automatically queue for human operator approval before dispatch.
  - Sensitive identifiers are sanitized automatically before queuing or delivery.
- **App-Bundled Connectors & Agent Tools**:
  - Exposes `imap-engine`, `postfix-smtp`, and `whatsapp-gateway` directly from `communication-hub/connectors/`.
- **Automated Intelligence & Knowledge Base Workflow (`comm-hub-intelligence`)**:
  - Syncs all configured Email (IMAP) and WhatsApp accounts, reads incoming threads, generates executive summaries, extracts action items and reminders, and persists searchable Knowledge Base articles under `/data/Documents/Communication_Hub_KB`.
