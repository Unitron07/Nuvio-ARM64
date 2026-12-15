import io
import json
import subprocess
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

import downstream as d


SHA = "a" * 40
BASE = "b" * 40
RELEASE = {"id": 42, "tag_name": "0.1.33-alpha", "prerelease": False,
           "draft": False, "updated_at": "2026-10-30T00:00:00Z", "html_url": "https://github.com/up/releases/42"}


class VersionTests(unittest.TestCase):
    def test_version_mapping_and_hotfix(self):
        self.assertEqual(d.version("0.1.33-alpha", 2, 10),
                         {"version": "0.1.33-alpha+arm64.2", "package_version": "1.0.10"})
        self.assertEqual(d.version("v1.2.3", 1, 11)["version"], "1.2.3+arm64.1")

    def test_invalid_versions_and_msi_bounds(self):
        for tag, revision, sequence in [("latest", 1, 1), ("1.0", 1, 1), ("1.0.0", 0, 1),
                                         ("1.0.0", 1, 65536), ("1.0.0+other", 1, 1)]:
            with self.assertRaises(ValueError):
                d.version(tag, revision, sequence)

    def test_immutable_release_identity(self):
        first = d.release_identity(RELEASE, SHA)
        self.assertEqual(first, d.release_identity(RELEASE, SHA))
        self.assertNotEqual(first["key"], d.release_identity(RELEASE, BASE)["key"])
        self.assertNotEqual(first["key"], d.release_identity(RELEASE | {"id": 43}, SHA)["key"])
        self.assertNotEqual(first["key"], d.release_identity(RELEASE | {"prerelease": True}, SHA)["key"])
        self.assertIsNone(d.release_identity(RELEASE | {"draft": True}, SHA))
        with self.assertRaises(ValueError):
            d.release_identity(RELEASE, "missing tag")


