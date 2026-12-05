# Security Posture & Assessment Report

**Repository:** `jsoehner/SSO-Demo`  
**Assessment Date:** 2026-12-05  
**Overall Posture:** 🟢 Hardened (Zero High/Medium SAST Findings, 19/19 Automated Tests Passing)

---

## Executive Summary

A full security governance assessment was performed across Python orchestrators, shell scripts, Docker Compose runtime templates, and GitHub Actions workflows using **Bandit SAST**, **Zizmor**, static regression analysis, and organizational policy verification (OKF standards).

All **9 High** and **2 Medium** code security findings, 4 functional/security defects, and 3 CI/CD governance gaps were remediated and locked down with automated unit and security regression tests.

### Before vs. After Metrics

| Control / Metric | Before Assessment | After Remediation | Status |
|---|---|---|---|
| **Bandit SAST (High Severity)** | 9 | **0** | 🟢 Remediated |
| **Bandit SAST (Medium Severity)** | 2 | **0** | 🟢 Remediated |
| **Hardcoded Credentials in Source** | 16 occurrences (`run_demo*.py`) | **0** (CSPRNG ephemeral / `.env`) | 🟢 Remediated |
| **Plaintext Secrets in `docker-compose.yml`** | 7 plaintext values | **0** (`${VAR:?required}` interpolation) | 🟢 Remediated |
| **Shell Injection (`shell=True` / `os.system`)** | 13 calls | **0** (`shell=False` arg lists) | 🟢 Remediated |
| **Automated Test Suite** | 0 tests | **19 unit & security tests (100% pass)** | 🟢 Verified |
| **Dependabot Cooldown (7-day)** | Missing | Configured (`default-days: 7`) | 🟢 Compliant |
| **CI Security Governance Workflow** | Missing | `.github/workflows/security-governance.yml` | 🟢 Active |
| **CODEOWNERS Protection** | Missing | `.github/CODEOWNERS` | 🟢 Active |

---

## Remediated Findings

| ID | Severity | CWE | Location | Remediation |
|---|---|---|---|---|
| **SEC-001** | High | CWE-78 | `run_demo.py`, `run_demo_v2.py` | Replaced all `shell=True` and `os.system()` calls with `shell=False` argument lists, container name allowlist validation, and ANSI screen clearing. |
| **SEC-002** | High | CWE-259 / CWE-798 | `run_demo.py`, `run_demo_v2.py`, `README.md` | Removed all hardcoded passwords; added `.env` / environment loading with `secrets.choice()` ephemeral fallback, `0o600` `.env.runtime`, `${VAR:?required}` Compose interpolation, and CLI secret redaction. |
| **SEC-003** | Medium | CWE-377 | `update_continue_prompt.py` | Replaced hardcoded `/tmp/` paths with `tempfile.TemporaryDirectory(prefix="continue_yaml_")` (`0o700` with guaranteed cleanup). |
| **SEC-004** | Medium | CWE-78 / Bug | `scripts/test_boms.sh`, `run_demo*.py` | Passed `$CBOM_FILE` via `sys.argv[1]` instead of Python string interpolation; fixed `kcadm.sh` `redirectUris` JSON quoting, container port `8080`, `curl -f` healthchecks, and `run_demo.py` runtime errors. |
| **SEC-005** | Medium | CWE-250 / CWE-1104 | Generated `docker-compose.yml` | Pinned `keyfactor/ejbca-ce:9.6.3`, bound host ports to `127.0.0.1`, added `no-new-privileges:true` on all services, and added MariaDB healthcheck. |
| **SEC-006** | Medium | OWASP A08 | `.github/` | Added `.github/workflows/security-governance.yml`, `.github/CODEOWNERS`, 7-day Dependabot cooldown, and `.gitignore` secret hygiene rules. |

---

## Accepted Residual Risks

Documented in [ADR-0002](docs/adr/0002-application-security-hardening-and-ci-governance.md):
1. **Container-Internal Healthcheck (`curl -k -f`)**: Targets container-local `https://localhost:8443` with EJBCA's initial self-signed certificate.
2. **Keycloak `start-dev`**: Scoped strictly to local `127.0.0.1` demo usage; production requires TLS 1.3 and `start`.
3. **`.github/workflows/sbom-cbom.yml` Checkout Token**: Retains default `actions/checkout` token persistence so `jsoehner/jsi-bom-actions` can push updated `docs/security/CRYPTOGRAPHIC_AUDIT.md` reports on `main`.

---

## Local Verification Commands

```bash
# 1. Bytecode compile check
python3 -m compileall -q run_demo.py run_demo_v2.py update_continue_prompt.py scripts tests

# 2. Run unit and security regression tests
python3 -m unittest discover -s tests -v

# 3. Run Bandit SAST (Medium/High gate)
bandit -r run_demo.py run_demo_v2.py update_continue_prompt.py scripts -ll -ii

# 4. Validate shell scripts
bash -n scripts/generate_boms.sh scripts/test_boms.sh scripts/attach_oci_bom.sh
```
