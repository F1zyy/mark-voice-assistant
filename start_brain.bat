@echo off
cd /d "%~dp0"
for /f "usebackq tokens=1,* delims=: " %%A in (`findstr /C:"\"low_memory\"" config.json`) do set LOWMEM=%%~B
if "%LOWMEM%"=="true, (
  set CTX=4096
  set PARALLEL=1
) else (
  set CTX=8192
  set PARALLEL=4
)
echo Starting local brain (ctx=%CTX%, parallel=%PARALLEL%)...
"llama\llama-server.exe" -m "models\Qwen3-4B-Q4_K_M.gguf" --host 127.0.0.1 --port 1234 --ctx-size %CTX% --parallel %PARALLEL% --n-gpu-layers 99
pause
