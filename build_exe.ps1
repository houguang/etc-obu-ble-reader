# 重新打包 exe（在仓库根目录执行）
# 依赖：Python 3.12 + pip install bleak pyinstaller

$python = "D:\Python\Python312\python.exe"
if (-not (Test-Path $python)) { $python = "python" }

Remove-Item build, dist, *.spec -Recurse -Force -ErrorAction SilentlyContinue

& $python -m PyInstaller --noconfirm --onefile --windowed --name "ETC-OBU-Reader" `
    --collect-submodules winrt `
    --hidden-import bleak --hidden-import bleak_winrt `
    etc_obu_gui.py

& $python -m PyInstaller --noconfirm --onefile --console --name "ETC-OBU-CLI" `
    --collect-submodules winrt `
    --hidden-import bleak --hidden-import bleak_winrt `
    etc_obu_reader.py

Write-Host "输出目录: dist\ETC-OBU-Reader.exe 与 dist\ETC-OBU-CLI.exe"
