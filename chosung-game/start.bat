@echo off
chcp 65001 >nul
title 초성 게임 서버
cd /d "%~dp0"

rem 같은 폴더의 node\node.exe(설치 없이 쓰는 Node)를 먼저 쓰고, 없으면 PC에 설치된 node를 쓴다
set "NODE=node"
if exist "%~dp0node\node.exe" set "NODE=%~dp0node\node.exe"

"%NODE%" -v >nul 2>&1
if errorlevel 1 (
  echo Node.js를 찾을 수 없습니다. node 폴더가 있는 zip을 다시 받아 압축을 푸세요.
  pause
  exit /b 1
)

echo 초성 게임 서버를 시작합니다. 이 창은 게임이 끝날 때까지 닫지 마세요.
echo 처음 실행할 때 Windows 방화벽 창이 뜨면 "허용"을 누르세요.
echo.
"%NODE%" src\server.js
echo.
echo 서버가 종료되었습니다. 아무 키나 누르면 창이 닫힙니다.
pause >nul