class ApiTests(unittest.TestCase):
    @patch.dict(d.os.environ, GH_TOKEN="test-only")
    def test_network_permissions_and_rate_limits_fail_closed(self):
        for code in [403, 429, 500]:
            with patch.object(d.urllib.request, "urlopen", side_effect=urllib.error.HTTPError("url", code, "error", {}, None)):
                with self.assertRaisesRegex(RuntimeError, f"HTTP {code}"):
                    d.GitHub().request("GET", "repos/test/repo/releases")

    @patch.dict(d.os.environ, GH_TOKEN="test-only")
    def test_missing_only_when_explicit(self):
        with patch.object(d.urllib.request, "urlopen", side_effect=urllib.error.HTTPError("url", 404, "missing", {}, None)):
            self.assertIsNone(d.GitHub().request("GET", "repos/test/repo/labels/name", missing=True))
            with self.assertRaises(RuntimeError):
                d.GitHub().request("GET", "repos/test/repo/releases/tags/missing")

    def test_pagination(self):
        api = d.GitHub()
        api.request = Mock(side_effect=[[{}] * 100, [{"id": 101}]])
        self.assertEqual(len(api.pages("repos/test/repo/releases")), 101)
        self.assertIn("page=2", api.request.call_args.args[1])

    def test_candidate_dedup_and_closed_record(self):
        api = Mock()
        api.pages.return_value = [{"number": 2, "body": "marker\nbody", "state": "closed"}]
        d.upsert_issue(api, "test/repo", "marker", "title", "body")
        api.request.assert_not_called()

    def test_new_bot_issue_is_created_with_labels(self):
        api = Mock()
        api.pages.return_value = []
        d.upsert_issue(api, "test/repo", "marker", "title", "body", labels=["arm64-candidate"])
        api.request.assert_called_once_with("POST", "repos/test/repo/issues",
            {"title": "title", "body": "marker\nbody", "labels": ["arm64-candidate"]})

    def test_existing_unlabeled_record_gets_missing_labels_only(self):
        api = Mock()
        api.pages.return_value = [{"number": 2, "body": "marker\nbody", "state": "closed",
                                   "labels": [{"name": "keep"}]}]
        d.upsert_issue(api, "test/repo", "marker", "title", "body", labels=["keep", "upstream-sync"])
        # Labels are added, but the closed record is not reopened or rewritten.
        api.request.assert_called_once_with("POST", "repos/test/repo/issues/2/labels",
                                            {"labels": ["upstream-sync"]})

    def test_body_refresh_keeps_dispatch_and_retry_receipts(self):
        receipts = ["<!-- candidate-dispatched:2-abc -->", "<!-- candidate-run:alpha41-r2 -->",
                    "<!-- candidate-retries-exhausted:2 -->"]
        api = Mock()
        api.pages.return_value = [{"number": 2, "body": "marker\nold\n" + "\n".join(receipts), "labels": []}]
        issue = d.upsert_issue(api, "test/repo", "marker", "title", "new")
        for receipt in receipts:
            self.assertIn(receipt, issue["body"])
        self.assertNotIn("old", issue["body"])


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        # Existing head PR, upstream releases, then open PRs scanned for superseded proposals.
        self.api.pages.side_effect = [[], [RELEASE], []]
        self.api.request.return_value = {"number": 7, "html_url": "https://example/pr/7", "draft": True,
                                         "head": {"sha": SHA}}

    def fake_git(self, *args, **kwargs):
        if args[0] == "rev-parse":
            return SHA if args[1].startswith("FETCH_HEAD") else BASE
        if args[0] == "merge-base":
            return "c" * 40
        if args[0] == "ls-remote":
            return BASE + "\trefs/heads/main"
        return "file.kt" if args[0] == "diff" else "commit"

    @patch.object(d, "ancestry", return_value=False)
    def test_new_upstream_lfs_objects_are_mirrored_before_merging(self, ancestor):
        oid = "a" * 64
        def lfs_git(*args, **kwargs):
            if args[:2] == ("lfs", "ls-files"):
                return f"{oid} - native/macos/runtime/arm64/libmpv.2.dylib\n"
            return self.fake_git(*args, **kwargs)
        with patch.object(d, "git", side_effect=lfs_git) as git, \
             patch.object(d.subprocess, "run", return_value=Mock(returncode=0)):
            d.sync(self.api, "test/repo", "up/repo", "Dev")
        calls = [c for c in git.call_args_list if c.args[0] == "lfs"]
        fetch = next(c for c in calls if c.args[1] == "fetch")
        self.assertEqual(fetch.args[2], "https://github.com/up/repo.git")
        self.assertIn("--include=native/macos/runtime/arm64/libmpv.2.dylib", fetch.args)
        self.assertFalse(fetch.kwargs.get("authenticated"))
        push = next(c for c in calls if c.args[1] == "push")
        self.assertEqual(push.args[2:], ("origin", "--object-id", oid))
        self.assertTrue(push.kwargs.get("authenticated"))
        order = [c.args[0] for c in git.call_args_list]
        self.assertLess(order.index("lfs"), order.index("commit"))

    @patch.object(d, "ancestry", return_value=False)
    def test_no_new_lfs_objects_means_no_lfs_traffic(self, ancestor):
        with patch.object(d, "git", side_effect=self.fake_git) as git, \
             patch.object(d.subprocess, "run", return_value=Mock(returncode=0)):
            d.sync(self.api, "test/repo", "up/repo", "Dev")
        self.assertFalse(any(c.args[:2] in (("lfs", "fetch"), ("lfs", "push")) for c in git.call_args_list))

    def test_unexpected_lfs_paths_are_refused(self):
        listing = f"{'b' * 64} * odd,path*.dylib"
        with patch.object(d, "git", return_value=listing):
            with self.assertRaisesRegex(RuntimeError, "unexpected paths"):
                d.mirror_lfs_objects("up/repo", "c" * 40, SHA)

    @patch.object(d, "ancestry", return_value=True)
    def test_no_changes_has_no_mutations(self, ancestor):
        with patch.object(d, "git", side_effect=self.fake_git):
            d.sync(self.api, "test/repo", "up/repo", "Dev")
        self.api.request.assert_not_called()
        self.api.pages.assert_not_called()

    @patch.object(d, "ancestry", return_value=False)
    def test_existing_pr_is_not_force_pushed(self, ancestor):
        self.api.pages.side_effect = [[{"number": 7, "state": "open", "draft": True, "html_url": "pr", "head": {"sha": SHA}}], []]
        with patch.object(d, "git", side_effect=self.fake_git) as git:
            d.sync(self.api, "test/repo", "up/repo", "Dev")
        self.assertFalse(any(c.args[0] == "push" for c in git.call_args_list))
        dispatch = next(c for c in self.api.request.call_args_list if 'dispatches' in c.args[1])
        self.assertEqual(dispatch.args[2]["inputs"]["source_sha"], SHA)

    @patch.object(d, "ancestry", return_value=False)
    def test_closed_candidate_requires_manual_decision(self, ancestor):
        self.api.pages.side_effect = [[{"state": "closed", "html_url": "pr"}]]
        with patch.object(d, "git", side_effect=self.fake_git):
            d.sync(self.api, "test/repo", "up/repo", "Dev")
        self.api.request.assert_not_called()

    @patch.object(d, "ancestry", return_value=False)
    def test_duplicate_run_does_not_dispatch_validation_again(self, ancestor):
        self.api.pages.side_effect = [[{"state": "open", "draft": True, "html_url": "pr",
                                       "body": f"<!-- validation-dispatched:{SHA} -->", "head": {"sha": SHA}}], []]
        with patch.object(d, "git", side_effect=self.fake_git):
            d.sync(self.api, "test/repo", "up/repo", "Dev")
        self.api.request.assert_not_called()

    @patch.object(d, "ancestry", return_value=False)
    def test_new_commits_merge_without_rewriting_history(self, ancestor):
        with patch.object(d, "git", side_effect=self.fake_git) as git, \
             patch.object(d.subprocess, "run", return_value=Mock(returncode=0)):
            d.sync(self.api, "test/repo", "up/repo", "Dev")
        pushes = [c for c in git.call_args_list if c.args[0] == "push"]
        self.assertEqual(len(pushes), 1)
        self.assertNotIn("--force", pushes[0].args)
        self.assertTrue(any(c.args[0] == "commit" for c in git.call_args_list))

    @patch.object(d, "ancestry", return_value=False)
    def test_conflict_reports_files_without_commit_or_push(self, ancestor):
        outcome = {"resolved": {"a.xml": "#1 union"}, "unresolved": {"file.kt": "#1 manual"}}
        with patch.object(d, "git", side_effect=self.fake_git) as git, \
             patch.object(d.subprocess, "run", return_value=Mock(returncode=1)), \
             patch.object(d.conflict_rules, "load_rules", return_value={}), \
             patch.object(d.conflict_rules, "resolve_worktree", return_value=outcome), \
             patch.object(d, "upsert_issue", return_value={"html_url": "conflict", "number": 3, "state": "closed"}) as issue:
            d.sync(self.api, "test/repo", "up/repo", "Dev")
        self.assertFalse(any(c.args[0] in ("commit", "push") for c in git.call_args_list))
        self.assertTrue(any(c.args[:2] == ("merge", "--abort") for c in git.call_args_list))
        self.assertIn("file.kt", issue.call_args.args[-1])
        # A single rolling issue, reopened when a previous blockage was closed.
        self.assertEqual(issue.call_args.args[2], d.CONFLICT_MARKER)
        self.assertEqual(issue.call_args.kwargs["labels"], ["upstream-sync"])
        self.api.request.assert_any_call("PATCH", "repos/test/repo/issues/3", {"state": "open"})

    @patch.object(d, "ancestry", return_value=False)
    def test_fully_auto_resolved_conflict_opens_labeled_draft(self, ancestor):
        outcome = {"resolved": {"a.xml": "#1 union"}, "unresolved": {}}
        self.api.request.side_effect = lambda method, path, data=None, **kw: (
            {"number": 8, "draft": True, "html_url": "pr", "body": data["body"], "head": {"sha": SHA}}
            if path.endswith("/pulls") else None)
        with patch.object(d, "git", side_effect=self.fake_git) as git, \
             patch.object(d.subprocess, "run", return_value=Mock(returncode=1)), \
             patch.object(d.conflict_rules, "load_rules", return_value={}), \
             patch.object(d.conflict_rules, "resolve_worktree", return_value=outcome):
            d.sync(self.api, "test/repo", "up/repo", "Dev")
        self.assertTrue(any(c.args[0] == "commit" for c in git.call_args_list))
        self.assertFalse(any(c.args[:2] == ("merge", "--abort") for c in git.call_args_list))
        pr = next(c for c in self.api.request.call_args_list if c.args[1].endswith("/pulls"))
        self.assertTrue(pr.args[2]["draft"])
        self.assertIn("auto-resolved", pr.args[2]["body"])
        self.assertIn("a.xml", pr.args[2]["body"])
        self.api.request.assert_any_call("POST", "repos/test/repo/issues/8/labels",
                                         {"labels": ["upstream-sync", "auto-resolved"]})

    @patch.object(d, "ancestry", return_value=False)
    def test_moved_main_cannot_push_stale_integration(self, ancestor):
        def moved(*args, **kwargs):
            return SHA + "\tmain" if args[0] == "ls-remote" else self.fake_git(*args, **kwargs)
        with patch.object(d, "git", side_effect=moved) as git, \
             patch.object(d.subprocess, "run", return_value=Mock(returncode=0)):
            with self.assertRaisesRegex(RuntimeError, "main moved"):
                d.sync(self.api, "test/repo", "up/repo", "Dev")
        self.assertFalse(any(c.args[0] == "push" for c in git.call_args_list))


