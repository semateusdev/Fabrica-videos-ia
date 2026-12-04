@echo off
setlocal
pushd "%~dp0"
if not exist ".venv-lora\Scripts\python.exe" (
  echo No se encontro .venv-lora\Scripts\python.exe. Consulte la documentacion del proyecto.
  popd
  exit /b 1
)
".venv-lora\Scripts\python.exe" "%~dp0fabrica.py" %*
set "factory_exit=%errorlevel%"
popd
exit /b %factory_exit%
