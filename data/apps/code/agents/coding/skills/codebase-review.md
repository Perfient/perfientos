---
name: codebase-review
title: Codebase Architecture & Dead Code Review
description: Review the entire codebase, detect unused or dead functions and files, and summarize architecture.
tools:
  - search_files
  - read_file
  - list_files
triggers:
  - review
  - review code
  - review codebase
  - review the entire code base
  - unused functions
  - unused files
  - dead code
  - audit code
---
When the user asks to review the codebase, find unused functions, or audit files:

1. Identify the attached project from the workspace snapshot and file inventory in the prompt.
2. For reviewing functions and finding unused/dead code:
   - Identify candidate function and class definitions across the codebase.
   - Trace where these functions are imported, called, or dispatched (including router registrations, event handlers, and CLI commands).
3. Distinguish between:
   - Truly unreferenced/dead internal functions.
   - Public API endpoints, router handlers, event listeners, or test fixtures that may not have direct internal callers.
4. Provide a structured review report:
   - **Codebase Inventory**: Summary of files and modules inspected in the attached project.
   - **Candidate Unused Functions**: List function names, file paths, and line numbers with context.
   - **Candidate Unreferenced Files**: List any files not imported or referenced by the project's entry points.
   - **Recommendations**: Safe cleanup or refactoring steps.
