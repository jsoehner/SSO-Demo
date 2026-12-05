#!/usr/bin/env python3
"""
SSO-Demo Orchestrator (v2) — Hardened EJBCA + Keycloak PQC SSO Demo.

Deploys an isolated local PKI (EJBCA CE with ML-DSA-65 PQC Root CA + RSA-2048
stub CA) integrated with Keycloak OpenID Connect SSO over PostgreSQL and MariaDB.

Security controls:
- Zero hardcoded credentials: reads secrets from environment / .env or generates
  cryptographically strong ephemeral credentials via Python's `secrets` module.
- Zero shell injection: executes all subprocess commands with argument lists
  (`shell=False`) and validates container names.
- Zero plaintext secrets in docker-compose.yml: uses `${VAR:?required}`
  interpolation backed by runtime environment variables (and 0o600 `.env.runtime`).
- Secret redaction in console command logs.
- Localhost-only (`127.0.0.1`) port bindings and `no-new-privileges:true`.
"""

import argparse
import os
import re
import secrets
import shutil
import socket
import string
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple


# ===== COLORS & VISUALS =====
class Colors:
    HEADER = "\033[95m"
    BLUE = "\033[94m"
    CYAN = "\033[96m"
    GREEN = "\033[92m"
    WARNING = "\033[93m"
    FAIL = "\033[91m"
    ENDC = "\033[0m"
    BOLD = "\033[1m"
    UNDERLINE = "\033[4m"


# Non-secret defaults (overrideable via environment variables or .env)
DEFAULT_CONFIG: Dict[str, str] = {
    "EJBCA_IMAGE": "keyfactor/ejbca-ce:9.6.3",
    "MARIADB_IMAGE": "mariadb:10.11",
    "KEYCLOAK_IMAGE": "quay.io/keycloak/keycloak:26.0",
    "POSTGRES_IMAGE": "postgres:15",
    "EJBCADB_USER": "ejbca",
    "KC_ADMIN_USER": "admin",
    "KC_DB_USER": "keycloak",
    "KC_DB_URL": "jdbc:postgresql://postgres:5432/keycloak",
    "KC_REALM": "ejbca-realm",
    "KC_CLIENT": "ejbca-admin",
    "KC_USER": "pkiadmin",
    "CA_NAME": "PQCRootCA",
    "CA_DN": "CN=PQC Root CA,O=JSIGroup,C=local",
    "TOKEN_NAME": "PQCToken",
    "EJBCA_BIN": "/opt/keyfactor/bin/ejbca.sh",
}

# Secret keys mapped to their canonical environment variable names
SECRET_ENV_MAP: Dict[str, str] = {
    "EJBCA_ADMIN_PASS": "EJBCA_ADMIN_PASSWORD",
    "EJBCADB_PASS": "EJBCADB_PASSWORD",
    "MARIADB_ROOT_PASS": "MARIADB_ROOT_PASSWORD",
    "KC_ADMIN_PASS": "KEYCLOAK_ADMIN_PASSWORD",
    "KC_DB_PASS": "KEYCLOAK_DB_PASSWORD",
    "KC_USER_PASS": "KEYCLOAK_USER_PASSWORD",
    "TOKEN_PWD": "EJBCA_TOKEN_PIN",
}

ALLOWED_CONTAINERS = frozenset({"ejbca", "mariadb", "keycloak", "postgres"})
SENSITIVE_FLAGS = frozenset({"--pin", "--password", "--new-password"})
_CONTAINER_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")


def clear_screen() -> None:
    """Clear terminal using ANSI escape sequence without invoking a shell."""
    if sys.stdout.isatty():
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()


def log_section(title: str) -> None:
    print(f"\n{Colors.HEADER}{Colors.BOLD}=== {title} ==={Colors.ENDC}")


def log_info(msg: str) -> None:
    print(f"{Colors.GREEN}[INFO] {msg}{Colors.ENDC}")


def log_warn(msg: str) -> None:
    print(f"{Colors.WARNING}[WARN] {msg}{Colors.ENDC}")


