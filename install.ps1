& {
    $ErrorActionPreference = 'Stop'
    $root = if ($env:YUNCHUANG_HOME) { $env:YUNCHUANG_HOME } else { Join-Path $HOME 'yunchuang-ocr' }
    if (!(Test-Path -LiteralPath $root)) {
        $tmp = New-Item -Type Directory -Path (Join-Path $env:TEMP ([guid]::NewGuid().ToString()))
        try {
            curl.exe -fSL --retry 3 https://github.com/Libidooo/yunchuang-ocr/archive/refs/heads/main.zip -o "$tmp\app.zip"
            if ($LASTEXITCODE) { throw 'Project download failed' }
            Expand-Archive -LiteralPath "$tmp\app.zip" -DestinationPath $tmp.FullName
            Move-Item -LiteralPath "$tmp\yunchuang-ocr-main" -Destination $root
        } finally { Remove-Item -LiteralPath $tmp.FullName -Recurse -Force }
    }
    Push-Location -LiteralPath $root
    try {
        if (!(Test-Path setup_local.py) -or !(Test-Path manifest.json)) { throw "Check existing folder: $root" }
        if (!(Test-Path .tools\uv.exe)) {
            $env:UV_UNMANAGED_INSTALL = Join-Path $root '.tools'
            try { Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression }
            finally { Remove-Item Env:UV_UNMANAGED_INSTALL -ErrorAction SilentlyContinue }
        }
        if (!(Test-Path .venv\Scripts\python.exe)) {
            .\.tools\uv.exe venv --python 3.12 .venv
            if ($LASTEXITCODE) { throw 'Python installation failed' }
        }
        .\.venv\Scripts\python.exe setup_local.py
        if ($LASTEXITCODE) { throw 'Setup or startup failed' }
    } finally { Pop-Location }
}
