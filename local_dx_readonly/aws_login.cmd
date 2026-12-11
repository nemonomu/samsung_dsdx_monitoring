@echo off
setlocal
set "AWS_CLI_AGENT_TOOLKIT_HINT_DISABLED=true"
"%USERPROFILE%\AppData\Local\Programs\Amazon\AWSCLIV2\aws.exe" login --profile dx-viewer-readonly --region us-east-1
exit /b %errorlevel%
