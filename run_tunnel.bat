@echo off
setlocal
chcp 65001 >nul
title EcomReview AI - HTTPS Tunnel (ngrok)

if not defined NGROK_DOMAIN set "NGROK_DOMAIN=clothing-similarly-delicacy.ngrok-free.dev"

where ngrok >nul 2>&1
if errorlevel 1 (
    echo [LOI] Khong tim thay ngrok trong PATH.
    echo Vui long cai dat va cau hinh ngrok 1 lan duy nhat:
    echo     winget install ngrok.ngrok
    echo     ngrok config add-authtoken ^<TOKEN_TRONG_NGROK_DASHBOARD^>
    pause
    exit /b 1
)

echo ==================================================
echo   EcomReview AI - Khoi dong HTTPS Tunnel (ngrok)
echo   Web URL        : https://%NGROK_DOMAIN%
echo   TikTok Callback: https://%NGROK_DOMAIN%/api/v1/integrations/oauth/tiktok/callback
echo   Shopee Callback: https://%NGROK_DOMAIN%/api/v1/integrations/oauth/shopee/callback
echo   Target Local   : http://127.0.0.1:5173
echo ==================================================
echo.

ngrok http --domain=%NGROK_DOMAIN% 5173
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [LOI] ngrok da dung voi ma loi %EXIT_CODE%.
    echo Neu chua them authtoken, chay: ngrok config add-authtoken ^<TOKEN^>
    pause
)

exit /b %EXIT_CODE%

REM CreBy: MenBoyBMN
