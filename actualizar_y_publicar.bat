@echo off
chcp 65001 >nul
cd /d "%~dp0"

where python >nul 2>&1 && (set PY=python) || (set PY=py -3)

echo.
echo [1/3] Descargando SEPA y filtrando Bahia Blanca...
%PY% sepa_bahia_blanca.py --out salida || goto :error

echo.
echo [2/3] Procesando precios...
%PY% pipeline_sepa.py --entrada salida --data docs\data || goto :error

echo.
echo [3/3] Publicando en GitHub...
where git >nul 2>&1
if errorlevel 1 goto :sin_git
git pull --rebase --autostash
git add docs/data datos
git diff --cached --quiet && (echo Sin cambios para publicar. & goto :fin)
git commit -m "Precios %date%"
git push
goto :fin

:sin_git
echo No se encontro git en esta compu.
echo Subi a mano a GitHub los archivos de las carpetas docs\data y datos
echo (con GitHub Desktop, o arrastrandolos en la web del repositorio).
goto :fin

:error
echo.
echo ERROR: algo fallo. Revisa el mensaje de arriba.

:fin
echo.
pause
