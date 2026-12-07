---
name: code-syntax-check
title: Code Syntax & Error Check
description: Inspect and validate source code files for syntax errors, tracebacks, compiler issues, and AST correctness.
tools:
  - search_files
  - read_file
  - list_files
triggers:
  - syntax
  - syntax error
  - check for syntax errors
  - check this file
  - compile error
  - syntax check
  - parse error
---
When the user asks to check a file or code for syntax errors, compile issues, or parse errors:

1. Identify the target file from the prompt, attachments, or storage path (e.g. server.py, Documents/server.py).
2. For large files, inspect the AST syntax pre-check and Smart Context Chunking summary in the context.
3. If specific line inspection is required, call read_file with start_line and end_line around the candidate area.
4. Verify AST validity: confirm whether 0 syntax errors were found, or identify the exact line number, column, and token of any syntax error.
5. Check for common issues: unmatched brackets/parentheses, indentation errors, invalid escape sequences, misplaced colons, unclosed string literals, and deprecated syntax.
6. Provide a clear, structured Markdown report:
   - State the Syntax Status (Pass / Error).
   - Report the file name, line count, and language.
   - If any errors exist, quote the exact line numbers and explain the fix.
   - If 0 syntax errors are detected, confirm that the file is well-formed.