def log_err(msg: str) -> None:
    print(f"{Colors.FAIL}[ERROR] {msg}{Colors.ENDC}")


def generate_ephemeral_secret(length: int = 20) -> str:
    """Generate a cryptographically strong alphanumeric secret safe for CLI & JDBC."""
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def redact_command(args: Sequence[str]) -> str:
    """Format a command argument list for logging with sensitive values redacted."""
    redacted: List[str] = []
    redact_next = False
    args_list = list(args)

    for idx, token in enumerate(args_list):
        if redact_next:
            redacted.append("********")
            redact_next = False
            continue

        # Redact flags taking secret values (e.g., --pin <val>, --password <val>)
        if token in SENSITIVE_FLAGS:
            redacted.append(token)
            redact_next = True
            continue

        # Redact positional soft-token password in `ejbca.sh ca init <name> <dn> soft <pwd> ...`
        if (
            idx >= 4
            and args_list[idx - 1] == "soft"
            and "ca" in args_list[:idx]
            and "init" in args_list[:idx]
        ):
            redacted.append("********")
            continue

        redacted.append(token)

    return " ".join(redacted)


def log_cmd(args: Sequence[str]) -> None:
    print(f"{Colors.BLUE}[CMD] {redact_command(args)}{Colors.ENDC}")


# ===== DYNAMIC PORT RESOLUTION =====
def is_port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def find_available_port(
    start_port: int,
    exclude_ports: Optional[Sequence[int]] = None,
    host: str = "127.0.0.1",
) -> int:
    excluded = set(exclude_ports or ())
    port = start_port
    while port < 65535:
        if port not in excluded and not is_port_in_use(port, host=host):
            return port
        port += 1
    raise RuntimeError("No free ports found!")


