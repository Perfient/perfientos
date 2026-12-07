# Customer Support App for PerfientOS

A modular App Package for PerfientOS providing an AI-assisted customer helpdesk, embeddable website chat widget, grounded documentation Q&A, and human escalation queue.

## Package Architecture

```text
customer-support/
├── perfient.yaml      # App identity, version, entry points, runtime
├── frontend/          # App UI (Portal + Embeddable Widget)
├── backend/           # App-specific REST endpoints
├── agents/            # Customer Support Specialist agent
├── workflows/         # Ticket triage and satisfaction survey workflows
├── skills/            # Ticket triage, QA, and escalation skills
├── connectors/        # Email dispatch and CRM webhook bridge declarations
├── permissions.yaml   # Scoped capability requests
├── tests/             # Package validation tests
├── Dockerfile         # Optional container runtime definition
└── README.md
```

## Importing into PerfientOS

1. In the PerfientOS Dashboard, navigate to **App Hub**.
2. Click **Import App Package**.
3. Select this folder or its `.zip` archive.
4. PerfientOS will run an automated security hazard scan, register the app, and dynamically mount the Customer Support Agent, Skills, and Workflows into the platform.
