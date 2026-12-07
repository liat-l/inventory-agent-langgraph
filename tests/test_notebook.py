"""Notebook synchronization and isolated repository-backed application tests."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def run_inline_notebook(*phases):
    with tempfile.TemporaryDirectory() as temporary:
        local_notebook = Path(temporary) / "inventory_agent.ipynb"
        shutil.copyfile(ROOT / "inventory_agent.ipynb", local_notebook)
        for phase in phases:
            result = subprocess.run(
                [sys.executable, "-I", str(ROOT / "tests" / "inline_notebook_runner.py"),
                 str(local_notebook), phase],
                cwd=ROOT, capture_output=True, text=True, timeout=45, encoding="utf-8",
            )
            if result.returncode:
                raise AssertionError(result.stdout + result.stderr)


class NotebookTests(unittest.TestCase):
    def test_generated_notebook_is_valid_and_current(self):
        subprocess.run([sys.executable, str(ROOT / "scripts" / "build_notebook.py"), "--check"],
                       cwd=ROOT, check=True, timeout=30)

    def test_inline_graph_with_scripted_model(self):
        run_inline_notebook("offline")

    def test_setup_only_installs_pins_on_supported_python_versions(self):
        notebook = json.loads((ROOT / "inventory_agent.ipynb").read_text(encoding="utf-8"))
        setup = next(cell for cell in notebook["cells"] if "setup" in cell["metadata"]["tags"])
        source = "".join(setup["source"])
        pins = [
            line.strip()
            for line in (ROOT / "requirements-lock.txt").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")
        ]
        for version in ((3, 11), (3, 12), (3, 13), (3, 14)):
            with self.subTest(version=version), patch.object(sys, "version_info", version), \
                    patch.object(subprocess, "run") as install:
                if version in ((3, 12), (3, 13)):
                    exec(source, {})
                    install.assert_called_once_with(
                        [sys.executable, "-m", "pip", "install", "--quiet", *pins], check=True,
                    )
                else:
                    with self.assertRaisesRegex(RuntimeError, r"Use a Python 3\.12 or 3\.13 runtime"):
                        exec(source, {})
                    install.assert_not_called()
