# Stage 6 — ARM64 release candidates

## Candidate discovery

`upstream-release-monitor.yml` checks every six hours (`43 */6 * * *`, UTC).
Manual dispatch accepts an exact upstream release tag. It paginates all public
releases, resolves each tag to its source commit, and records release ID, tag,
source, GitHub prerelease flag and update timestamp in deduplicated candidate
issues. Stable and preview releases are monitored; alpha/beta/rc suffixes remain
previews regardless of the GitHub flag. Drafts are ignored and upstream private
drafts are not visible to this token. A missing tag, rate limit, API/network or git
failure fails the job: it is never interpreted as no releases.

Changed tag targets, replaced IDs, and changed release metadata create a new
candidate identity. Deleted releases retain their audit issues and cannot pass
candidate preparation. Re-running identical data creates no duplicate issue.
The initial scan records historical releases as well; this is an intentional
bootstrap audit, not a request to build all of them. Candidate issues link sync
proposals and state whether the release commit is in main. If not, the owner
receives an automatically dispatched exact-tag sync proposal (release lineage can
differ from Dev). A persisted dispatch receipt suppresses repeated requests;
conflicts use the same diagnostic-issue path as Dev synchronization. Candidate
issues link the exact source branch search. Closed candidate records do not
request new syncs.

## Automatic release flow

A new upstream release is built and published without owner steps:

1. The monitor opens the candidate issue and dispatches an exact-tag sync PR.
   Only the newest upstream release is built; older open candidate issues are
   closed as superseded.
2. `upstream-validation.yml` runs native, QuickJS, integration and image checks on
   the exact sync PR head. When all pass, the PR has no rule-resolved conflicts
   and GitHub reports it mergeable, `merge_validated_sync.py` merges it and
   re-dispatches the monitor for that tag. Dev syncs, conflicted or failed syncs
   stay open for review.
3. The monitor sees the release source in main, allocates the next revision and
   globally increasing MSI sequence in a bot ledger PR, merges it, and dispatches
   `windows-arm64-release.yml`. A dispatched candidate is never rebuilt: if its
   build fails and no release with its version exists, a later monitor run
   allocates the next revision (`r2`, `r3`) and dispatches that instead, up to
   three candidates per upstream release. After the third failure the candidate
   issue gets one comment and the release waits for a manual revision.
4. When `.github/arm64-release-policy.json` sets both `publicDistributionCleared`
   and `nativeLicenseAndCorrespondingSourceClosure` to `true`, the `publish` job
   verifies the bundle checksums and publishes the release (a prerelease for
   alpha/beta/rc tags) with the MSI, the matching corresponding-source archive,
   notices and `SHA256SUMS.txt`. The body is a fixed install header followed by
   the upstream release notes, with @mentions quoted and `#123` references
   qualified to the upstream repository. The candidate issue is then closed.
   While either gate is false, the run instead produces the owner-encrypted
   candidate and a metadata-only draft, as before.

Fully unattended runs require the `arm64-internal-candidate` environment to have
no required reviewers; with reviewers configured, step 3 waits for approval.

## Version allocation

| Field | Example | Purpose |
|---|---|---|
| Upstream version | 0.1.33-alpha | Exact upstream basis |
| Downstream revision | 1, then 2 | Hotfixes against that basis |
| Human version / release tag | 0.1.33-alpha+arm64.1 | SemVer build metadata plus explicit fork revision comparison |
| MSI product version | 1.0.42 | Independent globally increasing owner-allocated sequence |
| Asset | Nuvio-ARM64-Windows-arm64-0.1.33-alpha+arm64.1.msi | Strict architecture and release binding |

MSI sequence must increase across ALL candidates, including channel changes,
previews and retries that change payload. It is 1..65535; stop and design a new
numeric epoch before exhaustion. Never reuse a sequence or human version for a
changed payload. Ledger checks prevent duplicate allocations; owner review must
also enforce increasing order. Human version orders upstream SemVer first,
numeric arm64 revision second. Build metadata alone would not work with a normal
SemVer comparator, so ARM64 uses its dedicated comparator. Changing channel does
not authorize a downgrade: a stable build can wait for a newer stable upstream
version. MSI numbers are not derived by stripping alpha. Dev images use revision
0 / MSI 1.0.0 and are not release assets.

## Controlled build procedure

The automatic flow above performs these steps; they remain valid for a manual
hotfix revision.

1. Integrate and validate the exact upstream source.
2. Add a record to `.github/arm64-candidates.json` on main, via PR:

```json
{
  "alpha33-r1": {
    "release_id": 426017592,
    "upstream_tag": "0.1.33-alpha",
    "upstream_sha": "<40-character resolved tag commit>",
    "downstream_sha": "<40-character approved integrated source commit>",
    "revision": 1,
    "package_sequence": 1
  }
}
```

3. Configure the GitHub environment `arm64-internal-candidate` with required
   owner reviewers and a main-only deployment restriction. This repository change
   does not configure GitHub environment protection. Its presence alone is not
   proof an approval gate is configured. The reviewed main ledger and manual
   dispatch are additional gates.
4. Run `windows-arm64-release.yml` from main with that candidate key. Preparation
   re-fetches upstream tag, compares release ID/tag/SHA, checks both ancestry
   relationships, and pins the immutable downstream source. A branch that moves
   cannot change the selected build source. Build jobs have read-only tokens and
   no inherited secrets. Set public NUVIO_SUPABASE_* repository variables if an
   owner image needs configured authentication; never add service-role keys.
