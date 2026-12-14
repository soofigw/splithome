# SplitHome en OCI

La instancia Rocky Linux usa x86_64. Construye la imagen en el Mac. El despliegue usa
`/srv/splithome`, el proyecto Compose `splithome` y su propia red y volúmenes. Gunicorn
escucha en `127.0.0.1:8020`. PostgreSQL y Redis solo aceptan conexiones de la red de Compose.

El Compose incluye un Nginx interno que solo sirve el volumen público `media` en
`127.0.0.1:8021`. Es opcional bajo el perfil `media-publica` y SplitHome no lo necesita
para los tickets. El Nginx del host reenvía todo el sitio a `8020`. WhiteNoise sirve los
estáticos y Django autoriza cada descarga privada.

## Construcción y transferencia desde el Mac

Ejecuta desde el repositorio, sobre la revisión que vayas a desplegar:

```bash
test -z "$(git status --porcelain)" || { echo "El checkout tiene cambios"; exit 1; }
revision="$(git rev-parse HEAD)"
docker buildx build --platform linux/amd64 --load -f Dockerfile.prod \
  --build-arg "VCS_REF=$revision" -t splithome-web:oci .
docker image inspect splithome-web:oci --format '{{.Os}}/{{.Architecture}}'
docker image save --platform linux/amd64 splithome-web:oci | gzip > /tmp/splithome-web-amd64.tar.gz
ssh rocky@129.80.136.208 'sudo install -d -m 0750 -o rocky -g rocky /srv/splithome && install -d -m 0750 /srv/splithome/deploy'
scp /tmp/splithome-web-amd64.tar.gz compose.prod.yaml .env.ejemplo rocky@129.80.136.208:/srv/splithome/
scp deploy/splithome.nginx.conf deploy/respaldo.sh rocky@129.80.136.208:/srv/splithome/deploy/
```

