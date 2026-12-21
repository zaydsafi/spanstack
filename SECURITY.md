# Security Policy

Spanstack is at version 0.1.0-alpha (Phase 1 foundation) and is **not**
production-ready. Do not deploy it to production yet.

- The bundled `spanstack dev` server is for local development only.
- Error responses hide internal details unless debug mode is enabled.
- Never commit API keys, passwords or secrets; use environment variables
  (prefix `SPANSTACK_`) or a `.env` file excluded from version control.

Security features from brief Part 16 (authentication, authorization, CSRF,
rate limiting, security headers, audit logging, …) are PLANNED for later
milestones — see docs/feature-status.md.

To report a vulnerability, contact the project owner privately rather than
opening a public issue. (A dedicated security contact will be published
before any public release.)
