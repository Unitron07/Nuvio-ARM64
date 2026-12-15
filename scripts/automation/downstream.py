"""Trusted automation entry point. Standard library only; never executes upstream code.

Run from a credential-free checkout of the downstream default branch. Git merges
use a separate worktree with hooks disabled. API failures are fatal, never 'no news'.
"""
import argparse
import base64
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request

import conflict_rules

CONFLICT_MARKER = "<!-- upstream-conflict -->"

def git(*args, cwd=None, ok=(0,), authenticated=False):
    env = dict(os.environ, GIT_LFS_SKIP_SMUDGE="1", GIT_TERMINAL_PROMPT="0")
    if authenticated:
        auth = base64.b64encode(f"x-access-token:{env['GH_TOKEN']}".encode()).decode()
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.https://github.com/.extraheader",
                   GIT_CONFIG_VALUE_0=f"AUTHORIZATION: basic {auth}")
    result = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=cwd,
                            env=env, text=True, capture_output=True)
    if result.returncode not in ok:
        raise RuntimeError(f"git {args[0]} failed ({result.returncode}): {result.stderr}")
    return result.stdout.strip()


class GitHub:
    def request(self, method, path, data=None, missing=False):
        request = urllib.request.Request("https://api.github.com/" + path,
            data=None if data is None else json.dumps(data).encode(), method=method,
            headers={"Authorization": "Bearer " + os.environ["GH_TOKEN"],
                     "Accept": "application/vnd.github+json", "User-Agent": "Nuvio-ARM64-maintenance",
                     "X-GitHub-Api-Version": "2022-11-28"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                payload = response.read()
                return json.loads(payload) if payload else None
        except urllib.error.HTTPError as error:
            if error.code == 404 and missing:
                return None
            raise RuntimeError(f"GitHub {method} {path}: HTTP {error.code}; retry after checking permissions/rate limits") from error

    def pages(self, path):
        result = []
        for page in range(1, 1001):
            items = self.request("GET", f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
            result.extend(items)
            if len(items) < 100:
                return result
        raise RuntimeError("Pagination limit exceeded; refusing partial discovery")


def validate_repo(value):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value):
        raise ValueError("Invalid repository")
    return value


def release_identity(release, source):
    if release.get("draft"):
        return None
    if not re.fullmatch(r"[0-9a-f]{40}", source):
        raise ValueError("Release tag must resolve to a commit")
    tag = release["tag_name"]
    version(tag, 1, 1)  # reject unsupported upstream versions before recording them
    canonical = {"id": release["id"], "tag": tag, "source": source,
                 "prerelease": release["prerelease"], "updated_at": release["updated_at"]}
    digest = hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()[:16]
    return canonical | {"key": f"{release['id']}-{digest}"}


def version(upstream, revision, sequence):
    # Build metadata identifies the fork without making stable builds prereleases.
    # The fork updater explicitly compares the numeric arm64 revision.
    if not re.fullmatch(r"v?\d+\.\d+\.\d+(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?", upstream):
        raise ValueError("Unsupported upstream version")
    if not 1 <= revision <= 65535 or not 1 <= sequence <= 65535:
        raise ValueError("revision and monotonically allocated package sequence must be 1..65535")
    return {"version": upstream.removeprefix("v") + f"+arm64.{revision}",
            "package_version": f"1.0.{sequence}"}


def summary(message):
    print(message)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            out.write(message + "\n")


def upsert_issue(api, repo, marker, title, body, labels=()):
    issues = api.pages(f"repos/{repo}/issues?state=all&creator=github-actions%5Bbot%5D")
    found = next((i for i in issues if not i.get("pull_request") and marker in (i.get("body") or "")), None)
    payload = {"title": title, "body": marker + "\n" + body}
    if found:
        # Labelled records are also skipped by unlabeled-issue triage if it ever runs here.
        present = {l["name"] for l in found.get("labels") or []}
        missing = [l for l in labels if l not in present]
        if missing:
            api.request("POST", f"repos/{repo}/issues/{found['number']}/labels", {"labels": missing})
        # Preserve successful dispatch receipts across later ancestry/body refreshes.
        for receipt in re.findall(r"<!-- (?:sync-dispatched:[0-9a-f]{40}|candidate-(?:dispatched|run|retries-exhausted):[A-Za-z0-9.-]+) -->", found.get("body") or ""):
            payload["body"] += "\n" + receipt
        # Keep closed records closed. Immutable candidate identities avoid repeated notifications.
        if found["body"] != payload["body"]:
            api.request("PATCH", f"repos/{repo}/issues/{found['number']}", payload)
        return found | {"body": payload["body"]}
    if labels:
        payload["labels"] = list(labels)
    return api.request("POST", f"repos/{repo}/issues", payload)


def ancestry(older, newer, cwd=None):
    result = subprocess.run(["git", "merge-base", "--is-ancestor", older, newer], cwd=cwd)
    if result.returncode not in (0, 1):
        raise RuntimeError("Cannot determine source ancestry")
    return result.returncode == 0


SYNC_PREFIX = "automation/upstream-"
LFS_LISTING = re.compile(r"([0-9a-f]{64}) [*-] (\S(?:.*\S)?)")
LFS_SAFE_PATH = re.compile(r"[A-Za-z0-9._/+@-]+")


def mirror_lfs_objects(upstream, previous, candidate):
    """Upload the Git LFS objects upstream added since the integrated ancestor.

    LFS storage is per repository, and GitHub rejects any push that references an
    object this repository does not hold (GH008). Without this, a bot merge, or a
    hand-resolved one, that brings new upstream LFS files cannot be pushed at all.
    Runs before the merge attempt so the objects are here for a hand resolution too.
    """
    objects = {}
    for line in git("lfs", "ls-files", "--long", previous, candidate).splitlines():
        match = LFS_LISTING.fullmatch(line.strip())
        if match:
            objects[match.group(1)] = match.group(2)
    if not objects:
        return
    paths = sorted(set(objects.values()))
    unsafe = [path for path in paths if not LFS_SAFE_PATH.fullmatch(path)]
    if unsafe:
        raise RuntimeError(f"Refusing to build an LFS include pattern from unexpected paths: {unsafe}")
    # Public upstream: fetch anonymously, so this repository's token is never sent there.
    git("lfs", "fetch", f"https://github.com/{upstream}.git", candidate, "--include=" + ",".join(paths))
    git("lfs", "push", "origin", "--object-id", *sorted(objects), authenticated=True)
    summary(f"Mirrored {len(objects)} upstream Git LFS object(s) into this repository.")


def close_superseded(api, repo, new_number, candidate):
    """Close older bot sync drafts whose whole candidate is contained in the new proposal."""
    for pr in api.pages(f"repos/{repo}/pulls?state=open&base=main"):
        ref = pr["head"]["ref"]
        old = ref[len(SYNC_PREFIX):]
        # Only untouched bot drafts from this repository; a PR the owner marked ready stays open.
        if (pr["number"] == new_number or not ref.startswith(SYNC_PREFIX) or not pr.get("draft")
                or (pr.get("user") or {}).get("login") != "github-actions[bot]"
                or ((pr["head"].get("repo") or {}).get("full_name")) != repo
                or not re.fullmatch("[0-9a-f]{40}", old) or old == candidate):
            continue
        try:
            contained = ancestry(old, candidate)
        except RuntimeError:
            continue  # Unknown history (e.g. a tag lineage not fetched here): leave it for the owner.
        if contained:
            api.request("POST", f"repos/{repo}/issues/{pr['number']}/comments",
                        {"body": f"Superseded by #{new_number}, which contains every commit in this proposal."})
            api.request("PATCH", f"repos/{repo}/pulls/{pr['number']}", {"state": "closed"})
            summary(f"Closed superseded {pr['html_url']}")


def sync(api, repo, upstream, branch, tag=""):
    validate_repo(upstream)
    if tag:
        version(tag, 1, 1)
        git("check-ref-format", "refs/tags/" + tag)
    else:
        git("check-ref-format", "--branch", branch)
    git("fetch", "--no-tags", "origin", "main")
    git("fetch", "--no-tags", f"https://github.com/{upstream}.git", f"refs/tags/{tag}" if tag else f"refs/heads/{branch}")
    if tag:
        branch = f"tag {tag}"
    candidate = git("rev-parse", "FETCH_HEAD^{commit}")
    base = git("rev-parse", "origin/main")
    previous = git("merge-base", base, candidate)
    if ancestry(candidate, base):
        summary(f"No upstream changes: {candidate} is integrated.")
        return
    mirror_lfs_objects(upstream, previous, candidate)
    name = f"{SYNC_PREFIX}{candidate}"
    prs = api.pages(f"repos/{repo}/pulls?state=all&head={repo.split('/')[0]}:{name}&base=main")
    existing = next(iter(prs), None)
    if existing and existing["state"] == "closed":
        summary(f"Candidate was already reviewed/closed: {existing['html_url']}; manual decision required.")
        return
    commits = git("log", "--format=%h %s", f"{base}..{candidate}")
    files = git("diff", "--stat", previous, candidate)
    releases = [r["tag_name"] for r in api.pages(f"repos/{upstream}/releases") if not r["draft"]]
    body = (f"Upstream: https://github.com/{upstream}, branch `{branch}`\n\n"
            f"Previous common/integrated ancestor: `{previous}`\nCandidate: `{candidate}`\nDownstream base: `{base}`\n\n"
            f"Published upstream versions (not a claim of integration): {', '.join(releases[:20])}\n\n"
            f"Commits:\n```text\n{commits[:18000]}\n```\nFiles:\n```text\n{files[:12000]}\n```\n\n"
            "ARM64 risk review: native JNI/libmpv/Skiko/WebView2 and lifecycle; D3D11VA/fallback; "
            "headers/addons/debrid; touch/scroll/menu/sidebar/cache; auth/sync/resume/profile isolation; "
            "x64 and shared mobile code; unsupported P2P guard. See docs/arm64/STAGE6_SURFACE_VALIDATION.md.\n\n"
            f"Validation: https://github.com/{repo}/actions/workflows/upstream-validation.yml\n"
            "A conflict-free release-tag sync auto-merges only after all matching-SHA checks pass; "
            "Dev syncs stay open for review. Conflicts, failed checks or unknown merge state stop automation. "
            "Surface hardware QA is optional.\n")
    if not existing:
        work = Path(os.environ.get("RUNNER_TEMP", ".")) / "upstream-merge"
        git("worktree", "add", "--detach", str(work), base)
        try:
            git("config", "user.name", "github-actions[bot]", cwd=work)
            git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com", cwd=work)
            result = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "merge.conflictStyle=diff3",
                                     "merge", "--no-ff", "--no-commit", candidate],
                                    cwd=work, capture_output=True, text=True,
                                    env=dict(os.environ, GIT_LFS_SKIP_SMUDGE="1"))
            resolution = ""
            if result.returncode:
                conflicts = git("diff", "--name-only", "--diff-filter=U", cwd=work)
                if not conflicts:
                    git("merge", "--abort", cwd=work)
                    raise RuntimeError("Integration failed without merge conflicts: " + result.stderr)
                # Rules come from this trusted checkout, never from the merge worktree.
                outcome = conflict_rules.resolve_worktree(
                    work, rules=conflict_rules.load_rules(), git=lambda *a, cwd=None: git(*a, cwd=cwd))
                report = conflict_rules.format_report(outcome)
                if outcome["unresolved"]:
                    git("merge", "--abort", cwd=work)
                    # One rolling issue instead of one per upstream commit.
                    issue = upsert_issue(api, repo, CONFLICT_MARKER,
                        f"Upstream sync blocked: {len(outcome['unresolved'])} file(s) need manual merge",
                        body + f"\nLatest attempt: `{candidate}` (no integration commit created).\n\n"
                        f"{report}\nResolve locally: merge `{candidate}` into main, then run "
                        "`python scripts/automation/conflict_rules.py` to apply the automatic rules "
                        "and finish the files marked manual.\n", labels=["upstream-sync"])
                    if issue.get("state") == "closed":
                        api.request("PATCH", f"repos/{repo}/issues/{issue['number']}", {"state": "open"})
                    summary(issue["html_url"])
                    return
                resolution = ("\nMerge conflict status: **auto-resolved by owner-reviewed rules** "
                              "(`.github/upstream-merge-rules.json`). Review every listed hunk.\n\n" + report)
            git("commit", "-m", f"Merge {upstream} {branch} at {candidate}", cwd=work)
            # Refuse stale snapshots; a normal push never rewrites a shared branch.
            if git("ls-remote", "origin", "refs/heads/main").split()[0] != base:
                raise RuntimeError("main moved during integration; rerun against fresh main")
            git("push", "origin", f"HEAD:refs/heads/{name}", cwd=work, authenticated=True)
        finally:
            git("worktree", "remove", "--force", str(work))
        existing = api.request("POST", f"repos/{repo}/pulls", {
            "title": f"Upstream Sync: NuvioDesktop {branch} — {datetime.date.today()}",
            "head": name, "base": "main", "draft": True,
            "body": body + (resolution or "\nMerge conflict status: clean at creation.\n")})
        labels = ["upstream-sync"] + (["auto-resolved"] if resolution else [])
        api.request("POST", f"repos/{repo}/issues/{existing['number']}/labels", {"labels": labels})
        close_superseded(api, repo, existing["number"], candidate)
    # Existing bot branches are immutable. Dispatch exact PR head through a trusted
    # default-branch workflow; GITHUB_TOKEN push/PR events alone are insufficient.
    if not existing["draft"]:
        raise RuntimeError("Sync PR is no longer draft; owner controls further updates")
    validation_marker = f"<!-- validation-dispatched:{existing['head']['sha']} -->"
    if validation_marker in (existing.get("body") or ""):
        summary(existing["html_url"] + " (unchanged; validation already requested)")
        return
    api.request("POST", f"repos/{repo}/actions/workflows/upstream-validation.yml/dispatches",
                {"ref": "main", "inputs": {"source_sha": existing["head"]["sha"], "upstream_tag": tag}})
    api.request("PATCH", f"repos/{repo}/pulls/{existing['number']}",
                {"body": (existing.get("body") or body) + "\n" + validation_marker})
    summary(existing["html_url"])


