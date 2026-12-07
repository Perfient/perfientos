---
name: knowledge-base-qa
title: Grounded Documentation Q&A
description: Answer customer inquiries strictly using indexed documentation and product manuals.
tools:
  - search_documents
  - read_document
triggers:
  - how do i
  - documentation
  - manual
  - guide
  - configure
---
When answering a technical question:
1. Search indexed files for exact product keywords.
2. Read the most relevant section of the manual.
3. Formulate the response quoting specific product guidelines.
4. If no information is found in storage, inform the user honestly that internal documentation does not cover the topic.
