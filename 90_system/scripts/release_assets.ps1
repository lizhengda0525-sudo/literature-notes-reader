# Loaded by the Windows desktop publisher and by the release build on GitHub.
# The caller provides $repo, $tempDirectory and $utf8.
function Invoke-GitHub([string]$Endpoint, [string]$Method = 'GET', $Body = $null) {
    $arguments = @('api', $Endpoint, '--hostname', 'github.com', '--method', $Method)
    if ($null -ne $Body) {
        $inputPath = Join-Path $tempDirectory ('request-' + [Guid]::NewGuid().ToString('N') + '.json')
        [IO.File]::WriteAllText($inputPath, ($Body | ConvertTo-Json -Depth 30 -Compress), $utf8)
        $arguments += @('--input', $inputPath)
    }
    $output = & gh @arguments
    if ($LASTEXITCODE -ne 0) { throw "GitHub CLI could not complete $Method $Endpoint. See its error above." }
    return ($output | Out-String | ConvertFrom-Json)
}

function Get-ReleaseTagCommit([string]$Tag) {
    $refs = @(Invoke-GitHub "repos/$repo/git/matching-refs/tags/$Tag")
    $ref = @($refs | Where-Object { $_.ref -ceq "refs/tags/$Tag" })
    if (-not $ref.Count) { return }
    $object = $ref[0].object
    while ($object.type -eq 'tag') {
        $object = (Invoke-GitHub "repos/$repo/git/tags/$($object.sha)").object
    }
    if ($object.type -ne 'commit') { throw "$Tag does not identify a commit." }
    return $object.sha
}

function Get-ReleaseRecord([string]$Tag) {
    $page = 1
    do {
        $records = @(Invoke-GitHub "repos/$repo/releases?per_page=100&page=$page")
        $matches = @($records | Where-Object { $_.tag_name -ceq $Tag })
        if ($matches.Count -gt 1) { throw "Multiple release records exist for $Tag." }
        if ($matches.Count) { return $matches[0] }
        $page++
    } while ($records.Count -eq 100)
}

function Get-MissingAssets($Release, $Local) {
    $remote = @($Release.assets | Where-Object { $_ })
    foreach ($asset in $remote) {
        if ($asset.name -cnotin $Local.Keys) { throw "Unexpected release asset: $($asset.name)" }
    }
    foreach ($name in $Local.Keys) {
        $found = @($remote | Where-Object { $_.name -ceq $name })
        if (-not $found.Count) { $Local[$name].file.FullName; continue }
        if ($found.Count -ne 1 -or $found[0].size -ne $Local[$name].file.Length -or $found[0].digest -cne $Local[$name].digest) {
            throw "Existing asset has conflicting contents: $name"
        }
    }
}

function Publish-VerifiedRelease([string]$Tag, [string]$Commit, [string]$Directory, [string]$NotesPath) {
    $assets = @{}
    foreach ($file in (Get-ChildItem -LiteralPath $Directory -File)) {
        $stream = $file.OpenRead()
        $hash = [Security.Cryptography.SHA256]::Create()
        try { $digest = [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-', '').ToLowerInvariant() }
        finally { $stream.Dispose(); $hash.Dispose() }
        $assets[$file.Name] = @{file=$file; digest="sha256:$digest"}
    }
    if (-not $assets.Count) { throw 'No release assets were staged.' }
    $tagCommit = Get-ReleaseTagCommit $Tag
    if ($tagCommit -and $tagCommit -ne $Commit) { throw "$Tag points to another commit." }
    $release = Get-ReleaseRecord $Tag
    if ($release) {
        if ($release.draft -and $release.target_commitish -ne $Commit) { throw "$Tag draft targets another revision." }
        if (-not $release.draft -and -not $tagCommit) { throw "Public release $Tag has no matching tag." }
    }
    $missing = @(Get-MissingAssets $release $assets)
    if ($release -and -not $release.draft) {
        if ($missing.Count -or $release.prerelease) { throw "Existing public release $Tag differs from this release." }
        return $release
    }
    if (-not $tagCommit) {
        $null = Invoke-GitHub "repos/$repo/git/refs" POST @{ref="refs/tags/$Tag"; sha=$Commit}
    }
    if (-not $release) {
        $release = Invoke-GitHub "repos/$repo/releases" POST @{tag_name=$Tag; target_commitish=$Commit; name="Literature Notes $($Tag.TrimStart('v'))"; body=[IO.File]::ReadAllText($NotesPath,$utf8); draft=$true; prerelease=$false}
    }
    if ($missing.Count) {
        & gh release upload $Tag @missing --repo "github.com/$repo"
        if ($LASTEXITCODE -ne 0) { throw "Asset upload failed for $Tag. Re-run to verify uploaded files and continue." }
    }
    $ready = Invoke-GitHub "repos/$repo/releases/$($release.id)"
    if ($ready.tag_name -cne $Tag -or -not $ready.draft -or $ready.target_commitish -ne $Commit -or (Get-ReleaseTagCommit $Tag) -ne $Commit) { throw 'Release identity changed while uploading.' }
    if (@(Get-MissingAssets $ready $assets).Count) { throw 'Some release assets are missing.' }
    $published = Invoke-GitHub "repos/$repo/releases/$($release.id)" PATCH @{draft=$false; make_latest='true'}
    if ($published.draft -or $published.prerelease -or $published.tag_name -cne $Tag -or (Get-ReleaseTagCommit $Tag) -ne $Commit -or @(Get-MissingAssets $published $assets).Count) {
        throw "Publication of $Tag could not be verified."
    }
    return $published
}
