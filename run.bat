@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul 2>&1
cd /d "%~dp0"
title Подготовка запуска приложения. Подождите, пожалуйста

set "APP_NAME=YouTube Playlist Downloader"
set "VENV_DIR=.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"
set "VENV_PYW=%VENV_DIR%\Scripts\pythonw.exe"
set "REQ_FILE=requirements.txt"
set "REQ_HASH_FILE=%VENV_DIR%\.requirements.sha256"

rem Поддержка --setup-only: только подготовить окружение и выйти.
set "APP_ARGS=%*"
rem Если аргументов нет, set сбрасывает переменную; подставляем пробел,
rem иначе подстановка %APP_ARGS:...% ниже ломает разбор if-блока.
if not defined APP_ARGS set "APP_ARGS= "
set "SETUP_ONLY=0"
if not "%APP_ARGS:--setup-only=%"=="%APP_ARGS%" (
    set "SETUP_ONLY=1"
    set "APP_ARGS=%APP_ARGS:--setup-only=%"
)
rem После удаления флага переменная могла стать пустой; снова подставляем
rem пробел, чтобы подстановка %APP_ARGS:...% ниже не ломала разбор if.
if not defined APP_ARGS set "APP_ARGS= "

set "IS_CLI=0"
if not "%APP_ARGS:--cli=%"=="%APP_ARGS%" set "IS_CLI=1"

echo ==========================================
echo   %APP_NAME%
echo ==========================================
echo.

if not exist "%REQ_FILE%" (
    echo [ОШИБКА] Не найден %REQ_FILE%.
    echo Запустите run.bat из корневой папки проекта.
    pause
    exit /b 1
)

rem --- 1. Python ---------------------------------------------------------
set "PY_CMD="
py -3 -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY_CMD=py -3"

if not defined PY_CMD (
    python -c "import sys" >nul 2>&1
    if not errorlevel 1 set "PY_CMD=python"
)

if not defined PY_CMD (
    echo [ОШИБКА] Python не найден.
    echo Установите Python 3.10 или новее: https://www.python.org/downloads/
    echo При установке включите пункт "Add Python to PATH".
    pause
    exit /b 1
)

%PY_CMD% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if errorlevel 1 (
    echo [ОШИБКА] Нужен Python 3.10 или новее.
    %PY_CMD% --version
    pause
    exit /b 1
)

rem --- 2. Виртуальное окружение ------------------------------------------
if not exist "%VENV_PY%" (
    echo [1/3] Создаю виртуальное окружение %VENV_DIR% ...
    %PY_CMD% -m venv "%VENV_DIR%"
    if errorlevel 1 goto :fail
    if exist "%REQ_HASH_FILE%" del /q "%REQ_HASH_FILE%"
) else (
    echo [1/3] Виртуальное окружение уже существует.
)

rem --- 3. Зависимости -----------------------------------------------------
set "NEED_INSTALL=0"

"%VENV_PY%" -c "import requests, PIL, ytmusicapi, yt_dlp, mutagen, openai, PySide6" >nul 2>&1
if errorlevel 1 set "NEED_INSTALL=1"

if not exist "%REQ_HASH_FILE%" set "NEED_INSTALL=1"

if "!NEED_INSTALL!"=="0" (
    "%VENV_PY%" -c "import hashlib,pathlib;print(hashlib.sha256(pathlib.Path(r'%REQ_FILE%').read_bytes()).hexdigest())" > "%TEMP%\ytpd_req_hash.txt" 2>nul
    set /p REQ_HASH=<"%TEMP%\ytpd_req_hash.txt"
    set /p OLD_HASH=<"%REQ_HASH_FILE%"
    if not "!REQ_HASH!"=="!OLD_HASH!" set "NEED_INSTALL=1"
)
del /q "%TEMP%\ytpd_req_hash.txt" >nul 2>&1

if "!NEED_INSTALL!"=="1" (
    echo [2/3] Устанавливаю зависимости из %REQ_FILE% ...
    echo     Это может занять несколько минут: скачиваются библиотеки.
    "%VENV_PY%" -m pip install --upgrade pip --disable-pip-version-check
    "%VENV_PY%" -m pip install -r "%REQ_FILE%" --disable-pip-version-check
    if errorlevel 1 goto :fail
    "%VENV_PY%" -c "import hashlib,pathlib;print(hashlib.sha256(pathlib.Path(r'%REQ_FILE%').read_bytes()).hexdigest())" > "%REQ_HASH_FILE%"
) else (
    echo [2/3] Зависимости уже установлены.
)

rem --- 4. FFmpeg ----------------------------------------------------------
echo [3/3] Проверяю FFmpeg ...
set "FFMPEG_FOUND=0"
if exist "ffmpeg.exe" set "FFMPEG_FOUND=1"
if exist "bin\ffmpeg.exe" set "FFMPEG_FOUND=1"
where ffmpeg >nul 2>&1
if not errorlevel 1 set "FFMPEG_FOUND=1"

if "%FFMPEG_FOUND%"=="0" (
    echo [!] FFmpeg не найден ни в PATH, ни в папке приложения.
    echo     Без него не будет конвертации в MP3/WAV.

    if "%SETUP_ONLY%"=="1" (
        echo     Установите вручную: winget install Gyan.FFmpeg
    ) else (
        where winget >nul 2>&1
        if not errorlevel 1 (
            choice /C YN /T 15 /D N /M "Установить FFmpeg через winget сейчас"
            if errorlevel 2 (
                echo     Пропускаю установку FFmpeg.
                echo     Установите вручную: winget install Gyan.FFmpeg
            ) else (
                winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
                set "PATH=!PATH!;%LOCALAPPDATA%\Microsoft\WinGet\Links"
                where ffmpeg >nul 2>&1
                if errorlevel 1 (
                    echo     FFmpeg установлен, но текущее окно его ещё не видит.
                    echo     Перезапустите run.bat или откройте новый терминал.
                ) else (
                    echo     FFmpeg установлен.
                )
            )
        ) else (
            echo     winget не найден. Установите FFmpeg вручную:
            echo     https://ffmpeg.org/download.html
        )
    )
) else (
    echo FFmpeg найден.
)

if "%SETUP_ONLY%"=="1" (
    echo.
    echo Окружение готово. Запуск приложения пропущен ^(--setup-only^).
    exit /b 0
)

if "%IS_CLI%"=="1" (
    echo.
    echo Запускаю приложение в консольном режиме ...
    title %APP_NAME% - консольный режим
    "%VENV_PY%" main.py %APP_ARGS%
    set "APP_EXIT=!ERRORLEVEL!"
    title %APP_NAME% - приложение завершено
    if not "!APP_EXIT!"=="0" (
        echo.
        echo Приложение завершилось с кодом !APP_EXIT!.
    )
    echo.
    echo Нажмите любую клавишу, чтобы закрыть окно ...
    pause >nul
    exit /b !APP_EXIT!
)

echo.
echo Запускаю приложение ...
title %APP_NAME%
if exist "%VENV_PYW%" (
    start "" "%VENV_PYW%" main.py %APP_ARGS%
) else (
    start "" "%VENV_PY%" main.py %APP_ARGS%
)
if errorlevel 1 (
    echo.
    echo [ОШИБКА] Не удалось запустить приложение.
    pause
    exit /b 1
)

echo Приложение запущено. Это окно закроется через 10 секунд ...
timeout /t 10 /nobreak >nul
exit /b 0

:fail
echo.
echo [ОШИБКА] Не удалось подготовить окружение. Смотрите сообщения выше.
pause
exit /b 1