5. ARM64/x64 integration and QuickJS pass before native ARM64 image construction.
   Candidate builds first run `windows-arm64-media-source.yml` from the pinned
   builder recipe, then package only its hash-matched ARM64 DLL. The source archive
   and source manifest must match the exact DLL hash and record every resolved
   dependency revision. Existing media lifecycle, HTTP/HTTPS, closure, image/JAR
   PE audit and packaged startup smoke remain required. The audited image is
   passed to native jpackage/WiX, not rebuilt by a second Compose packaging task.
   The resulting MSI must report Arm64 template, exact ProductName/Version/
   UpgradeCode and per-user scope. WiX must be on PATH. Native ARM64 jpackage
   capability is a construction gate; a failure must not be worked around using
   an x64 launcher.
6. The internal candidate bundle includes the MSI, SHA256SUMS, image file hash
   inventory, native provenance, license notices, the matching
   `CORRESPONDING-SOURCE.tar.zst`, LICENSE and explicit unsigned/development
   status. `arm64-candidate-metadata` records the exact upstream and downstream
   relationship. The source archive is kept with the candidate so the exact
   corresponding sources can be attached with any later public binary.
7. A separate write-token job executes no checked-out application code. With the
   public gates cleared it publishes the release described in the automatic flow;
   otherwise it creates a **metadata-only draft** with no installers attached.
   Existing releases are never modified. There is no automatic-installer enable
   switch.

Native release packaging is experimental pending the first approved candidate
run. Normal PR CI supplies an app image, not an installer. Current ledger is empty
because Stage 6 source is not yet approved/integrated. No matching Stage 6 MSI is
claimed. For actual public shipping a follow-up must validate candidate bytes,
reattest source/run identity, collect full notices/sources and gate final binary
attachment/publication through a protected approval environment.

## Identity, profile and trust

ARM64 uses display/launcher/package/menu name `Nuvio-ARM64`, vendor
`Nuvio-ARM64 contributors`, per-user install, and upgrade UUID
`febc83be-f241-4a78-8f6c-10af5e358acc`. It is distinct from official Nuvio's UUID
and install name. Windows icon customization uses only fork-named shortcuts and
a separate fork icon directory, preserving official Nuvio shortcuts. MSI ProductCodes are generated per package. Validate actual
registry, shortcuts, install directory and uninstall behavior are not required to be tested on hardware for any release. They remain unverified unless the owner chooses to perform optional QA.
Production `%APPDATA%/Nuvio`, cache and SDK authentication identity are preserved;
there is NO silent profile migration. The fork and official app may share data:
installer identity separation does not establish safe simultaneous production
profile use. Use a separate Windows test user for all installation tests.

The owner chose unsigned public distribution. Packages remain unsigned; checksums do not establish publisher identity or SmartScreen trust. Windows may warn or block the installer. jpackage
Windows prerequisites are documented by [Oracle](https://docs.oracle.com/en/java/javase/21/jpackage/packaging-overview.html).

## Public release gate status

`.github/arm64-release-policy.json` records the owner's release decisions. The
owner cleared public distribution and native source closure, so candidate runs
publish automatically. Inherited desktop/mobile release workflows are restricted
to the official upstream repository to avoid a fork publish bypass.

- The historical libmpv archive
  `015f133399b3525021b6d937cf54ace2761d4f70224d5e62f5df24191b28f398` is not
  source-cleared and is used only by development images. Release builds use the
  downstream source build, which captures the exact transitive source revisions
  and packages a matching source archive. Source closure is enforced per release:
  `Build-Installer.ps1` refuses media without closure or whose source archive hash
  differs from the DLL manifest, and the `publish` job attaches that exact
  archive beside the MSI. Retain original upstream and vendor licenses for
  QuickJS, Vulkan, WebView2, JDK, Skiko and every other shipped dependency.
- Windows ARM64 credential values in desktop preferences are protected with
  current-user DPAPI encryption; ordinary preferences keep their existing format.
  Legacy plaintext values, Supabase sessions and PKCE verifiers migrate on first
  read. Debrid, TMDB, MDBList and IntroDB API keys, Simkl access tokens, pending
  provider authorization data and saved server credentials use the protected path.
  Settings sync omits those API keys; a successful pull also replaces legacy cloud
  profile blobs that still contain them. DPAPI data is bound to the same Windows
  user and machine; transfer/recovery is not supported. This closes the
  credential-storage decision for the ARM64 Windows release.
- Physical Surface installer, upgrade, uninstall, rollback and profile-preservation
  testing is optional owner QA, not a gate for this or future ARM64 releases. Do
  not claim these behaviors were validated unless the optional tests were run.
- The owner explicitly chose unsigned public distribution. The decision is recorded;
  no publisher identity or signature claim is made. Releases must identify the MSI as
  unsigned and publish checksums. Windows may show SmartScreen/Smart App Control
  warnings or block the installer under device policy.
- No integrity-verified automatic installation path has been implemented.

Public artifacts must exclude profiles, credentials, provider URLs, raw logs and
owner testing data. Development evidence and package inventory are not clearance
to distribute native binaries. Keep internal candidates access-controlled under
repository/environment policy until the gates close.

## First MSI preparation after Stage 6 merge

PR #17 is merged. The first proposed candidate uses integrated 0.1.32-alpha,
application source 086ec17bc8d4e3d01bb868ce7e05af0d519cfb04, downstream revision 1
and MSI sequence 1. [FIRST_MSI_CANDIDATE.md](FIRST_MSI_CANDIDATE.md) supersedes the
original empty-ledger/pre-construction status above and documents the jpackage
MSI architecture defect, WiX4 container, owner-only encryption and exact approval
steps. Candidate-mode uploads are encrypted; an environment approval alone does
not make public-repository artifacts private. The native source-closure gate remains open. Credential storage is protected and the explicit unsigned-trust decision is recorded. Physical installer/upgrade QA is not a
release gate for any candidate or future release.
