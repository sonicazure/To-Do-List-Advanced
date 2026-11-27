$ErrorActionPreference = 'Stop'
$productRoot = Split-Path -Parent $PSScriptRoot
$entryName = (Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $productRoot 'product.json') | ConvertFrom-Json).entry
$entryPath = Join-Path $productRoot $entryName
$compilerPath = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $compilerPath /nologo /target:winexe /optimize+ /platform:x64 /reference:System.Windows.Forms.dll "/win32icon:$productRoot\resources\app.ico" "/win32manifest:$PSScriptRoot\launcher.manifest" "/out:$entryPath" "$PSScriptRoot\Launcher.cs"
if ($LASTEXITCODE -ne 0) { throw 'Launcher compilation failed.' }
Get-Item -LiteralPath $entryPath | Select-Object Name,Length
