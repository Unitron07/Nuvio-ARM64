"""Auto-merge only exact, conflict-free upstream sync PRs after validation succeeds."""
import json
import os
import re
import time
import urllib.request

from downstream import GitHub, summary, validate_repo, version

MERGEABLE_POLLS = 10
MERGEABLE_WAIT_SECONDS = 6


def graphql(token, query, variables):
    request = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": variables}).encode(),
        method="POST",
        headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json", "User-Agent": "Nuvio-ARM64-validated-sync"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        result = json.loads(response.read())
    if result.get("errors"):
        raise RuntimeError("GitHub could not mark the validated sync ready: " + json.dumps(result["errors"]))
    return result["data"]


def merge_validated_sync(api, repo, source, upstream_tag):
    if not re.fullmatch(r"[0-9a-f]{40}", source):
        raise ValueError("Immutable source SHA required")
    if upstream_tag:
        version(upstream_tag, 1, 1)
    # Validation runs on the sync PR's head commit (the downstream merge), while the bot
    # names the branch after the upstream candidate. Find the PR by its head commit, then
    # check that the branch's upstream candidate is that commit or one of its parents.
    prs = [pr for pr in api.pages(f"repos/{repo}/pulls?state=open&base=main")
           if (pr.get("head") or {}).get("sha") == source
           and ((pr.get("head") or {}).get("repo") or {}).get("full_name") == repo]
    if len(prs) != 1:
        raise RuntimeError(f"Expected one open exact-source sync PR, found {len(prs)}")
    pr = prs[0]
    match = re.fullmatch(r"automation/upstream-([0-9a-f]{40})", (pr.get("head") or {}).get("ref") or "")
    if not match:
        raise RuntimeError("Sync PR identity or base does not match the validated candidate")
    candidate = match.group(1)
    if candidate != source:
        commit = api.request("GET", f"repos/{repo}/commits/{source}")
        if candidate not in {parent.get("sha") for parent in (commit or {}).get("parents") or []}:
            raise RuntimeError("Sync PR identity or base does not match the validated candidate")
    labels = {label["name"] for label in pr.get("labels") or []}
    if ((pr.get("user") or {}).get("login") != "github-actions[bot]"
            or (pr.get("head") or {}).get("sha") != source
            or ((pr.get("head") or {}).get("repo") or {}).get("full_name") != repo
            or (pr.get("base") or {}).get("ref") != "main"
            or "upstream-sync" not in labels):
        raise RuntimeError("Sync PR identity or base does not match the validated candidate")
    if not upstream_tag:
        summary(f"Left {pr['html_url']} open: only release-tag syncs merge automatically; Dev syncs need review.")
        return
    if "auto-resolved" in labels:
        summary(f"Left {pr['html_url']} open: it had merge conflicts resolved by rules.")
        return
    # The list endpoint never reports mergeability; GitHub computes it lazily per PR.
    for _ in range(MERGEABLE_POLLS):
        pr = api.request("GET", f"repos/{repo}/pulls/{pr['number']}")
        if pr.get("mergeable") is not None:
            break
        time.sleep(MERGEABLE_WAIT_SECONDS)
    if pr.get("head", {}).get("sha") != source:
        raise RuntimeError("Sync PR head moved after validation; refusing to merge unvalidated commits")
    if pr.get("mergeable") is not True:
        summary(f"Left {pr['html_url']} open: GitHub did not confirm a conflict-free merge.")
        return

    if pr.get("draft"):
        graphql(os.environ["GH_TOKEN"],
                "mutation($id:ID!){markPullRequestReadyForReview(input:{pullRequestId:$id}){pullRequest{id isDraft}}}",
                {"id": pr["node_id"]})
    result = api.request("PUT", f"repos/{repo}/pulls/{pr['number']}/merge",
                         {"sha": source, "merge_method": "merge"})
    if not result.get("merged"):
        raise RuntimeError("GitHub did not merge the validated sync PR")
    summary(f"Auto-merged clean validated sync {pr['html_url']} at {result['sha']}.")

    if upstream_tag:
        api.request("POST", f"repos/{repo}/actions/workflows/upstream-release-monitor.yml/dispatches",
                    {"ref": "main", "inputs": {"upstream_tag": upstream_tag}})
        summary(f"Dispatched release preparation for upstream tag {upstream_tag}.")


def main():
    repo = validate_repo(os.environ["GITHUB_REPOSITORY"])
    if repo != "Unitron07/Nuvio-ARM64":
        raise RuntimeError("Automation is restricted to the downstream repository")
    api = GitHub()
    merge_validated_sync(api, repo, os.environ["SOURCE_SHA"], os.environ.get("UPSTREAM_TAG", ""))


if __name__ == "__main__":
    main()
