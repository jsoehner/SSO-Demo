#!/usr/bin/env python3
"""Safely update ~/.continue/config.yaml using an isolated private temporary directory."""

import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Optional

INNER_SCRIPT = """import os
import sys
from ruamel.yaml import YAML

config_path = sys.argv[1]

yaml = YAML()
yaml.preserve_quotes = True

with open(config_path, 'r', encoding='utf-8') as f:
    config = yaml.load(f) or {}

prompt_addition = (
    "\\n\\nCRITICAL DIRECTIVE FOR FILE EDITS:\\n"
    "Never use find-and-replace or diff-based tools for modifying files. "
    "When asked to edit, refactor, or update code, you MUST output the completely rewritten, "
    "full file from the very first line to the very last line in a single code block. "
    "Do not use placeholders, do not truncate, and do not skip any sections."
)

current_message = config.get("systemMessage", "")

if "CRITICAL DIRECTIVE FOR FILE EDITS" in current_message:
    print("The directive is already present in your systemMessage. No changes made.")
else:
    config["systemMessage"] = current_message + prompt_addition
    with open(config_path, 'w', encoding='utf-8') as f:
        yaml.dump(config, f)
    print("Successfully updated systemMessage in Continue config.")
"""


def update_continue_config(config_path: Optional[Path] = None) -> int:
    """Back up and update Continue YAML config inside a secure temporary workspace."""
    target_path = Path(config_path) if config_path else Path(os.path.expanduser("~/.continue/config.yaml"))

    print("============================================================")
    print("Updating Continue YAML Configuration")
    print("============================================================")

    if not target_path.exists():
        print(f"Error: Could not find Continue config at {target_path}", file=sys.stderr)
        return 1

    backup_path = target_path.with_name(
        f"{target_path.name}.backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    )
    shutil.copy2(target_path, backup_path)
    print(f"Backed up current config to: {backup_path}")

    with tempfile.TemporaryDirectory(prefix="continue_yaml_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        venv_dir = tmp_path / "venv"
        script_path = tmp_path / "update_yaml_inner.py"

        print("Setting up isolated environment for safe YAML editing...")
        subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True)

        bin_dir = "Scripts" if os.name == "nt" else "bin"
        pip_path = venv_dir / bin_dir / "pip"
        python_venv_path = venv_dir / bin_dir / "python"

        subprocess.run([str(pip_path), "install", "--quiet", "ruamel.yaml"], check=True)

        script_path.write_text(INNER_SCRIPT, encoding="utf-8")
        subprocess.run([str(python_venv_path), str(script_path), str(target_path)], check=True)

    print("\nImportant: Restart VSCode or use the 'Developer: Reload Window' command to apply changes.")
    return 0


def main() -> None:
    sys.exit(update_continue_config())


if __name__ == "__main__":
    main()
