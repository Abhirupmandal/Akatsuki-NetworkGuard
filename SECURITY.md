# Security Policy & DevSecOps Controls

## Supported Versions
`main` branch is actively maintained and gated by `.github/workflows/ci.yml` and `.github/workflows/devsecops.yml`.

## 10 Enforced DevSecOps Controls
1. **SAST:** Bandit (`api_server/`, `backend/`) + TypeScript strict (`tsc --noEmit`).
2. **SCA:** `pip-audit` and `npm audit`.
3. **Secret Scanning:** Gitleaks across commit history.
4. **Container Security:** Trivy vulnerability scan on built Docker images.
5. **IaC Security:** Trivy config scan on `Dockerfile`s and `docker-compose.yml`.
6. **SBOM:** CycloneDX SBOM generated via Anchore Syft.
7. **DAST:** Automated live HTTP probe verifying `401` on protected routes and security headers.
8. **Runtime Hardening:** `SecurityHeadersMiddleware` (CSP, HSTS, `X-Frame-Options: DENY`, `nosniff`) + non-root `USER appuser`.
9. **Immutable Audit Chain:** SHA-256 hash-chained `audit_logs` ledger (`/api/audit/verify`).
10. **Policy-as-Code:** Automated CI compliance gate on every PR.
