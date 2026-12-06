# SSO-Demo: EJBCA (ML-DSA-65 PQC) + Keycloak OIDC

Hardened local Single Sign-On (SSO) and Post-Quantum Public Key Infrastructure (PKI) demonstration integrating **EJBCA Community Edition** (NIST FIPS 204 `ML-DSA-65` Root CA + `RSA-2048` stub CA) with **Keycloak** OpenID Connect over PostgreSQL and MariaDB.

![SSO-Demo Architecture](docs/images/sso-demo-architecture.png)

## How It Works

`run_demo_v2.py` orchestrates an isolated Docker bridge network (`pki-network`) bound strictly to `127.0.0.1`, generates ephemeral CSPRNG credentials, boots the four pinned containers, provisions a Post-Quantum `ML-DSA-65` Root CA inside EJBCA, and configures Keycloak OpenID Connect SSO end-to-end:

```mermaid
flowchart LR
    S0["0. Init & Secrets<br/>.env / .env.runtime (0600)"] --> S1["1. Keycloak + Postgres<br/>127.0.0.1:8080"]
    S1 --> S2["2. EJBCA + MariaDB<br/>127.0.0.1:443 & 80"]
    S2 --> S3["3. ML-DSA-65 PKI<br/>PQCRootCA + Keycloak CA"]
    S3 --> S4["4. Keycloak Realm<br/>ejbca-realm / pkiadmin"]
    S4 --> S5["5. OIDC SSO Wiring<br/>Trusted OAuth Provider"]
```

For full system topology, OIDC login sequence diagrams, and security architecture details, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Features

- **Hybrid Post-Quantum PKI:** Automatically provisions an `ML-DSA-65` (NIST FIPS 204) Root CA (`PQCRootCA`) alongside an `RSA-2048` compatibility CA (`Keycloak`) inside EJBCA.
- **Automated OIDC SSO Wiring:** Creates the Keycloak `ejbca-realm`, confidential `ejbca-admin` client, `pkiadmin` user, and registers the trusted OAuth provider in EJBCA.
- **Zero Hardcoded Secrets:** Reads credentials from environment variables or `.env`, or generates cryptographically strong 20-character ephemeral secrets at runtime (saved with `chmod 0600` to `.env.runtime`).
- **Hardened Container Stack:** Pins image versions (`keyfactor/ejbca-ce:9.6.3`, `keycloak:26.0`, `postgres:15`, `mariadb:10.11`), binds host ports strictly to `127.0.0.1`, enables `no-new-privileges:true`, and uses `${VAR:?required}` interpolation in `docker-compose.yml`.

## Prerequisites

- **Docker** and **Docker Compose** (`docker compose` or `docker-compose`)
- **Python 3.11+**

## Quick Start

1. *(Optional)* Copy `.env.example` to `.env` (`chmod 600 .env`) to supply custom credentials. If omitted, `run_demo_v2.py` generates strong ephemeral credentials automatically.
   ```bash
   cp .env.example .env && chmod 600 .env
   ```
2. Launch the full stack and configure PKI + Keycloak SSO:
   ```bash
   python3 run_demo_v2.py
   ```
   Pass `--show-secrets` to display the generated demo credentials in the final summary banner, or read them from `.env.runtime`.

### CLI Options

| Flag | Default | Description |
|---|---|---|
| `--env-file PATH` | `.env` | Path to optional `.env` configuration file |
| `--show-secrets` | `false` | Display generated demo credentials in the final summary banner |
| `--no-clear` | `false` | Keep existing terminal output instead of clearing the screen on start |

## Console Demo Output

