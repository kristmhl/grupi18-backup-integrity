@echo off
setlocal enabledelayedexpansion
REM Pret derisa run_reps_night1.bat te mbaroje (asnje python.exe per 3 kontrolla radhazi), pastaj restore per reps 4 dhe 5.
cd /d %~dp0
echo Po pres qe nata 1 te mbaroje...
set N=0
:wait
tasklist /FI "IMAGENAME eq python.exe" 2>nul | find /i "python.exe" >nul
if errorlevel 1 (set /a N+=1) else (set N=0)
if !N! GEQ 3 goto go
timeout /t 20 /nobreak >nul
goto wait
:go
for %%R in (4 5) do (
  echo === restore rep %%R ===
  python restore.py --rep %%R
  if errorlevel 1 (echo GABIM ne restore rep %%R & exit /b 1)
)
echo GATI restore 4 dhe 5
echo Laptopi do te fiket pas 20 minutash. Per ta anuluar: shutdown /a
shutdown /s /t 1200 /c "Eksperimentet e grupit 18 mbaruan"
