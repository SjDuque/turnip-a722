#!/usr/bin/env python3
"""Builds the markdown body for a GitHub release from what turnip_builder.sh wrote.

Reads build metadata and patch logs from OUT_DIR, looks up upstream Freedreno
commits since the previous release, and lists every archive in OUT_DIR with its
SHA-256 checksum. Fails if OUT_DIR/build-info.env is missing; missing GitHub API
data or empty logs omit their section quietly.
"""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent
OUT_DIR = Path(os.environ.get("OUT_DIR", ROOT / "out"))
PATCH_DIR = Path(os.environ.get("PATCH_DIR", ROOT / "patches"))

MESA_WEB = "https://gitlab.freedesktop.org/mesa/mesa"
MAX_UPSTREAM_COMMITS = 60


def read_env_file(path):
    """Parse KEY=VALUE lines; skip empty lines and comments."""
    out = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k] = v
    return out


def read_patch_log(variant):
    """Return [(patch_name, status), ...] from OUT_DIR/patches-<variant>.txt."""
    path = OUT_DIR / f"patches-{variant}.txt"
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        if "\t" in line:
            name, status = line.split("\t", 1)
            out.append((name, status))
    return out


def patch_description(path):
    """First non-empty line of a patch's docblock or Subject header."""
    if not path.exists():
        return None
    text = path.read_text(errors="replace")
    if path.suffix in (".patch", ".diff"):
        for line in text.splitlines():
            if line.startswith("Subject:"):
                subj = line[len("Subject:"):].strip()
                return re.sub(r"^\[PATCH[^\]]*\]\s*", "", subj)
        return None
    if path.suffix == ".py":
        m = re.match(r'(?:#![^\n]*\n|#[^\n]*\n|\s)*("""|\'\'\')(.+?)\1', text, re.S)
        if m:
            for line in m.group(2).splitlines():
                line = line.strip()
                if line:
                    return line
        return None
    if path.suffix == ".sh":
        for line in text.splitlines():
            if line.startswith("#!"):
                continue
            if line.startswith("#"):
                s = line.lstrip("#").strip()
                if s:
                    return s
                continue
            break
    return None


def variant_description(variant):
    """Optional one-line note in patches/variants/<name>/DESCRIPTION."""
    p = PATCH_DIR / "variants" / variant / "DESCRIPTION"
    if not p.exists():
        return None
    return " ".join(p.read_text().splitlines()).strip() or None


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def previous_release(current_version):
    """Latest published release whose tag differs from current_version."""
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        return None
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/releases?per_page=10",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "release_notes"},
    )
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            releases = json.load(r)
    except (urllib.error.URLError, json.JSONDecodeError):
        return None
    for rel in releases:
        if not rel.get("draft") and rel.get("tag_name") not in (current_version, f"v{current_version}", f"mesa-{current_version}"):
            return rel
    return None


def mesa_commit_from_body(body):
    m = re.search(r"mesa/-/commit/([0-9a-f]{7,40})", body or "")
    return m.group(1) if m else None


def upstream_commits(prev_rel, to_commit, mesa_ref, mesa_repo):
    """Commits touching src/freedreno between the previous release and this build."""
    if not prev_rel:
        return None
    from_sha = mesa_commit_from_body(prev_rel.get("body"))
    if not from_sha:
        return None
    tmp = OUT_DIR / "_mesa_log"
    subprocess.run(["rm", "-rf", str(tmp)], check=False)
    res = subprocess.run(
        ["git", "clone", "--filter=blob:none", "--no-checkout", "--branch", mesa_ref, mesa_repo, str(tmp)],
        capture_output=True, text=True, check=False,
    )
    if res.returncode != 0:
        return None
    res = subprocess.run(
        ["git", "-C", str(tmp), "log", "--format=%H\t%s", f"{from_sha}..{to_commit}", "--", "src/freedreno"],
        capture_output=True, text=True, check=False,
    )
    subprocess.run(["rm", "-rf", str(tmp)], check=False)
    if res.returncode != 0:
        return None
    commits = [line.split("\t", 1) for line in res.stdout.splitlines() if "\t" in line]
    return prev_rel, commits


A7XX_RE = re.compile(r"\ba7(xx|\d\d)\b", re.I)


def group_commits(commits):
    groups = {"A7xx": [], "Turnip (tu)": [], "Compiler (ir3)": [], "Other": []}
    for sha, subject in commits:
        prefix = subject.split(":", 1)[0].strip().lower() if ":" in subject else ""
        if A7XX_RE.search(subject):
            key = "A7xx"
        elif re.match(r"(tu|turnip)\b", prefix):
            key = "Turnip (tu)"
        elif re.match(r"ir3\b", prefix):
            key = "Compiler (ir3)"
        else:
            key = "Other"
        groups[key].append((sha, subject))
    return [(title, group) for title, group in groups.items() if group]