class SupersedeTests(unittest.TestCase):
    OLD, OTHER = "1" * 40, "2" * 40

    def pr(self, number, sha, draft=True, user="github-actions[bot]", repo="test/repo", prefix=d.SYNC_PREFIX):
        return {"number": number, "draft": draft, "html_url": f"pr/{number}", "user": {"login": user},
                "head": {"ref": prefix + sha, "repo": {"full_name": repo}}}

    def closed(self, api):
        return [c.args[1] for c in api.request.call_args_list if c.args[0] == "PATCH"]

    def test_contained_bot_drafts_are_closed_with_a_pointer(self):
        api = Mock()
        api.pages.return_value = [self.pr(5, self.OLD), self.pr(9, SHA)]
        with patch.object(d, "ancestry", return_value=True):
            d.close_superseded(api, "test/repo", 9, SHA)
        self.assertEqual(self.closed(api), ["repos/test/repo/pulls/5"])
        api.request.assert_any_call("POST", "repos/test/repo/issues/5/comments",
            {"body": "Superseded by #9, which contains every commit in this proposal."})

    def test_unrelated_owner_or_ready_prs_stay_open(self):
        api = Mock()
        api.pages.return_value = [
            self.pr(1, self.OLD, draft=False),             # owner marked it ready
            self.pr(2, self.OLD, user="Unitron07"),        # not the bot
            self.pr(3, self.OLD, repo="someone/fork"),     # head from another repository
            self.pr(4, self.OLD, prefix="feature/"),       # not a sync branch
            self.pr(6, self.OTHER),                        # diverged lineage
        ]
        with patch.object(d, "ancestry", side_effect=lambda old, new: old != self.OTHER):
            d.close_superseded(api, "test/repo", 9, SHA)
        self.assertEqual(self.closed(api), [])

    def test_unknown_history_is_left_for_the_owner(self):
        api = Mock()
        api.pages.return_value = [self.pr(5, self.OLD)]
        with patch.object(d, "ancestry", side_effect=RuntimeError("Cannot determine source ancestry")):
            d.close_superseded(api, "test/repo", 9, SHA)
        api.request.assert_not_called()


