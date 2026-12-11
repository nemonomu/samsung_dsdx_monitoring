@echo off
"%USERPROFILE%\AppData\Local\Programs\Amazon\AWSCLIV2\aws.exe" login --profile dx-local-readonly --region us-east-1
exit /b %errorlevel%
