@echo off
chcp 65001 >nul
cd /d "%~dp0"
tasklist /FI "IMAGENAME eq app.exe" | find /I "app.exe" >nul && (echo Close app.exe first, then run build.bat again. & goto :end)
echo Merging latest data into factory_app.db ...
py merge_db.py
if errorlevel 1 goto :fail
echo Building Box design ...
py -m PyInstaller --onedir --clean -y --add-data "fonts;fonts" --add-data "icons;icons" --add-data "invoices;invoices" --add-data "logs;logs" --add-data "logo.jpg;." --add-data "factory_app.db;." --add-data "workshop.db;." --add-data "factory_app_data.json;." --add-data "sales_system_data.json;." app.py
if errorlevel 1 goto :fail
echo Copying files next to app.exe (existing files are NOT overwritten) ...
for %%D in (fonts icons invoices logs) do xcopy "%%D" "dist\app\%%D\" /E /I /D /Y >nul
for %%F in (logo.jpg factory_app.db workshop.db factory_app_data.json sales_system_data.json) do if not exist "dist\app\%%F" copy "%%F" "dist\app\" >nul
if not exist "dist\app\backups" mkdir "dist\app\backups"
echo.
echo Done. The program is in: dist\app\app.exe
goto :end
:fail
echo BUILD STOPPED - see the messages above.
:end
pause