def automatic_candidate_key(upstream_tag, revision):
    match = re.fullmatch(r"v?\d+\.\d+\.(\d+)(?:-([A-Za-z0-9.-]+))?", upstream_tag)
    if not match:
        raise ValueError("Unsupported upstream release tag")
    patch = int(match.group(1))
    channel = (match.group(2) or "stable").split(".", 1)[0].lower()
    channel = re.sub(r"[^a-z0-9]", "", channel) or "preview"
    return f"{channel}{patch}-r{revision}"


def read_ledger(downstream_sha):
    # Read the ledger at the exact main commit being extended, not the job checkout,
    # which can predate a sync merge that happened after this run started.
    return json.loads(git("show", f"{downstream_sha}:.github/arm64-candidates.json"))


def prepare_integrated_candidate(api, repo, release, upstream_sha, downstream_sha, retry=False):
    """Allocate and validate a candidate ledger PR, then merge the generated record.

    Returns (candidate_id, created). Only a newly allocated candidate is built, so
    records the owner allocated or an earlier run built are never dispatched twice.
    retry allocates the next revision of a release whose candidates all failed.
    """
    ledger = read_ledger(downstream_sha)
    for key, record in ledger.items():
        if record.get("release_id") == release["id"] and not retry:
            return key, False

    prior = [record for record in ledger.values() if record.get("upstream_tag") == release["tag_name"]]
    revision = max((int(record["revision"]) for record in prior), default=0) + 1
    sequence = max((int(record["package_sequence"]) for record in ledger.values()), default=0) + 1
    recipient = next((record.get("delivery_recipient") for record in ledger.values()
                      if record.get("delivery_recipient")), "")
    if not re.fullmatch(r"age1[0-9a-z]{58}", recipient):
        raise ValueError("Owner encryption recipient required; no plaintext candidate is allowed")
    if not re.fullmatch(r"[0-9a-f]{40}", upstream_sha) or not re.fullmatch(r"[0-9a-f]{40}", downstream_sha):
        raise ValueError("Immutable upstream and downstream SHAs are required")
    if not ancestry(upstream_sha, downstream_sha):
        raise ValueError("Upstream release source is not an ancestor of the integrated downstream source")
    values = version(release["tag_name"], revision, sequence)
    candidate_id = automatic_candidate_key(release["tag_name"], revision)
    if candidate_id in ledger:
        raise ValueError("Candidate key collision; manual allocation is required")
    ledger[candidate_id] = {
        "release_id": release["id"],
        "upstream_tag": release["tag_name"],
        "upstream_sha": upstream_sha,
        "downstream_sha": downstream_sha,
        "revision": revision,
        "package_sequence": sequence,
        "delivery_recipient": recipient,
    }
    marker = f"<!-- arm64-auto-candidate:{candidate_id} -->"

    for pr in api.pages(f"repos/{repo}/pulls?state=all&base=main"):
        if marker not in (pr.get("body") or ""):
            continue
        if pr["state"] == "closed":
            if pr.get("merged_at"):
                return candidate_id, False
            raise RuntimeError("Candidate allocation PR was closed without merge; refusing to reopen it")
        if ((pr.get("user") or {}).get("login") != "github-actions[bot]"
                or (pr.get("base") or {}).get("ref") != "main"
                or ((pr.get("head") or {}).get("repo") or {}).get("full_name") != repo):
            raise RuntimeError("Existing candidate PR is not a trusted automation PR")
        api.request("PUT", f"repos/{repo}/pulls/{pr['number']}/merge",
                    {"sha": pr["head"]["sha"], "merge_method": "merge"})
        return candidate_id, True

    branch = f"automation/arm64-candidate-{release['id']}-{revision}"
    if git("ls-remote", "origin", f"refs/heads/{branch}"):
        raise RuntimeError("Candidate branch exists without its audit PR; refusing to overwrite it")
    work = Path(os.environ.get("RUNNER_TEMP", ".")) / f"arm64-candidate-{release['id']}-{revision}"
    git("worktree", "add", "--detach", str(work), downstream_sha)
    try:
        git("config", "user.name", "github-actions[bot]", cwd=work)
        git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com", cwd=work)
        candidate_file = work / ".github" / "arm64-candidates.json"
        candidate_file.write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")
        git("add", ".github/arm64-candidates.json", cwd=work)
        git("commit", "-m", f"Allocate ARM64 candidate {candidate_id}", cwd=work)
        if git("ls-remote", "origin", "refs/heads/main").split()[0] != downstream_sha:
            raise RuntimeError("main moved during candidate allocation; retry from the new main")
        git("push", "origin", f"HEAD:refs/heads/{branch}", cwd=work, authenticated=True)
        head = git("rev-parse", "HEAD", cwd=work)
    finally:
        git("worktree", "remove", "--force", str(work))

    marker_body = (marker + "\nAutomatically allocated from integrated upstream release "
                   + release["tag_name"] + ".\n\nUpstream release ID: " + str(release["id"])
                   + "; source: " + upstream_sha + ".\nIntegrated downstream source: "
                   + downstream_sha + ".\nVersion: " + values["version"] + "; MSI sequence: "
                   + str(sequence) + ".\n\nThe trusted monitor verified release identity, source ancestry, "
                   + "monotonic sequence and owner encryption recipient. This ledger-only PR auto-merges "
                   + "when GitHub reports no conflicts.")
    pr = api.request("POST", f"repos/{repo}/pulls", {
        "title": f"Automated ARM64 candidate: {release['tag_name']} r{revision}",
        "head": branch, "base": "main", "draft": False, "body": marker_body,
    })
    api.request("POST", f"repos/{repo}/issues/{pr['number']}/labels", {"labels": ["arm64-candidate"]})
    result = api.request("PUT", f"repos/{repo}/pulls/{pr['number']}/merge",
                         {"sha": head, "merge_method": "merge"})
    if not (result or {}).get("merged"):
        raise RuntimeError(f"GitHub did not merge candidate allocation {pr['html_url']}")
    return candidate_id, True