def escape(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def main():
    info_path = OUT_DIR / "build-info.env"
    if not info_path.exists():
        sys.exit(f"{info_path} not found, run turnip_builder.sh first")
    info = read_env_file(info_path)

    version = info["BUILD_VERSION"]
    mesa_commit = info["MESA_COMMIT"]
    android = read_env_file(OUT_DIR / "android-info.env") if (OUT_DIR / "android-info.env").exists() else {}
    linux = read_env_file(OUT_DIR / "linux-info.env") if (OUT_DIR / "linux-info.env").exists() else {}
    ndk = android.get("NDK_VERSION", "").replace("android-ndk-", "")

    files = list(OUT_DIR.glob("*.zip")) + list(OUT_DIR.glob("*.tar.zst"))
    kind_of = {}
    for f in files:
        if f.name.endswith("-linux-aarch64.tar.zst"):
            target = "linux"
            stem_no_ext = f.name[:-len("-linux-aarch64.tar.zst")]
            rest = stem_no_ext.rsplit(version, 1)[-1].lstrip("-")
        else:
            target = "android"
            rest = f.stem.rsplit(version, 1)[-1].lstrip("-")
        kind_of[f] = (rest or "base", target)

    files.sort(key=lambda f: (kind_of[f][1] != "android", kind_of[f][0] != "base", f.name))
    variants = list(dict.fromkeys(kind_of[f][0] for f in files))

    lines = []
    add = lines.append

    add("> Automated Turnip Adreno 722 (`0x43020100`) build from upstream Mesa.")
    add("> Not officially supported - do **not** report issues to Mesa upstream.")
    add("")
    add("---")
    add("")

    add(f"## Changes in {version}")
    changes = [c.strip() for c in os.environ.get("CHANGES", "").split(";") if c.strip()]
    for c in changes:
        add(f"- {c}")
    notes_file = ROOT / "release_notes" / f"v{version}.md"
    if notes_file.exists():
        add(notes_file.read_text().strip())
    if not changes and not notes_file.exists():
        add(f"- Built from upstream Mesa `{info.get('MESA_REF', 'main')}` ({info['MESA_VERSION']})")
    add("")

    add("## Build Info")
    add("| | |")
    add("|---|---|")
    add(f"| Mesa | {info['MESA_VERSION']} |")
    add(f"| Mesa commit | [`{mesa_commit[:12]}`]({MESA_WEB}/-/commit/{mesa_commit}) ({info['MESA_COMMIT_DATE']}) |")
    add(f"| Vulkan | {info['VULKAN_VERSION']} |")
    if ndk:
        add(f"| Android NDK | {ndk} |")
    if linux:
        add(f"| Linux build host | {linux.get('LINUX_BUILD_HOST', '')} |")
    add(f"| Build date | {datetime.now(timezone.utc).strftime('%Y-%m-%d')} |")
    add("")

    base = [n for n, s in read_patch_log("base") if s == "applied"]
    extras = {v: [n for n, s in read_patch_log(v) if s == "applied" and n not in base]
              for v in variants if v != "base"}
    linux_only = list(dict.fromkeys(
        n for v in variants for n, s in read_patch_log(f"linux-{v}") if s == "applied"))
    if base or any(extras.values()) or linux_only:
        add("## Applied Patches")
    if not base and (any(extras.values()) or linux_only):
        add("None in the standard build.")
    for name in base:
        desc = patch_description(PATCH_DIR / name)
        add(f"- `{name}`" + (f" - {desc}" if desc else ""))
    for variant, extra in extras.items():
        if not extra:
            continue
        add("")
        add(f"Only in the `{variant}` variant:")
        for name in extra:
            desc = patch_description(PATCH_DIR / name)
            add(f"- `{Path(name).name}`" + (f" - {desc}" if desc else ""))
    if linux_only:
        add("")
        add("Only in the Linux build:")
        for name in linux_only:
            desc = patch_description(PATCH_DIR / name)
            add(f"- `{Path(name).name}`" + (f" - {desc}" if desc else ""))
    if base or any(extras.values()) or linux_only:
        add("")

    result = upstream_commits(previous_release(version), mesa_commit, info.get("MESA_REF", "main"),
                              info.get("MESA_REPO", MESA_WEB))
    if result:
        prev, commits = result
        prev_name = prev.get("tag_name", "previous release")
        add(f"## Upstream Freedreno Changes Since {prev_name}")
        if not commits:
            add("No new commits under `src/freedreno`.")
        else:
            add(f"{len(commits)} commits under `src/freedreno`, grouped by commit title.")
            add("")
            for title, group in group_commits(commits):
                add("<details>")
                add(f"<summary>{title} ({len(group)})</summary>")
                add("")
                for sha, subject in group[:MAX_UPSTREAM_COMMITS]:
                    add(f"- [`{sha[:10]}`]({MESA_WEB}/-/commit/{sha}) {escape(subject)}")
                if len(group) > MAX_UPSTREAM_COMMITS:
                    add(f"- ... and {len(group) - MAX_UPSTREAM_COMMITS} more")
                add("")
                add("</details>")
                add("")
        add("")

    add("## GPU Target")
    add("Targets **Qualcomm Adreno 722** (`chip_id 0x43020100`, 1 MiB GMEM, `num_ccu=2`, `tile_align_h=16`, `highest_bank_bit=15`, `cs_shared_mem_size=32 KiB`).")
    add("")
    add("## Files")
    for f in files:
        variant, target = kind_of[f]
        if variant == "base":
            desc = "sysmem default (PREFER_SYSMEM)"
        elif variant == "gmem":
            desc = "gmem autotune (BANDWIDTH)"
        else:
            desc = variant_description(variant) or f"{variant} variant"
        plat = "Linux aarch64 (msm, Wayland+X11)" if target == "linux" else "Android (kgsl, AdrenoTools)"
        add(f"- `{f.name}` - {plat}, {desc}")
    add("")
    add("<details>")
    add("<summary>SHA-256</summary>")
    add("")
    add("```")
    for f in files:
        add(f"{sha256(f)}  {f.name}")
    add("```")
    add("")
    add("</details>")

    print("\n".join(lines))


if __name__ == "__main__":
    main()
