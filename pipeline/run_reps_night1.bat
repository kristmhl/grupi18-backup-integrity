@echo off
REM Nata 1: hash+GPG dhe native per reps 2..5 (rreth 5.5 ore). Mund te rinisesh pa problem: vazhdon aty ku mbeti.
cd /d %~dp0
docker compose -f ..\lab\docker-compose.yml ps
for %%R in (2 3 4 5) do (
  if not exist ..\data\results\.done_hash_%%R (
    echo === hash rep %%R ===
    python integrity.py verify --rep %%R
    if errorlevel 1 (echo GABIM ne hash rep %%R & exit /b 1)
    type nul > ..\data\results\.done_hash_%%R
  )
  echo === native rep %%R ===
  python native.py --rep %%R
  if errorlevel 1 (echo GABIM ne native rep %%R & exit /b 1)
)
echo GATI nata 1 (hash+native)
call run_reps_night2.bat
if errorlevel 1 exit /b 1
echo GATI GJITHCKA