MAX_CANDIDATE_ATTEMPTS = 3
FAILED_CONCLUSIONS = {"failure", "cancelled", "timed_out", "startup_failure"}


def latest_candidate_run(api, repo, candidate_id):
    response = api.request("GET", f"repos/{repo}/actions/workflows/windows-arm64-release.yml/runs"
                                  "?event=workflow_dispatch&per_page=100")
    title = f"ARM64 candidate {candidate_id}"
    runs = [run for run in response["workflow_runs"] if run.get("display_title") == title]
    return max(runs, key=lambda run: (run["created_at"], run["id"]), default=None)


def dispatch_candidate(api, repo, issue, candidate_id):
    api.request("POST", f"repos/{repo}/actions/workflows/windows-arm64-release.yml/dispatches",
                {"ref": "main", "inputs": {"candidate_id": candidate_id}})
    issue["body"] = (issue.get("body") or "") + f"\n<!-- candidate-run:{candidate_id} -->"
    api.request("PATCH", f"repos/{repo}/issues/{issue['number']}", {"body": issue["body"]})


def retry_failed_candidate(api, repo, release, upstream_sha, downstream_sha, issue):
    """Allocate another revision when the newest candidate build of a release failed.

    A dispatched candidate is never rebuilt (its version is immutable), so a failed
    build would otherwise stall the release. Retries are capped per upstream release.
    """
    attempts = {key: record for key, record in read_ledger(downstream_sha).items()
                if record.get("release_id") == release["id"]}
    if not attempts:
        return
    latest_id, latest = max(attempts.items(), key=lambda item: int(item[1]["revision"]))
    run = latest_candidate_run(api, repo, latest_id)
    if run is None:
        # A retry is recorded only once dispatched; one without that receipt was
        # allocated but never reached GitHub, so dispatch it now.
        if int(latest["revision"]) > 1 and f"<!-- candidate-run:{latest_id} -->" not in (issue.get("body") or ""):
            dispatch_candidate(api, repo, issue, latest_id)
            summary(f"Dispatched allocated retry {latest_id}.")
        return
    if run.get("status") != "completed" or run.get("conclusion") not in FAILED_CONCLUSIONS:
        return
    tag = version(latest["upstream_tag"], int(latest["revision"]), int(latest["package_sequence"]))["version"]
    if api.request("GET", f"repos/{repo}/releases/tags/{urllib.parse.quote(tag, safe='')}", missing=True):
        return
    if len(attempts) >= MAX_CANDIDATE_ATTEMPTS:
        exhausted = f"<!-- candidate-retries-exhausted:{release['id']} -->"
        if exhausted not in (issue.get("body") or ""):
            api.request("POST", f"repos/{repo}/issues/{issue['number']}/comments",
                        {"body": f"Build of candidate {latest_id} failed ({run['html_url']}). "
                                 f"All {MAX_CANDIDATE_ATTEMPTS} automatic attempts for {release['tag_name']} "
                                 "have failed; fix the build, then allocate a new revision manually."})
            issue["body"] = (issue.get("body") or "") + "\n" + exhausted
            api.request("PATCH", f"repos/{repo}/issues/{issue['number']}", {"body": issue["body"]})
            summary(f"Gave up on {release['tag_name']} after {len(attempts)} failed candidates.")
        return
    candidate_id, created = prepare_integrated_candidate(api, repo, release, upstream_sha, downstream_sha,
                                                         retry=True)
    if not created:
        return
    api.request("POST", f"repos/{repo}/issues/{issue['number']}/comments",
                {"body": f"Build of candidate {latest_id} failed ({run['html_url']}); "
                         f"retrying as {candidate_id} (attempt {len(attempts) + 1} of {MAX_CANDIDATE_ATTEMPTS})."})
    dispatch_candidate(api, repo, issue, candidate_id)
    summary(f"Candidate {latest_id} failed; allocated and dispatched retry {candidate_id}.")


