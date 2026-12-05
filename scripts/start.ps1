# 議事録システムを起動する(「起動.bat」から呼ばれる)
# Docker Desktopの起動、コンテナの起動、LLMモデルの取得、起動完了の待機、ブラウザ表示までを自動で行う。
# Windows PowerShell 5.1 では stderr をリダイレクトした docker コマンドが "Stop" だと例外になるため Continue にし、
# 成否は $LASTEXITCODE で判定する
$ErrorActionPreference = "Continue"
# docker の出力(UTF-8)を文字化けさせずに表示する
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Host.UI.RawUI.WindowTitle = "議事録システム 起動中..."

$Root = Split-Path -Parent $PSScriptRoot
$AppUrl = "http://localhost:8000"
# 起動確認は 127.0.0.1 で行う。Windows PowerShell は localhost を IPv6(::1) で先に試し、
# Docker のポート転送では応答が返らずタイムアウトし続けるため
$HealthUrl = "http://127.0.0.1:8000/"
$DockerDesktopExe = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
Set-Location $Root

function Write-Step($msg) { Write-Host ""; Write-Host "▶ $msg" -ForegroundColor Cyan }
function Write-Ok($msg) { Write-Host "  ✔ $msg" -ForegroundColor Green }
function Fail($msg) {
    Write-Host ""
    Write-Host "✖ $msg" -ForegroundColor Red
    exit 1
}

function Test-DockerRunning {
    docker info *> $null
    return $LASTEXITCODE -eq 0
}

Write-Host "=============================================="
Write-Host "  お立会試験 議事録システム 起動"
Write-Host "=============================================="

# 1. Docker Desktop
Write-Step "Docker Desktop を確認しています"
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Fail "Docker Desktop がインストールされていません。https://www.docker.com/products/docker-desktop/ からインストールしてください。"
}
if (-not (Test-DockerRunning)) {
    if (-not (Test-Path $DockerDesktopExe)) {
        Fail "Docker Desktop が起動していません。スタートメニューから Docker Desktop を起動してから、もう一度実行してください。"
    }
    Write-Host "  Docker Desktop を起動しています(1〜2分かかることがあります)..."
    Start-Process $DockerDesktopExe
    $deadline = (Get-Date).AddMinutes(5)
    while (-not (Test-DockerRunning)) {
        if ((Get-Date) -gt $deadline) {
            Fail "Docker Desktop が5分たっても起動しませんでした。Docker Desktop の画面にエラーが出ていないか確認してください。"
        }
        Start-Sleep -Seconds 3
    }
}
Write-Ok "Docker Desktop は起動しています"

# 2. WSL2のメモリ設定(無い場合のみ作成。反映はPC再起動後)
$wslConfig = Join-Path $env:USERPROFILE ".wslconfig"
if (-not (Test-Path $wslConfig)) {
    $cpus = [Math]::Min(8, [Environment]::ProcessorCount)
    Set-Content -Path $wslConfig -Encoding ASCII -Value "[wsl2]`r`nmemory=12GB`r`nprocessors=$cpus"
    Write-Ok ".wslconfig を作成しました(PCを再起動すると反映されます)"
}

# 3. コンテナ起動(初回はイメージのビルドで10〜30分かかる)
Write-Step "システムを起動しています(初回はダウンロードとビルドで10〜30分かかります)"
docker compose up -d
if ($LASTEXITCODE -ne 0) {
    Fail "コンテナの起動に失敗しました。上に表示されたエラーを確認してください(インターネット接続、GPUドライバーなど)。"
}
Write-Ok "コンテナを起動しました"

# 4. LLMモデル(Ollama)の取得。settings.yamlのllm.modelを使う
$settings = Get-Content (Join-Path $Root "app\config\settings.yaml") -Encoding UTF8
$modelLine = $settings | Where-Object { $_ -match '^\s+model:\s*(\S+)' } | Select-Object -First 1
$model = if ($modelLine -match '^\s+model:\s*(\S+)') { $Matches[1] } else { "qwen3.5:9b" }

Write-Step "AIモデル($model)を確認しています"
$deadline = (Get-Date).AddMinutes(2)
while ($true) {
    $list = docker exec minutes-ollama ollama list 2>$null
    if ($LASTEXITCODE -eq 0) { break }
    if ((Get-Date) -gt $deadline) { Fail "Ollamaコンテナが応答しません。docker compose logs minutes-ollama でログを確認してください。" }
    Start-Sleep -Seconds 2
}
if (-not ($list | Select-String -SimpleMatch $model)) {
    Write-Host "  初回のみ $model をダウンロードします(約6.6GB、10〜30分程度)..."
    docker exec minutes-ollama ollama pull $model
    if ($LASTEXITCODE -ne 0) {
        Fail "AIモデルのダウンロードに失敗しました。インターネット接続を確認して、もう一度実行してください(途中から再開されます)。"
    }
}
Write-Ok "AIモデルの準備ができています"

