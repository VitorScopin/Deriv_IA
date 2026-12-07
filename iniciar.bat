@echo off
setlocal
cd /d "%~dp0"
title DERIV IA - iniciando
echo ==========================================
echo   DERIV IA - preparando e iniciando tudo
echo ==========================================
echo.

set "PY=python"
%PY% --version >nul 2>nul
if errorlevel 1 set "PY=py -3"
%PY% --version >nul 2>nul
if errorlevel 1 goto sem_python

call npm --version >nul 2>nul
if errorlevel 1 goto sem_node

if exist ".venv\Scripts\python.exe" goto venv_ok
echo [1/4] Criando ambiente Python...
%PY% -m venv .venv
if errorlevel 1 goto erro
:venv_ok

echo [2/4] Instalando dependencias Python...
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto erro

if exist ".env" goto env_ok
copy ".env.example" ".env" >nul
echo       Arquivo .env criado a partir do .env.example.
echo       Para usar a conta DEMO, preencha DERIV_APP_ID, DERIV_DEMO_ACCOUNT_ID e DERIV_DEMO_TOKEN nele.
:env_ok

echo [3/4] Instalando dependencias da interface...
if exist "node_modules\vite" goto node_ok
call npm install
if errorlevel 1 goto erro
:node_ok

echo [4/4] Iniciando servidor, robo e interface...
start "DERIV IA - servidor e robo" cmd /k ".venv\Scripts\python.exe -m uvicorn server:app --host 127.0.0.1 --port 8000"
start "DERIV IA - interface" cmd /k "npm run dev"
timeout /t 6 /nobreak >nul
start "" "http://127.0.0.1:5173"
echo.
echo Pronto. A interface abriu no navegador.
echo Para desligar, feche as janelas "DERIV IA - servidor e robo" e "DERIV IA - interface".
echo.
pause
exit /b 0

:sem_python
echo Python nao encontrado. Instale o Python 3.11 ou mais novo em https://www.python.org/downloads/
echo Na instalacao, marque a opcao "Add python.exe to PATH". Depois abra este arquivo de novo.
start "" "https://www.python.org/downloads/"
pause
exit /b 1

:sem_node
echo Node.js nao encontrado. Instale o Node.js 22 ou mais novo em https://nodejs.org/
echo Depois abra este arquivo de novo.
start "" "https://nodejs.org/"
pause
exit /b 1

:erro
echo.
echo Algo deu errado na etapa acima. Leia a mensagem de erro e tente de novo.
pause
exit /b 1