La inspección debe mostrar `linux/amd64`. La imagen guarda el SHA completo en
`org.opencontainers.image.revision`. El [README](../README.md#producción-respaldo-y-revisión-desplegada)
muestra cómo contrastar la etiqueta del contenedor en ejecución con GitHub Actions. Los comandos transfieren la imagen y la
configuración de SplitHome. El `.env` se prepara directamente en OCI.

## Arranque en el servidor

```bash
ssh rocky@129.80.136.208
cd /srv/splithome
sudo ss -ltn '( sport = :8020 or sport = :8021 )'
getenforce
sudo docker compose ls
sudo docker load -i splithome-web-amd64.tar.gz
test -f .env || install -m 600 .env.ejemplo .env
chmod 600 .env
nano .env
```

Para el primer arranque HTTP, configura estas variables. Genera una clave de aplicación
con `openssl rand -hex 48` y otra contraseña para PostgreSQL con `openssl rand -hex 32`.
Los valores entre `<…>` son marcadores y deben reemplazarse.

```dotenv
DEBUG=False
SECRET_KEY=<clave propia>
POSTGRES_PASSWORD=<contraseña propia>
DATABASE_URL=postgres://postgres:<misma contraseña>@db:5432/postgres
CACHE_URL=redis://redis:6379/0
SPLITHOME_IMAGE=splithome-web:oci
PUERTO_WEB=8020
PUERTO_MEDIA=8021
ALLOWED_HOSTS=splithome.22130870.fs2.jcarlos19.com
CSRF_TRUSTED_ORIGINS=https://splithome.22130870.fs2.jcarlos19.com
ALLAUTH_TRUSTED_PROXY_COUNT=1
ADMIN_URL=admin/
SPLITHOME_URL=https://splithome.22130870.fs2.jcarlos19.com
SECURE_SSL_REDIRECT=False
SECURE_HSTS_SECONDS=0
HSTS_SOLO_HOST=False
SESSION_COOKIE_SECURE=False
CSRF_COOKIE_SECURE=False
ADMINS=<correo para errores>
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=<host SMTP>
EMAIL_PORT=465
EMAIL_USE_SSL=True
EMAIL_HOST_USER=<usuario SMTP>
EMAIL_HOST_PASSWORD=<contraseña SMTP>
DEFAULT_FROM_EMAIL=<remitente autorizado>
STRIPE_SECRET_KEY=
STRIPE_WEBHOOK_SECRET=
```

Usa los valores SMTP de tu proveedor. El ejemplo configura SMTP sobre SSL explícitamente
según las opciones del proyecto. Las credenciales de Stripe se agregan después de HTTPS.

```bash
cd /srv/splithome
sudo docker compose -p splithome -f compose.prod.yaml config --quiet
sudo docker compose -p splithome -f compose.prod.yaml up -d --no-build --wait
sudo docker compose -p splithome -f compose.prod.yaml exec web python manage.py migrate
sudo docker compose -p splithome -f compose.prod.yaml exec web python manage.py createsuperuser
curl -I -H 'Host: splithome.22130870.fs2.jcarlos19.com' http://127.0.0.1:8020/
sudo docker compose -p splithome -f compose.prod.yaml ps
sudo docker stats --no-stream
```

Gunicorn empieza con un worker y dos threads, con límite de contenedor de 224 MiB.
PostgreSQL usa 20 conexiones máximas, `shared_buffers=32MB`, `work_mem=2MB` y límite
de 256 MiB. Redis usa `allkeys-lru`, techo de caché de 32 MiB y límite de contenedor
de 64 MiB. Los límites son techos, y la medición en OCI debe incluir la memoria de
los cuatro servicios previos y del host. El arranque de Gunicorn espera el healthcheck
de PostgreSQL. Mantén SELinux en enforcing. Si el proxy devuelve 502 y Gunicorn
responde por loopback, revisa los AVC con `sudo ausearch -m AVC -ts recent` antes de
cambiar la política. Los datos están en volúmenes nombrados de Docker.

## DNS, Nginx y HTTPS

1. En la zona autorizada, agrega un registro A para
   `splithome.22130870.fs2.jcarlos19.com.` apuntando a `129.80.136.208`. Si la zona
   está alojada en ese `named`, incrementa su serial, ejecuta
   `sudo named-checkzone <zona> <archivo-de-zona>` y `sudo rndc reload <zona>`.
2. Desde el Mac, comprueba que `dig +short A splithome.22130870.fs2.jcarlos19.com`
   devuelve esa IP. Para el desafío HTTP, comprueba que HTTPS y HTTP puedan llegar
   al Nginx del host por 443 y 80. Los puertos de los contenedores quedan en loopback.
3. Instala solo el bloque de SplitHome y prueba el conjunto antes de recargar:

```bash
cd /srv/splithome
sudo install -m 0644 deploy/splithome.nginx.conf /etc/nginx/conf.d/splithome.conf
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx --redirect -d splithome.22130870.fs2.jcarlos19.com
sudo nginx -t
```

Si Certbot aún no está instalado, usa el procedimiento de Certbot para Rocky Linux con
Nginx. El bloque dedicado sobrescribe `X-Forwarded-Proto` y pasa al backend la IP del
cliente del proxy único. Comprueba también los cuatro sitios anteriores después de
recargar.

4. Con HTTPS funcionando, cambia en `.env`:

```dotenv
SECURE_SSL_REDIRECT=True
SECURE_HSTS_SECONDS=3600
HSTS_SOLO_HOST=True
SESSION_COOKIE_SECURE=True
CSRF_COOKIE_SECURE=True
```

`HSTS_SOLO_HOST` documenta la política y silencia solo `security.W005` y
`security.W021`. La cabecera HSTS cubre el host publicado. Se evita anunciar
`includeSubDomains` o `preload` para ese dominio. Empieza con una hora al validar el
certificado y sus renovaciones.

```bash
sudo docker compose -p splithome -f compose.prod.yaml up -d --no-build --wait
sudo docker compose -p splithome -f compose.prod.yaml exec web python manage.py check --deploy --fail-level WARNING
curl -I https://splithome.22130870.fs2.jcarlos19.com/
```

5. En el sandbox de Stripe, crea un destino de **eventos snapshot** de tu propia cuenta
   para `https://splithome.22130870.fs2.jcarlos19.com/stripe/webhook/`. Selecciona
   `checkout.session.completed`, `checkout.session.async_payment_succeeded`,
   `checkout.session.async_payment_failed` y `checkout.session.expired`. Copia la
   clave de prueba y el secreto de firma **de ese destino** a `.env` y vuelve a ejecutar
   `sudo docker compose -p splithome -f compose.prod.yaml up -d --no-build --wait`.
   Comprueba una invitación y una liquidación de prueba desde el sitio publicado.

## Respaldo diario con crond

Prueba el script antes de programarlo. Crea un dump y un archivo de tickets privados.
Los artefactos se comprueban antes de guardarse. Son capturas separadas. Para una
restauración consistente de datos y tickets, toma el respaldo durante una ventana
sin escrituras de SplitHome.

```bash
sudo /bin/bash /srv/splithome/deploy/respaldo.sh
sudo ls -l /srv/splithome/resguardos
sudo tee /etc/cron.d/splithome-respaldo >/dev/null <<'CRON'
CRON_TZ=America/Monterrey
20 3 * * * root /bin/bash /srv/splithome/deploy/respaldo.sh
CRON
sudo chmod 0644 /etc/cron.d/splithome-respaldo
```

El script y la tarea se limitan a SplitHome. Una prueba de restauración se hace sobre
una base separada. Comprueba el uso de disco y la copia fuera de la instancia antes
de usar el respaldo como única vía de recuperación.

## Actualizar una instalación existente y cargar Roomies

Con HTTPS y el Compose actual funcionando, la actualización cambia solo la imagen de
`web`. Mantén el mismo proyecto `splithome`, el `.env` y los volúmenes existentes.
Haz primero un respaldo con el script de esta guía. Transfiere únicamente la imagen.

Desde el Mac, sobre la revisión que vas a publicar:

```bash
test -z "$(git status --porcelain)" || { echo "El checkout tiene cambios"; exit 1; }
revision="$(git rev-parse HEAD)"
docker buildx build --platform linux/amd64 --load -f Dockerfile.prod \
  --build-arg "VCS_REF=$revision" -t splithome-web:oci .
docker image inspect splithome-web:oci --format '{{.Os}}/{{.Architecture}}'
docker image save --platform linux/amd64 splithome-web:oci | gzip > /tmp/splithome-web-amd64.tar.gz
scp /tmp/splithome-web-amd64.tar.gz rocky@129.80.136.208:/srv/splithome/
ssh rocky@129.80.136.208
```

En OCI, desde `/srv/splithome`:

```bash
cd /srv/splithome
sudo /bin/bash deploy/respaldo.sh
sudo docker load -i splithome-web-amd64.tar.gz
sudo docker compose -p splithome -f compose.prod.yaml up -d --no-deps --no-build --force-recreate web
sudo docker compose -p splithome -f compose.prod.yaml exec web python manage.py check --deploy --fail-level WARNING
curl -fsS -o /dev/null https://splithome.22130870.fs2.jcarlos19.com/
```

`seed_roommates_demo` no requiere migraciones. Para cargarlo por primera vez después
de la actualización, usa una contraseña propia de al menos 12 caracteres. La
contraseña se solicita sin eco y se pasa por stdin al contenedor:

```bash
read -rsp 'Contraseña para las cuentas ficticias: ' SPLITHOME_DEMO_PASSWORD
printf '\n'
printf '%s\n' "$SPLITHOME_DEMO_PASSWORD" |
  sudo docker compose -p splithome -f compose.prod.yaml exec -T web sh -c '
    IFS= read -r SPLITHOME_DEMO_PASSWORD
    export SPLITHOME_DEMO_PASSWORD
    exec python manage.py seed_roommates_demo
  '
unset SPLITHOME_DEMO_PASSWORD
```

El comando requiere la cuenta verificada `demo-admin@splithome.test` de
`seed_demo`. Agrega su membresía de lectura y uso normal en Casa Magnolia con el rol
**Miembro**. Las cuentas, gastos y liquidaciones de Demo Tarjeta y Demo OXXO se
conservan. Una segunda ejecución conserva las ediciones hechas a los escenarios Roomies.

## Actualizar liquidaciones simultáneas

La migración `gastos.0006_reservas_individuales` quita la restricción de una
reserva por casa. La actualización conserva las liquidaciones existentes, incluidos
los cupones pendientes y los Checkout reservados. Durante la ventana, Stripe
puede terminar una sesión que ya estaba abierta. Conserva las referencias y
revisa la entrega de webhooks después de levantar el servicio.

### Preparar la imagen

Desde el Mac, sobre el commit que se quiera publicar y con el árbol limpio:

```bash
test -z "$(git status --porcelain)" || { echo "Hay cambios sin publicar"; exit 1; }
revision="$(git rev-parse HEAD)"
docker buildx build --platform linux/amd64 --load -f Dockerfile.prod \
  --build-arg "VCS_REF=$revision" -t splithome-web:reservas .
docker image inspect splithome-web:reservas \
  --format '{{.Os}}/{{.Architecture}} {{ index .Config.Labels "org.opencontainers.image.revision" }}'
docker image save --platform linux/amd64 splithome-web:reservas | gzip > /tmp/splithome-reservas-amd64.tar.gz
scp /tmp/splithome-reservas-amd64.tar.gz rocky@129.80.136.208:/srv/splithome/
```

### Respaldar y migrar

En una sesión Bash de OCI, conserva `.env`, Nginx, el webhook y los mismos
volúmenes. Ejecuta el respaldo con `web` detenido para que las filas y los
comprobantes correspondan al mismo punto.

```bash
sudo -i
cd /srv/splithome
set -euo pipefail
umask 077
dc() { docker compose -p splithome -f compose.prod.yaml "$@"; }
dc config --quiet
CID="$(dc ps -q web)"
test -n "$CID"
ACTUAL="$(docker inspect --format '{{.Config.Image}}' "$CID")"
case "$ACTUAL" in *@*|sha256:*) echo "La imagen actual debe tener una etiqueta"; exit 1 ;; esac
SELLO="$(date -u +%Y%m%d%H%M%S)"
ANTERIOR="splithome-web:antes-reservas-$SELLO"
NUEVA="splithome-web:reservas"
docker tag "$(docker inspect --format '{{.Image}}' "$CID")" "$ANTERIOR"
docker load -i /srv/splithome/splithome-reservas-amd64.tar.gz
test "$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$NUEVA")" = linux/amd64

mkdir -p resguardos
B="$(mktemp -d "/srv/splithome/resguardos/reservas-$SELLO.XXXXXX")"
install -m 600 .env "$B/env.previo"
install -m 600 compose.prod.yaml "$B/compose.prod.yaml"
printf '%s\n' "$ACTUAL" "$ANTERIOR" > "$B/imagenes.txt"
printf 'Respaldo: %s\n' "$B"

dc stop web
dc exec -T db pg_dump -U postgres -Fc postgres > "$B/postgres.dump"
dc exec -T db pg_restore --list < "$B/postgres.dump" > "$B/postgres.lista"
docker run --rm --network none --volumes-from "$CID":ro --entrypoint tar "$ANTERIOR" \
  -C /code/archivos_privados -czf - . > "$B/tickets.tar.gz"
docker run --rm --network none --volumes-from "$CID":ro --entrypoint tar "$ANTERIOR" \
  -C /code/media -czf - . > "$B/media.tar.gz"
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
dc exec -T web python manage.py showmigrations gastos
curl -fsS -o /dev/null https://splithome.22130870.fs2.jcarlos19.com/
```

Verifica que `0006_reservas_individuales` esté aplicada. Abre **Liquidaciones**
y comprueba que las reservas históricas mantienen el mismo UUID, importe y
estado, salvo pagos cuyo resultado se haya confirmado durante la ventana. Revisa
en el sandbox si Stripe quedó pendiente de entregar algún webhook y reenvía el
evento correspondiente si hace falta. Pide a quienes tengan formularios abiertos
que recarguen la pantalla antes de iniciar otro abono.

### Recuperación y reversión

Si la migración falla, revisa `showmigrations gastos` con la imagen candidata
antes de levantar una versión. PostgreSQL aplica la eliminación de la
restricción de forma atómica. Si `0006` no se aplicó, puedes iniciar la imagen
anterior con el mismo esquema. Si `0006` se aplicó, comprueba que cada casa
tenga a lo sumo una reserva abierta antes de restaurar el esquema antiguo.

En la misma sesión Bash, con `ANTERIOR`, `ACTUAL`, `NUEVA` y `dc` definidos:

```bash
dc stop web
MULTIPLES="$(dc exec -T db psql -XAt -U postgres -d postgres -v ON_ERROR_STOP=1 -c "
  SELECT count(*) FROM (
    SELECT organizacion_id FROM gastos_liquidacion
    WHERE estado IN ('reservada', 'pendiente')
    GROUP BY organizacion_id HAVING count(*) > 1
  ) AS casas;")"
test "$MULTIPLES" = 0 || { echo "Esquema anterior incompatible. Conserva la versión nueva."; exit 1; }
candidata migrate gastos 0005_liquidacion_cancelada --noinput
docker tag "$ANTERIOR" "$ACTUAL"
dc up -d --no-deps --no-build --force-recreate web
dc exec -T web python manage.py migrate --check
```

Si hay varias reservas en una casa, vuelve a iniciar la versión nueva. Espera
su resolución por Stripe o cancela solo los Checkout que la aplicación pueda
cerrar con seguridad. Después podrás repetir la comprobación. Para verificar el
dump sin tocar producción, sigue la
[restauración a una base separada](PLATAFORMA.md#recuperación).
Antes de considerar restaurar un punto anterior tras actividad de Stripe,
reconcilia los eventos posteriores al respaldo y conserva la base actual.
