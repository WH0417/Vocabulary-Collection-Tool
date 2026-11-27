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
