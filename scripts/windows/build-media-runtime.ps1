param(
    [string]$BuildRoot = "$PSScriptRoot/../../build/windows-media-arm64",
    [string]$SourceBuildDirectory = ''
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ([Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString() -ne 'Arm64') {
    throw 'This build recipe requires native Windows ARM64.'
}
function Run([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed: $LASTEXITCODE" }
}
function Download([string]$Url, [string]$Destination, [string]$Sha256) {
    if (-not (Test-Path -LiteralPath $Destination)) { Invoke-WebRequest $Url -OutFile $Destination }
    if ((Get-FileHash $Destination -Algorithm SHA256).Hash -ine $Sha256) { throw "Download hash mismatch: $Destination" }
}
function Source([string]$Name, [string]$Url, [string]$Revision) {
    $directory = Join-Path $BuildRoot $Name
    if (-not (Test-Path "$directory/.git")) { Run git @('clone', $Url, $directory) | Out-Host }
    Run git @('-C', $directory, 'checkout', '--detach', $Revision) | Out-Host
    if ((& git -C $directory rev-parse HEAD) -ne $Revision) { throw "Revision mismatch: $Name" }
    if (& git -C $directory status --porcelain) { throw "Source must be clean: $Name" }
    return $directory
}
$BuildRoot = [IO.Path]::GetFullPath($BuildRoot)
New-Item -ItemType Directory -Force $BuildRoot | Out-Null
$runtime = Join-Path $BuildRoot 'runtime'
New-Item -ItemType Directory -Force $runtime | Out-Null
$sourceClosed = $false
$sourceBundlePath = $null
$mpvHash = '015f133399b3525021b6d937cf54ace2761d4f70224d5e62f5df24191b28f398'
$mpvRevision = 'e471496c56f0f49c133bd88b50aed62b845f1909'
$ffmpegRevision = '9a861e9687d30e657d59521817cad18405995983'
if ($SourceBuildDirectory) {
    $sourceRoot = [IO.Path]::GetFullPath($SourceBuildDirectory)
    $mediaProvenancePath = Join-Path $sourceRoot 'provenance.json'
    if (-not (Test-Path -LiteralPath $mediaProvenancePath)) { throw 'Source-build provenance is required.' }
    $mediaProvenance = Get-Content -LiteralPath $mediaProvenancePath -Raw | ConvertFrom-Json
    if ($mediaProvenance.schema -ne 'nuvio-arm64-corresponding-source-v1') { throw 'Unexpected media source manifest.' }
    $sourceDll = Join-Path $sourceRoot 'runtime/libmpv-2.dll'
    if (-not (Test-Path -LiteralPath $sourceDll)) { throw 'Source-built ARM64 libmpv is missing.' }
    $sourceDllHash = (Get-FileHash -LiteralPath $sourceDll -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($sourceDllHash -ine $mediaProvenance.runtimeDll.sha256 -or $sourceDllHash -ine $mediaProvenance.binary.sha256) {
        throw 'The source-built libmpv hash does not match its provenance.'
    }
    $sourceBundlePath = Join-Path $sourceRoot $mediaProvenance.correspondingSource.name
    if (-not (Test-Path -LiteralPath $sourceBundlePath)) { throw 'Matching corresponding-source archive is missing.' }
    if ((Get-FileHash -LiteralPath $sourceBundlePath -Algorithm SHA256).Hash -ine $mediaProvenance.correspondingSource.sha256) {
        throw 'Corresponding-source archive hash mismatch.'
    }
    $mpvArchivePath = Join-Path $sourceRoot $mediaProvenance.builderArchive.name
    if (-not (Test-Path -LiteralPath $mpvArchivePath) -or
        (Get-FileHash -LiteralPath $mpvArchivePath -Algorithm SHA256).Hash -ine $mediaProvenance.builderArchive.sha256) {
        throw 'The source-build archive is missing or does not match provenance.'
    }
    $mediaNoticesPath = Join-Path $sourceRoot 'notices/media'
    $licenseIndexPath = Join-Path $mediaNoticesPath 'LICENSE-INDEX.json'
    if (-not (Test-Path -LiteralPath $licenseIndexPath)) { throw 'Media dependency license index is missing.' }
    $licenseEntries = @(Get-Content -LiteralPath $licenseIndexPath -Raw | ConvertFrom-Json)
    if ($licenseEntries.Count -eq 0) { throw 'Media dependency license index is empty.' }
    foreach ($entry in $licenseEntries) {
        $relative = [string]$entry.path
        if ([IO.Path]::IsPathRooted($relative) -or $relative.Split('/') -contains '..') { throw 'Unsafe path in media license index.' }
        $noticeFile = Join-Path $mediaNoticesPath ($relative.Replace('/',[IO.Path]::DirectorySeparatorChar))
        if (-not (Test-Path -LiteralPath $noticeFile -PathType Leaf)) { throw "Indexed media license file is missing: $relative" }
        if ((Get-FileHash -LiteralPath $noticeFile -Algorithm SHA256).Hash -ine $entry.sha256) { throw "Media license hash mismatch: $relative" }
    }
    $buildMediaNotices = Join-Path $BuildRoot 'notices/media'
    New-Item -ItemType Directory -Force $buildMediaNotices | Out-Null
    Copy-Item -Path (Join-Path $mediaNoticesPath '*') -Destination $buildMediaNotices -Recurse -Force
    $repos = @($mediaProvenance.resolvedSourceRepositories)
    $mpvRepo = $repos | Where-Object { $_.name -ieq 'mpv' } | Select-Object -First 1
    $ffmpegRepo = $repos | Where-Object { $_.name -ieq 'ffmpeg' } | Select-Object -First 1
    if (-not $mpvRepo -or $mpvRepo.revision -notmatch '^[0-9a-f]{40}
$loaderPin = 'f703f919c30c5b67958d35d40a4297cb3823ed78'
$headersPin = '9a0f3099c8a9607a7c0f3127d8abfdc19a93e8c5'
$loader = Source 'Vulkan-Loader' 'https://github.com/KhronosGroup/Vulkan-Loader.git' $loaderPin
$headers = Source 'Vulkan-Headers' 'https://github.com/KhronosGroup/Vulkan-Headers.git' $headersPin
$vswhere = "${env:ProgramFiles(x86)}/Microsoft Visual Studio/Installer/vswhere.exe"
$vs = (& $vswhere -latest -products '*' -format json | ConvertFrom-Json) | Select-Object -First 1
$major = [int]($vs.installationVersion.Split('.')[0])
$generator = if ($major -eq 18) { 'Visual Studio 18 2026' } elseif ($major -eq 17) { 'Visual Studio 17 2022' } else { throw "Unsupported MSVC generator: $major" }
$prefix = Join-Path $BuildRoot 'vulkan-install'
Run cmake @('-S', $headers, '-B', "$BuildRoot/headers-build", '-G', $generator, '-A', 'ARM64', "-DCMAKE_INSTALL_PREFIX=$prefix")
Run cmake @('--install', "$BuildRoot/headers-build", '--config', 'Release')
Run cmake @('-S', $loader, '-B', "$BuildRoot/loader-build", '-G', $generator, '-A', 'ARM64',
    "-DVULKAN_HEADERS_INSTALL_DIR=$prefix", '-DBUILD_TESTS=OFF', "-DCMAKE_INSTALL_PREFIX=$prefix")
Run cmake @('--build', "$BuildRoot/loader-build", '--config', 'Release', '--parallel', '2')
Run cmake @('--install', "$BuildRoot/loader-build", '--config', 'Release')
Copy-Item "$prefix/bin/vulkan-1.dll" $runtime
& "$PSScriptRoot/verify-pe-architecture.ps1" -Architecture arm64 -Path $runtime
$sdk = Join-Path $BuildRoot 'webview2'
$sdkArchive = Join-Path $BuildRoot 'webview2.zip'
Download 'https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4078.44/microsoft.web.webview2.1.0.4078.44.nupkg' $sdkArchive 'dc4d1d9168df26b830398303e50210b6e1729f6ce5a7ac69d2c766852f489962'
if (-not (Test-Path "$sdk/build/native/include/WebView2.h")) { Expand-Archive -LiteralPath $sdkArchive -DestinationPath $sdk }
& "$PSScriptRoot/verify-pe-architecture.ps1" -Architecture arm64 -Path "$sdk/build/native/arm64/WebView2Loader.dll"
$notices = Join-Path $BuildRoot 'notices'
New-Item -ItemType Directory -Force $notices | Out-Null
Copy-Item "$loader/LICENSE*" $notices
Copy-Item "$headers/LICENSE*" $notices
$sourceSha256 = if ($sourceClosed) { (Get-FileHash -LiteralPath $sourceBundlePath -Algorithm SHA256).Hash.ToLowerInvariant() } else { $null }
$buildPurpose = if ($sourceClosed) { 'Source-built ARM64 media binary and exact corresponding-source archive.' } else { 'Development-only prebuilt media runtime; not cleared for distribution.' }
[ordered]@{
    architecture='arm64'; mpvArchiveSha256=$mpvHash
    mpv=$mpvRevision; ffmpeg=$ffmpegRevision
    mediaBuilder='1f8d2e76255abc48f0456d9be99b4cab9c6566e6'
    nativeLicenseAndCorrespondingSourceClosure=$sourceClosed
    correspondingSourceSha256=$sourceSha256
    vulkanLoader=$loaderPin; vulkanHeaders=$headersPin; webview2Version='1.0.4078.44'
    purpose=$buildPurpose
    files=@(Get-ChildItem $runtime -Filter '*.dll' | ForEach-Object {
        @{name=$_.Name;sha256=(Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()}
    })
} | ConvertTo-Json -Depth 5 | Set-Content "$BuildRoot/provenance.json"
Write-Output "ARM64 media runtime: $runtime"
 -or
        -not $ffmpegRepo -or $ffmpegRepo.revision -notmatch '^[0-9a-f]{40}
$loaderPin = 'f703f919c30c5b67958d35d40a4297cb3823ed78'
$headersPin = '9a0f3099c8a9607a7c0f3127d8abfdc19a93e8c5'
$loader = Source 'Vulkan-Loader' 'https://github.com/KhronosGroup/Vulkan-Loader.git' $loaderPin
$headers = Source 'Vulkan-Headers' 'https://github.com/KhronosGroup/Vulkan-Headers.git' $headersPin
$vswhere = "${env:ProgramFiles(x86)}/Microsoft Visual Studio/Installer/vswhere.exe"
$vs = (& $vswhere -latest -products '*' -format json | ConvertFrom-Json) | Select-Object -First 1
$major = [int]($vs.installationVersion.Split('.')[0])
$generator = if ($major -eq 18) { 'Visual Studio 18 2026' } elseif ($major -eq 17) { 'Visual Studio 17 2022' } else { throw "Unsupported MSVC generator: $major" }
$prefix = Join-Path $BuildRoot 'vulkan-install'
Run cmake @('-S', $headers, '-B', "$BuildRoot/headers-build", '-G', $generator, '-A', 'ARM64', "-DCMAKE_INSTALL_PREFIX=$prefix")
Run cmake @('--install', "$BuildRoot/headers-build", '--config', 'Release')
Run cmake @('-S', $loader, '-B', "$BuildRoot/loader-build", '-G', $generator, '-A', 'ARM64',
    "-DVULKAN_HEADERS_INSTALL_DIR=$prefix", '-DBUILD_TESTS=OFF', "-DCMAKE_INSTALL_PREFIX=$prefix")
Run cmake @('--build', "$BuildRoot/loader-build", '--config', 'Release', '--parallel', '2')
Run cmake @('--install', "$BuildRoot/loader-build", '--config', 'Release')
Copy-Item "$prefix/bin/vulkan-1.dll" $runtime
& "$PSScriptRoot/verify-pe-architecture.ps1" -Architecture arm64 -Path $runtime
$sdk = Join-Path $BuildRoot 'webview2'
$sdkArchive = Join-Path $BuildRoot 'webview2.zip'
Download 'https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4078.44/microsoft.web.webview2.1.0.4078.44.nupkg' $sdkArchive 'dc4d1d9168df26b830398303e50210b6e1729f6ce5a7ac69d2c766852f489962'
if (-not (Test-Path "$sdk/build/native/include/WebView2.h")) { Expand-Archive -LiteralPath $sdkArchive -DestinationPath $sdk }
& "$PSScriptRoot/verify-pe-architecture.ps1" -Architecture arm64 -Path "$sdk/build/native/arm64/WebView2Loader.dll"
$notices = Join-Path $BuildRoot 'notices'
New-Item -ItemType Directory -Force $notices | Out-Null
Copy-Item "$loader/LICENSE*" $notices
Copy-Item "$headers/LICENSE*" $notices
[ordered]@{
    architecture='arm64'; mpvArchiveSha256=$mpvHash
    mpv='e471496c56f0f49c133bd88b50aed62b845f1909'
    ffmpeg='9a861e9687d30e657d59521817cad18405995983'
    mediaBuilder='1f8d2e76255abc48f0456d9be99b4cab9c6566e6'
    vulkanLoader=$loaderPin; vulkanHeaders=$headersPin; webview2Version='1.0.4078.44'
    purpose='Development runtime only; static mpv dependency notices/source audit remains a distribution gate.'
    files=@(Get-ChildItem $runtime -Filter '*.dll' | ForEach-Object {
        @{name=$_.Name;sha256=(Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()}
    })
} | ConvertTo-Json -Depth 5 | Set-Content "$BuildRoot/provenance.json"
Write-Output "ARM64 media runtime: $runtime"
) {
        throw 'Exact mpv and FFmpeg source revisions are required.'
    }
    $mpvHash = $mediaProvenance.builderArchive.sha256
    $mpvRevision = $mpvRepo.revision
    $ffmpegRevision = $ffmpegRepo.revision
    Copy-Item -LiteralPath $sourceDll -Destination (Join-Path $runtime 'libmpv-2.dll')
    Copy-Item -LiteralPath $sourceBundlePath -Destination (Join-Path $BuildRoot 'CORRESPONDING-SOURCE.tar.zst')
    Copy-Item -LiteralPath $mediaProvenancePath -Destination (Join-Path $BuildRoot 'MEDIA-SOURCE-PROVENANCE.json')
    $sourceBundlePath = Join-Path $BuildRoot 'CORRESPONDING-SOURCE.tar.zst'
    $sourceClosed = $true
} else {
    $archive = Join-Path $BuildRoot 'mpv-dev-aarch64.7z'
    Download 'https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/20261021/mpv-dev-aarch64-20261021-git-e471496c56.7z' $archive $mpvHash
    $mpv = Join-Path $BuildRoot 'mpv-dev'
    New-Item -ItemType Directory -Force $mpv | Out-Null
    Run tar @('-xf', $archive, '-C', $mpv)
    Copy-Item "$mpv/libmpv-2.dll" $runtime
}
$loaderPin = 'f703f919c30c5b67958d35d40a4297cb3823ed78'
$headersPin = '9a0f3099c8a9607a7c0f3127d8abfdc19a93e8c5'
$loader = Source 'Vulkan-Loader' 'https://github.com/KhronosGroup/Vulkan-Loader.git' $loaderPin
$headers = Source 'Vulkan-Headers' 'https://github.com/KhronosGroup/Vulkan-Headers.git' $headersPin
$vswhere = "${env:ProgramFiles(x86)}/Microsoft Visual Studio/Installer/vswhere.exe"
$vs = (& $vswhere -latest -products '*' -format json | ConvertFrom-Json) | Select-Object -First 1
$major = [int]($vs.installationVersion.Split('.')[0])
$generator = if ($major -eq 18) { 'Visual Studio 18 2026' } elseif ($major -eq 17) { 'Visual Studio 17 2022' } else { throw "Unsupported MSVC generator: $major" }
$prefix = Join-Path $BuildRoot 'vulkan-install'
Run cmake @('-S', $headers, '-B', "$BuildRoot/headers-build", '-G', $generator, '-A', 'ARM64', "-DCMAKE_INSTALL_PREFIX=$prefix")
Run cmake @('--install', "$BuildRoot/headers-build", '--config', 'Release')
Run cmake @('-S', $loader, '-B', "$BuildRoot/loader-build", '-G', $generator, '-A', 'ARM64',
    "-DVULKAN_HEADERS_INSTALL_DIR=$prefix", '-DBUILD_TESTS=OFF', "-DCMAKE_INSTALL_PREFIX=$prefix")
Run cmake @('--build', "$BuildRoot/loader-build", '--config', 'Release', '--parallel', '2')
Run cmake @('--install', "$BuildRoot/loader-build", '--config', 'Release')
Copy-Item "$prefix/bin/vulkan-1.dll" $runtime
& "$PSScriptRoot/verify-pe-architecture.ps1" -Architecture arm64 -Path $runtime
$sdk = Join-Path $BuildRoot 'webview2'
$sdkArchive = Join-Path $BuildRoot 'webview2.zip'
Download 'https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4078.44/microsoft.web.webview2.1.0.4078.44.nupkg' $sdkArchive 'dc4d1d9168df26b830398303e50210b6e1729f6ce5a7ac69d2c766852f489962'
if (-not (Test-Path "$sdk/build/native/include/WebView2.h")) { Expand-Archive -LiteralPath $sdkArchive -DestinationPath $sdk }
& "$PSScriptRoot/verify-pe-architecture.ps1" -Architecture arm64 -Path "$sdk/build/native/arm64/WebView2Loader.dll"
$notices = Join-Path $BuildRoot 'notices'
New-Item -ItemType Directory -Force $notices | Out-Null
Copy-Item "$loader/LICENSE*" $notices
Copy-Item "$headers/LICENSE*" $notices
[ordered]@{
    architecture='arm64'; mpvArchiveSha256=$mpvHash
    mpv='e471496c56f0f49c133bd88b50aed62b845f1909'
    ffmpeg='9a861e9687d30e657d59521817cad18405995983'
    mediaBuilder='1f8d2e76255abc48f0456d9be99b4cab9c6566e6'
    vulkanLoader=$loaderPin; vulkanHeaders=$headersPin; webview2Version='1.0.4078.44'
    purpose='Development runtime only; static mpv dependency notices/source audit remains a distribution gate.'
    files=@(Get-ChildItem $runtime -Filter '*.dll' | ForEach-Object {
        @{name=$_.Name;sha256=(Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()}
    })
} | ConvertTo-Json -Depth 5 | Set-Content "$BuildRoot/provenance.json"
Write-Output "ARM64 media runtime: $runtime"
