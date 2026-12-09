"""Prune only managed assets after a complete release upload; dry-run by default."""

import argparse
import json
import os
import subprocess

PLATFORMS = {
    "linux_amd64",
    "linux_arm64",
    "macos_arm64",
    "macos_intel",
    "windows_amd64",
}


def api(path, method="GET"):
    raw = subprocess.check_output(["gh", "api", "--method", method, path], text=True)
    return json.loads(raw) if raw.strip() else None


def pages(path, key=None):
    result = []
    page = 1
    while True:
        data = api(f"{path}?per_page=100&page={page}")
        items = data[key] if key else data
        result.extend(items)
        if len(items) < 100:
            return result
        page += 1


def managed_assets(release):
    # Restrict deletion to the exact naming convention used by this workflow.
    tag = release["tag_name"]
    suffixes = tuple(
        f"_{p}_{tag}{ext}" for p in PLATFORMS for ext in (".zip", ".dmg", "_cli.zip")
    )
    return [a for a in release["assets"] if a["name"].endswith(suffixes)]


def plan(releases, artifacts, manifest, tag, run_id, run_created):
    current = next(r for r in releases if r["tag_name"] == tag)
    files = manifest["files"]
    if manifest["version"] != tag or set(files) != PLATFORMS:
        raise ValueError(
            "Incomplete or mismatched release manifest; no cleanup permitted"
        )
    uploaded = {a["name"]: a for a in current["assets"]}
    if "version-info.json" not in uploaded:
        raise ValueError("Remote version manifest is missing")
    for entry in files.values():
        for asset in entry.get("assets", [entry]):
            remote = uploaded.get(asset["name"])
            if (
                not remote
                or remote.get("state") != "uploaded"
                or remote["size"] != asset["size"]
            ):
                raise ValueError(
                    "Missing, incomplete or wrong-size installer; no cleanup permitted"
                )
    # Keep current plus the immediately preceding managed release. Never touch newer releases.
    older = sorted(
        (
            r
            for r in releases
            if r["id"] != current["id"]
            and r["created_at"] < current["created_at"]
            and managed_assets(r)
        ),
        key=lambda r: r["created_at"],
        reverse=True,
    )
    asset_ids = [a["id"] for r in older[1:] for a in managed_assets(r)]
    artifact_ids = [
        a["id"]
        for a in artifacts
        if a["name"].startswith("release-manifest-")
        and str(a.get("workflow_run", {}).get("id")) != str(run_id)
        and a["created_at"] < run_created
    ]
    return asset_ids, artifact_ids


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    repo = os.environ["GITHUB_REPOSITORY"]
    tag = os.environ["DRAFT_TAG"]
    run_id = os.environ["GITHUB_RUN_ID"]
    base = f"repos/{repo}"
    releases = pages(f"{base}/releases")
    # Release responses may truncate assets; always fetch the full asset lists.
    for release in releases:
        release["assets"] = pages(f"{base}/releases/{release['id']}/assets")
    manifest = json.loads(
        subprocess.check_output(
            [
                "gh",
                "release",
                "download",
                tag,
                "--repo",
                repo,
                "--pattern",
                "version-info.json",
                "--output",
                "-",
            ],
            text=True,
        )
    )
    run = api(f"{base}/actions/runs/{run_id}")
    assets, artifacts = plan(
        releases,
        pages(f"{base}/actions/artifacts", "artifacts"),
        manifest,
        tag,
        run_id,
        run["created_at"],
    )
    print(
        f"Old installer assets: {len(assets)}; old manifest artifacts: {len(artifacts)}"
    )
    for kind, ids in [("releases/assets", assets), ("actions/artifacts", artifacts)]:
        for item in ids:
            print(f"{'Deleting' if args.apply else 'Would delete'} {kind}/{item}")
            if args.apply:
                api(f"{base}/{kind}/{item}", "DELETE")


if __name__ == "__main__":
    main()