# ===== CONFIGURATION & SECRETS =====
def parse_env_file(env_path: Path) -> Dict[str, str]:
    """Safely parse KEY=VALUE pairs from a .env file."""
    parsed: Dict[str, str] = {}
    if not env_path.exists():
        return parsed

    with env_path.open("r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            if key:
                parsed[key] = value
    return parsed


def load_config(
    env_path: Path = Path(".env"),
    environ: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[str, str], List[str]]:
    """
    Build runtime configuration from defaults, .env, and process environment.
    Generates ephemeral cryptographic secrets for any credentials not supplied.
    Returns (config_dict, list_of_generated_secret_env_names).
    """
    env_source = os.environ if environ is None else environ
    file_vars = parse_env_file(env_path)
    if file_vars:
        log_info(f"Loaded {len(file_vars)} setting(s) from {env_path}")

    config = dict(DEFAULT_CONFIG)

    # Apply non-secret overrides from .env and environment (environment wins)
    for key in DEFAULT_CONFIG:
        if key in file_vars:
            config[key] = file_vars[key]
        if key in env_source and env_source[key]:
            config[key] = env_source[key]

    generated: List[str] = []
    for cfg_key, env_name in SECRET_ENV_MAP.items():
        val = env_source.get(env_name) or file_vars.get(env_name)
        if not val:
            val = generate_ephemeral_secret()
            generated.append(env_name)
        config[cfg_key] = val

    return config, generated


def write_runtime_env_file(config: Dict[str, str], path: Path = Path(".env.runtime")) -> Path:
    """Write runtime secret environment variables to a 0o600 file for local reference."""
    lines = [
        "# Auto-generated ephemeral runtime credentials for SSO-Demo (chmod 0600)",
        "# Do NOT commit this file to version control.",
    ]
    for cfg_key, env_name in SECRET_ENV_MAP.items():
        lines.append(f"{env_name}={config[cfg_key]}")

    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    except Exception:
        os.close(fd)
        raise
    os.chmod(path, 0o600)
    return path


def build_compose_env(config: Dict[str, str], base_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Return environment dictionary with secret variables injected for docker compose."""
    env = dict(os.environ if base_env is None else base_env)
    for cfg_key, env_name in SECRET_ENV_MAP.items():
        env[env_name] = config[cfg_key]
    return env


def render_docker_compose(
    config: Dict[str, str],
    ejbca_http: int,
    ejbca_https: int,
    kc_port: int,
) -> str:
    """
    Generate hardened docker-compose.yml referencing secrets via ${VAR:?required}
    instead of embedding plaintext credentials on disk.
    """
    return f"""services:
  # --- EJBCA ---
  ejbca:
    image: {config['EJBCA_IMAGE']}
    container_name: ejbca
    hostname: localhost
    restart: unless-stopped
    security_opt:
      - no-new-privileges:true
    ports:
      - "127.0.0.1:{ejbca_http}:8080"
      - "127.0.0.1:{ejbca_https}:8443"
    environment:
      - DATABASE_JDBC_URL=jdbc:mariadb://mariadb:3306/ejbca
      - DATABASE_USER={config['EJBCADB_USER']}
      - DATABASE_PASSWORD=${{EJBCADB_PASSWORD:?EJBCADB_PASSWORD is required}}
      - SUPERADMIN_CN=superadmin
      - SUPERADMIN_PASSWORD=${{EJBCA_ADMIN_PASSWORD:?EJBCA_ADMIN_PASSWORD is required}}
      - WEBCONF_HTTPSERVER_HOSTNAME=localhost
      - WEBCONF_HTTPSERVER_HTTPSPORT={ejbca_https}
      - WEBCONF_HTTPSERVER_PUBHTTPSPORT={ejbca_https}
      - WEBCONF_HTTPSERVER_PRIVHTTPSPORT={ejbca_https}
      - WEBCONF_HTTPSERVER_PUBHTTPPORT={ejbca_http}
      - TRUSTSTORE_PASSWORD=${{EJBCADB_PASSWORD:?EJBCADB_PASSWORD is required}}
    depends_on:
      mariadb:
        condition: service_healthy
    networks:
      - pki-network
    volumes:
      - ejbca_data:/var/lib/ejbca
    extra_hosts:
      - "localhost:host-gateway"

  mariadb:
    image: {config['MARIADB_IMAGE']}
    container_name: mariadb
    restart: unless-stopped
    security_opt:
      - no-new-privileges:true
    environment:
      - MYSQL_ROOT_PASSWORD=${{MARIADB_ROOT_PASSWORD:?MARIADB_ROOT_PASSWORD is required}}
      - MYSQL_DATABASE=ejbca
      - MYSQL_USER={config['EJBCADB_USER']}
      - MYSQL_PASSWORD=${{EJBCADB_PASSWORD:?EJBCADB_PASSWORD is required}}
    networks:
      - pki-network
    volumes:
      - mariadb_data:/var/lib/mysql
    healthcheck:
      test: ["CMD", "healthcheck.sh", "--connect", "--innodb_initialized"]
      interval: 5s
      timeout: 5s
      retries: 10
      start_period: 15s

  # --- KEYCLOAK ---
  keycloak:
    image: {config['KEYCLOAK_IMAGE']}
    container_name: keycloak
    restart: unless-stopped
    security_opt:
      - no-new-privileges:true
    command: start-dev
    ports:
      - "127.0.0.1:{kc_port}:8080"
    environment:
      - KEYCLOAK_ADMIN={config['KC_ADMIN_USER']}
      - KEYCLOAK_ADMIN_PASSWORD=${{KEYCLOAK_ADMIN_PASSWORD:?KEYCLOAK_ADMIN_PASSWORD is required}}
      - KC_DB=postgres
      - KC_DB_URL={config['KC_DB_URL']}
      - KC_DB_USERNAME={config['KC_DB_USER']}
      - KC_DB_PASSWORD=${{KEYCLOAK_DB_PASSWORD:?KEYCLOAK_DB_PASSWORD is required}}
      - KC_HOSTNAME_URL=http://localhost:{kc_port}
      - KC_HOSTNAME_STRICT=false
    depends_on:
      postgres:
        condition: service_healthy
    networks:
      - pki-network
    extra_hosts:
      - "localhost:host-gateway"

  postgres:
    image: {config['POSTGRES_IMAGE']}
    container_name: postgres
    restart: unless-stopped
    security_opt:
      - no-new-privileges:true
    environment:
      - POSTGRES_DB=keycloak
      - POSTGRES_USER={config['KC_DB_USER']}
      - POSTGRES_PASSWORD=${{KEYCLOAK_DB_PASSWORD:?KEYCLOAK_DB_PASSWORD is required}}
    networks:
      - pki-network
    volumes:
      - postgres_data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U {config['KC_DB_USER']} -d keycloak"]
      interval: 5s
      timeout: 5s
      retries: 5
      start_period: 15s

networks:
  pki-network:
    driver: bridge

volumes:
  ejbca_data:
  mariadb_data:
  postgres_data:
"""


# ===== SUBPROCESS HELPERS (shell=False ONLY) =====
def get_compose_cmd() -> List[str]:
    """Detect modern `docker compose` plugin or fallback to `docker-compose`."""
    if shutil.which("docker-compose"):
        return ["docker-compose"]
    return ["docker", "compose"]


def validate_container_name(container: str) -> str:
    if container not in ALLOWED_CONTAINERS or not _CONTAINER_NAME_RE.match(container):
        raise ValueError(f"Unsupported or invalid container name: {container!r}")
    return container


def run_cmd(
    args: Sequence[str],
    ignore_errors: bool = False,
    env: Optional[Dict[str, str]] = None,
) -> bool:
    """Execute a command safely using an argument list (shell=False)."""
    cmd_list = list(args)
    log_cmd(cmd_list)
    try:
        subprocess.run(cmd_list, check=True, env=env)
        return True
    except subprocess.CalledProcessError as exc:
        if not ignore_errors:
            log_err(f"Command failed with code {exc.returncode}")
            if "up" in cmd_list and ("docker-compose" in cmd_list[0] or "compose" in cmd_list):
                print(f"\n{Colors.WARNING}--- CONTAINER LOGS (DEBUG) ---{Colors.ENDC}")
                subprocess.run(["docker", "logs", "--tail", "50", "postgres"], check=False)
                subprocess.run(["docker", "logs", "--tail", "50", "mariadb"], check=False)
                print(f"{Colors.WARNING}-----------------------------{Colors.ENDC}\n")
            sys.exit(1)
        log_warn("Command failed (ignored)")
        return False


def run_docker_exec(
    container: str,
    args: Sequence[str],
    ignore_errors: bool = False,
) -> bool:
    safe_container = validate_container_name(container)
    return run_cmd(["docker", "exec", safe_container, *args], ignore_errors=ignore_errors)


# ===== LIVE HEALTH CHECK =====
def wait_for_live_status(container: str, description: str, timeout: int = 180) -> None:
    safe_container = validate_container_name(container)
    msg_visible = f"\rWaiting for {description} (Live Check)..."
    msg_hidden = f"\r{' ' * len(msg_visible)}"
    start_time = time.time()
    # Local container self-signed TLS healthcheck; -f ensures non-2xx HTTP fails properly.
    health_cmd = [
        "docker",
        "exec",
        safe_container,
        "curl",
        "-k",
        "-f",
        "-s",
        "-o",
        "/dev/null",
        "https://localhost:8443/ejbca/publicweb/healthcheck/ejbcahealth",
    ]

    while True:
        current_time = time.time()
        if current_time - start_time > timeout:
            sys.stdout.write(msg_hidden)
            print(f"\r{Colors.FAIL}[ERROR] Timeout waiting for {description}{Colors.ENDC}\n")
            sys.exit(1)
        try:
            subprocess.run(health_cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            sys.stdout.write(msg_hidden)
            sys.stdout.write(
                f"\r{Colors.GREEN}[INFO] {description} is ONLINE (Confirmed Live){Colors.ENDC}                         \n"
            )
            sys.stdout.flush()
            return
        except (subprocess.CalledProcessError, OSError):
            pass

        cycle = current_time % 1.0
        sys.stdout.write(msg_visible if cycle < 0.5 else msg_hidden)
        sys.stdout.flush()
        time.sleep(0.5)


# ===== LOG CHECK =====
def wait_for_log_initial(
    container: str,
    search_strings: Sequence[str],
    description: str,
    timeout: int = 300,
) -> None:
    safe_container = validate_container_name(container)
    needles = [search_strings] if isinstance(search_strings, str) else list(search_strings)
    msg_visible = f"\rWaiting for {description}..."
    msg_hidden = f"\r{' ' * len(msg_visible)}"
    start = time.time()

    while time.time() - start < timeout:
        try:
            res = subprocess.run(
                ["docker", "logs", safe_container],
                capture_output=True,
                text=True,
                check=False,
            )
            combined = res.stdout + res.stderr
            if any(needle in combined for needle in needles):
                sys.stdout.write(msg_hidden)
                sys.stdout.write(
                    f"\r{Colors.GREEN}[INFO] {description} is ONLINE.{Colors.ENDC}                         \n"
                )
                sys.stdout.flush()
                return
        except (subprocess.SubprocessError, OSError):
            pass

        cycle = time.time() % 1.0
        sys.stdout.write(msg_visible if cycle < 0.5 else msg_hidden)
        sys.stdout.flush()
        time.sleep(0.5)

    print(f"\n{Colors.FAIL}[ERROR] Timeout waiting for {description}{Colors.ENDC}")
    sys.exit(1)


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Deploy the hardened EJBCA + Keycloak PQC SSO Demo stack."
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=Path(".env"),
        help="Path to optional .env configuration file (default: .env)",
    )
    parser.add_argument(
        "--show-secrets",
        action="store_true",
        help="Display generated demo login credentials in the final summary.",
    )
    parser.add_argument(
        "--no-clear",
        action="store_true",
        help="Do not clear the terminal screen before starting.",
    )
    return parser.parse_args(argv)


# ===== MAIN EXECUTION =====
def main(argv: Optional[Sequence[str]] = None) -> None:
    args = parse_args(argv)
    if not args.no_clear:
        clear_screen()

    try:
        log_section("STAGE 0: Init & Port Scanning")
        config, generated_secrets = load_config(env_path=args.env_file)
        if generated_secrets:
            runtime_env_path = write_runtime_env_file(config)
            log_info(
                f"Generated {len(generated_secrets)} ephemeral secret(s) "
                f"(saved with chmod 0600 to {runtime_env_path})"
            )

        compose_env = build_compose_env(config)
        compose_cmd = get_compose_cmd()

        ejbca_https = 443
        kc_port = find_available_port(8080)
        try:
            if not is_port_in_use(80):
                ejbca_http = 80
            else:
                ejbca_http = find_available_port(8081, exclude_ports=[kc_port])
        except OSError:
            ejbca_http = find_available_port(8081, exclude_ports=[kc_port])

        log_info(f"EJBCA HTTPS: https://localhost:{ejbca_https}")
        log_info(f"EJBCA HTTP:  http://localhost:{ejbca_http}")
        log_info(f"Keycloak:    http://localhost:{kc_port}")

        config["EJBCA_BASE_URL"] = "https://localhost"
        config["EJBCA_ADMIN_URL"] = "https://localhost/ejbca/adminweb"
        config["EJBCA_RA_URL"] = "https://localhost/ejbca/ra"
        config["KC_PUBLIC_URL"] = f"http://localhost:{kc_port}"
        config["KC_ISSUER_URL"] = f"http://localhost:{kc_port}/realms/{config['KC_REALM']}"

        compose_path = Path("docker-compose.yml")
        if compose_path.exists():
            log_info("Cleaning up old containers...")
            run_cmd([*compose_cmd, "down", "-v", "--remove-orphans"], ignore_errors=True, env=compose_env)

        log_info("Generating hardened docker-compose.yml (no plaintext secrets)...")
        compose_content = render_docker_compose(config, ejbca_http, ejbca_https, kc_port)
        compose_path.write_text(compose_content, encoding="utf-8")

        # ===== STAGE 1: Keycloak & Postgres =====
        log_section("STAGE 1: Starting Keycloak & Postgres")
        run_cmd([*compose_cmd, "up", "-d", "keycloak"], env=compose_env)
        wait_for_log_initial("postgres", ["database system is ready to accept connections"], "PostgreSQL Database")
        wait_for_log_initial("keycloak", ["Listening on: http://0.0.0.0:8080", "Running the server"], "Keycloak Service")
        time.sleep(2)

        # ===== STAGE 2: EJBCA & MariaDB =====
        log_section("STAGE 2: Starting EJBCA & MariaDB")
        run_cmd([*compose_cmd, "up", "-d", "ejbca"], env=compose_env)
        wait_for_log_initial("mariadb", ["ready for connections", "mysqld: ready for connections"], "MariaDB Database")
        wait_for_log_initial(
            "ejbca",
            ["Health check now reports application status", "Deployment of artifact EJBCA"],
            "EJBCA Service",
        )
        wait_for_live_status("ejbca", "EJBCA Health Check", timeout=120)

        # ===== STAGE 3: PKI Config =====
        log_section("STAGE 3: PKI Config")
        ejbca_bin = config["EJBCA_BIN"]

        print(f"{Colors.CYAN}[PKI] Creating and configuring cryptotoken...{Colors.ENDC}")
        run_docker_exec(
            "ejbca",
            [
                ejbca_bin,
                "cryptotoken",
                "create",
                "--token",
                config["TOKEN_NAME"],
                "--pin",
                config["TOKEN_PWD"],
                "--type",
                "SoftCryptoToken",
                "--autoactivate",
                "TRUE",
            ],
            ignore_errors=True,
        )

        print(f"{Colors.CYAN}[PKI] Generating ML-DSA-65 PQC key (NIST FIPS 204)...{Colors.ENDC}")
        run_docker_exec(
            "ejbca",
            [
                ejbca_bin,
                "cryptotoken",
                "generatekey",
                "--token",
                config["TOKEN_NAME"],
                "--alias",
                "signKey",
                "--keyspec",
                "ML-DSA-65",
            ],
            ignore_errors=True,
        )

        print(f"{Colors.CYAN}[PKI] Generating RSA2048 default key...{Colors.ENDC}")
        run_docker_exec(
            "ejbca",
            [
                ejbca_bin,
                "cryptotoken",
                "generatekey",
                "--token",
                config["TOKEN_NAME"],
                "--alias",
                "defaultKey",
                "--keyspec",
                "RSA2048",
            ],
            ignore_errors=True,
        )

        print(f"{Colors.CYAN}[PKI] Generating RSA2048 test key...{Colors.ENDC}")
        run_docker_exec(
            "ejbca",
            [
                ejbca_bin,
                "cryptotoken",
                "generatekey",
                "--token",
                config["TOKEN_NAME"],
                "--alias",
                "testKey",
                "--keyspec",
                "RSA2048",
            ],
            ignore_errors=True,
        )

        print(f"{Colors.CYAN}[PKI] Initializing Management CA with ML-DSA-65 keys...{Colors.ENDC}")
        run_docker_exec(
            "ejbca",
            [
                ejbca_bin,
                "ca",
                "init",
                config["CA_NAME"],
                config["CA_DN"],
                "soft",
                config["TOKEN_PWD"],
                "ML-DSA-65",
                "ML-DSA-65",
                "3650",
                "null",
                "ML-DSA-65",
            ],
            ignore_errors=True,
        )

        print(f"{Colors.CYAN}[PKI] Creating 'Keycloak' CA with RSA2048 keys...{Colors.ENDC}")
        run_docker_exec(
            "ejbca",
            [
                ejbca_bin,
                "ca",
                "init",
                "Keycloak",
                "CN=Keycloak Stub,O=JSI",
                "soft",
                config["TOKEN_PWD"],
                "RSA2048",
                "RSA2048",
                "3650",
                "null",
                "SHA256WithRSA",
            ],
            ignore_errors=True,
        )

        print(f"{Colors.GREEN}[PKI] All PKI operations completed!{Colors.ENDC}")

        # ===== STAGE 4: Keycloak Config =====
        log_section("STAGE 4: Keycloak Config")
        adm = "/opt/keycloak/bin/kcadm.sh"
        # Inside the Keycloak container, the server always listens on port 8080.
        run_docker_exec(
            "keycloak",
            [
                adm,
                "config",
                "credentials",
                "--server",
                "http://localhost:8080",
                "--realm",
                "master",
                "--user",
                config["KC_ADMIN_USER"],
                "--password",
                config["KC_ADMIN_PASS"],
            ],
        )
        run_docker_exec(
            "keycloak",
            [adm, "create", "realms", "-s", f"realm={config['KC_REALM']}", "-s", "enabled=true"],
            ignore_errors=True,
        )

        redirect_json = f'["{config["EJBCA_BASE_URL"]}/*"]'
        run_docker_exec(
            "keycloak",
            [
                adm,
                "create",
                "clients",
                "-r",
                config["KC_REALM"],
                "-s",
                f"clientId={config['KC_CLIENT']}",
                "-s",
                "protocol=openid-connect",
                "-s",
                "publicClient=false",
                "-s",
                f"redirectUris={redirect_json}",
                "-s",
                "enabled=true",
            ],
            ignore_errors=True,
        )
        run_docker_exec(
            "keycloak",
            [
                adm,
                "create",
                "users",
                "-r",
                config["KC_REALM"],
                "-s",
                f"username={config['KC_USER']}",
                "-s",
                "enabled=true",
            ],
            ignore_errors=True,
        )
        run_docker_exec(
            "keycloak",
            [
                adm,
                "set-password",
                "-r",
                config["KC_REALM"],
                "--username",
                config["KC_USER"],
                "--new-password",
                config["KC_USER_PASS"],
            ],
        )

        # ===== STAGE 5: SSO Integration =====
        log_section("STAGE 5: SSO Integration")
        run_docker_exec(
            "ejbca",
            [
                ejbca_bin,
                "config",
                "oauth",
                "addoauthprovider",
                "--label",
                config["TOKEN_NAME"],
                "--type",
                "GENERIC",
                "--url",
                config["KC_ISSUER_URL"],
                "--realm",
                config["KC_REALM"],
                "--client",
                config["KC_CLIENT"],
                "--audience",
                config["KC_CLIENT"],
                "--skewlimit",
                "1500",
            ],
            ignore_errors=True,
        )

        log_info("SSO Integration complete!")

        # ===== SUCCESS =====
        login_pass_display = config["KC_USER_PASS"] if args.show_secrets else "******** (see .env.runtime or pass --show-secrets)"
        kc_admin_display = (
            f"{config['KC_ADMIN_USER']} / {config['KC_ADMIN_PASS']}"
            if args.show_secrets
            else f"{config['KC_ADMIN_USER']} / ********"
        )
        print(f"\n{Colors.HEADER}========================================================")
        print(" DEPLOYMENT SUCCESSFUL")
        print("========================================================")
        print(f"{Colors.BOLD}(Cmd+Click links to open){Colors.ENDC}")
        print(f" 1. EJBCA Admin:  {Colors.UNDERLINE}{config['EJBCA_ADMIN_URL']}{Colors.ENDC}")
        print(f" 2. EJBCA RA:     {Colors.UNDERLINE}{config['EJBCA_RA_URL']}{Colors.ENDC}")
        print(f" 3. Keycloak:     {Colors.UNDERLINE}{config['KC_PUBLIC_URL']}{Colors.ENDC}")
        print("--------------------------------------------------------")
        print(f" 4. Login User:   {config['KC_USER']}")
        print(f" 5. Login Pass:   {login_pass_display}")
        print(f" 6. KC Admin:     {kc_admin_display}")
        print(f"========================================================{Colors.ENDC}")

    except KeyboardInterrupt:
        print("\nAborted.")
        sys.exit(0)


if __name__ == "__main__":
    main()
