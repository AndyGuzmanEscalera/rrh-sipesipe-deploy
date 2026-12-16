$ErrorActionPreference = 'Stop'
$name = 'rrhh-api-test-dedup'
$port = 55449
$image = 'postgres:16-alpine'
$url = "postgresql+psycopg://rrhh_test:secret@127.0.0.1:${port}/rrhh_api_test_dedup"

$existing = docker ps -a --filter "name=$name" --format "{{.Names}}"
if ($existing -eq $name) {
    docker start $name | Out-Null
} else {
    docker run -d --name $name -e POSTGRES_USER=rrhh_test -e POSTGRES_PASSWORD=secret `
        -e POSTGRES_DB=rrhh_api_test_dedup -p "${port}:5432" $image | Out-Null
}

for ($i = 0; $i -lt 30; $i++) {
    if (docker exec $name pg_isready -U rrhh_test -d rrhh_api_test_dedup 2>$null) {
        Write-Host "PostgreSQL listo: $url"
        Write-Host "Exporte: `$env:RRHH_TEST_DATABASE_URL='$url'"
        exit 0
    }
    Start-Sleep -Seconds 1
}
throw 'PostgreSQL de prueba no respondió a tiempo.'