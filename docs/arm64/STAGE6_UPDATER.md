# Stage 6 — fork updater

## Verified call path

`AppUpdaterController.ensureAutoCheckStarted()` / `checkForUpdates()` call
`AppUpdaterRepository.getLatestChannelUpdate()`, using `httpRequestRaw` against
GitHub's REST API. `releasePath`, `selectUpdate`, `ReleaseSelector` and
`VersionUtils` control discovery and comparison. Desktop formerly forced
ALL_RELEASES, took the newest returned release with permissive asset fallback,
and used `isRemoteNewerLegacy`. `downloadUpdateAsset` streamed a file;
`installDownloadedUpdate` called `launchInstaller`, `windowsInstallerCommand`
(`msiexec /i` for MSI), then scheduled process exit. This was verified in code,
not inferred from README links. Original download did not verify checksums.

## Windows ARM64 policy

The release source is fixed when the package is built, not chosen from the
runtime CPU. Fork builds (`isForkWindowsArm64` in `composeApp/build.gradle.kts`,
generated as `AppVersionConfig.DESKTOP_FORK_WINDOWS_ARM64`) query only
Unitron07/Nuvio-ARM64 and never install automatically. Upstream builds keep
NuvioMedia/NuvioDesktop and its distribution behavior. A fork build running on
an x64 or emulated JVM therefore can no longer be offered upstream's x64 MSI
(PR #83; see `DesktopReleaseSourceTest`).

ARM64 fetches the first 100 releases for all channels, with semantic sorting
rather than relying on latest/publication order. Stable excludes GitHub previews
and semantic prereleases. Beta and All include them but still enforce monotonic
version comparison; legacy changed-label comparison is never used for ARM64.
Older releases outside that 100-item discovery window are not searched (safe
no-update rather than architecture fallback). Missing/empty/no-compatible-release
results use the existing no-update handling; network/API errors use existing
failure feedback. Ignored version and selected channel are stored in a separate
`nuvio_arm64_updater` settings store, without migrating account/profile data.
Existing controller channel-switch cancellation, state reset and ignored-tag
reset remain in place. Dismissing an informational ARM64 banner stores the ignored tag, so it does not
repeat automatically. Forced manual checks may show an ignored update.

`ForkArm64Updates.select()` accepts only an exact name bound to a parsed fork tag:
`Nuvio-ARM64-Windows-arm64-<version>.msi`. It requires a nonzero size, GitHub API
SHA256 digest syntax, and exact fork release-page/download URL. x64-only releases,
foreign hosts, drafts, invalid metadata, missing assets or missing digests never
fall back to another installer. Release notes come from that same release.
`ForkArm64Version` compares upstream SemVer then numeric downstream revision, so
revision 10 exceeds 2, equivalent versions do not repeat, and older upstream
versions cannot be offered as hotfix upgrades. Revision-0 development builds can
transition to revision 1 of the same upstream basis.

## Transition gates

**Phase A (superseded):** informational discovery only; the action was **View
release** and opened the validated fork release page.

**Phase C implemented (owner-approved):** the banner matches upstream: **Update**
downloads with a progress bar, then runs `msiexec /i` on the MSI and exits.
Integrity binding, all in `AppUpdaterPlatform.desktop.kt`:

- `ForkArm64Updates.select()` still accepts only the exact fork asset name, URL
  and release page, and now carries the asset's GitHub `sha256:` digest as
  `AppUpdate.expectedSha256`.
- The fork downloader refuses a missing/malformed digest or any URL outside
  `Unitron07/Nuvio-ARM64/releases/download/`, hashes bytes while streaming, and
  deletes the partial file on a size or SHA-256 mismatch.
- Verified paths are remembered in memory only. Right before `msiexec`, the file
  is hashed again; a mismatch or a file not verified in this process is deleted
  and refused, so a file swapped in the user-writable updates folder never runs.
- Packages are still unsigned, so the GitHub digest is the trust anchor: it
  protects against corrupted or substituted downloads, not against a compromised
  GitHub account. Authenticode signing remains a release gate.

Upstream builds pass no digest and keep their original behavior.

Original Nuvio attribution/documentation/license links remain. Updater tests in
`ForkArm64UpdatesTest` cover strict assets/URLs/digests, missing release/asset,
stable and preview policy, numeric revisions, invalid/older/equal versions and
repository list selection. Existing controller/repository/network behavior tests
remain applicable; complete fault-injected HTTP/controller tests for ARM64 are
still follow-up work. UI text uses a new resource with normal English fallback.

## Windows regression-suite portability

Adding all desktop updater tests to ARM64/x64 Windows CI exposed three inherited
Linux command-construction tests with hard-coded Unix absolute-path expectations.
Their fixture expectations now use the host's File.absolutePath, matching the
existing command builder; Linux product behavior is unchanged. The suite remains
included on both Windows architectures rather than excluding those tests.
