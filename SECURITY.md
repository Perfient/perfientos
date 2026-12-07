# Security Policy & Vulnerability Disclosure

Perfient takes the security and privacy of self-hosted enterprise infrastructure seriously. Data sovereignty and execution boundary integrity are foundational principles of the platform.

---

## Supported Versions

Only the latest release of PerfientOS receives security updates:

| Version | Supported |
| :--- | :--- |
| 1.x (Current) | :white_check_mark: |
| < 1.0 (Beta) | :x: |

---

## Reporting a Vulnerability

If you discover a security vulnerability or potential execution boundary bypass in PerfientOS:

1. **Do not create a public GitHub issue.**
2. Email full technical details, proof-of-concept steps, and affected version information to:
   **[vignesh.selvaraj@perfient.com](mailto:vignesh.selvaraj@perfient.com)**
3. If you wish to encrypt your disclosure, request our PGP public key in your initial outreach.

### What to Include:
- Summary of the vulnerability (e.g. sandbox escape, unauthenticated API access, SSRF, command injection, path traversal).
- Step-by-step reproduction instructions or code snippet.
- Assessment of impact on data confidentiality, integrity, or host boundaries.
- Any suggested remediations or mitigations.

### Response Commitment:
- We acknowledge receipt of security disclosures within **48 hours**.
- We provide an initial validation and triage assessment within **5 business days**.
- Once a fix is verified, a coordinated disclosure date and patch release will be scheduled.

---

## Security Boundaries & Design Assumptions

- **Agent Sandbox:** Agents execute commands only through designated tools (`perfient-code-runner`). Unapproved execution or host filesystem access is strictly forbidden.
- **Docker Socket Access:** App Hub lifecycle actions are constrained to allowlisted compose operations; arbitrary container creation by untrusted users is prevented.
- **Data Perimeter:** Local models and embeddings operate strictly within local containers. External network calls occur only when explicitly enabled by the administrator.
