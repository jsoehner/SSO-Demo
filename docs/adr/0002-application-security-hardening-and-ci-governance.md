# ADR-0002: Application Security Hardening, Secret Elimination, and CI Governance

## Metadata

| Field | Value |
|---|---|
| ADR ID | ADR-0002 |
| Status | Accepted |
| Created Date | 2026-12-05 |
| Decision Date | 2026-12-05 |
| Effective Date | 2026-12-05 |
| Architecture Domain | Application Security / Container Hardening / CI/CD Governance |
| Scope | Python Orchestrators, Docker Compose Runtime, Helper Scripts, GitHub Actions |
| Decision Owner | Lead DevSecOps Architect |
| Tags | security, cwe-78, cwe-259, cwe-377, cwe-798, secrets, docker, bandit, ci-cd |

---

## Threat Context & Problem Statement

A comprehensive security assessment (Bandit SAST, Zizmor GitHub Actions audit, manual code review, and organizational policy verification) of `SSO-Demo` identified **9 High**, **2 Medium**, and multiple governance/functional defects:

| STRIDE Vector | Finding | CWE | Affected Components |
|---|---|---|---|
| **Tampering / Elevation of Privilege** | OS command injection via `subprocess.run(..., shell=True)` and `os.system()` with unescaped `.env` values | CWE-78 | `run_demo.py`, `run_demo_v2.py` |
| **Information Disclosure / Spoofing** | Hardcoded static credentials (`foo123`, `admin`, `password123`, `ejbca_admin_pass`) embedded in source code, written in plaintext to `docker-compose.yml`, and printed in console logs | CWE-259 / CWE-798 | `run_demo.py`, `run_demo_v2.py`, `README.md` |
| **Tampering / Local Privilege Escalation** | Predictable hardcoded `/tmp/` paths without private permissions or guaranteed cleanup | CWE-377 | `update_continue_prompt.py` |
| **Tampering** | Shell-to-Python string interpolation of `$CBOM_FILE` inside inline `python3 -c` | CWE-78 / CWE-94 | `scripts/test_boms.sh` |
| **Elevation of Privilege / Exposure** | Unpinned `:latest` container image, missing `no-new-privileges:true`, wildcard `0.0.0.0` port bindings, missing MariaDB healthcheck | CWE-250 / CWE-1104 | Generated `docker-compose.yml` |
| **Supply Chain Tampering** | Missing 7-day Dependabot cooldown, missing authoritative CI security governance workflow, missing `CODEOWNERS` | OWASP A08 | `.github/dependabot.yml`, `.github/workflows/` |

Additionally, functional bugs were uncovered: shell quote stripping broke `kcadm.sh create clients ... redirectUris`, `kcadm.sh` targeted host `kc_port` instead of container-internal port `8080`, `run_demo.py` contained `NameError` (`KC_DB_USER`) and `AttributeError` (`Colors.UNDERLINE`), and `run_demo_v2.py` omitted `-f` on `curl` healthchecks.

---

## Decision

Adopt defense-in-depth hardening across orchestration code, container configuration, and CI/CD:

1. **Zero Shell Execution (`shell=False`)**:
   - Refactor `run_demo_v2.py` and `run_demo.py` to execute all `docker` and `docker compose` commands via explicit argument lists (`list[str]`) with `shell=False`.
   - Validate container names against an explicit allowlist (`ejbca`, `mariadb`, `keycloak`, `postgres`).
   - Replace `os.system('clear')` with an ANSI escape sequence.
   - Replace `/tmp/setup.sh` container injection in `run_demo.py` with direct `docker exec` argument-list invocations and a native Python retry loop.
   - Pass `$CBOM_FILE` via `sys.argv[1]` in `scripts/test_boms.sh`.

