---
name: contract-analysis
title: Contract & Agreement Analysis
description: Analyze commercial contracts, MSAs, NDAs, renewal dates, and indemnity clauses.
tools:
  - search_documents
  - read_document
  - search_files
triggers:
  - contract
  - agreement
  - msa
  - nda
  - renewal
  - indemnity
---
When the user asks about an enterprise contract or legal agreement:
1. Search storage for candidate contract files with search_documents and search_files.
2. Read the relevant clauses with read_document.
3. Extract effective dates, termination conditions, liability caps, and renewal notice requirements.
4. Provide structured quotes and milestone summaries.
