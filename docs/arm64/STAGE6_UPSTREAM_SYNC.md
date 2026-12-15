# Stage 6 — upstream synchronization

## Inspection and implementation plan

Inspected fork main `4cfa5499` (merged Stage 5 PR #10) and upstream Dev
`3e876f699e59e38b66ccc738331fa8071cbf29cc` on 2026-10-30. Upstream default is
`Dev`; the other observed active branch is `feat/desktoptorengine`. No release
branch was observed. Fork default is `main`. Their common ancestor is
`5e18596aa919a6a4e7b6cdee7f90dfaabbf71b00`; main has 75 unique commits, Dev 85.
Upstream release `0.1.33-alpha`, release ID `426017592`, reports target commit
`5f99fb4dba1ee43258977abacde7703a27e941fa`; release automation always resolves the
actual tag commit rather than trusting target_commitish. Upstream labels this
alpha non-prerelease: we must inspect semantic suffixes as well as GitHub flags.

Original desktop packaging is Compose/jpackage, display name Nuvio, MSI upgrade
UUID `395990ee-9b8a-3548-922c-e7a23a495b8d`, architecture-based artifact names,
no observed Windows signing configuration. Existing Windows workflows cover
QuickJS on ARM64/x64, native architecture checks, Stage 3 integration on both
architectures, and an ARM64 development image with closure/startup checks.
The official desktop release workflow builds x64 Windows packages, not this port.

Plan: A) merge proposals and trusted CI dispatch; B) immutable release candidate
records; C) fork identity and internal MSI construction; D) architecture-specific
informational updater; E) reviewed ledger + pinned internal build + metadata-only
draft. C and E remain experimental until native CI and owner installer evidence.
Public publication and automatic installation are deliberately unimplemented.

## Operation

`upstream-sync.yml` checks every six hours (`17 */6 * * *`, UTC), or via Actions →
Upstream synchronization proposals → Run workflow → main. Inputs default to
`NuvioMedia/NuvioDesktop`, `Dev`. Optional upstream_tag selects an exact release
source instead; the release monitor dispatches it once per unintegrated candidate. Only the downstream repository and main execute
the maintenance job. Schedules begin only after owner merges the Stage 6 PR;
this implementation does not merge it. Configure repository Actions permissions
to allow GITHUB_TOKEN to create pull requests. No PAT is needed.

A merge preserves provenance and downstream commits. Cherry-picking loses merge
ancestry and requires maintaining a separate integration ledger; repeated rebases
would rewrite shared history. `merge-base(main,candidate)` is the last shared
integrated ancestor, and ancestry is the integration truth. No main reset,
force-push, blanket upstream-preference conflict resolution, or auto-merge exists.

Each upstream SHA has an immutable `automation/upstream-<full SHA>` branch and at
most one PR. The clean merge is based on the current main snapshot; if main moves
before push the run fails for retry. An existing candidate PR is reused without
rewriting its branch. Once its validation-dispatch marker exists, unchanged runs
only print its link. Closed candidates require an owner decision. A later upstream
revision gets a new proposal rather than changing already-reviewed source; review
and close superseded drafts explicitly. Human edits to a bot branch are not
rewritten. A branch left by an interrupted push/PR API transaction is never
force-pushed: inspect it and recover the PR manually, or remove only that bot
branch after review. Re-running after API failure is safe for main.

Conflicts abort the merge and create/update a deduplicated issue containing exact
SHAs, commit list, diff statistics, and conflicting paths. There is no invalid
merge commit. For resolution, create a separate branch from current main, merge
the reported upstream SHA, resolve each conflict while preserving the ARM64
implementation, then run the complete CI and Surface checklist before merging.
Do not squash a sync merge: retain the upstream parent ancestry. A squash merge
would cause future runs to rediscover the same upstream commits.

The PR links upstream versions (a discovery list, not proof of source inclusion),
compatibility risks and CI. `upstream-validation.yml` is explicitly dispatched at
main with the immutable PR head. It calls existing reusable validation workflows
without inherited secrets and with read-only tokens, credential-free checkout,
and no write credentials. The write job only runs trusted main automation and git
operations with hooks disabled; no upstream scripts execute there. Deployment
values in the image workflow use public repository variables, not secrets.
Concurrent maintenance runs are serialized; pushes use ordinary fast-forward
checks. Failed validation can be manually rerun for the exact head; never treat a
workflow dispatch link as a test pass. GitHub bot push events alone are not CI
orchestration; see [GitHub dispatch documentation](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows).

## Contribution and licensing

Keep LICENSE (GPLv3), upstream attribution and vendored notices. Upstream
CONTRIBUTING restricts major changes to approved feature requests. The fork owner
explicitly requested this downstream milestone; no upstream PR is authorized or
created. The Stage 6 draft links a tracking issue recording that owner request.
No new third-party application dependency is introduced by this automation.

