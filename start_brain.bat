@echo off
cd /d "%~dp0"
echo Starting local brain (llama.cpp + Vulkan)...
"llama\llama-server.exe" -m "models\Qwen3-4B-Q4_K_M.gguf" --host 127.0.0.1 --port 1234 --ctx-size 8192 --n-gpu-layers 99
pause
