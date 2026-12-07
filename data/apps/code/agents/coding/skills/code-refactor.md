---
name: code-refactor
title: Code Refactoring & Modularization
description: Analyze, clean up, modularize, and optimize source code for readability, performance, and maintainability.
tools:
  - search_files
  - read_file
  - list_files
triggers:
  - refactor
  - clean up code
  - modularize
  - simplify
  - optimize code
---
When the user asks to refactor, modularize, or clean up code:

1. Use read_file to inspect the relevant functions, classes, or modules.
2. Break down monolithic files or repetitive routines into cleanly separated helper functions or modules.
3. Preserve all existing functionality, interfaces, docstrings, and comments unless explicitly instructed otherwise.
4. Output the complete refactored code without abbreviations or placeholders using PERFIENT_FILE: path/to/file.
