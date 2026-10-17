# 議事録システムを停止する(「停止.bat」から呼ばれる)
# 生成済みの議事録(output/)とダウンロード済みのモデルは消えない。
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "議事録システムを停止しています..."
docker compose stop
if ($LASTEXITCODE -ne 0) {
    Write-Host "✖ 停止に失敗しました。Docker Desktop が起動しているか確認してください。" -ForegroundColor Red
    exit 1
}
Write-Host "✔ 停止しました(議事録とモデルは残っています)" -ForegroundColor Green
exit 0
