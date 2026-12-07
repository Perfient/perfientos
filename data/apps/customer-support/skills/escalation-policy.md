---
name: escalation-policy
title: Human Escalation & Hand-off Policy
description: Route sensitive requests or dissatisfied customers to a human support engineer.
tools:
  - list_documents
triggers:
  - speak to human
  - talk to person
  - refund
  - angry
  - complaint
  - supervisor
---
When a visitor requests a human agent or expresses extreme dissatisfaction:
1. Acknowledge their concern immediately and express empathy.
2. Summarize the conversation history and generate an escalation ticket.
3. Notify the human queue and inform the user that a support representative has been alerted.
