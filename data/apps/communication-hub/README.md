# Communication Hub — PerfientOS App

Private on-premise two-way email gateway for AI agents running on PerfientOS.

## Features
- **Two-Way Email Architecture**:
  - **Outbound (Sending)**: Dispatch emails via local Postfix or authenticated SMTP relays with `aiosmtplib` and fallback `smtplib`.
  - **Inbound (Reading)**: Retrieve, parse, and monitor mailbox folders via standard IMAP (`imaplib` with SSL) directly into local SQLite storage.
- **Zero Third-Party Data Sharing**: No email bodies, credentials, or correspondence leave your appliance or pass through external aggregator APIs.
- **Human-in-the-Loop Verification**: External recipients automatically queue for human approval before transmission; internal domain emails dispatch immediately.
- **PII & Secret Sanitization**: Automatically redacts sensitive identifiers (credit cards, SSNs, phone numbers, API keys) before queuing or delivery.
- **Interactive Web Dashboard**:
  - **📥 Inbox Tab**: Search, filter unread, view full messages, and quick-reply to incoming mail.
  - **📤 Outbox Tab**: Review approval queues, view dispatched audit logs, and send quick messages.
  - **⚙️ Settings Tab**: Independent configuration and connection tests for both SMTP and IMAP.