# 5. アプリの起動待ち(初回は文字起こしモデル約3GBのダウンロードがある)
# 戻り値: "ok"(起動完了) / "crashed"(起動途中で停止) / "timeout"
function Wait-AppReady {
    $startRestarts = [int](docker inspect -f "{{.RestartCount}}" minutes-app 2>$null)
    $waitStart = Get-Date
    $deadline = $waitStart.AddMinutes(40)
    $lastShown = ""
    $spinner = "|/-\"
    $tick = 0
    while ($true) {
        try {
            $res = Invoke-WebRequest -Uri $HealthUrl -UseBasicParsing -TimeoutSec 3
            if ($res.StatusCode -eq 200) { Write-Host ("`r" + " " * 70 + "`r") -NoNewline; return "ok" }
        } catch { }

        $restarts = [int](docker inspect -f "{{.RestartCount}}" minutes-app 2>$null)
        if ($restarts -gt $startRestarts) {
            Write-Host ""
            docker compose logs --tail=30 minutes-app
            return "crashed"
        }
        if ((Get-Date) -gt $deadline) { Write-Host ""; return "timeout" }

        # 進み具合が分かるよう、アプリの最新ログ行(ブラウザのアクセスログは除く)を表示する
        $line = docker logs --tail 5 minutes-app 2>&1 | ForEach-Object { "$_" } |
            Where-Object { $_ -and $_ -notmatch '"(GET|POST|HEAD) ' } | Select-Object -Last 1
        if ($line -and $line -ne $lastShown) {
            $lastShown = $line
            Write-Host ("`r" + " " * 70 + "`r") -NoNewline
            Write-Host "  $lastShown" -ForegroundColor DarkGray
        }

        # 止まって見えないよう、経過時間を同じ行で更新し続ける
        $elapsed = (Get-Date) - $waitStart
        $mark = $spinner[$tick % $spinner.Length]
        $tick++
        Write-Host ("`r  {0} 待っています... 経過 {1:mm\:ss}(このままお待ちください)" -f $mark, $elapsed) -NoNewline -ForegroundColor Yellow
        Start-Sleep -Seconds 2
    }
}

# 再ビルドに必要なサイト(Pythonライブラリ取得元のPyPIと、Docker Hub)に届くかを確かめる。
# 応答のステータスがエラー(Docker Hubは認証なしだと401)でも、返事が来ればつながっているとみなす
function Test-Internet {
    foreach ($url in @("https://pypi.org/simple/", "https://registry-1.docker.io/v2/")) {
        try {
            Invoke-WebRequest -Uri $url -Method Head -UseBasicParsing -TimeoutSec 10 | Out-Null
        } catch {
            if ($null -eq $_.Exception.Response) { return $false }
        }
    }
    return $true
}

Write-Step "文字起こしモデルを読み込んでいます(初回はダウンロードで数分〜十数分かかります)"
$result = Wait-AppReady
if ($result -eq "crashed") {
    # 必要なライブラリが変わったのにイメージが古いまま、などはイメージの作り直し(再ビルド)で直る。
    # 再ビルドはインターネットが必要なため、つながっているときだけ尋ねる
    Write-Host ""
    Write-Host "✖ アプリが起動途中で停止しました(上のログを参照)。" -ForegroundColor Red
    Write-Host "  インターネット接続を確認しています..."
    if (-not (Test-Internet)) {
        Fail "インターネットにつながっていないため、再ビルドできません。インターネットに接続してから、もう一度「起動.bat」を実行してください(README「7. よくあるトラブル」も参照)。"
    }
    Write-Ok "インターネットにつながっています"
    Write-Host "  アプリを作り直す(再ビルドする)と直る場合があります。数分〜30分程度かかります。"
    $answer = Read-Host "  再ビルドしますか? (Y/N)"
    if ($answer -notmatch '^\s*[Yy]') {
        Fail "再ビルドを中止しました。上のログを確認してください(README「7. よくあるトラブル」も参照)。"
    }
    Write-Step "アプリを再ビルドしています"
    docker compose up -d --build minutes-app
    if ($LASTEXITCODE -ne 0) {
        Fail "再ビルドに失敗しました。上に表示されたエラーを確認してください。"
    }
    Write-Ok "再ビルドしました"
    Write-Step "文字起こしモデルを読み込んでいます"
    $result = Wait-AppReady
    if ($result -eq "crashed") {
        Fail "再ビルド後もアプリが起動途中で停止しました。上のログを確認してください(README「7. よくあるトラブル」も参照)。"
    }
}
if ($result -eq "timeout") {
    Fail "40分たっても起動が完了しませんでした。docker compose logs minutes-app でログを確認してください。"
}
Write-Ok "起動が完了しました"

# 6. ブラウザで開く
Start-Process $AppUrl
$Host.UI.RawUI.WindowTitle = "議事録システム 起動完了"
Write-Host ""
Write-Host "=============================================="
Write-Host "  起動完了: $AppUrl をブラウザで開きました" -ForegroundColor Green
Write-Host "  (Chrome / Edge で開いてください)"
Write-Host "  終了するときは「停止.bat」をダブルクリックします"
Write-Host "=============================================="
exit 0
