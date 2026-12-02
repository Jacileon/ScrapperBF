@echo off
REM ======================================================================
REM  VEILLE BF - Installation de la tâche planifiée quotidienne (Windows)
REM ======================================================================

cd /d "%~dp0"
title Veille BF - Installation Tache Planifiee

echo ======================================================================
echo   Configuration de la recuperation quotidienne automatique dans Windows
echo   La tache s'executera chaque jour a 07:00 du matin.
echo ======================================================================
echo.

set TASK_NAME=VeilleBF_Recuperation_Quotidienne
set SCRIPT_PATH=%~dp0lancer_recuperation_quotidienne.bat

schtasks /Create /SC DAILY /TN "%TASK_NAME%" /TR "\"%SCRIPT_PATH%\"" /ST 07:00 /F

if %ERRORLEVEL% EQU 0 (
    echo.
    echo [SUCCES] Tache planifiee "%TASK_NAME%" creee avec succes !
    echo Elle s'executera automatiquement chaque jour a 07h00.
) else (
    echo.
    echo [ATTENTION] La creation de la tache planifiee necessite eventuellement
    echo d'executer ce fichier en faisant un Clic Droit -> "Executer en tant qu'administrateur".
)

echo.
pause
