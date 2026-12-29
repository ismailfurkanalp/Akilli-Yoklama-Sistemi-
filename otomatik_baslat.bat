@echo off
chcp 65001 >nul
cd /d "%~dp0"
powershell -NoProfile -Command "$k = Join-Path ([Environment]::GetFolderPath('Startup')) 'AkilliYoklama.lnk'; $s = (New-Object -ComObject WScript.Shell).CreateShortcut($k); $s.TargetPath = '%~dp0panel_ag.bat'; $s.WorkingDirectory = '%~dp0'; $s.WindowStyle = 7; $s.Save(); if (Test-Path $k) { exit 0 } else { exit 1 }"
if errorlevel 1 goto hata
start "Akilli Yoklama" /min cmd /c "%~dp0panel_ag.bat"
echo.
echo TAMAM: Site artik Windows acilinca kendiliginden baslayacak.
echo Site simdi de aciliyor. Birkac saniye sonra: http://127.0.0.1:5000
echo Siyah pencere gorev cubugunda kucuk durur, kapatirsan site de kapanir.
echo Vazgecersen otomatik_baslat_kaldir.bat dosyasina cift tikla.
echo.
pause
exit /b 0
:hata
echo.
echo HATA: Otomatik baslatma kurulamadi. Siteyi panel_ag.bat ile acmaya devam edebilirsin.
echo.
pause
exit /b 1
