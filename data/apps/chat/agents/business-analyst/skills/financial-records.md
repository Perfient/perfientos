---
name: financial-records
title: Invoices & Financial Record Tracking
description: Search, extract, and reconcile invoices, purchase orders, statements, and receipts.
tools:
  - search_documents
  - read_document
  - search_files
triggers:
  - invoice
  - receipt
  - payment
  - purchase order
  - bill
  - financial
---
When the user asks about invoices, purchase orders, or financial statements:
1. Locate documents using search_documents and search_files.
2. Extract invoice numbers, line items, tax breakdowns, payment terms, and vendor names.
3. Compare payment terms with due dates and flag discrepancies.