```text
$ python3 run_demo_v2.py --no-clear

=== STAGE 0: Init & Port Scanning ===
[INFO] Generated 7 ephemeral secret(s) (saved with chmod 0600 to .env.runtime)
[INFO] EJBCA HTTPS: https://localhost:443
[INFO] EJBCA HTTP:  http://localhost:80
[INFO] Keycloak:    http://localhost:8080
[INFO] Generating hardened docker-compose.yml (no plaintext secrets)...

=== STAGE 1: Starting Keycloak & Postgres ===
[CMD] docker compose up -d keycloak
 ✔ Network sso-demo_pki-network    Created                                0.1s
 ✔ Volume  sso-demo_postgres_data  Created                                0.0s
 ✔ Container postgres              Healthy                                5.7s
 ✔ Container keycloak              Started                                5.7s
[INFO] PostgreSQL Database is ONLINE.
[INFO] Keycloak Service is ONLINE.

=== STAGE 2: Starting EJBCA & MariaDB ===
[CMD] docker compose up -d ejbca
 ✔ Volume  sso-demo_ejbca_data     Created                                0.0s
 ✔ Volume  sso-demo_mariadb_data   Created                                0.0s
 ✔ Container mariadb               Healthy                                6.2s
 ✔ Container ejbca                 Started                                6.4s
[INFO] MariaDB Database is ONLINE.
[INFO] EJBCA Service is ONLINE.
[INFO] EJBCA Health Check is ONLINE (Confirmed Live)

=== STAGE 3: PKI Config ===
[PKI] Creating and configuring cryptotoken...
[CMD] docker exec ejbca /opt/keyfactor/bin/ejbca.sh cryptotoken create --token PQCToken --pin ******** --type SoftCryptoToken --autoactivate TRUE
  -> CryptoToken created successfully.
[PKI] Generating ML-DSA-65 PQC key (NIST FIPS 204)...
[CMD] docker exec ejbca /opt/keyfactor/bin/ejbca.sh cryptotoken generatekey --token PQCToken --alias signKey --keyspec ML-DSA-65
  -> Key pair generated successfully.
[PKI] Generating RSA2048 default & test keys...
  -> defaultKey (RSA2048) and testKey (RSA2048) generated successfully.
[PKI] Initializing Management CA with ML-DSA-65 keys...
[CMD] docker exec ejbca /opt/keyfactor/bin/ejbca.sh ca init PQCRootCA CN=PQC Root CA,O=JSIGroup,C=local soft ******** ML-DSA-65 ML-DSA-65 3650 null ML-DSA-65
  -> CA 'PQCRootCA' initialized (ML-DSA-65, 3650d, self-signed).
[PKI] Creating 'Keycloak' CA with RSA2048 keys...
  -> CA 'Keycloak' initialized (RSA2048 / SHA256WithRSA, 3650d).
[PKI] All PKI operations completed!

=== STAGE 4: Keycloak Config ===
[CMD] docker exec keycloak /opt/keycloak/bin/kcadm.sh config credentials --server http://localhost:8080 --realm master --user admin --password ********
[CMD] docker exec keycloak /opt/keycloak/bin/kcadm.sh create realms -s realm=ejbca-realm -s enabled=true
  -> Created new realm 'ejbca-realm'
[CMD] docker exec keycloak /opt/keycloak/bin/kcadm.sh create clients -r ejbca-realm -s clientId=ejbca-admin -s protocol=openid-connect -s publicClient=false -s redirectUris=["https://localhost/*"] -s enabled=true
  -> Created OIDC client 'ejbca-admin'
[CMD] docker exec keycloak /opt/keycloak/bin/kcadm.sh create users -r ejbca-realm -s username=pkiadmin -s enabled=true
[CMD] docker exec keycloak /opt/keycloak/bin/kcadm.sh set-password -r ejbca-realm --username pkiadmin --new-password ********

=== STAGE 5: SSO Integration ===
[CMD] docker exec ejbca /opt/keyfactor/bin/ejbca.sh config oauth addoauthprovider --label PQCToken --type GENERIC --url http://localhost:8080/realms/ejbca-realm --realm ejbca-realm --client ejbca-admin --audience ejbca-admin --skewlimit 1500
  -> Trusted OAuth Provider 'PQCToken' added successfully!
[INFO] SSO Integration complete!

========================================================
 DEPLOYMENT SUCCESSFUL
========================================================
(Cmd+Click links to open)
 1. EJBCA Admin:  https://localhost/ejbca/adminweb
 2. EJBCA RA:     https://localhost/ejbca/ra
 3. Keycloak:     http://localhost:8080
--------------------------------------------------------
 4. Login User:   pkiadmin
 5. Login Pass:   ******** (see .env.runtime or pass --show-secrets)
 6. KC Admin:     admin / ********
========================================================
```

## Testing & Security Verification

Run the automated unit tests and SAST checks locally:

```bash
python3 -m compileall -q run_demo.py run_demo_v2.py update_continue_prompt.py scripts tests
python3 -m unittest discover -s tests -v
bandit -r run_demo.py run_demo_v2.py update_continue_prompt.py scripts -ll -ii
bash -n scripts/generate_boms.sh scripts/test_boms.sh scripts/attach_oci_bom.sh
```

See [SECURITY_POSTURE.md](SECURITY_POSTURE.md) for the full security assessment, STRIDE threat summary, and remediation report.

## SBOM, CBOM & PQC Governance

This repository integrates the [`jsoehner/jsi-bom-actions`](https://github.com/jsoehner/jsi-bom-actions) GitHub Action ([`.github/workflows/sbom-cbom.yml`](.github/workflows/sbom-cbom.yml)) for automated Software Bill of Materials (SBOM), Cryptographic Bill of Materials (CBOM), and Post-Quantum Cryptography (PQC) readiness auditing.

- **Latest Audit Report:** [`docs/security/CRYPTOGRAPHIC_AUDIT.md`](docs/security/CRYPTOGRAPHIC_AUDIT.md)
- **Learn More:** [jsoehner/jsi-bom-actions](https://github.com/jsoehner/jsi-bom-actions)

## Architecture Decisions (ADRs)

- [**ADR-0002: Application Security Hardening, Secret Elimination, and CI Governance**](docs/adr/0002-application-security-hardening-and-ci-governance.md) — Eliminates shell injection and hardcoded credentials, hardens Docker Compose, and enforces CI security gates.
- [**ADR-0001: Automated SBOM and CBOM Supply Chain Governance Pipeline**](docs/adr/0001-automated-sbom-cbom-supply-chain-governance.md) — Establishes dual-engine SBOM/CBOM scanning, AST call-site analysis, and PQC readiness reporting.

To browse all architectural decisions and metadata, see the ADR index in [docs/adr/README.md](docs/adr/README.md).

## Contributing

Contributions are welcome! Please follow the guidelines in [CONTRIBUTING.md](CONTRIBUTING.md), including Conventional Commits and local security verification before opening a Pull Request.
