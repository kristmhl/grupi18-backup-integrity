@echo off
REM Nata 2: restore per reps 2..3 (rreth 1.5 ore per rep). Vazhdon aty ku mbeti.
cd /d %~dp0
for %%R in (2 3) do (
  echo === restore rep %%R ===
  python restore.py --rep %%R
  if errorlevel 1 (echo GABIM ne restore rep %%R & exit /b 1)
)
echo GATI nata 2