## Limits

Mocked automation tests do not demonstrate live scheduled execution. Bot PR
creation, dispatch permissions, conflicts against future revisions, and CI
capacity must be verified after integration. The scheduled workflow never
executes a candidate application's code with write tokens. Existing trusted
main workflow definitions orchestrate read-only builds of untrusted candidate
code. Review workflow changes in each sync PR before integration.

## CI checkout correction

Credential-free checkout exposed an inherited orphan gitlink: libass-android
`c10b71ab8b4d90796d4a795f775d337c29198ad0` had no .gitmodules mapping. Restored
its verified source URL peerless2012/libass-android and the second orphan
`vendor/quickjs-kt` mapping to dokar3/quickjs-kt. Neither gitlink commit is changed,
and mobile dependencies are not initialized. This permits checkout auth cleanup
without retaining credentials. Stage 6 Windows actions are pinned to verified
checkout/setup-java/upload-artifact commit SHAs.

## Current upstream merge rehearsal

An isolated merge of Dev `3e876f699e59e38b66ccc738331fa8071cbf29cc` into Stage 6
`8d262384` conflicted in `composeApp/src/desktopMain/resources/player-ui/controls.css`.
The merge was aborted and the temporary worktree removed. No integration commit,
main change, or upstream preference resolution was made. Review Stage 4 touch
controls when resolving this conflict; clean merges in other files still need
the full regression suite.

## Rule-based conflict resolution (Stage 7)

Every scheduled attempt from 0.1.33 to 0.1.38 stopped on conflicts and opened a
new issue, so the fork fell 606 commits behind. Sync now merges with diff3 markers
and passes each conflicted file to `scripts/automation/conflict_rules.py`. That
script is standard-library only, treats upstream content as data and reads
`.github/upstream-merge-rules.json` from the trusted main checkout. Each hunk is
either resolved by one named rule or left for a human:

| Rule | Resolves |
|---|---|
| `identical` | both sides made the same change |
| `contained` | both added code and one addition already includes the other |
| `union` | both appended to an allowlisted resource (string table, player CSS) |
| `imports` | Kotlin import blocks: upstream's set, minus imports the fork removed, plus fork imports still referenced |
| `fork-modifier` | the fork only appended its scroll modifiers; they are reapplied after the same unique anchor call in upstream's rewritten line |

A file is staged only when all of its hunks resolve, and resource XML must still
parse with no duplicate names. Paths in `never_auto_paths` (workflows,
automation, native code, the desktop player, Gradle) are always left manual.
If every file resolves, the bot opens the usual draft PR, labelled
`auto-resolved`, with a per-hunk report. It is never merged automatically. If any
file is left, the merge is aborted and one rolling `<!-- upstream-conflict -->`
issue is updated (and reopened when it was closed) instead of opening a new
issue per commit. Maintainers stopped on a conflicted merge can run
`python scripts/automation/conflict_rules.py` (or `--dry-run`) locally.

On the 0.1.38 merge (upstream Dev `bcb930c2`), the rules resolved 9 of the 14
conflicted files, with output identical to the hand resolution apart from line
breaks. Five files were resolved by hand: `DropdownChip.kt`, `ShelfComponents.kt`,
`Main.kt` (one hunk), `NativePlayerController.kt` and `player_bridge.cpp`.

Touch scrolling after 0.1.38: upstream added a window-level Windows touch
fallback (`WindowsTouchScroll.kt`) that converts unhandled touch drags into wheel
events. Both systems read the Main pointer pass, where the innermost handler
sees an event first, so the fork's drag scroll on a container takes and consumes
the drag. The fallback then stops (`change.isConsumed`), which prevents double
scrolling. The fallback covers surfaces the fork never wired up, such as
dialogs, popups and menus. New upstream settings pages use the plain
`LazyColumn`, so they scroll through the fallback without fork momentum. This
needs Surface validation before any candidate build.

## Git LFS objects from upstream

Git LFS storage is per repository, and GitHub rejects a push that references an
LFS object the repository does not hold (`GH008`). Upstream keeps its macOS and
Windows media runtimes in LFS, so any upstream change to them made every merge
branch unpushable, whether the bot or a person resolved it. Before each merge
attempt, the sync now lists the LFS files upstream changed since the integrated
ancestor (`git lfs ls-files <ancestor> <candidate>`), fetches those objects from
upstream anonymously and uploads them here with the workflow token. It runs even
when the merge then stops on conflicts, so the objects are already present for
the hand resolution. Paths outside a plain character set stop the run instead of
being turned into an include pattern.
