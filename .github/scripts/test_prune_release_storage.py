import copy
import unittest
from prune_release_storage import PLATFORMS, plan


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.manifest = {
            "version": "v3",
            "files": {p: {"name": f"app_{p}_v3.zip", "size": 10} for p in PLATFORMS},
        }
        self.releases = [
            {
                "id": 3,
                "tag_name": "v3",
                "created_at": "2026-12-03",
                "assets": [
                    {"id": 30 + i, "name": e["name"], "size": 10, "state": "uploaded"}
                    for i, e in enumerate(self.manifest["files"].values())
                ]
                + [{"id": 39, "name": "version-info.json"}],
            }
        ]
        for i in (1, 2, 4):
            self.releases.append(
                {
                    "id": i,
                    "tag_name": f"v{i}",
                    "created_at": f"2026-12-0{i}",
                    "assets": [
                        {"id": i, "name": f"app_linux_amd64_v{i}.zip"},
                        {"id": i + 10, "name": "user-document.zip"},
                    ],
                }
            )
        self.artifacts = [
            {"id": i, "name": name, "created_at": date, "workflow_run": {"id": run}}
            for i, name, date, run in [
                (1, "release-manifest-linux_amd64", "2026-12-01", 1),
                (2, "test-results", "2026-12-01", 1),
                (3, "release-manifest-linux_arm64", "2026-12-03", 3),
                (4, "release-manifest-linux_amd64", "2026-12-04", 4),
            ]
        ]

    def run_plan(self):
        return plan(
            self.releases, self.artifacts, self.manifest, "v3", "3", "2026-12-03"
        )

    def test_keep_current_previous_newer_and_unrelated_files(self):
        self.assertEqual(self.run_plan(), ([1], [1]))

    def test_missing_platform_blocks_everything(self):
        self.manifest["files"].pop("macos_arm64")
        with self.assertRaises(ValueError):
            self.run_plan()

    def test_failed_upload_blocks_everything(self):
        self.releases[0]["assets"][0]["state"] = "new"
        with self.assertRaises(ValueError):
            self.run_plan()

    def test_wrong_size_blocks_everything(self):
        self.releases[0]["assets"][0]["size"] = 1
        with self.assertRaises(ValueError):
            self.run_plan()

    def test_missing_extra_cli_blocks_everything(self):
        entry = self.manifest["files"]["macos_intel"]
        entry["assets"] = [copy.copy(entry), {"name": "missing_cli.zip", "size": 10}]
        with self.assertRaises(ValueError):
            self.run_plan()

    def test_missing_remote_manifest_blocks_everything(self):
        self.releases[0]["assets"].pop()
        with self.assertRaises(ValueError):
            self.run_plan()

    def test_only_one_version_deletes_no_installers(self):
        self.releases = self.releases[:1]
        self.assertEqual(self.run_plan()[0], [])


if __name__ == "__main__":
    unittest.main()