2. **Zero Hardcoded Secrets & Runtime Secret Hygiene**:
   - Remove all static passwords from source code (`DEFAULT_CONFIG` holds non-secret settings only).
   - Resolve secrets from process environment variables or `.env`, falling back to cryptographically strong 20-character ephemeral secrets generated via Python's `secrets.choice()` for local demo convenience.
   - Persist generated ephemeral secrets to `.env.runtime` with `chmod 0600` (gitignored) and provide `.env.example` with placeholder values.
   - Generate `docker-compose.yml` using `${VAR:?required}` interpolation so plaintext secrets are never written into Compose manifests.
   - Redact sensitive CLI flags (`--pin`, `--password`, `--new-password`, `ca init ... soft <pwd>`) in console logs and mask credentials in the final banner unless `--show-secrets` is passed.

3. **Secure Temporary Directories**:
   - Refactor `update_continue_prompt.py` to use `tempfile.TemporaryDirectory(prefix="continue_yaml_")` (`0o700`, automatic cleanup on exit or exception).

4. **Container & Network Hardening**:
   - Pin `keyfactor/ejbca-ce:9.6.3` (overrideable via `EJBCA_IMAGE`), `mariadb:10.11`, `quay.io/keycloak/keycloak:26.0`, and `postgres:15`.
   - Bind published host ports strictly to `127.0.0.1` instead of `0.0.0.0`.
   - Enforce `security_opt: ["no-new-privileges:true"]` on all containers and add a MariaDB `healthcheck` with `depends_on: condition: service_healthy`.

5. **CI/CD Security Governance**:
   - Add `.github/workflows/security-governance.yml` with least-privilege permissions (`contents: read`, `security-events: write`), SHA-pinned actions, `persist-credentials: false`, Bandit SAST (`-ll -ii`), Python compile checks, `unittest` suite, and `bash -n` syntax validation.
   - Add `cooldown: default-days: 7` to `.github/dependabot.yml` and create `.github/CODEOWNERS`.

---

## Consequences

### Positive
- **Bandit SAST**: Reduced from **9 High / 2 Medium** findings to **0 High / 0 Medium** with zero `#nosec` suppressions.
- **Automated Regression Protection**: 19 unit and static security tests in `tests/` run on every PR and push.
- **Functional Reliability**: Fixed Keycloak OIDC client creation (`redirectUris` JSON parsing), internal container port targeting, and EJBCA HTTP status verification.

### Trade-offs & Residual Risks
- **Local Self-Signed TLS (`curl -k`)**: The container-internal EJBCA healthcheck retains `-k` because EJBCA generates a self-signed certificate on first boot. Mitigated by restricting the check to `https://localhost:8443` inside the container namespace and adding `-f` to fail on HTTP errors.
- **Keycloak `start-dev` Mode**: Retained for local localhost HTTP demonstration; production deployments must run Keycloak `start` behind TLS 1.3 with `KC_HOSTNAME_STRICT=true`.
- **`sbom-cbom.yml` Checkout Credentials**: `actions/checkout` in `.github/workflows/sbom-cbom.yml` does not set `persist-credentials: false` because `jsoehner/jsi-bom-actions` commits updated `docs/security/CRYPTOGRAPHIC_AUDIT.md` reports back to `main` (`publish-audit-report: 'true'`). Accepted as an operational requirement scoped to `main` branch pushes.

---

## Compliance Traceability

- **OKF Enterprise Production Security Baseline**: Zero secret hardcoding enforced.
- **OKF GitHub Actions Security Governance Standard**: Single authoritative `security-governance.yml`, SHA-pinned actions, `persist-credentials: false`, 7-day Dependabot cooldown.
- **OWASP Top 10 (2021)**: Addresses A02 (Cryptographic Failures), A03 (Injection), A05 (Security Misconfiguration), A07 (Identification & Authentication Failures), A08 (Software & Data Integrity Failures).

---

## Review and Lifecycle

- **Supersedes**: None.
- **Superseded By**: None.
- **Related**: [ADR-0001: Automated SBOM and CBOM Supply Chain Governance Pipeline](0001-automated-sbom-cbom-supply-chain-governance.md).
