import json
import unittest
from unittest.mock import Mock, patch

import downstream as d
import merge_validated_sync as m
import prepare_candidate as p
import release_notes as n


SHA = "a" * 40
BASE = "b" * 40
MERGE = "c" * 40
RECIPIENT = "age1" + "a" * 58


def release(rid, tag, published):
    return {"id": rid, "tag_name": tag, "draft": False, "prerelease": False, "published_at": published,
            "updated_at": published, "html_url": f"https://github.com/up/releases/{tag}"}


OLD = release(1, "0.1.40-alpha", "2026-11-29T00:00:00Z")
NEW = release(2, "0.1.41-alpha", "2026-11-30T00:00:00Z")


class ReleaseNotesTests(unittest.TestCase):
    def test_mentions_are_quoted_and_issue_refs_qualified(self):
        text = n.neutralize("fix(ui): cards @KhooLy (#123)\nsee owner/repo#9 and email a@b.com")
        self.assertIn("`@KhooLy`", text)
        self.assertIn("NuvioMedia/NuvioDesktop#123", text)
        self.assertIn("owner/repo#9", text)
        self.assertNotIn("NuvioMedia/NuvioDesktop#9", text)
        self.assertIn("a@b.com", text)

    def test_code_is_left_verbatim(self):
        text = n.neutralize("```\n@decorator #1\n```\nrun `@x #2` now")
        self.assertIn("\n@decorator #1\n", text)
        self.assertIn("`@x #2`", text)

    def test_body_has_header_assets_and_upstream_notes(self):
        candidate = {"upstream_tag": "0.1.41-alpha", "upstream_url": "https://up/0.1.41-alpha",
                     "version": "0.1.41-alpha+arm64.1", "prerelease": True, "downstream_sha": BASE,
                     "upstream_release_notes": "- faster startup @dev"}
        body = n.compose(candidate, "app.msi", "src.tar.zst")
        self.assertIn("Download `app.msi`", body)
        self.assertIn("`src.tar.zst`", body)
        self.assertIn("Pre-release", body)
        self.assertTrue(body.rstrip().endswith("- faster startup `@dev`"))
        empty = n.compose(candidate | {"upstream_release_notes": ""}, "a.msi", "s")
        self.assertIn("no release notes", empty)


class PolicyTests(unittest.TestCase):
    def test_publishing_needs_every_public_gate(self):
        self.assertFalse(p.public_release_allowed({"publicDistributionCleared": True}))
        self.assertFalse(p.public_release_allowed({"publicDistributionCleared": True,
                                                   "nativeLicenseAndCorrespondingSourceClosure": "true"}))
        self.assertTrue(p.public_release_allowed({"publicDistributionCleared": True,
                                                  "nativeLicenseAndCorrespondingSourceClosure": True}))

    def test_candidate_key_matches_ledger_convention(self):
        self.assertEqual(d.automatic_candidate_key("0.1.41-alpha", 1), "alpha41-r1")
        self.assertEqual(d.automatic_candidate_key("1.2.3", 2), "stable3-r2")


class MonitorTests(unittest.TestCase):
    def run_monitor(self, releases, issue_body="", integrated=True, created=True):
        api = Mock()
        api.pages.return_value = releases
        issues = {r["id"]: {"number": r["id"] + 100, "state": "open", "body": issue_body,
                            "html_url": f"https://issues/{r['id']}"} for r in releases}
        upsert = lambda api_, repo, marker, title, body, labels=(): issues[
            next(r["id"] for r in releases if r["tag_name"] in title)]
        with patch.object(d, "git", return_value=SHA), patch.object(d, "ancestry", return_value=integrated), \
             patch.object(d, "upsert_issue", side_effect=upsert), \
             patch.object(d, "prepare_integrated_candidate", return_value=("alpha41-r1", created)) as allocate, \
             patch.object(d, "summary"):
            d.monitor(api, "me/fork", "up/stream", "")
        return api, allocate

    def calls(self, api, method, fragment):
        return [c for c in api.request.call_args_list if c.args[0] == method and fragment in c.args[1]]

    def test_only_newest_release_is_built_and_older_issue_closed(self):
        api, allocate = self.run_monitor([NEW, OLD])
        allocate.assert_called_once()
        self.assertEqual(allocate.call_args.args[2]["id"], NEW["id"])
        self.assertEqual(len(self.calls(api, "POST", "windows-arm64-release.yml/dispatches")), 1)
        closed = [c for c in self.calls(api, "PATCH", "issues/101") if c.args[2].get("state") == "closed"]
        self.assertEqual(len(closed), 1)

    def test_unintegrated_newest_requests_sync_not_build(self):
        api, allocate = self.run_monitor([NEW], integrated=False)
        allocate.assert_not_called()
        self.assertEqual(len(self.calls(api, "POST", "upstream-sync.yml/dispatches")), 1)

    def test_existing_allocation_is_not_dispatched_again(self):
        api, allocate = self.run_monitor([NEW], created=False)
        allocate.assert_called_once()
        self.assertEqual(self.calls(api, "POST", "windows-arm64-release.yml/dispatches"), [])

    def test_receipt_prevents_second_allocation(self):
        receipt = f"<!-- candidate-dispatched:{NEW['id']}-"
        identity = d.release_identity(NEW, SHA)
        with patch.object(d, "retry_failed_candidate") as retry:
            api, allocate = self.run_monitor([NEW], issue_body=f"{receipt}{identity['key']} -->")
        allocate.assert_not_called()
        retry.assert_called_once()


