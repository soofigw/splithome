# Administración de SplitHome

## Rutas y permisos

| Ruta | Uso y permiso |
| --- | --- |
| `/plataforma/` | Indicadores reales de casas, usuarios, aprobaciones y cierres. |
| `/plataforma/casas/` | Búsqueda, filtros, paginación y acceso al detalle. |
| `/plataforma/casas/<uuid>/` | Información general, moderación, cierre y auditoría. |
| `/plataforma/cierres/` | Solicitudes pendientes y resoluciones, incluidas casas eliminadas. |
| `/plataforma/usuarios/` | Búsqueda, filtro, paginación y control de acceso de cuentas. |
| `/o/<slug>/configuracion/` | Información, edición, transferencia y solicitudes de cierre de la propia casa. |

Las rutas de plataforma requieren una cuenta activa con acceso de personal de Django
y el permiso `organizaciones.aprobar_organizacion`. El grupo existente
**Administradores de plataforma** concede ese permiso. Tras iniciar sesión en SplitHome,
la cuenta de plataforma entra al panel si el enlace no pedía otro destino autorizado.
El menú conserva el acceso a Django Admin.

Configuración requiere una membresía activa de administración. La plataforma requiere
membresía para abrir las vistas privadas de la casa como cualquier otro usuario.
Una cuenta sin permiso recibe **403**. Una casa u objeto ajeno devuelve **404**.
Todas las mutaciones usan **POST con CSRF**. El panel global no cambia contraseñas,
grupos ni privilegios. Para desactivar acceso, exige salvar saldos, terminar las
liquidaciones abiertas relacionadas y conservar un administrador activo en cada casa
que lo necesite. Protege la cuenta propia y la última cuenta global. El campo de estado
de cuentas existentes se gestiona desde el panel web, en vez de editarlo directamente
en Django Admin.

## Estados y cierre

- Una casa pendiente puede aprobarse o rechazarse. Las casas activas se pueden
  suspender con motivo cuando no tienen una liquidación abierta. Reactivarlas también
  exige registrar un motivo. Las suspendidas dejan de admitir acceso a sus datos.
- La configuración conserva el slug cuando cambia el nombre. La transferencia
  promueve a una persona activa de la misma casa y cambia el rol de quien transfiere
  a miembro dentro de la misma transacción.
- La administradora de casa solicita el cierre o cancela la solicitud pendiente. La
  plataforma acepta, rechaza o inicia y resuelve un cierre directo. Antes de solicitar
  y antes de aprobar se exige saldo cero, ausencia de liquidaciones abiertas y que
  los gastos pendientes y las invitaciones vigentes estén resueltos.
- Archivar deja consultas, historial, exportación y comprobantes en modo de solo
  lectura para integrantes autorizados. Bloquea mutaciones en el servidor. El webhook
  de un pago ya finalizado puede registrar un evento tardío y duplicados se ignoran.
- Eliminar requiere escribir el slug exacto, una sola membresía administrativa activa,
  y ausencia de gastos, liquidaciones, categorías e invitaciones históricas. La
  solicitud y auditoría conservan el UUID y nombre originales aunque se borre la casa.
  Si hay historial relevante, la vía disponible es archivar.
- El flujo guarda actores, fechas y motivos. Los cambios de estado de casa y de
  cuenta invalidan permisos de uso según corresponda y las casas usan el mismo
  bloqueo que los gastos y pagos al validar transiciones.

## Publicación posterior en OCI

La migración `organizaciones.0003_gestion_plataforma` añade la descripción con
valor por defecto vacío también en PostgreSQL, amplía las opciones de estado y
crea las tablas de cierres y auditoría. No reescribe saldos ni cambia registros
de Stripe. El valor por defecto permite que la imagen anterior siga insertando
casas si hay que revertir solo la imagen antes de habilitar la plataforma nueva.

