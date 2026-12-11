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
#   .\check.ps1 -NeonBackup     backup of the server's database (Neon) into
#                               backups\neon_<date>_<time>.dump, then a
#                               restore test: the file goes into a throwaway
#                               PostgreSQL container and the rows are counted
#                               there and in Neon. Nothing else. (8O, C4)
#   .\check.ps1 -Neon           ONE TIME ONLY (done 11 Dec): copy this
#                               computer's database into an empty Neon.
#                               Refuses if Neon already has our tables.
#
# The Neon options read the address from the file .neon_url and never print
# it. Switches can be combined, e.g. .\check.ps1 -Build -Audit
# It never commits, pushes or deletes anything of yours.

param(
    [string]$Tests = "",
    [switch]$Build,
    [switch]$Audit,
    [switch]$Migrate,
    [switch]$Neon,
    [switch]$NeonBackup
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

# Like Step, but runs docker directly with each argument kept whole. For
# values with spaces, quotes or "&" (an SQL query, the Neon address), which
# cmd would cut apart.
function StepDirect($title, [string[]]$arguments, $shown) {
    $line = "===== $title ====="
    Write-Host $line -ForegroundColor Cyan
    Add-Content -Path $out -Value "`n$line`n> $shown" -Encoding utf8
    $result = & docker @arguments 2>&1 | ForEach-Object { "$_" }
    $result | Write-Host
    $result | Out-File -FilePath $out -Append -Encoding utf8
    Add-Content -Path $out -Value "(exit code: $LASTEXITCODE)" -Encoding utf8
}

function Done {
    Add-Content -Path $out -Value ("`n===== DONE " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss") + " =====") -Encoding utf8
    Write-Host "Done. Tell Claude: check hoye geche." -ForegroundColor Green
}

function Stop-With($message) {
    Write-Host "$message Tell Claude." -ForegroundColor Red
    Add-Content -Path $out -Value "STOPPED: $message" -Encoding utf8
    exit 1
}

# The Neon address (with its password) from .neon_url. Never printed.
function Read-NeonUrl {
    $urlFile = Join-Path $PSScriptRoot ".neon_url"
    if (-not (Test-Path $urlFile)) { Stop-With "No .neon_url file, nothing done." }
    return (Get-Content $urlFile -Raw).Trim()
}

Add-Content -Path $out -Value ("started: " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss")) -Encoding utf8

# Every option needs Docker Desktop. Without it each step fails with a
# long "dockerDesktopLinuxEngine" error, so say it plainly first.
& docker info 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) { Stop-With "Docker Desktop is not running. Start it, wait until it says Engine running, then run this again." }

# Row counts of the main tables, to compare two databases.
$countSql = "select 'users', count(*) from accounts_user union all select 'tickets', count(*) from tickets_ticket union all select 'comments', count(*) from tickets_comment union all select 'history', count(*) from tickets_ticketchange union all select 'ai logs', count(*) from tickets_ailog union all select 'doc pages', count(*) from knowledge_docpage union all select 'doc chunks', count(*) from knowledge_docchunk union all select 'chunks with embedding', count(*) from knowledge_docchunk where embedding is not null union all select 'image descriptions', count(*) from knowledge_imagedescription union all select 'module overviews', count(*) from knowledge_moduleoverview;"

if ($NeonBackup) {
    $neonUrl = Read-NeonUrl
    # pg_dump must be at least as new as the server, and a dump from a newer
    # pg_dump cannot be read by an older pg_restore. So ask Neon its major
    # version (e.g. 170005 -> 17) and use the same PostgreSQL + pgvector image
    # for both the dump and the restore test.
    Add-Content -Path $out -Value "`n===== neon backup: server version =====`n> psql (NEON_URL) -tAc 'show server_version_num'" -Encoding utf8
    $num = (& docker compose exec -T db psql $neonUrl -tAc "show server_version_num" 2>&1 | ForEach-Object { "$_" }) -join ""
    $num = $num.Trim()
    Add-Content -Path $out -Value "$num`n(exit code: $LASTEXITCODE)" -Encoding utf8
    if ($num -notmatch "^\d{5,6}$") { Stop-With "Could not read Neon's version." }
    $major = [int]([math]::Floor([int]$num / 10000))
    $image = "pgvector/pgvector:pg$major"
    Add-Content -Path $out -Value "image for dump and restore: $image" -Encoding utf8

    $backupsDir = Join-Path $PSScriptRoot "backups"
    New-Item -ItemType Directory -Force -Path $backupsDir | Out-Null
    $stamp = Get-Date -Format "yyyy-MM-dd_HHmm"
    $name = "neon_$stamp.dump"

    # 1. The backup. A one-off container (--rm: removed when it ends) with the
    # backups folder mounted, so the file lands straight in backups\.
    StepDirect "neon backup: dump" @("run", "--rm", "-v", "${backupsDir}:/backups", $image, "pg_dump", "-Fc", "-f", "/backups/$name", $neonUrl) "docker run --rm -v backups:/backups $image pg_dump -Fc -f /backups/$name (NEON_URL)"
    $size = (Get-Item (Join-Path $backupsDir $name) -ErrorAction SilentlyContinue).Length
    Add-Content -Path $out -Value "backup file: backups\$name, $size bytes" -Encoding utf8
    if (-not $size) { Stop-With "Backup failed, no restore test." }

    # 2. The restore test, in a throwaway PostgreSQL: never our real local
    # database and never Neon. No port is opened, so "trust" (no password)
    # reaches only from inside the container itself.
    $test = "triagehub_restore_test"
    & docker rm -f $test 2>&1 | Out-Null
    StepDirect "restore test: start a throwaway database" @("run", "-d", "--name", $test, "-e", "POSTGRES_HOST_AUTH_METHOD=trust", "-v", "${backupsDir}:/backups:ro", $image) "docker run -d --name $test -e POSTGRES_HOST_AUTH_METHOD=trust -v backups:/backups:ro $image"
    # Ready only when it answers over TCP: during its first setup the image
    # runs a temporary server on the socket only, then restarts.
    $ready = $false
    for ($i = 0; $i -lt 60; $i++) {
        & docker exec $test pg_isready -h 127.0.0.1 -U postgres 2>&1 | Out-Null
        if ($LASTEXITCODE -eq 0) { $ready = $true; break }
        Start-Sleep -Seconds 1
    }
    Add-Content -Path $out -Value "throwaway database ready: $ready (after about $i s)" -Encoding utf8
    if (-not $ready) {
        & docker rm -f $test 2>&1 | Out-Null
        Stop-With "Throwaway database did not start."
    }
    StepDirect "restore test: restore the file" @("exec", $test, "pg_restore", "--no-owner", "--no-acl", "-h", "127.0.0.1", "-U", "postgres", "-d", "postgres", "/backups/$name") "docker exec $test pg_restore --no-owner --no-acl -U postgres -d postgres /backups/$name"
    StepDirect "restore test: counts in the restored copy" @("exec", $test, "psql", "-h", "127.0.0.1", "-U", "postgres", "-d", "postgres", "-c", $countSql) "psql (restored copy) -c (row counts)"
    StepDirect "restore test: counts in Neon" @("exec", $test, "psql", $neonUrl, "-c", $countSql) "psql (NEON_URL) -c (row counts)"
    StepDirect "restore test: remove the throwaway database" @("rm", "-f", $test) "docker rm -f $test"
    Done
    exit 0
}

if ($Neon) {
    $neonUrl = Read-NeonUrl
    # Guard (12 Dec): the server now writes to Neon every day. Restoring our
    # local copy over it would mix two databases, so only into an empty Neon.
    $exists = ((& docker compose exec -T db psql $neonUrl -tAc "select to_regclass('public.tickets_ticket') is not null" 2>&1 | ForEach-Object { "$_" }) -join "").Trim()
    Add-Content -Path $out -Value "`n===== neon: guard =====`nNeon already has tickets_ticket: $exists" -Encoding utf8
    if ($exists -ne "f") { Stop-With "Neon is not empty (or did not answer). -Neon is only for an empty Neon; nothing done." }
    $envLines = Get-Content (Join-Path $PSScriptRoot ".env")
    $dbName = (($envLines | Where-Object { $_ -match "^DB_NAME=" }) -split "=", 2)[1].Trim()
    $dbUser = (($envLines | Where-Object { $_ -match "^DB_USER=" }) -split "=", 2)[1].Trim()
    Step "neon: fresh backup here" "docker compose exec -T db pg_dump -U $dbUser -Fc -f /tmp/neon.dump $dbName" "docker compose exec -T db pg_dump -U (DB_USER) -Fc -f /tmp/neon.dump (DB_NAME)"
    # --no-owner --no-acl: Neon has its own user names; ours do not exist there.
    StepDirect "neon: restore there" @("compose", "exec", "-T", "db", "pg_restore", "--no-owner", "--no-acl", "-d", $neonUrl, "/tmp/neon.dump") "docker compose exec -T db pg_restore --no-owner --no-acl -d (NEON_URL) /tmp/neon.dump"
    StepDirect "neon: counts here" @("compose", "exec", "-T", "db", "psql", "-U", $dbUser, "-d", $dbName, "-c", $countSql) "psql (local) -c (row counts)"
    StepDirect "neon: counts in Neon" @("compose", "exec", "-T", "db", "psql", $neonUrl, "-c", $countSql) "psql (NEON_URL) -c (row counts)"
    Done
    exit 0
}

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

Done
