# 저장소 git 훅(.githooks) 사용 설정.
# 사용: powershell -ExecutionPolicy Bypass -File scripts\install_hooks.ps1
$ErrorActionPreference = "Stop"
$root = (git rev-parse --show-toplevel).Trim()
if (-not $root) { throw "git 저장소 안에서 실행하세요." }
Set-Location $root
git config core.hooksPath .githooks
if ($LASTEXITCODE -ne 0) { throw "git config 실패" }
# Windows에서 체크아웃한 훅 파일에 실행 비트를 기록(다른 OS 클론용)
try {
    $ErrorActionPreference = "Continue"
    git ls-files --error-unmatch .githooks/pre-push *> $null
    if ($LASTEXITCODE -eq 0) { git update-index --chmod=+x .githooks/pre-push *> $null }
} catch {} finally { $ErrorActionPreference = "Stop" }
Write-Host "core.hooksPath = $(git config core.hooksPath)"
Write-Host "pre-push 훅 활성화: push 전에 빠른 테스트(-m 'not slow')가 실행됩니다."
Write-Host "긴급 시 건너뛰기: `$env:LP_SKIP_PREPUSH='1'; git push"
