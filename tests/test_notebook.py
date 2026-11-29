"""Notebook synchronization and isolated inline application tests."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def run_inline_notebook(*phases):
    with tempfile.TemporaryDirectory() as temporary:
        local_notebook = Path(temporary) / "inventory_agent.ipynb"
        shutil.copyfile(ROOT / "inventory_agent.ipynb", local_notebook)
        for phase in phases:
            result = subprocess.run(
                [sys.executable, "-I", str(ROOT / "tests" / "inline_notebook_runner.py"),
                 str(local_notebook), phase],
                cwd=temporary, capture_output=True, text=True, timeout=45, encoding="utf-8",
            )
            if result.returncode:
                raise AssertionError(result.stdout + result.stderr)


class NotebookTests(unittest.TestCase):
    def test_generated_notebook_is_valid_and_current(self):
        subprocess.run([sys.executable, str(ROOT / "scripts" / "build_notebook.py"), "--check"],
                       cwd=ROOT, check=True, timeout=30)

    def test_inline_graph_with_scripted_model(self):
        run_inline_notebook("offline")