def newest_release(releases):
    """The one upstream release worth building: the most recently published non-draft."""
    published = [r for r in releases if not r.get("draft") and r.get("published_at")]
    return max(published, key=lambda r: (r["published_at"], r["id"]), default=None)


def monitor(api, repo, upstream, tag):
    # Always list every release so an explicit --tag still knows which one is newest.
    releases = api.pages(f"repos/{upstream}/releases")
    newest = newest_release(releases)
    if tag:
        releases = [api.request("GET", f"repos/{upstream}/releases/tags/{urllib.parse.quote(tag, safe='')}")]
    git("fetch", "--no-tags", "origin", "main")
    base = git("rev-parse", "origin/main")
    for release in releases:
        if release["draft"]:
            continue
        git("fetch", "--no-tags", f"https://github.com/{upstream}.git", f"refs/tags/{release['tag_name']}")
        source = git("rev-parse", "FETCH_HEAD^{commit}")
        identity = release_identity(release, source)
        integrated = ancestry(source, base)
        marker = f"<!-- upstream-release:{identity['key']} -->"
        body = (f"Upstream release: {release['html_url']}\n\n```json\n{json.dumps(identity, indent=2)}\n```\n\n"
                f"Source ancestor of downstream `{base}`: **{integrated}**.\n\n"
                f"Sync proposals: https://github.com/{repo}/pulls?q=is%3Apr+label%3Aupstream-sync\n"
                f"Exact-source sync proposal: https://github.com/{repo}/pulls?q=is%3Apr+head%3Aautomation%2Fupstream-{source}\n"
                "Unintegrated sources request a sync proposal for this exact release tag, once per source. "
                "A Dev merge alone is not proof that a release on another lineage is integrated.\n\n"
                "Automatic release flow: a conflict-free release-tag sync auto-merges after every matching-SHA "
                "validation job passes. Once integrated, the monitor allocates the next revision and MSI sequence "
                "and dispatches windows-arm64-release, which publishes a prerelease carrying the upstream release "
                "notes when .github/arm64-release-policy.json clears public distribution (otherwise an encrypted "
                "internal candidate and a metadata-only draft). Conflicts or failed checks stop the flow here; a "
                f"failed release build is retried as a new revision, up to {MAX_CANDIDATE_ATTEMPTS} candidates. "
                "Only the newest upstream release is built; older open records are closed as superseded.\n\n"
                "Alpha/beta/rc are prereleases even if GitHub labels them stable. "
                "Deleted/replaced releases do not delete this audit record; changed tags create a new identity.\n")
        issue = upsert_issue(api, repo, marker, f"ARM64 candidate: {release['tag_name']} ({identity['key']})", body,
                             labels=["arm64-candidate"])
        if issue.get("state") == "closed":
            summary(issue["html_url"] + " (closed)")
            continue
        if newest and release["id"] != newest["id"]:
            api.request("POST", f"repos/{repo}/issues/{issue['number']}/comments",
                        {"body": f"Superseded by upstream {newest['tag_name']} ({newest['html_url']}). "
                                 "Only the newest upstream release is built automatically."})
            api.request("PATCH", f"repos/{repo}/issues/{issue['number']}",
                        {"state": "closed", "state_reason": "not_planned"})
            summary(f"Closed superseded {issue['html_url']}")
            continue
        receipt = f"<!-- sync-dispatched:{source} -->"
        if not integrated and receipt not in (issue.get("body") or ""):
            api.request("POST", f"repos/{repo}/actions/workflows/upstream-sync.yml/dispatches",
                        {"ref": "main", "inputs": {"upstream_repository": upstream,
                                                   "upstream_branch": "Dev", "upstream_tag": release["tag_name"]}})
            api.request("PATCH", f"repos/{repo}/issues/{issue['number']}",
                        {"body": issue["body"] + "\n" + receipt})
        candidate_receipt = f"<!-- candidate-dispatched:{release['id']}-{identity['key']} -->"
        if integrated and candidate_receipt not in (issue.get("body") or ""):
            candidate_id, created = prepare_integrated_candidate(api, repo, release, source, base)
            if created:
                api.request("POST", f"repos/{repo}/actions/workflows/windows-arm64-release.yml/dispatches",
                            {"ref": "main", "inputs": {"candidate_id": candidate_id}})
                summary(f"Allocated and dispatched ARM64 candidate {candidate_id}.")
            else:
                summary(f"Candidate {candidate_id} was already allocated; not dispatching it again.")
            api.request("PATCH", f"repos/{repo}/issues/{issue['number']}",
                        {"body": issue["body"] + "\n" + candidate_receipt})
        elif integrated:
            retry_failed_candidate(api, repo, release, source, base, issue)
        summary(issue["html_url"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["sync", "monitor", "version"])
    parser.add_argument("--upstream", default="NuvioMedia/NuvioDesktop")
    parser.add_argument("--branch", default="Dev")
    parser.add_argument("--tag", default="")
    parser.add_argument("--revision", type=int, default=1)
    parser.add_argument("--sequence", type=int, default=1)
    args = parser.parse_args()
    if args.command == "version":
        print(json.dumps(version(args.tag, args.revision, args.sequence)))
        return
    repo = validate_repo(os.environ["GITHUB_REPOSITORY"])
    if repo != "Unitron07/Nuvio-ARM64":
        raise RuntimeError("Automation is restricted to the downstream repository")
    validate_repo(args.upstream)
    api = GitHub()
    # Labels are idempotent and never execute a fetched script.
    for label, color in (("upstream-sync", "0366d6"), ("auto-resolved", "fbca04"), ("arm64-candidate", "5319e7")):
        if api.request("GET", f"repos/{repo}/labels/{label}", missing=True) is None:
            api.request("POST", f"repos/{repo}/labels", {"name": label, "color": color})
    if args.command == "sync":
        sync(api, repo, args.upstream, args.branch, args.tag)
    else:
        monitor(api, repo, args.upstream, args.tag)


if __name__ == "__main__":
    main()
