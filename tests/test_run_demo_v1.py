"""Unit tests for hardened run_demo.py (v1 compatibility mode) and update_continue_prompt.py."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run_demo
import update_continue_prompt


class TestRunDemoV1OAuthRoleMapping(unittest.TestCase):
    @patch("run_demo.time.sleep")
    @patch("run_demo.run_docker_exec")
    def test_configure_oauth_and_role_retries_and_succeeds(self, mock_exec, mock_sleep):
        # 1st call: addoauthprovider -> True
        # 2nd call: addrolemember attempt 1 -> False
        # 3rd call: addrolemember attempt 2 -> True
        mock_exec.side_effect = [True, False, True]
        ok = run_demo.configure_ejbca_oauth_and_role(
            ejbca_bin="/opt/keyfactor/bin/ejbca.sh",
            kc_issuer_url="http://localhost:8080/realms/ejbca-realm",
            kc_realm="ejbca-realm",
            kc_client="ejbca-admin",
            kc_user="pkiadmin",
            max_retries=3,
            retry_delay=0.01,
        )
        self.assertTrue(ok)
        self.assertEqual(mock_exec.call_count, 3)
        mock_sleep.assert_called_once()

    @patch("run_demo.time.sleep")
    @patch("run_demo.run_docker_exec")
    def test_configure_oauth_and_role_exhausts_retries(self, mock_exec, mock_sleep):
        mock_exec.side_effect = [True, False, False]
        ok = run_demo.configure_ejbca_oauth_and_role(
            ejbca_bin="/opt/keyfactor/bin/ejbca.sh",
            kc_issuer_url="http://localhost:8080/realms/ejbca-realm",
            kc_realm="ejbca-realm",
            kc_client="ejbca-admin",
            kc_user="pkiadmin",
            max_retries=2,
            retry_delay=0.01,
        )
        self.assertFalse(ok)


class TestUpdateContinuePrompt(unittest.TestCase):
    def test_missing_config_returns_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = update_continue_prompt.update_continue_config(Path(tmp) / "missing.yaml")
            self.assertEqual(rc, 1)

    @patch("update_continue_prompt.subprocess.run")
    def test_uses_private_tempdir_and_creates_backup(self, mock_run):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.yaml"
            cfg.write_text("systemMessage: 'hello'\n", encoding="utf-8")

            rc = update_continue_prompt.update_continue_config(cfg)
            self.assertEqual(rc, 0)

            backups = list(Path(tmp).glob("config.yaml.backup_*"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(mock_run.call_count, 3)

            # Verify no hardcoded /tmp/continue_yaml_venv or /tmp/update_yaml_inner.py was used
            for call in mock_run.call_args_list:
                cmd = call.args[0]
                joined = " ".join(cmd)
                self.assertNotIn("/tmp/continue_yaml_venv", joined)
                self.assertNotIn("/tmp/update_yaml_inner.py", joined)


if __name__ == "__main__":
    unittest.main()
