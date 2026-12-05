#!/usr/bin/env python3
"""
SSO-Demo Orchestrator (v1 — Legacy Compatibility Mode).

Retained for backward compatibility with the v1 Keycloak role-mapping workflow,
hardened to share the same zero-shell-injection, zero-hardcoded-secret, and
container security controls as `run_demo_v2.py`.
"""

import sys
import time
from pathlib import Path
from typing import Optional, Sequence

from run_demo_v2 import (
    Colors,
    build_compose_env,
    clear_screen,
    find_available_port,
    get_compose_cmd,
    is_port_in_use,
    load_config,
    log_err,
    log_info,
    log_section,
    log_warn,
    parse_args,
    render_docker_compose,
    run_cmd,
    run_docker_exec,
    wait_for_live_status,
    wait_for_log_initial,
    write_runtime_env_file,
)


def configure_ejbca_oauth_and_role(
    ejbca_bin: str,
    kc_issuer_url: str,
    kc_realm: str,
    kc_client: str,
    kc_user: str,
    max_retries: int = 20,
    retry_delay: float = 3.0,
) -> bool:
    """Register Keycloak OAuth provider and map Super Administrator Role safely without temp scripts."""
    log_info("Registering Keycloak OAuth provider in EJBCA...")
    run_docker_exec(
        "ejbca",
        [
            ejbca_bin,
            "config",
            "oauth",
            "addoauthprovider",
            "--label",
            "Keycloak",
            "--type",
            "Keycloak",
            "--url",
            kc_issuer_url,
            "--realm",
            kc_realm,
            "--client",
            kc_client,
            "--audience",
            kc_client,
            "--skewlimit",
            "1500",
        ],
        ignore_errors=True,
    )

    log_info("Mapping Super Administrator Role (Match: Username)...")
    for attempt in range(1, max_retries + 1):
        ok = run_docker_exec(
            "ejbca",
            [
                ejbca_bin,
                "roles",
                "addrolemember",
                "--role",
                "Super Administrator Role",
                "--caname",
                "Keycloak",
                "--with",
                "Username",
                "--value",
                kc_user,
            ],
            ignore_errors=True,
        )
        if ok:
            log_info("Role mapping SUCCESSFUL.")
            return True
        log_warn(f"Role mapping attempt {attempt}/{max_retries} failed. Retrying...")
        if attempt < max_retries:
            time.sleep(retry_delay)

    log_err("Failed to map Super Administrator Role after retries.")
    return False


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
        compose_path.write_text(
            render_docker_compose(config, ejbca_http, ejbca_https, kc_port),
            encoding="utf-8",
        )

        # STAGE 1: Keycloak & Postgres
        log_section("STAGE 1: Starting Keycloak & Postgres")
        run_cmd([*compose_cmd, "up", "-d", "keycloak"], env=compose_env)
        wait_for_log_initial("postgres", ["database system is ready to accept connections"], "PostgreSQL Database")
        wait_for_log_initial("keycloak", ["Listening on: http://0.0.0.0:8080", "Running the server"], "Keycloak Service")
        time.sleep(2)

        # STAGE 2: EJBCA & MariaDB
        log_section("STAGE 2: Starting EJBCA & MariaDB")
        run_cmd([*compose_cmd, "up", "-d", "ejbca"], env=compose_env)
        wait_for_log_initial("mariadb", ["ready for connections", "mysqld: ready for connections"], "MariaDB Database")
        wait_for_log_initial(
            "ejbca",
            ["Health check now reports application status", "Deployment of artifact EJBCA"],
            "EJBCA Service",
        )
        log_info("Waiting for EJBCA to fully initialize...")
        wait_for_live_status("ejbca", "EJBCA Health Check", timeout=120)

        # STAGE 3: PKI Config
        log_section("STAGE 3: PKI Config")
        ejbca_bin = config["EJBCA_BIN"]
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
        run_docker_exec(
            "ejbca",
            [ejbca_bin, "cryptotoken", "generatekey", "--token", config["TOKEN_NAME"], "--alias", "signKey", "--keyspec", "ML-DSA-65"],
            ignore_errors=True,
        )
        run_docker_exec(
            "ejbca",
            [ejbca_bin, "cryptotoken", "generatekey", "--token", config["TOKEN_NAME"], "--alias", "defaultKey", "--keyspec", "RSA2048"],
            ignore_errors=True,
        )
        run_docker_exec(
            "ejbca",
            [ejbca_bin, "cryptotoken", "generatekey", "--token", config["TOKEN_NAME"], "--alias", "testKey", "--keyspec", "RSA2048"],
            ignore_errors=True,
        )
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

        # STAGE 4: Keycloak Config
        log_section("STAGE 4: Keycloak Config")
        adm = "/opt/keycloak/bin/kcadm.sh"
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
            [adm, "create", "users", "-r", config["KC_REALM"], "-s", f"username={config['KC_USER']}", "-s", "enabled=true"],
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

        # STAGE 5: SSO Integration
        log_section("STAGE 5: SSO Integration")
        if not configure_ejbca_oauth_and_role(
            ejbca_bin=ejbca_bin,
            kc_issuer_url=config["KC_ISSUER_URL"],
            kc_realm=config["KC_REALM"],
            kc_client=config["KC_CLIENT"],
            kc_user=config["KC_USER"],
        ):
            sys.exit(1)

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
