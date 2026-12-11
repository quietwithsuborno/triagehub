# check.ps1: runs the usual checks in one go and saves everything to
# check_output.txt, which Claude reads directly (no copy and paste).
#
#   .\check.ps1                 Black, all tests, deploy check, git status
#   .\check.ps1 -Tests config   only these tests (quick "see it fail" step)
#   .\check.ps1 -Build          first rebuild the image (after Dockerfile or
#                               requirements.txt changes)
#   .\check.ps1 -Audit          also pip-audit (after a new package)
#   .\check.ps1 -Migrate        first a database backup into backups\, then
#                               migrate (when a change brings migrations)
#
# Switches can be combined, e.g. .\check.ps1 -Build -Audit
# It only reads and tests; it never commits, pushes or deletes anything.

param(
    [string]$Tests = "",
    [switch]$Build,
    [switch]$Audit,
    [switch]$Migrate
)

$out = Join-Path $PSScriptRoot "check_output.txt"
Set-Content -Path $out -Value "" -Encoding utf8

function Step($title, $command, $shown = $command) {
    $line = "===== $title ====="
    Write-Host $line -ForegroundColor Cyan
    Add-Content -Path $out -Value "`n$line`n> $shown" -Encoding utf8
    # cmd /c joins normal output and error output in the right order, and
    # Out-File writes UTF-8 (PowerShell's ">" would write UTF-16).
    cmd /c "$command 2>&1" | Tee-Object -Variable result | Write-Host
    $result | Out-File -FilePath $out -Append -Encoding utf8
    Add-Content -Path $out -Value "(exit code: $LASTEXITCODE)" -Encoding utf8
}

Add-Content -Path $out -Value ("started: " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss")) -Encoding utf8

if ($Build) {
    Step "build and restart" "docker compose up -d --build"
}

# Black and pip-audit live in the container's user folder and vanish when
# the container is rebuilt, so install them every time (quick if present).
Step "tools" "docker compose exec -T web pip install -q black pip-audit"

if ($Migrate) {
    # Backup first (rule since 8B): a wrong migration must never cost data.
    # The database name and user come from .env; only those two are read,
    # and they are not written to check_output.txt.
    $envLines = Get-Content (Join-Path $PSScriptRoot ".env")
    $dbName = (($envLines | Where-Object { $_ -match "^DB_NAME=" }) -split "=", 2)[1].Trim()
    $dbUser = (($envLines | Where-Object { $_ -match "^DB_USER=" }) -split "=", 2)[1].Trim()
    $stamp = Get-Date -Format "yyyy-MM-dd_HHmm"
    $file = "backups\triagehub_$stamp.dump"
    Step "backup: dump" "docker compose exec -T db pg_dump -U $dbUser -Fc -f /tmp/backup.dump $dbName" "docker compose exec -T db pg_dump -U (DB_USER) -Fc -f /tmp/backup.dump (DB_NAME)"
    Step "backup: copy out" "docker compose cp db:/tmp/backup.dump $file"
    $size = (Get-Item $file -ErrorAction SilentlyContinue).Length
    Add-Content -Path $out -Value "backup file: $file, $size bytes" -Encoding utf8
    if (-not $size) {
        Add-Content -Path $out -Value "BACKUP FAILED: migrate not run." -Encoding utf8
        Write-Host "Backup failed, migrate not run. Tell Claude." -ForegroundColor Red
        exit 1
    }
    Step "migrate" "docker compose exec -T web python manage.py migrate"
}

# The shared cache lives in a table (8L, A4). Makes it if missing.
Step "cache table" "docker compose exec -T web python manage.py createcachetable"

if ($Tests -ne "") {
    Step "tests: $Tests" "docker compose exec -T web python manage.py test $Tests"
} else {
    Step "black" "docker compose exec -T web python -m black ."
    # Fails if a model changed without its migration file.
    Step "missing migrations" "docker compose exec -T web python manage.py makemigrations --check --dry-run"
    Step "all tests" "docker compose exec -T web python manage.py test"
    Step "deploy check (DEBUG=False)" "docker compose exec -T -e DEBUG=False web python manage.py check --deploy"
    if ($Audit) {
        Step "pip-audit" "docker compose exec -T web python -m pip_audit --timeout 60"
    }
    Step "git status" "git status --untracked-files=all"
}

Add-Content -Path $out -Value ("`n===== DONE " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss") + " =====") -Encoding utf8
Write-Host "Done. Tell Claude: check hoye geche." -ForegroundColor Green
