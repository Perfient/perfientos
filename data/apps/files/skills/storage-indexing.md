---
name: storage-indexing
title: Private Storage & Document Indexing
description: Scan directories and index documents into local vector stores.
tools:
  - list_files
  - search_documents
triggers:
  - index
  - vectorize
  - scan directory
  - update index
---
When the user asks to index or update their document storage:
1. Scan the target directory with list_files.
2. Verify document formats (PDF, DOCX, TXT, MD, CSV).
3. Report the candidate files ready for indexing.
