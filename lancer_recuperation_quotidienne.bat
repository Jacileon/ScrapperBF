@echo off
REM ======================================================================
REM  VEILLE BF - Récupération et synchronisation quotidienne des Quotidiens
REM ======================================================================

cd /d "%~dp0"
title Veille BF - Recuperation Quotidienne

echo ======================================================================
echo   VEILLE BF - Verification et telechargement des nouveaux Quotidiens
echo   Source : SECOP / DGCMEF (Ministere des Finances du Burkina Faso)
echo ======================================================================
echo.

python recuperer_nouveaux_pdf_quotidien.py

echo.
echo ======================================================================
echo   Operation terminee.
echo ======================================================================
timeout /t 10
