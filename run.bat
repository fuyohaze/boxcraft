@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================
echo  箱ディバイダー ジェネレーターを起動します
echo  自動でブラウザが開きます。開かない場合は
echo  http://127.0.0.1:8765/ を手動で開いてください。
echo  終了するにはこのウィンドウを閉じてください。
echo ============================================

where python >nul 2>nul
if %errorlevel%==0 (
    python server.py
) else (
    where py >nul 2>nul
    if %errorlevel%==0 (
        py server.py
    ) else (
        echo Python が見つかりません。Python 3 をインストールしてください。
        pause
        exit /b 1
    )
)

pause