def record(revision, sequence):
    return {"release_id": NEW["id"], "upstream_tag": NEW["tag_name"], "revision": revision,
            "package_sequence": sequence, "delivery_recipient": RECIPIENT}


def run(candidate_id, conclusion="failure", status="completed", created="2026-12-03T00:00:00Z"):
    return {"id": 7, "display_title": f"ARM64 candidate {candidate_id}", "status": status,
            "conclusion": conclusion, "created_at": created, "html_url": "https://runs/7"}


class RetryTests(unittest.TestCase):
    def retry(self, ledger, runs, published=None, body="", created=True):
        api = Mock()

        def request(method, path, data=None, missing=False):
            if "/runs?" in path:
                return {"workflow_runs": runs}
            if "/releases/tags/" in path:
                return published
            return {}
        api.request.side_effect = request
        issue = {"number": 96, "body": body}
        with patch.object(d, "git", return_value=json.dumps(ledger)), patch.object(d, "summary"), \
             patch.object(d, "prepare_integrated_candidate",
                          return_value=(f"alpha41-r{len(ledger) + 1}", created)) as allocate:
            d.retry_failed_candidate(api, "me/fork", NEW, SHA, BASE, issue)
        return api, allocate, issue

    def calls(self, api, method, fragment):
        return [c for c in api.request.call_args_list if c.args[0] == method and fragment in c.args[1]]

    def test_failed_build_gets_next_revision_and_is_dispatched(self):
        api, allocate, issue = self.retry({"alpha41-r1": record(1, 4)}, [run("alpha41-r1")])
        self.assertTrue(allocate.call_args.kwargs["retry"])
        dispatch = self.calls(api, "POST", "windows-arm64-release.yml/dispatches")
        self.assertEqual([c.args[2]["inputs"]["candidate_id"] for c in dispatch], ["alpha41-r2"])
        self.assertIn("<!-- candidate-run:alpha41-r2 -->", issue["body"])
        self.assertIn("attempt 2 of 3", self.calls(api, "POST", "/comments")[0].args[2]["body"])

    def test_running_successful_or_published_builds_are_left_alone(self):
        for runs, published in [([run("alpha41-r1", None, "in_progress")], None),
                                ([run("alpha41-r1", "success")], None),
                                ([run("alpha41-r1")], {"id": 1})]:
            api, allocate, _ = self.retry({"alpha41-r1": record(1, 4)}, runs, published)
            allocate.assert_not_called()
            self.assertEqual(self.calls(api, "POST", ""), [])

    def test_only_the_newest_attempt_counts(self):
        ledger = {"alpha41-r1": record(1, 4), "alpha41-r2": record(2, 5)}
        api, allocate, _ = self.retry(ledger, [run("alpha41-r1"), run("alpha41-r2", None, "queued")])
        allocate.assert_not_called()

    def test_attempts_are_capped_and_reported_once(self):
        ledger = {f"alpha41-r{i}": record(i, 3 + i) for i in range(1, d.MAX_CANDIDATE_ATTEMPTS + 1)}
        last = f"alpha41-r{d.MAX_CANDIDATE_ATTEMPTS}"
        api, allocate, issue = self.retry(ledger, [run(last)])
        allocate.assert_not_called()
        self.assertEqual(len(self.calls(api, "POST", "/comments")), 1)
        api, allocate, _ = self.retry(ledger, [run(last)], body=issue["body"])
        self.assertEqual(self.calls(api, "POST", ""), [])

    def test_allocated_retry_that_never_ran_is_dispatched_once(self):
        ledger = {"alpha41-r1": record(1, 4), "alpha41-r2": record(2, 5)}
        api, allocate, issue = self.retry(ledger, [run("alpha41-r1")])
        allocate.assert_not_called()
        self.assertEqual(len(self.calls(api, "POST", "windows-arm64-release.yml/dispatches")), 1)
        api, _, _ = self.retry(ledger, [run("alpha41-r1")], body=issue["body"])
        self.assertEqual(self.calls(api, "POST", ""), [])

    def test_first_candidate_without_a_run_is_not_redispatched(self):
        api, allocate, _ = self.retry({"alpha41-r1": record(1, 4)}, [])
        self.assertEqual(self.calls(api, "POST", ""), [])


