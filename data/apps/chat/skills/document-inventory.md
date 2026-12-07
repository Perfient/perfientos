---
name: document-inventory
title: Enterprise Document Inventory & Catalog
description: Inventory documents across corporate storage, tracking file types, dates, and categorization.
tools:
  - list_documents
  - list_files
  - search_files
triggers:
  - inventory
  - catalog
  - file list
  - overview
---
When the user asks for a document catalog or storage inventory:
1. Use list_documents and list_files to inspect directory contents.
2. Group files by business category (Legal, Finance, Operations, Technical).
3. Present counts and total sizes in a clean Markdown summary.
