"""The server release env must select exactly one valid version per application."""

import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/release_images.py"


class ReleaseVersion(unittest.TestCase):
    def read(self, content: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "release.toml"
            path.write_text(content)
            return subprocess.run(
                ["python3", str(SCRIPT), str(path)],
                text=True,
                capture_output=True,
                timeout=5,
            )

    def test_independent_image_versions_are_preserved(self):
        result = self.read("[images]\nbackend='1.0.0'\nai='1.0.1'\nweb='sha-" + "a" * 40 + "'\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            "AI_IMAGE_TAG=1.0.1", "BACKEND_IMAGE_TAG=1.0.0", "WEB_IMAGE_TAG=sha-" + "a" * 40,
        ])

    def test_missing_duplicate_unknown_or_invalid_pin_fails(self):
        valid = "[images]\nbackend='1.0.0'\nai='1.0.1'\nweb='1.0.0'\n"
        for content in (
            valid.replace("ai='1.0.1'\n", ""),
            valid.replace("ai='1.0.1'", "ai='latest'") ,
            valid.replace("ai='1.0.1'", "ai='1.0.1;echo bad'") ,
        ):
            with self.subTest(content=content):
                self.assertNotEqual(self.read(content).returncode, 0)

    def test_release_env_example_is_valid(self):
        result = subprocess.run(
            ["python3", str(SCRIPT), "release.toml"],
            cwd=ROOT, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_set_updates_only_requested_service_and_is_idempotent(self):
        initial = "# Comment kept\n[images]\nbackend = \"1.0.2\"\nai = \"1.0.6\"\nweb = \"1.0.2\"\n"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "release.toml"
            path.write_text(initial)

            first = subprocess.run(
                ["python3", str(SCRIPT), str(path), "--set", "ai", "1.0.7"],
                text=True, capture_output=True, timeout=5,
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(first.stdout.strip(), "changed=true")
            updated = path.read_text()
            self.assertEqual(
                updated,
                "# Comment kept\n[images]\nbackend = \"1.0.2\"\nai = \"1.0.7\"\nweb = \"1.0.2\"\n",
            )

            second = subprocess.run(
                ["python3", str(SCRIPT), str(path), "--set", "ai", "1.0.7"],
                text=True, capture_output=True, timeout=5,
            )
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual(second.stdout.strip(), "changed=false")

    def test_set_rejects_invalid_service_or_tag_without_modifying_file(self):
        initial = "[images]\nbackend = \"1.0.2\"\nai = \"1.0.6\"\nweb = \"1.0.2\"\n"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "release.toml"
            path.write_text(initial)
            for service, tag in (("unknown", "1.0.7"), ("ai", "latest"), ("web", "v1.0.3")):
                with self.subTest(service=service, tag=tag):
                    result = subprocess.run(
                        ["python3", str(SCRIPT), str(path), "--set", service, tag],
                        text=True, capture_output=True, timeout=5,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(path.read_text(), initial)


if __name__ == "__main__":
    unittest.main()
