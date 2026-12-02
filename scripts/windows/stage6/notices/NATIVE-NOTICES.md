# Native dependency provenance and corresponding-source status

Application: GPLv3; upstream LICENSE and vendor compose-media-player LICENSE are
retained. JDK runtime legal/ and existing JAR META-INF notices are preserved.
QuickJS-KT a081755bcdb18ee6afa7ffee25b8fa976f06d31f, QuickJS
04be246001599f5995fa2f2d8c91a0f198d3f34c and c-vector
774773d4cb1e66dd736e90e7f482d4f22af464c6 license files/provenance are copied from
the verified source build. Vulkan-Loader/Headers notices are kept in separate
directories to avoid filename collisions. WebView2 SDK 1.0.4078.44 LICENSE and
NOTICE are copied from the hash-verified NuGet package; no WebView2 browser
runtime is silently downloaded or bundled by the MSI.

## Historical ARM64 mpv/FFmpeg archive

The previously used mpv development archive has SHA256
`015f133399b3525021b6d937cf54ace2761d4f70224d5e62f5df24191b28f398`.
Its pinned recipe is
[mpv-winbuild-cmake](https://github.com/shinchiro/mpv-winbuild-cmake/tree/1f8d2e76255abc48f0456d9be99b4cab9c6566e6).
The archive identifies mpv
`e471496c56f0f49c133bd88b50aed62b845f1909` and FFmpeg
`9a861e9687d30e657d59521817cad18405995983`, but it does not carry the exact
transitive source trees used by its `ninja update` build. The upstream build log
artifact is retained for one day. License texts and those two commit IDs alone
cannot establish the source for the full statically linked DLL. This review found
no evidence of a license violation; it cannot clear that old binary for public
redistribution.

## Downstream corresponding-source build

`.github/workflows/windows-arm64-media-source.yml` now builds the ARM64 media
runtime from the pinned builder recipe rather than downloading that old binary for
candidate builds. It records every resolved source repository and revision, retains
the builder recipe and patches, captures the resolved and extracted package source
trees plus build configuration/logs, and creates a checksummed
`CORRESPONDING-SOURCE.tar.zst` tied to the produced `libmpv-2.dll` hash.

The candidate workflow consumes the matching source-build artifact. The Windows
runtime step verifies the DLL, archive, mpv and FFmpeg revisions against the
build manifest. `Build-Installer.ps1` rejects a candidate without the matching
source archive and includes that archive and source provenance in the internal
candidate bundle. Development-only image checks may still use the historical
prebuilt archive; those bytes are not eligible for public distribution.

The new workflow is a build path, not yet evidence that a particular release
binary has passed source closure. Before setting
`nativeLicenseAndCorrespondingSourceClosure=true`, inspect a completed source
build artifact, confirm the source archive hash matches the DLL manifest, confirm
the resolved dependency inventory is complete, and ensure the unencrypted
corresponding-source archive will be distributed alongside the exact public
binary. Keep `publicDistributionCleared=false` until the matching source asset is
actually included with the release.

Build-only tools: WiX 4.0.6 package (MS-RL), source commit
73c897383236ddbbbc6ba257634013c1269ceec2; age 1.3.2 (BSD-3-Clause),
https://github.com/FiloSottile/age/tree/v1.3.2. Their archive hashes are recorded in
BUILD-PROVENANCE.json. Their executables/private keys are not installed into the
application payload. Source/build provenance and inventory are evidence, not an
assertion that the public release gates have been cleared.
