# Contributing to PerfientOS

Thank you for your interest in contributing to PerfientOS! We welcome community bug reports, pull requests, and new extensions under `data/`.

---

## Code of Conduct

Please treat all contributors and community members with dignity, professionalism, and respect. Harassment, abuse, or exclusionary behavior will not be tolerated.

---

## How to Contribute

### 1. Reporting Bugs

- Search existing issues to ensure the bug has not already been reported.
- Open an issue with a clear title and description, including your operating environment (OS, Docker version, GPU hardware), reproduction steps, and expected vs. actual behavior.
- **Do not post security vulnerabilities to public issues.** See [SECURITY.md](SECURITY.md) for our responsible disclosure process.

### 2. Suggesting Enhancements

- Open a feature discussion or issue outlining the problem your suggestion solves.
- Explain whether the enhancement belongs in the core platform or as a user-installable extension under `data/agents/`, `data/inference/`, `data/skills/`, `data/plugins/`, or `data/apps/`.

### 3. Pull Request Process

1. Fork the repository and create your feature branch from `main`:
   ```bash
   git checkout -b feature/my-feature
   ```
2. Ensure your code conforms to the codebase conventions (Python 3.12+, clean typing, PEP 8, modular layers).
3. Add automated unit or integration tests in `tests/` covering your changes.
4. Run the full test suite and ensure all tests pass:
   ```bash
   pip install -r requirements-dev.txt
   python -m pytest tests/ -v
   ```
5. Submit your pull request with a descriptive title and summary of changes.

---

## Licensing & Contributor License Agreement (CLA)

PerfientOS is licensed under the **Business Source License 1.1 (BSL 1.1)** (see [LICENSE](LICENSE)), converting to **Apache License 2.0** on each release's Change Date.

By submitting a Pull Request or other contribution to Perfient Technologies, you affirm and agree that:

1. Your contribution is your original work (or you have the necessary rights to submit it), and it introduces no incompatible third-party copyleft obligations into PerfientOS core.
2. You grant Perfient Technologies a perpetual, worldwide, non-exclusive, royalty-free, irrevocable license to use, reproduce, modify, sublicense, and distribute your contribution under:
   - the **BSL 1.1** terms governing PerfientOS,
   - **Perfient Technologies Commercial Licenses**, and
   - the **Apache License 2.0** Change License upon the applicable Change Date.
3. For enterprise contributor agreements or commercial licensing questions, contact `vignesh.selvaraj@perfient.com`.
