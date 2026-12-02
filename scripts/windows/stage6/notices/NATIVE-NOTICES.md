# Native dependency provenance and unresolved distribution review

Application: GPLv3; upstream LICENSE and vendor compose-media-player LICENSE are
retained. JDK runtime legal/ and existing JAR META-INF notices are preserved.
QuickJS-KT a081755bcdb18ee6afa7ffee25b8fa976f06d31f, QuickJS
04be246001599f5995fa2f2d8c91a0f198d3f34c and c-vector
774773d4cb1e66dd736e90e7f482d4f22af464c6 license files/provenance are copied from
the verified source build. Vulkan-Loader/Headers notices are kept in separate
directories to avoid filename collisions. WebView2 SDK 1.0.4078.44 LICENSE and
NOTICE are copied from the hash-verified NuGet package; no WebView2 browser
runtime is silently downloaded or bundled by the MSI.

## ARM64 mpv/FFmpeg review

mpv source: https://github.com/mpv-player/mpv/tree/e471496c56f0f49c133bd88b50aed62b845f1909
FFmpeg source: https://github.com/FFmpeg/FFmpeg/tree/9a861e9687d30e657d59521817cad18405995983
Builder recipe:
https://github.com/shinchiro/mpv-winbuild-cmake/tree/1f8d2e76255abc48f0456d9be99b4cab9c6566e6
Archive SHA256: 015f133399b3525021b6d937cf54ace2761d4f70224d5e62f5df24191b28f398.

The pinned builder recipe's ARM64 workflow includes an aarch64 build, runs
`ninja update` before compiling, and its FFmpeg recipe uses static pkg-config
linking with `--enable-gpl` and `--enable-version3`. It enables a broad codec and
library set, including x264, x265, libvpx, dav1d, aom, SVT-AV1, libass, OpenSSL,
libjxl, libplacebo, and others. The workflow uploads build/configure logs as an
artifact with one-day retention. The published dev archive contains the binaries
and development headers; it does not contain the resolved source commits, full
build logs, source trees, or complete corresponding-source bundle for every linked
dependency.

Therefore the mpv/FFmpeg license texts and the pinned builder recipe are not enough
to identify the exact source and licenses for all code in this ARM64 DLL. The
upstream build updates dependency repositories without a checked-in lockfile;
the archive's mpv and FFmpeg commit identifiers do not establish every transitive
dependency revision. This review found no evidence that the archive itself
provides complete corresponding source. It does not establish a license violation,
but it cannot clear redistribution.

**Required to close this gate:** build the ARM64 media DLL from a downstream
manifest that pins every direct and transitive source revision; preserve the exact
configure/build arguments, patches, and notices; generate and review a dependency
inventory; and publish a source bundle corresponding to those exact binaries.
Until that is complete, keep
`nativeLicenseAndCorrespondingSourceClosure=false` and
`publicDistributionCleared=false`. Do not reuse this prebuilt DLL for public
distribution while claiming source closure.

Build-only tools: WiX 4.0.6 package (MS-RL), source commit
73c897383236ddbbbc6ba257634013c1269ceec2; age 1.3.2 (BSD-3-Clause),
https://github.com/FiloSottile/age/tree/v1.3.2. Their archive hashes are recorded in
BUILD-PROVENANCE.json. Their executables/private keys are not installed into the
application payload. Source/build provenance and inventory are evidence, not an
assertion that every public-release obligation has been closed.
