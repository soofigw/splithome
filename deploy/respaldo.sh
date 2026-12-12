#!/usr/bin/env bash
set -euo pipefail
umask 077

cd /srv/splithome
destino=/srv/splithome/resguardos
mkdir -p "$destino"
temporal="$(mktemp -d "$destino/.parcial.XXXXXX")"
trap 'rm -rf -- "$temporal"' EXIT

compose=(docker compose -p splithome -f compose.prod.yaml)
"${compose[@]}" exec -T db pg_dump -U postgres -Fc postgres > "$temporal/postgres.dump"
"${compose[@]}" exec -T db pg_restore --list < "$temporal/postgres.dump" >/dev/null
"${compose[@]}" exec -T web tar -C /code/archivos_privados -czf - . > "$temporal/tickets.tar.gz"
tar -tzf "$temporal/tickets.tar.gz" >/dev/null
final="$(mktemp -d "$destino/$(date -u +%Y%m%dT%H%M%SZ).XXXXXX")"
mv -- "$temporal/postgres.dump" "$temporal/tickets.tar.gz" "$final/"
printf 'Respaldo de SplitHome guardado en %s\n' "$final"
