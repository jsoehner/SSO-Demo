"""Static security governance and regression tests for SSO-Demo."""

import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestSecurityPostureRegressions(unittest.TestCase):
    def test_no_shell_true_or_os_system_in_orchestrators(self):
        for rel_path in ("run_demo.py", "run_demo_v2.py", "update_continue_prompt.py"):
            source = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
            self.assertNotIn("shell=True", source, f"shell=True found in {rel_path}")
            self.assertNotIn("os.system(", source, f"os.system() found in {rel_path}")

    def test_no_hardcoded_tmp_paths_in_update_continue_prompt(self):
        source = (REPO_ROOT / "update_continue_prompt.py").read_text(encoding="utf-8")
        self.assertNotIn('"/tmp/', source)
        self.assertNotIn("'/tmp/", source)

    def test_dependabot_has_7_day_cooldown(self):
        content = (REPO_ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
        self.assertIn("cooldown:", content)
        self.assertIn("default-days: 7", content)

    def test_security_governance_workflow_hardened(self):
        wf = (REPO_ROOT / ".github" / "workflows" / "security-governance.yml").read_text(encoding="utf-8")
        self.assertIn("persist-credentials: false", wf)
        self.assertIn("permissions:", wf)
        self.assertIn("bandit", wf)
        self.assertIn("unittest", wf)

    def test_bom_script_uses_argv_not_string_interpolation(self):
        script = (REPO_ROOT / "scripts" / "test_boms.sh").read_text(encoding="utf-8")
        self.assertIn("sys.argv[1]", script)
        self.assertNotIn('with open("\'"$CBOM_FILE"\'")', script)

    def test_gitignore_protects_env_and_key_material(self):
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        for pattern in (".env", "!.env.example", "*.pem", "*.key", "*.p12"):
            self.assertIn(pattern, gitignore)

    def test_repo_governance_dx_and_commit_lint_present(self):
        self.assertTrue((REPO_ROOT / "CONTRIBUTING.md").is_file())
        self.assertTrue((REPO_ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md").is_file())
        commit_lint = (REPO_ROOT / ".github" / "workflows" / "commit-lint.yml").read_text(encoding="utf-8")
        self.assertIn("persist-credentials: false", commit_lint)
        self.assertIn("permissions:", commit_lint)
        self.assertIn("wagoid/commitlint-github-action@", commit_lint)

    def test_architecture_documentation_and_illustration_present(self):
        self.assertTrue((REPO_ROOT / "docs" / "ARCHITECTURE.md").is_file())
        self.assertTrue((REPO_ROOT / "docs" / "images" / "sso-demo-architecture.png").is_file())
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("docs/images/sso-demo-architecture.png", readme)
        self.assertIn("docs/ARCHITECTURE.md", readme)


if __name__ == "__main__":
    unittest.main()
