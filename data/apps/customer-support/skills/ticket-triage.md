---
name: ticket-triage
title: Automated Support Ticket Triage
description: Categorize customer inquiries by urgency, sentiment, and topic (billing, technical, sales).
tools:
  - search_documents
  - read_document
triggers:
  - triage
  - urgent
  - priority
  - category
  - billing
---
When triaging a new customer inquiry:
1. Identify the core intent of the message (Technical Issue, Billing Query, Feature Request, or Escalation).
2. Rate the urgency: High, Medium, or Low.
3. Summarize the user's issue into a single sentence and tag appropriate keywords.
