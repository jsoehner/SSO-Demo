# SSO-Demo Architecture

This document explains how **SSO-Demo** provisions a hardened local Post-Quantum Public Key Infrastructure (PKI) with **EJBCA Community Edition** (`ML-DSA-65`, NIST FIPS 204) and wires it to **Keycloak** OpenID Connect (OIDC) Single Sign-On.

![SSO-Demo Architecture Illustration](images/sso-demo-architecture.png)

---

## System Topology

All containers run inside an isolated Docker bridge network (`pki-network`) with host ports bound strictly to `127.0.0.1` and `no-new-privileges:true` enforced on every service.

```mermaid
flowchart TB
    subgraph Host["Local Host (127.0.0.1)"]
        Browser["Admin / RA Browser"]
        Orch["run_demo_v2.py<br/>(Python 3.11+ Orchestrator)"]
        Env[".env / .env.runtime (0600)<br/>Ephemeral CSPRNG Secrets"]
        Compose["Generated docker-compose.yml<br/>(${VAR:?required} interpolation)"]

        Orch --> Env
        Orch --> Compose
    end

    subgraph Network["Docker Bridge Network: pki-network"]
        subgraph PKI["PKI Stack"]
            EJBCA["EJBCA CE 9.6.3<br/>HTTPS 127.0.0.1:443 -> 8443<br/>HTTP 127.0.0.1:80 -> 8080"]
            MariaDB[("MariaDB 10.11<br/>Database: ejbca")]
            Token["PQCToken (SoftCryptoToken)<br/>signKey: ML-DSA-65<br/>defaultKey & testKey: RSA-2048"]
            CAs["Certificate Authorities<br/>PQCRootCA (ML-DSA-65, 3650d)<br/>Keycloak Stub CA (RSA-2048, 3650d)"]

            EJBCA --> MariaDB
            EJBCA --- Token
            EJBCA --- CAs
        end

        subgraph IAM["Identity Provider Stack"]
            Keycloak["Keycloak 26.0<br/>HTTP 127.0.0.1:8080 -> 8080<br/>Realm: ejbca-realm<br/>Client: ejbca-admin | User: pkiadmin"]
            Postgres[("PostgreSQL 15<br/>Database: keycloak")]

            Keycloak --> Postgres
        end

        EJBCA <-->|"OIDC / Trusted OAuth Provider"| Keycloak
    end

    Browser -->|"HTTPS AdminWeb / RA"| EJBCA
    Browser -->|"OIDC Login Redirect"| Keycloak
    Orch -->|"docker compose / docker exec (shell=False)"| Network
```

---

## 6-Stage Automated Deployment Pipeline

`run_demo_v2.py` executes six deterministic stages from a clean environment to a live SSO-integrated PKI:

```mermaid
flowchart LR
    S0["Stage 0<br/>Init & Port Scan<br/>Load .env or generate<br/>7 CSPRNG secrets"]
    S1["Stage 1<br/>Keycloak & Postgres<br/>Start containers &<br/>wait for readiness logs"]
    S2["Stage 2<br/>EJBCA & MariaDB<br/>Start containers &<br/>verify live healthcheck"]
    S3["Stage 3<br/>PKI Provisioning<br/>PQCToken, ML-DSA-65,<br/>PQCRootCA & Keycloak CA"]
    S4["Stage 4<br/>Keycloak Config<br/>ejbca-realm, ejbca-admin<br/>OIDC client & pkiadmin"]
    S5["Stage 5<br/>SSO Integration<br/>Register Keycloak as<br/>EJBCA OAuth Provider"]

    S0 --> S1 --> S2 --> S3 --> S4 --> S5
```

