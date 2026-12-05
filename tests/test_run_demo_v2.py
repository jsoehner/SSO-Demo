"""Unit tests for hardened run_demo_v2.py orchestrator."""

import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run_demo_v2 as demo


class TestSecretsAndConfig(unittest.TestCase):
    def test_defaults_contain_no_secret_keys(self):
        for secret_key in demo.SECRET_ENV_MAP:
            self.assertNotIn(secret_key, demo.DEFAULT_CONFIG)

    def test_load_config_generates_strong_ephemeral_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg1, gen1 = demo.load_config(env_path=Path(tmp) / "missing.env", environ={})
            cfg2, gen2 = demo.load_config(env_path=Path(tmp) / "missing.env", environ={})

            self.assertEqual(set(gen1), set(demo.SECRET_ENV_MAP.values()))
            self.assertEqual(set(gen2), set(demo.SECRET_ENV_MAP.values()))
            for secret_key in demo.SECRET_ENV_MAP:
                self.assertGreaterEqual(len(cfg1[secret_key]), 16)
                self.assertNotEqual(cfg1[secret_key], cfg2[secret_key])

    def test_env_file_and_environ_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "# Comment line\n"
                "EJBCA_ADMIN_PASSWORD='from_file_pass'\n"
                'KEYCLOAK_DB_PASSWORD="db_file_pass"\n'
                "KC_REALM=custom-realm\n",
                encoding="utf-8",
            )
            cfg, generated = demo.load_config(
                env_path=env_file,
                environ={"EJBCA_ADMIN_PASSWORD": "from_env_override"},
            )
            self.assertEqual(cfg["EJBCA_ADMIN_PASS"], "from_env_override")
            self.assertEqual(cfg["KC_DB_PASS"], "db_file_pass")
            self.assertEqual(cfg["KC_REALM"], "custom-realm")
            self.assertNotIn("EJBCA_ADMIN_PASSWORD", generated)
            self.assertNotIn("KEYCLOAK_DB_PASSWORD", generated)

    def test_write_runtime_env_file_enforces_0600_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg, _ = demo.load_config(env_path=Path(tmp) / "none", environ={})
            out_path = Path(tmp) / ".env.runtime"
            demo.write_runtime_env_file(cfg, path=out_path)
            mode = stat.S_IMODE(out_path.stat().st_mode)
            self.assertEqual(mode, 0o600)
            content = out_path.read_text(encoding="utf-8")
            for env_name in demo.SECRET_ENV_MAP.values():
                self.assertIn(f"{env_name}=", content)


class TestDockerComposeHardening(unittest.TestCase):
    def test_render_compose_has_no_plaintext_secrets_and_hardened_controls(self):
        cfg, _ = demo.load_config(
            env_path=Path("/nonexistent"),
            environ={
                "EJBCA_ADMIN_PASSWORD": "SUPER_SECRET_ADMIN_VALUE_1",
                "EJBCADB_PASSWORD": "SUPER_SECRET_DB_VALUE_2",
                "MARIADB_ROOT_PASSWORD": "SUPER_SECRET_ROOT_VALUE_3",
                "KEYCLOAK_ADMIN_PASSWORD": "SUPER_SECRET_KC_ADMIN_4",
                "KEYCLOAK_DB_PASSWORD": "SUPER_SECRET_KC_DB_5",
                "KEYCLOAK_USER_PASSWORD": "SUPER_SECRET_USER_6",
                "EJBCA_TOKEN_PIN": "SUPER_SECRET_PIN_7",
            },
        )
        rendered = demo.render_docker_compose(cfg, ejbca_http=8081, ejbca_https=443, kc_port=8080)

        # Zero plaintext secrets on disk
        for secret_key in demo.SECRET_ENV_MAP:
            self.assertNotIn(cfg[secret_key], rendered)

        # Required interpolation variables present
        self.assertIn("${EJBCA_ADMIN_PASSWORD:?EJBCA_ADMIN_PASSWORD is required}", rendered)
        self.assertIn("${KEYCLOAK_ADMIN_PASSWORD:?KEYCLOAK_ADMIN_PASSWORD is required}", rendered)
        self.assertIn("${MARIADB_ROOT_PASSWORD:?MARIADB_ROOT_PASSWORD is required}", rendered)

        # Hardening controls
        self.assertIn('"127.0.0.1:8081:8080"', rendered)
        self.assertIn('"127.0.0.1:443:8443"', rendered)
        self.assertIn('"127.0.0.1:8080:8080"', rendered)
        self.assertEqual(rendered.count("no-new-privileges:true"), 4)
        self.assertNotIn(":latest", rendered)
        self.assertIn("keyfactor/ejbca-ce:9.6.3", rendered)
        self.assertIn("condition: service_healthy", rendered)


class TestCommandSafetyAndRedaction(unittest.TestCase):
    def test_redact_command_masks_all_secret_patterns(self):
        cmd1 = ["docker", "exec", "ejbca", "/opt/keyfactor/bin/ejbca.sh", "cryptotoken", "create", "--pin", "TopSecretPin"]
        self.assertNotIn("TopSecretPin", demo.redact_command(cmd1))
        self.assertIn("--pin ********", demo.redact_command(cmd1))

        cmd2 = ["docker", "exec", "keycloak", "/opt/keycloak/bin/kcadm.sh", "set-password", "--new-password", "UltraSecret99"]
        self.assertNotIn("UltraSecret99", demo.redact_command(cmd2))
        self.assertIn("--new-password ********", demo.redact_command(cmd2))

        cmd3 = [
            "docker", "exec", "ejbca", "/opt/keyfactor/bin/ejbca.sh",
            "ca", "init", "PQCRootCA", "CN=PQC Root CA", "soft", "TokenSecret123", "ML-DSA-65",
        ]
        self.assertNotIn("TokenSecret123", demo.redact_command(cmd3))
        self.assertIn("soft ******** ML-DSA-65", demo.redact_command(cmd3))

    def test_validate_container_name_rejects_injection(self):
        for valid in ("ejbca", "mariadb", "keycloak", "postgres"):
            self.assertEqual(demo.validate_container_name(valid), valid)

        for invalid in ("ejbca; id", "$(whoami)", "unknown", "../etc", ""):
            with self.assertRaises(ValueError):
                demo.validate_container_name(invalid)

    @patch("run_demo_v2.subprocess.run")
    def test_run_cmd_executes_without_shell(self, mock_run):
        result = demo.run_cmd(["docker", "ps"])
        self.assertTrue(result)
        mock_run.assert_called_once()
        args, kwargs = mock_run.call_args
        self.assertEqual(args[0], ["docker", "ps"])
        self.assertFalse(kwargs.get("shell", False))

    @patch("run_demo_v2.is_port_in_use")
    def test_find_available_port_respects_exclusions(self, mock_in_use):
        mock_in_use.side_effect = lambda port, host="127.0.0.1": port == 8080
        port = demo.find_available_port(8080, exclude_ports=[8081])
        self.assertEqual(port, 8082)


if __name__ == "__main__":
    unittest.main()