class MonitorTests(unittest.TestCase):
    @patch.object(d, "git", return_value=SHA)
    @patch.object(d, "ancestry", return_value=False)
    def test_processed_release_does_not_repeat_sync_dispatch(self, ancestor, git):
        api = Mock()
        api.pages.return_value = [RELEASE]
        with patch.object(d, "upsert_issue", return_value={"number": 9, "html_url": "candidate",
                    "body": f"<!-- sync-dispatched:{SHA} -->"}):
            d.monitor(api, "test/repo", "up/repo", "")
        api.request.assert_not_called()

    @patch.object(d, "git", return_value=SHA)
    @patch.object(d, "ancestry", return_value=True)
    def test_integrated_release_never_requests_sync(self, ancestor, git):
        api = Mock()
        api.pages.return_value = [RELEASE]
        with patch.object(d, "upsert_issue", return_value={"number": 9, "body": "candidate", "html_url": "candidate"}), \
             patch.object(d, "prepare_integrated_candidate", return_value=("stable0-r1", False)):
            d.monitor(api, "test/repo", "up/repo", "")
        self.assertFalse(any("upstream-sync.yml" in c.args[1] for c in api.request.call_args_list))

    @patch.object(d, "git", return_value=SHA)
    @patch.object(d, "ancestry", return_value=False)
    def test_unintegrated_stable_and_prerelease_only_record_candidates(self, ancestor, git):
        for release in [RELEASE, RELEASE | {"prerelease": True, "tag_name": "1.0.0-beta.1"}]:
            api = Mock()
            api.pages.return_value = [release]
            with patch.object(d, "upsert_issue", return_value={"number": 9, "body": "candidate", "html_url": "candidate"}) as issue:
                d.monitor(api, "test/repo", "up/repo", "")
            self.assertIn("**False**", issue.call_args.args[-1])
            self.assertEqual(issue.call_args.kwargs["labels"], ["arm64-candidate"])
            dispatch = next(c for c in api.request.call_args_list if c.args[0] == "POST")
            self.assertIn("upstream-sync.yml/dispatches", dispatch.args[1])
            self.assertEqual(dispatch.args[2]["inputs"]["upstream_tag"], release["tag_name"])

    def test_missing_tag_or_api_failure_does_not_create_candidate(self):
        api = Mock()
        api.pages.return_value = [RELEASE]
        api.request.side_effect = RuntimeError("HTTP 404")
        with patch.object(d, "upsert_issue") as issue:
            with self.assertRaises(RuntimeError):
                d.monitor(api, "test/repo", "up/repo", "missing")
        issue.assert_not_called()


if __name__ == "__main__":
    unittest.main()
