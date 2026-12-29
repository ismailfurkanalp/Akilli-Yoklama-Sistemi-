@echo off
chcp 65001 >nul
powershell -NoProfile -Command "$k = Join-Path ([Environment]::GetFolderPath('Startup')) 'AkilliYoklama.lnk'; if (Test-Path $k) { Remove-Item $k }; if (Test-Path $k) { exit 1 } else { exit 0 }"
echo.
if errorlevel 1 goto hata
echo TAMAM: Site artik Windows ile birlikte baslamayacak.
echo Su an aciksa siyah pencereyi kapatarak durdurabilirsin.
echo Siteyi yine panel_ag.bat ile acabilirsin.
echo.
pause
exit /b 0
:hata
echo HATA: Kisayol silinemedi.
echo.
pause
exit /b 1
