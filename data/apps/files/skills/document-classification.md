---
name: document-classification
title: Enterprise Document Categorization
description: Automatically classify corporate files into Finance, Legal, Operations, or Technical buckets.
tools:
  - list_documents
  - read_document
triggers:
  - classify
  - categorize
  - organize
  - group documents
---
When categorizing documents:
1. Read the header and title of each document with read_document.
2. Assign the primary corporate department bucket.
3. Output a clean markdown summary table.
