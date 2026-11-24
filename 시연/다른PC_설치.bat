@echo off
chcp 65001 >nul
cd /d "%~dp0..\backend"
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt rapidocr onnxruntime faster-whisper imageio-ffmpeg
if errorlevel 1 (echo 설치 실패: 위 메시지를 확인하세요.) else (echo 설치가 끝났어요. 서버_시작.bat 을 실행하세요.)
pause
