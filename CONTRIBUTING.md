# Contributing to SSO-Demo

Thank you for contributing to **SSO-Demo**! This guide covers local setup, commit conventions, security verification, and the Pull Request process.

## Development Setup

### Prerequisites
- **Python 3.11+**
- **Docker** and **Docker Compose** (`docker compose` or `docker-compose`)
- **Git**
- **Bandit** (`pip install bandit`) for local SAST verification

### Quick Setup
1. Clone the repository:
   ```bash
   git clone https://github.com/jsoehner/SSO-Demo.git
   cd SSO-Demo
   ```
2. Create a feature branch:
   ```bash
   git checkout -b feat/your-change
   ```
3. *(Optional)* Copy `.env.example` to `.env` (`chmod 600 .env`) if you want custom local demo credentials. Never commit `.env`, `.env.runtime`, or key material.

## Local Verification (Required Before PR)

Run all security and regression checks before opening a Pull Request:

```bash
# 1. Python bytecode compilation check
python3 -m compileall -q run_demo.py run_demo_v2.py update_continue_prompt.py scripts tests

# 2. Unit and security regression tests
python3 -m unittest discover -s tests -v

# 3. Bandit SAST (must report 0 Medium/High findings)
bandit -r run_demo.py run_demo_v2.py update_continue_prompt.py scripts -ll -ii

# 4. Shell script syntax validation
bash -n scripts/generate_boms.sh scripts/test_boms.sh scripts/attach_oci_bom.sh
```

## Security & Architecture Standards

- **Zero Hardcoded Secrets:** Use environment variables, `.env`, or CSPRNG ephemeral generation (`secrets.choice()`). Never commit credentials or plaintext secrets in `docker-compose.yml` or documentation.
- **No Shell Injection:** Execute subprocesses with `shell=False` argument lists and validate container identifiers against `ALLOWED_CONTAINERS`.
- **Immutable CI Action Pinning:** All GitHub Actions `uses:` references must be pinned to 40-character commit SHAs with a trailing version comment (e.g., `# v7.0.1`) and least-privilege `permissions:`.
- **Architectural Decisions (ADRs):** Significant changes to security posture, container architecture, or CI/CD workflows should be documented in `docs/adr/` and indexed in `docs/adr/README.md`.

## Commit Message Guidelines

This repository enforces **Conventional Commits** via `.github/workflows/commit-lint.yml`:

- `feat(scope):` A new feature
- `fix(scope):` A bug fix
- `docs(scope):` Documentation or diagram updates
- `ci(scope):` CI/CD workflows and governance updates
- `refactor(scope):` Code restructuring without behavior changes
- `test(scope):` Adding or updating tests
- `chore(scope):` Maintenance and tooling updates

Example: `docs(architecture): add visual architecture diagram and deployment guide`

## Pull Request Process

1. Ensure all local verification commands pass cleanly.
2. Update `README.md`, `docs/ARCHITECTURE.md`, or `docs/adr/` if behavior or architecture changed.
3. Fill out `.github/PULL_REQUEST_TEMPLATE.md` completely, including testing evidence and security impact.
4. Wait for CI checks (`Security Governance & Verification`, `SBOM & CBOM`, `Dependabot Governance`, and `Commit Lint`) to pass before requesting review.