| Stage | Primary Actions | Verification Gate |
|---|---|---|
| **Stage 0: Init & Port Scanning** | Loads `.env` / environment overrides, generates 20-char CSPRNG secrets for any unset credentials (saved to `.env.runtime` with `chmod 0600`), scans available localhost ports (`443`, `80`/`8081+`, `8080+`), tears down prior containers, and renders `docker-compose.yml` with `${VAR:?required}` interpolation. | No plaintext secrets written to `docker-compose.yml`. |
| **Stage 1: Keycloak & PostgreSQL** | Launches `postgres:15` and `quay.io/keycloak/keycloak:26.0` via `docker compose up -d keycloak`. | Waits for PostgreSQL `ready to accept connections` and Keycloak startup logs. |
| **Stage 2: EJBCA & MariaDB** | Launches `mariadb:10.11` and `keyfactor/ejbca-ce:9.6.3` via `docker compose up -d ejbca`. | Waits for MariaDB readiness, EJBCA deployment logs, and HTTP 2xx from `/ejbca/publicweb/healthcheck/ejbcahealth`. |
| **Stage 3: PKI Config** | Uses `ejbca.sh` to create `PQCToken` (`SoftCryptoToken`), generate `signKey` (`ML-DSA-65`), `defaultKey` and `testKey` (`RSA2048`), initialize `PQCRootCA` (`ML-DSA-65`, 3650 days), and initialize the `Keycloak` stub CA (`RSA2048`, `SHA256WithRSA`). | All CLI commands run via `docker exec` with argument lists (`shell=False`) and redacted logs. |
| **Stage 4: Keycloak Config** | Uses `kcadm.sh` against container-local `http://localhost:8080` to create `ejbca-realm`, confidential OIDC client `ejbca-admin` (redirect URI `https://localhost/*`), and user `pkiadmin`. | Admin authentication and password provisioning must succeed. |
| **Stage 5: SSO Integration** | Registers the Keycloak realm issuer URL as a `GENERIC` trusted OAuth provider (`PQCToken`) in EJBCA with client/audience `ejbca-admin` and `skewlimit 1500`. | Prints AdminWeb, RA, and Keycloak URLs (with secrets redacted unless `--show-secrets` is passed). |

---

## OIDC Single Sign-On Flow

Once deployed, administrators authenticate to EJBCA AdminWeb or RA through Keycloak via OpenID Connect:

```mermaid
sequenceDiagram
    participant U as Administrator Browser
    participant E as EJBCA CE (127.0.0.1:443)
    participant K as Keycloak (127.0.0.1:8080)

    U->>E: GET https://localhost/ejbca/adminweb
    E-->>U: Redirect to Keycloak OIDC Authorization Endpoint (realm: ejbca-realm)
    U->>K: Authenticate as pkiadmin
    K-->>U: Authorization Code + Redirect to https://localhost/*
    U->>E: Deliver Authorization Code
    E->>K: Exchange code & validate ID/Access Token (client: ejbca-admin)
    K-->>E: Signed JWT Claims (aud: ejbca-admin)
    E-->>U: Authenticated EJBCA AdminWeb / RA Session
```

---

## Security Controls & Governance Architecture

- **Zero Hardcoded Secrets:** All 7 runtime credentials (`EJBCA_ADMIN_PASSWORD`, `EJBCADB_PASSWORD`, `MARIADB_ROOT_PASSWORD`, `EJBCA_TOKEN_PIN`, `KEYCLOAK_ADMIN_PASSWORD`, `KEYCLOAK_DB_PASSWORD`, `KEYCLOAK_USER_PASSWORD`) are injected via environment variables or generated via `secrets.choice()` and persisted only in gitignored `.env.runtime` (`0o600`).
- **Command Execution Hardening:** Every subprocess call uses `shell=False` argument lists, validates container names against an explicit allowlist (`ejbca`, `mariadb`, `keycloak`, `postgres`), and redacts `--pin`, `--password`, `--new-password`, and positional `ca init ... soft <pwd>` arguments from console output.
- **Supply Chain & CI Gates:**
  - `.github/workflows/security-governance.yml` runs Python bytecode compilation, Bandit SAST (failing on Medium/High severity), unit and security regression tests, and shell syntax checks.
  - `.github/workflows/sbom-cbom.yml` runs dual-engine SBOM/CBOM generation and Post-Quantum Cryptography (PQC) readiness auditing via `jsoehner/jsi-bom-actions`.
  - `.github/workflows/dependabot-governance.yml` enforces Dependabot config validation, alert posture checks, and 7-day cooldown governance via `jsoehner/jsi-depend-manager`.
  - `.github/workflows/commit-lint.yml` enforces Conventional Commits on pushes and pull requests.

For full architectural decision records and threat assessments, see [docs/adr/README.md](adr/README.md) and [SECURITY_POSTURE.md](../SECURITY_POSTURE.md).
