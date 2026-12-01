param([string]$OutputDirectory = $PSScriptRoot)

$ErrorActionPreference = 'Stop'
$source = $PSScriptRoot
$buildDirectory = Join-Path ([IO.Path]::GetTempPath()) 'yingyu-shici-build'
New-Item -ItemType Directory -Path $buildDirectory, $OutputDirectory -Force | Out-Null
$tkScripts = Join-Path $buildDirectory ('tk-' + [Guid]::NewGuid().ToString('N'))

# Python 3.14 on Windows can keep its Tcl/Tk scripts in a virtual ZIP filesystem.
@'
from pathlib import Path
import sys
import tkinter

destination = Path(sys.argv[1])
destination.mkdir()
root = tkinter.Tk()
root.withdraw()
try:
    for library, folder in (("tcl_library", "_tcl_data"), ("tk_library", "_tk_data")):
        root.tk.call("file", "copy", root.tk.call("set", library), str(destination / folder))
finally:
    root.destroy()
'@ | python -B - $tkScripts
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$sdkVersion = '1.0.3595.46'
$sdkName = "microsoft.web.webview2.$sdkVersion.nupkg"
$sdk = Join-Path $buildDirectory $sdkName
$sdkSha256 = 'F448C20859199ECD846A7D693710D143A8CD019AD1DCDC4CD6332D842D871054'
if (-not (Test-Path -LiteralPath $sdk) -or (Get-FileHash -LiteralPath $sdk).Hash -ne $sdkSha256) {
    $sdkUrl = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$sdkVersion/$sdkName"
    Invoke-WebRequest -UseBasicParsing -Uri $sdkUrl -OutFile $sdk
}
if ((Get-FileHash -LiteralPath $sdk).Hash -ne $sdkSha256) {
    throw 'WebView2 SDK checksum mismatch.'
}
$popupSource = Join-Path $source 'web_translation'
$popupBundle = Join-Path $source 'build\youdao-window'
@'
from pathlib import Path
import sys
from zipfile import ZipFile

destination = Path(sys.argv[2])
destination.mkdir(parents=True, exist_ok=True)
files = {
    "lib/net462/Microsoft.Web.WebView2.Core.dll": "Microsoft.Web.WebView2.Core.dll",
    "lib/net462/Microsoft.Web.WebView2.WinForms.dll": "Microsoft.Web.WebView2.WinForms.dll",
    "runtimes/win-x64/native/WebView2Loader.dll": "WebView2Loader.dll",
    "LICENSE.txt": "WebView2-LICENSE.txt",
}
with ZipFile(sys.argv[1]) as sdk:
    for source, name in files.items():
        (destination / name).write_bytes(sdk.read(source))
'@ | python -B - $sdk $popupBundle
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$popupAssets = @((Join-Path $popupSource 'youdao_form.js'), (Join-Path $popupSource 'youdao_result.css'))
Copy-Item -LiteralPath $popupAssets -Destination $popupBundle
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$cscArgs = @(
    '/nologo', '/target:winexe', '/platform:x64', '/optimize+', '/codepage:65001',
    '/reference:System.Windows.Forms.dll', '/reference:System.Drawing.dll', '/reference:System.Web.Extensions.dll',
    ('/reference:' + (Join-Path $popupBundle 'Microsoft.Web.WebView2.Core.dll')),
    ('/reference:' + (Join-Path $popupBundle 'Microsoft.Web.WebView2.WinForms.dll')),
    ('/out:' + (Join-Path $popupBundle 'YoudaoWindow.exe')),
    (Join-Path $popupSource 'YoudaoWindow.cs')
)
& $csc @cscArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$name = 'EnglishPick'
$bundleArgs = @(
    '--noconfirm', '--onefile', '--windowed', '--name', $name,
    '--icon', (Join-Path $source 'sample/icon.ico'),
    '--add-data', ((Join-Path $source 'data/dictionary.sqlite3') + ';data'),
    '--add-data', ((Join-Path $source 'data/ECDICT-LICENSE.txt') + ';data'),
    '--add-data', ((Join-Path $tkScripts '_tcl_data') + ';_tcl_data'),
    '--add-data', ((Join-Path $tkScripts '_tk_data') + ';_tk_data'),
    '--add-data', ((Join-Path $source 'sample') + ';sample'),
    '--add-data', ((Join-Path $source 'vendor/legacy_doc-0.2.1-py3-none-any.whl') + ';vendor'),
    '--add-data', ($popupBundle + ';web_translation'),
    '--copy-metadata', 'pymupdf',
    '--exclude-module', 'pymupdf.layout',
    '--exclude-module', 'onnxruntime',
    '--exclude-module', 'numpy',
    '--exclude-module', 'PIL',
    '--workpath', (Join-Path $buildDirectory 'work'),
    '--specpath', $buildDirectory,
    '--distpath', (Join-Path $buildDirectory 'dist'),
    (Join-Path $source 'app.py')
)
python -m PyInstaller @bundleArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Copy-Item -LiteralPath (Join-Path $buildDirectory "dist/$name.exe") -Destination (Join-Path $OutputDirectory '英语拾词.exe')
