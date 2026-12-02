#!/usr/bin/env python3
"""Package the exact sources and ARM64 libmpv binary produced by the pinned builder."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import tarfile
from datetime import datetime, timezone
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def git_value(path: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), *args],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    return result.stdout.strip()


def copy_tree(source: Path, destination: Path, *, omit_git: bool = True) -> None:
    def ignore(_directory: str, names: list[str]) -> set[str]:
        ignored = {".git"} if omit_git and ".git" in names else set()
        return ignored

    shutil.copytree(source, destination, dirs_exist_ok=True, symlinks=True, ignore=ignore)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--builder-root", type=Path, required=True)
    parser.add_argument("--build-dir", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--extracted-dll", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--builder-commit", required=True)
    parser.add_argument("--application-source-commit", required=True)
    parser.add_argument("--configure-arguments", required=True)
    args = parser.parse_args()

    builder = args.builder_root.resolve()
    build_dir = args.build_dir.resolve()
    archive = args.archive.resolve()
    dll = args.extracted_dll.resolve()
    output = args.output_dir.resolve()
    actual_builder_commit = git_value(builder, "rev-parse", "HEAD")
    if actual_builder_commit != args.builder_commit:
        raise SystemExit("The checked-out builder does not match its pinned commit.")
    source_cache = builder / "src_packages"
    if not source_cache.is_dir() or not build_dir.is_dir():
        raise SystemExit("The builder source cache or build directory is missing.")
    if not archive.is_file() or not dll.is_file() or dll.name.lower() != "libmpv-2.dll":
        raise SystemExit("The matching libmpv archive or ARM64 DLL is missing.")

    output.mkdir(parents=True, exist_ok=True)
    bundle = output / "corresponding-source"
    if bundle.exists():
        shutil.rmtree(bundle)
    bundle.mkdir()

    recipe = bundle / "mpv-winbuild-cmake"
    recipe.mkdir()
    recipe_tar = output / "builder-source.tar"
    subprocess.run(
        ["git", "-C", str(builder), "archive", "--format=tar",
         "--output", str(recipe_tar), args.builder_commit],
        check=True,
    )
    subprocess.run(["tar", "-xf", str(recipe_tar), "-C", str(recipe)], check=True)
    recipe_tar.unlink()
    cache_copy = bundle / "src_packages"
    copy_tree(source_cache, cache_copy)

    package_sources = bundle / "build-sources"
    package_sources.mkdir()
    source_dirs = sorted(
        path for path in (build_dir / "packages").rglob("*")
        if path.is_dir() and (path.name.endswith("-src") or path.name == "src")
    )
    for source in source_dirs:
        if source.name == "src" and not source.parent.name.endswith("-prefix"):
            continue
        relative = source.relative_to(build_dir / "packages")
        target = package_sources / relative
        copy_tree(source, target)

    build_metadata = bundle / "build-metadata"
    build_metadata.mkdir()
    builder_diff = subprocess.run(
        ["git", "-C", str(builder), "diff", "--binary", "HEAD"],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ).stdout
    (build_metadata / "builder-working-tree.patch").write_bytes(builder_diff)
    for name in ("CMakeCache.txt", "build.ninja", "install_manifest.txt"):
        source = build_dir / name
        if source.is_file():
            shutil.copy2(source, build_metadata / name)
    for source in build_dir.rglob("*"):
        if not source.is_file():
            continue
        if source.name.lower().endswith(".log") or source.as_posix().endswith("/ffbuild/config.log"):
            relative = source.relative_to(build_dir)
            target = build_metadata / "logs" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)

    repos: list[dict[str, object]] = []
    for repo_dir in sorted(path for path in source_cache.iterdir() if path.is_dir()):
        if not (repo_dir / ".git").exists():
            continue
        remote = git_value(repo_dir, "remote", "get-url", "origin")
        revision = git_value(repo_dir, "rev-parse", "HEAD")
        status = git_value(repo_dir, "status", "--porcelain")
        diff = subprocess.run(
            ["git", "-C", str(repo_dir), "diff", "--binary", "HEAD"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ).stdout
        repos.append({
            "name": repo_dir.name,
            "origin": remote,
            "revision": revision,
            "workingTreeClean": not bool(status),
            "workingTreeDiffSha256": hashlib.sha256(diff).hexdigest(),
        })
    names = {str(item["name"]).lower() for item in repos}
    if "mpv" not in names or "ffmpeg" not in names:
        raise SystemExit("Resolved mpv and FFmpeg source checkouts were not captured.")

    licenses: list[dict[str, str]] = []
    for path in bundle.rglob("*"):
        if path.is_file() and any(
            token in path.name.lower() for token in ("license", "copying", "copyright", "notice", "patent")
        ):
            licenses.append({
                "path": path.relative_to(bundle).as_posix(),
                "sha256": sha256(path),
            })

    manifest = {
        "schema": "nuvio-arm64-corresponding-source-v1",
        "createdUtc": datetime.now(timezone.utc).isoformat(),
        "architecture": "arm64",
        "builder": {
            "repository": "https://github.com/shinchiro/mpv-winbuild-cmake",
            "commit": args.builder_commit,
            "workingTreeClean": not bool(builder_diff),
            "workingTreeDiffSha256": hashlib.sha256(builder_diff).hexdigest(),
            "workingTreePatch": "build-metadata/builder-working-tree.patch",
            "configureArguments": args.configure_arguments,
            "buildCommands": [
                "ninja -C build_aarch64 download || true",
                "download the pinned-recipe toolchain sources",
                "ninja -C build_x86_64 llvm-download rustup-download",
                "ninja -C build_x86_64 llvm",
                "ninja -C build_x86_64 rustup",
                "ninja -C build_x86_64 cargo-clean",
                "ninja -C build_aarch64 llvm-clang",
                "ninja -C build_aarch64 mpv",
                "ninja -C build_aarch64 mpv-packaging",
            ],
        },
        "applicationSourceCommit": args.application_source_commit,
        "resolvedSourceRepositories": repos,
        "licenseFiles": licenses,
        "sourceTreeDirectories": [
            path.relative_to(bundle).as_posix() for path in [recipe, cache_copy, package_sources]
        ],
        "binary": {"name": "libmpv-2.dll", "sha256": sha256(dll)},
        "builderArchive": {"name": archive.name, "sha256": sha256(archive)},
    }
    (bundle / "SOURCE-MANIFEST.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    media_notices = output / "notices" / "media"
    media_notices.mkdir(parents=True, exist_ok=True)
    for entry in licenses:
        source = bundle / entry["path"]
        target = media_notices / entry["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    (media_notices / "LICENSE-INDEX.json").write_text(
        json.dumps(licenses, indent=2) + "\n", encoding="utf-8"
    )

    (bundle / "BUILD-INSTRUCTIONS.md").write_text(
        "# Corresponding source for the ARM64 libmpv build\n\n"
        "This bundle accompanies the exact libmpv-2.dll whose SHA-256 is recorded "
        "in SOURCE-MANIFEST.json. It contains the pinned build recipe, resolved "
        "source checkouts, extracted package source trees, build configuration, "
        "patches, and available build logs. The manifest records repository URLs, "
        "commit IDs, working-tree patch hashes, binary hash, and the packaged "
        "archive hash.\n\n"
        "Build using the recorded configure arguments and commands in the "
        "Arch Linux build container shown in the workflow run. The source trees "
        "are included as working files so generated or locally patched source "
        "is retained along with the pristine repository snapshots. Apply "
        "build-metadata/builder-working-tree.patch to the pinned builder checkout "
        "before rebuilding; its SHA-256 is recorded in SOURCE-MANIFEST.json.\n",
        encoding="utf-8",
    )

    sums = []
    for path in sorted(p for p in bundle.rglob("*") if p.is_file()):
        sums.append(f"{sha256(path)}  {path.relative_to(bundle).as_posix()}")
    (bundle / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")

    dll_out = output / "runtime" / "libmpv-2.dll"
    dll_out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(dll, dll_out)
    archive_out = output / archive.name
    shutil.copy2(archive, archive_out)

    source_tar = output / "CORRESPONDING-SOURCE.tar.zst"
    subprocess.run(
        ["tar", "--zstd", "--sort=name", "--mtime=UTC 1970-01-01",
         "--owner=0", "--group=0", "--numeric-owner", "-cf",
         str(source_tar), "-C", str(output), "corresponding-source"],
        check=True,
    )

    result = dict(manifest)
    result["correspondingSource"] = {
        "name": source_tar.name,
        "sha256": sha256(source_tar),
        "format": "tar.zst",
    }
    result["runtimeDll"] = {
        "path": "runtime/libmpv-2.dll",
        "sha256": sha256(dll_out),
    }
    result["licenseNotices"] = {
        "path": "notices/media/LICENSE-INDEX.json",
        "sha256": sha256(media_notices / "LICENSE-INDEX.json"),
        "fileCount": len(licenses),
    }
    (output / "provenance.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({
        "runtimeDll": str(dll_out),
        "sourceBundle": str(source_tar),
        "provenance": str(output / "provenance.json"),
        "binarySha256": sha256(dll_out),
        "sourceSha256": sha256(source_tar),
        "sourceRepositories": len(repos),
    }, indent=2))


if __name__ == "__main__":
    main()