class AllocationTests(unittest.TestCase):
    def test_already_allocated_release_returns_existing_key(self):
        ledger = {"alpha41-r1": {"release_id": NEW["id"], "package_sequence": 4}}
        with patch.object(d, "git", return_value=json.dumps(ledger)):
            self.assertEqual(d.prepare_integrated_candidate(Mock(), "me/fork", NEW, SHA, BASE),
                             ("alpha41-r1", False))

    def test_retry_allocates_the_next_revision_and_sequence(self):
        ledger = {"alpha41-r1": record(1, 4)}
        api = Mock()
        api.pages.return_value = [{"state": "closed", "merged_at": "2026-12-03T00:00:00Z",
                                   "body": "<!-- arm64-auto-candidate:alpha41-r2 -->"}]
        with patch.object(d, "git", return_value=json.dumps(ledger)), patch.object(d, "ancestry", return_value=True):
            self.assertEqual(d.prepare_integrated_candidate(api, "me/fork", NEW, SHA, BASE, retry=True),
                             ("alpha41-r2", False))


class MergeValidatedSyncTests(unittest.TestCase):
    # The bot names the branch after the upstream candidate (SHA); validation runs on the
    # PR's head, the downstream merge commit (MERGE) whose parents are main and SHA.
    def pr(self, **extra):
        return {"number": 7, "html_url": "https://pr/7", "draft": False, "node_id": "n",
                "user": {"login": "github-actions[bot]"}, "labels": [{"name": "upstream-sync"}],
                "base": {"ref": "main"},
                "head": {"sha": MERGE, "ref": f"automation/upstream-{SHA}", "repo": {"full_name": "me/fork"}}} | extra

    def run_merge(self, listed, fetched, tag="0.1.41-alpha", source=MERGE, parents=(BASE, SHA)):
        api = Mock()
        api.pages.return_value = listed if isinstance(listed, list) else [listed]
        commit = [] if source == SHA else [{"parents": [{"sha": parent} for parent in parents]}]
        responses = commit + list(fetched) + [{"merged": True, "sha": BASE}, None]
        api.request.side_effect = lambda method, path, data=None: responses.pop(0)
        with patch.object(m, "summary"), patch.object(m.time, "sleep"):
            m.merge_validated_sync(api, "me/fork", source, tag)
        return api

    def test_dev_sync_is_left_for_review(self):
        api = self.run_merge(self.pr(), [], tag="")
        self.assertEqual([c.args[0] for c in api.request.call_args_list], ["GET"])

    def test_waits_for_mergeability_then_merges_and_redispatches_monitor(self):
        api = self.run_merge(self.pr(), [self.pr(mergeable=None), self.pr(mergeable=True)])
        methods = [(c.args[0], c.args[1]) for c in api.request.call_args_list]
        self.assertEqual(methods[0], ("GET", f"repos/me/fork/commits/{MERGE}"))
        self.assertIn(("PUT", "repos/me/fork/pulls/7/merge"), methods)
        self.assertIn(("POST", "repos/me/fork/actions/workflows/upstream-release-monitor.yml/dispatches"), methods)

    def test_finds_the_sync_pr_by_head_commit_among_open_prs(self):
        other = self.pr(number=8, head={"sha": BASE, "ref": "feature", "repo": {"full_name": "me/fork"}})
        api = self.run_merge([other, self.pr()], [self.pr(mergeable=True)])
        self.assertIn(("PUT", "repos/me/fork/pulls/7/merge"), [(c.args[0], c.args[1]) for c in api.request.call_args_list])

    def test_fast_forward_sync_needs_no_parent_lookup(self):
        head = {"sha": SHA, "ref": f"automation/upstream-{SHA}", "repo": {"full_name": "me/fork"}}
        api = self.run_merge(self.pr(head=head), [self.pr(head=head, mergeable=True)], source=SHA)
        self.assertFalse(any("/commits/" in c.args[1] for c in api.request.call_args_list))
        self.assertIn(("PUT", "repos/me/fork/pulls/7/merge"), [(c.args[0], c.args[1]) for c in api.request.call_args_list])

    def test_branch_candidate_must_be_a_parent_of_the_validated_head(self):
        with self.assertRaisesRegex(RuntimeError, "identity"):
            self.run_merge(self.pr(), [], parents=(BASE, "d" * 40))

    def test_no_open_pr_for_the_validated_head_is_refused(self):
        with self.assertRaisesRegex(RuntimeError, "found 0"):
            self.run_merge(self.pr(head={"sha": BASE, "ref": f"automation/upstream-{SHA}",
                                         "repo": {"full_name": "me/fork"}}), [])

    def test_conflicted_or_unknown_is_not_merged(self):
        api = self.run_merge(self.pr(), [self.pr(mergeable=False)])
        self.assertFalse(any(c.args[0] == "PUT" for c in api.request.call_args_list))

    def test_moved_head_is_refused(self):
        moved = self.pr(mergeable=True)
        moved["head"] = moved["head"] | {"sha": BASE}
        with self.assertRaisesRegex(RuntimeError, "head moved"):
            self.run_merge(self.pr(), [moved])


if __name__ == "__main__":
    unittest.main()