Construye y transfiere una imagen `linux/amd64` desde la revisión aprobada, siguiendo
la [guía de OCI](OCI.md#construcción-y-transferencia-desde-el-mac). Usa una etiqueta
nueva para la candidata, por ejemplo `splithome-web:plataforma`, y conserva el servicio
actual mientras transfieres el archivo. En los comandos se usa el archivo
`/srv/splithome/splithome-plataforma.tar.gz`. Mantén `.env`, los volúmenes, Nginx,
certificados y secretos de Stripe de la instalación.

Desde una sesión Bash en OCI, con espacio disponible para el dump y archivos:

```bash
sudo -i
cd /srv/splithome
set -euo pipefail
umask 077
dc() { docker compose -p splithome -f compose.prod.yaml "$@"; }
dc config --quiet
df -h /srv/splithome

CID="$(dc ps -q web)"
test -n "$CID"
ACTUAL="$(docker inspect --format '{{.Config.Image}}' "$CID")"
case "$ACTUAL" in *@*|sha256:*) echo "La referencia actual no admite reetiquetado"; exit 1 ;; esac
SELLO="$(date -u +%Y%m%d%H%M%S)"
ANTERIOR="splithome-web:antes-plataforma-$SELLO"
docker tag "$(docker inspect --format '{{.Image}}' "$CID")" "$ANTERIOR"
NUEVA="splithome-web:plataforma"
docker load -i splithome-plataforma.tar.gz
test "$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$NUEVA")" = linux/amd64

dc exec -T web python manage.py shell -c '
from gastos.models import Liquidacion
if Liquidacion.objects.filter(estado__in=Liquidacion.ESTADOS_ABIERTOS).exists():
    raise SystemExit("Hay liquidaciones abiertas. Reprograma la ventana.")
'
mkdir -p resguardos
B="$(mktemp -d "/srv/splithome/resguardos/plataforma-$SELLO.XXXXXX")"
install -m 600 .env "$B/env.previo"
install -m 600 compose.prod.yaml "$B/compose.prod.yaml"
printf '%s\n' "$ACTUAL" "$ANTERIOR" > "$B/imagenes.txt"
printf 'Respaldo: %s\n' "$B"

dc stop web
dc exec -T db pg_dump -U postgres -Fc -d postgres > "$B/postgres.dump"
dc exec -T db pg_restore --list < "$B/postgres.dump" > "$B/postgres.lista"
docker run --rm --network none --volumes-from "$CID":ro \
  --entrypoint tar "$ANTERIOR" -C /code/archivos_privados -czf - . > "$B/tickets.tar.gz"
docker run --rm --network none --volumes-from "$CID":ro \
  --entrypoint tar "$ANTERIOR" -C /code/media -czf - . > "$B/media.tar.gz"
tar -tzf "$B/tickets.tar.gz" >/dev/null
tar -tzf "$B/media.tar.gz" >/dev/null
(cd "$B" && sha256sum postgres.dump tickets.tar.gz media.tar.gz > SHA256SUMS)

candidata() { SPLITHOME_IMAGE="$NUEVA" dc run --rm --no-deps -T web python manage.py "$@"; }
candidata check --deploy --fail-level WARNING
candidata migrate --plan
candidata migrate --noinput
candidata migrate --check
docker tag "$NUEVA" "$ACTUAL"
dc up -d --no-deps --no-build --force-recreate web
dc exec -T web python manage.py shell -c 'from django.core.cache import cache; from paginas.indicadores import invalidar_total_casas; invalidar_total_casas()'
curl -fsS -o /dev/null https://splithome.22130870.fs2.jcarlos19.com/
```

Comprueba inicio de sesión global, listado privado y GET de Configuración antes
de hacer cambios reales. Una sesión sin privilegios debe recibir 403 en
`/plataforma/`. La sesión normal debe conservar sus propias casas, gastos y
comprobantes. Para operaciones destructivas usa una casa de práctica y confirma
que Stripe esté en modo de prueba al realizar demos.

### Recuperación

Si falla la migración atómica o el arranque antes de usar el nuevo módulo, revisa
la salida de `showmigrations organizaciones` y los logs. Puedes volver a la imagen
anterior dejando la ampliación de esquema instalada:

```bash
docker tag "$ANTERIOR" "$ACTUAL"
dc up -d --no-deps --no-build --force-recreate web
dc exec -T web python manage.py shell -c 'from paginas.indicadores import invalidar_total_casas; invalidar_total_casas()'
dc logs --tail=80 web
```

Una imagen anterior no entiende los nuevos estados de organización. Si ya hubo
moderación o cierres, no reviertas el esquema ni sobrescribas producción para
resolver un problema solo visual. Revisa el historial y las escrituras ocurridas
después del respaldo antes de decidir una recuperación de datos.

Para comprobar el respaldo sin tocar la base operativa:

```bash
(cd "$B" && sha256sum -c SHA256SUMS)
RECUP="splithome_restaurada_$(date -u +%Y%m%d%H%M%S)"
dc exec -T db createdb -U postgres -T template0 "$RECUP"
dc exec -T db pg_restore -U postgres --exit-on-error --single-transaction \
  -d "$RECUP" < "$B/postgres.dump"
dc exec -T db psql -X -U postgres -d "$RECUP" -v ON_ERROR_STOP=1 \
  -c 'SELECT count(*) AS casas FROM organizaciones_organizacion;' \
  -c 'SELECT count(*) AS gastos FROM gastos_gasto;'
```

Si se aprueba volver **a ese punto anterior**, detén `web`, comprueba que no
haya conexiones al nombre que vas a intercambiar y conserva la base posterior
bajo otro nombre. La transacción se ejecuta desde `template1`.

```bash
dc stop web
RETENIDA="splithome_retenida_$(date -u +%Y%m%d%H%M%S)"
dc exec -T db psql -X -U postgres -d template1 -v ON_ERROR_STOP=1 \
  -v recuperada="$RECUP" -v retenida="$RETENIDA" --single-transaction -f - <<'SQL'
ALTER DATABASE postgres RENAME TO :"retenida";
ALTER DATABASE :"recuperada" RENAME TO postgres;
SQL
docker tag "$ANTERIOR" "$ACTUAL"
dc run --rm --no-deps -T web tar --no-same-owner -xzf - -C /code/archivos_privados < "$B/tickets.tar.gz"
dc run --rm --no-deps -T web tar --no-same-owner -xzf - -C /code/media < "$B/media.tar.gz"
dc up -d --no-deps --no-build --force-recreate web
dc exec -T web python manage.py check --deploy --fail-level WARNING
```

La copia anterior a la recuperación y los volúmenes permanecen disponibles. Conserva
los respaldos privados y contrasta las liquidaciones en Stripe si hubo actividad
posterior a la captura. [Restauración en PostgreSQL](https://www.postgresql.org/docs/18/app-pgrestore.html)
