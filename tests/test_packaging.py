"""Build from a clean source copy: the installed wheel must serve its own WebUI."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(importlib.util.find_spec("build"), "Install build to verify wheel contents")
class PackagingTests(unittest.TestCase):
    def test_installed_wheel_serves_all_assets_without_source_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            for name in ("pyproject.toml", "requirements.txt", "README.md"):
                shutil.copy2(ROOT / name, source / name)
            shutil.copytree(ROOT / "a2ac", source / "a2ac", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            result = subprocess.run(
                [sys.executable, "-m", "build", "--wheel", "--no-isolation", "--outdir", str(root / "dist"), str(source)],
                capture_output=True, text=True, encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"}, timeout=90,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            wheel = next((root / "dist").glob("*.whl"))
            with zipfile.ZipFile(wheel) as archive:
                members = archive.namelist()
                for name in ("index.html", "app.css", "app.js"):
                    self.assertIn("a2ac/web/" + name, members, "WebUI asset missing from distribution")
                for name in members:
                    self.assertTrue(name.startswith("a2ac/") or ".dist-info/" in name, name)
                    self.assertNotIn("__pycache__", name)
                archive.extractall(root / "installed")
            script = (
                "import sys, threading, urllib.request; sys.path.insert(0, sys.argv[1]); "
                "from a2ac.webui import create_server; s=create_server(port=0); "
                "t=threading.Thread(target=s.serve_forever, daemon=True); t.start(); "
                "base=f'http://127.0.0.1:{s.server_port}'; "
                "responses=[urllib.request.urlopen(base+p) for p in ('/', '/assets/app.css', '/assets/app.js')]; "
                "assert all(r.status==200 and r.read() for r in responses); "
                "[r.close() for r in responses]; s.shutdown(); s.server_close(); print('installed assets OK')"
            )
            smoke = subprocess.run([sys.executable, "-I", "-c", script, str(root / "installed")], cwd=root,
                                   capture_output=True, text=True, timeout=20)
            self.assertEqual(smoke.returncode, 0, smoke.stderr)
            self.assertIn("installed assets OK", smoke.stdout)


if __name__ == "__main__":
    unittest.main()
