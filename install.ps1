& {
    $ErrorActionPreference = 'Stop'
    $root = if ($env:YUNCHUANG_HOME) { $env:YUNCHUANG_HOME } else { Join-Path $HOME 'yunchuang-ocr' }
    [void][IO.Directory]::CreateDirectory($root)
    Push-Location -LiteralPath $root
    try {
        Write-Host "[1/5] Yunchuang -> $root"
        if (!(Test-Path setup_local.py) -or !(Test-Path manifest.json)) {
            if (Get-ChildItem -Force | Where-Object { $_.Name -notin '.yc-install','desktop.ini' }) { throw 'Choose an empty folder or the original install folder.' }
            $tmp = Join-Path $root '.yc-install'
            [void][IO.Directory]::CreateDirectory($tmp)
            Write-Host 'Downloading GitHub main + fonts'
            curl.exe -fSL --retry 3 https://github.com/Libidooo/yunchuang-ocr/archive/refs/heads/main.zip -o "$tmp\app.zip"
            if ($LASTEXITCODE) { throw 'Project download failed' }
            Expand-Archive -Force -LiteralPath "$tmp\app.zip" -DestinationPath $tmp
            Get-ChildItem -LiteralPath "$tmp\yunchuang-ocr-main" -Force | Copy-Item -Destination $root -Recurse -Force
            Remove-Item -LiteralPath $tmp -Recurse -Force
        }
        Write-Host '[2/5] Installing uv and Python 3.12'
        $env:UV_PYTHON_INSTALL_DIR = Join-Path $root '.tools\python'
        $env:UV_CACHE_DIR = Join-Path $root '.tools\cache'
        $env:PIP_CACHE_DIR = Join-Path $root '.tools\pip'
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
