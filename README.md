# SplitHome

Aplicación web para personas que comparten casa. Registra quién pagó cada gasto, reparte
importes en MXN y consulta saldos y propuestas de liquidación por casa. Proyecto final
individual de Desarrollo Web Full Stack II, tema 31.

**Sitio publicado** · [SplitHome](https://splithome.22130870.fs2.jcarlos19.com/)

## Funcionalidades

- Casas independientes con registro, aprobación por plataforma e invitaciones por correo
  de un solo uso. Una cuenta puede tener roles distintos en casas diferentes.
- **Mis casas** muestra el rol, el saldo personal y una vista previa de integrantes
  de las casas aprobadas. Las pantallas interiores usan nombres, avatares con iniciales
  y colores estables. La portada pública mantiene su diseño y recursos propios.
- **Mi perfil** permite editar el nombre y los apellidos, consultar si el correo de
  acceso está verificado y abrir el formulario de cambio de contraseña.
- Gastos con categoría, fecha, pagador, participantes, ticket privado y miniatura.
  La interfaz admite partes iguales, porcentajes y montos exactos.
- Gastos en **Borrador**, **En revisión**, **Devuelto**, **Aprobado** y **Anulado**.
  El historial guarda estado anterior, estado nuevo, actor, fecha y comentario.
- Saldos por integrante, propuesta con hasta `n−1` pagos para `n` saldos pendientes
  e historial de liquidaciones.
- Panel por mes y año con una dona de gastos aprobados por categoría y una comparación
  del total pagado con la parte asignada de cada integrante. La tabla muestra la
  diferencia del periodo junto al saldo vigente, que incluye todos los gastos
  aprobados y las liquidaciones confirmadas.
  La exportación CSV por casa y periodo conserva estados y modalidades, usa UTF-8 con
  BOM y neutraliza fórmulas en campos de texto.
- Stripe Checkout **exclusivamente en modo de prueba** con tarjeta y OXXO en MXN.
  Las confirmaciones actualizan el saldo de demostración. SplitHome no transfiere fondos.
- Avisos de invitación, gasto devuelto y liquidación confirmada en texto y HTML.
- Panel de plataforma para moderar casas, resolver cierres y gestionar acceso de cuentas.
- Configuración de casa para editar datos generales, transferir la administración y solicitar el cierre.

## Arquitectura y tecnologías

Django 5.2 con plantillas, Bootstrap 5, crispy-forms y django-allauth. PostgreSQL 18
almacena datos y transacciones. Redis almacena temporalmente el HTML de la portada
anónima y los límites de allauth. Pillow genera miniaturas y pypdf valida los PDF.
Producción usa Docker Compose, Gunicorn, WhiteNoise, Nginx y HTTPS.

| Componente | Responsabilidad |
|---|---|
| `cuentas` | Usuario personalizado. Allauth gestiona ingreso por correo, verificación y recuperación. |
| `organizaciones` | Registro, membresías, invitaciones, configuración, cierre y auditoría de plataforma. `OrganizacionMixin` aplica el aislamiento y el modo de solo lectura. |
| `gastos` | Gastos, repartos, historial, saldos, categorías, archivos privados, panel, CSV, Stripe y comandos de demostración. |
| `paginas` | Portada pública y caché del HTML anónimo. |
| `deploy` | Guías de OCI y Stripe, configuración de Nginx y script de respaldo. |

Las URL de cada casa usan `/o/<slug>/`. Las rutas de gastos, categorías y liquidaciones
usan UUID. Un objeto ajeno devuelve **404**. Una acción sin permiso en una casa accesible
devuelve **403**.

## Roles

| Rol | Acceso |
|---|---|
| Administrador de plataforma | Usa `/plataforma/` para moderar casas, resolver cierres y gestionar cuentas. Requiere personal de Django y el permiso `organizaciones.aprobar_organizacion`, asignado al grupo **Administradores de plataforma**. Las vistas privadas de casa requieren membresía. |
| Administrador de casa | Gestiona su casa desde `/o/<slug>/configuracion/`. También invita, administra categorías y aprueba, devuelve y anula gastos según el estado. Puede corregir gastos aprobados con motivo. |
| Miembro | Registra gastos, edita y envía sus borradores o devueltos según el estado, consulta el panel y puede iniciar sus propias liquidaciones. |
| Visitante anónimo | Puede abrir la portada y las pantallas públicas de cuenta. Las vistas de casa requieren autenticación. |

El [manual de administración](deploy/PLATAFORMA.md) documenta rutas, auditoría,
reglas de cierre y publicación segura en OCI. Django Admin conserva su acción de aprobación.

## Reglas de negocio

- Los importes se guardan como centavos enteros. En partes iguales se distribuye el
  residuo por orden estable. En porcentajes se exige 100 % y se asignan los sobrantes
  a los mayores residuos. Los montos exactos deben sumar el importe del gasto.
- Cada formulario de alta tiene un identificador firmado para esa membresía y casa.
  PostgreSQL serializa el alta bajo un bloqueo de la casa y el UUID identifica el gasto ya
  creado. Repetir el envío abre el gasto original. Otro formulario puede registrar
  legítimamente un gasto con los mismos datos.
- Solo los gastos aprobados y las liquidaciones confirmadas modifican saldos. Las
  correcciones o anulaciones de un aprobado se reflejan al recalcular los saldos.
- Para asignar o aprobar gastos se requiere que el pagador y los participantes
  tengan cuenta y membresía activas. La desactivación conserva sus datos históricos.
- La administración de la casa puede desactivar o reactivar una categoría desde
  **Categorías → Editar**. La eliminación definitiva requiere confirmación y solo
  está disponible cuando ningún gasto la referencia, incluidos los anulados.
  El borrado y el alta de gastos usan el mismo bloqueo por casa.
- Un integrante puede salir con saldo cero, sin gastos pendientes que le afecten y sin
  liquidaciones abiertas en las que participe. La casa debe conservar una persona administradora
  con membresía activa y cuenta habilitada.
- Cada propuesta admite el pago total o un abono personalizado. El servidor vuelve a
  calcular el máximo vigente y valida el importe en centavos. El saldo cambia por
  el importe confirmado y la siguiente propuesta refleja el saldo restante.
- Pueden coexistir varias liquidaciones. Cada reserva resta capacidad por pagar al
  deudor y por recibir al acreedor. Los saldos vigentes usan gastos aprobados y
  liquidaciones confirmadas. Los cambios de gastos aprobados se permiten mientras
  sigan cubriendo todas las reservas existentes.
- Solo quien paga puede reanudar, cambiar o cancelar su Checkout. El cambio requiere
  confirmar el cierre sin cobro de esa sesión y validar la capacidad otra vez.
  Una referencia OXXO vigente o una respuesta incierta de Stripe conservan su reserva.
- El webhook firmado consulta el resultado vigente en Stripe y evita confirmar
  un pago dos veces. **Consultar estado en Stripe** también puede conciliar un
  cobro confirmado directamente por Stripe. La URL de retorno solo muestra el estado local.
- JPEG, PNG, WebP y PDF admiten hasta 5 MB. Las descargas y miniaturas pasan por una
  vista que valida la membresía. Los tickets se guardan en `archivos_privados/`
  fuera de los medios públicos.
- La portada cachea solo el HTML anónimo sin mensajes, sesión ni CSRF durante un
  máximo de cinco minutos. Al confirmar cambios en las casas, la generación anterior
  del caché queda invalidada. Las pantallas privadas se calculan por solicitud.

## Modelo de datos

```mermaid
erDiagram
    USUARIO_PERSONALIZADO ||--o{ EMAIL_ADDRESS : verifica
    USUARIO_PERSONALIZADO }o--o{ GRUPO_DJANGO : pertenece
    GRUPO_DJANGO }o--o{ PERMISO_DJANGO : concede
    USUARIO_PERSONALIZADO ||--o{ MEMBRESIA : tiene
    ORGANIZACION ||--o{ MEMBRESIA : agrupa
    USUARIO_PERSONALIZADO ||--o{ INVITACION : envia
    ORGANIZACION ||--o{ INVITACION : emite
    ORGANIZACION ||--o{ CATEGORIA : define
    ORGANIZACION ||--o{ GASTO : registra
    CATEGORIA ||--o{ GASTO : clasifica
    MEMBRESIA ||--o{ GASTO : autoria
    MEMBRESIA ||--o{ GASTO : paga
    GASTO ||--o{ REPARTO : distribuye
    MEMBRESIA ||--o{ REPARTO : participa
    GASTO ||--o{ CAMBIO_ESTADO_GASTO : registra
    MEMBRESIA ||--o{ CAMBIO_ESTADO_GASTO : ejecuta
    ORGANIZACION ||--o{ LIQUIDACION : contabiliza
    MEMBRESIA ||--o{ LIQUIDACION : deudor
    MEMBRESIA ||--o{ LIQUIDACION : acreedor
    LIQUIDACION ||--o{ EVENTO_STRIPE : recibe
```

`Membresia` une usuario y organización y conserva el rol y la pertenencia histórica.
`Reparto` es la relación muchos a muchos entre gasto y participantes y guarda la
cuota asignada. Las restricciones de base de datos protegen unicidad y referencias.
Los servicios validan que las relaciones pertenezcan a la misma casa y que las cuotas
sumen el importe.

## Instalación local

Requiere Docker con Compose. Crea `.env` una sola vez a partir de
[.env.ejemplo](.env.ejemplo). Genera `SECRET_KEY` con
`python3 -c 'import secrets; print(secrets.token_urlsafe(50))'` y guárdala en ese
archivo. Si usas otro puerto, ajusta juntos `PUERTO` y `SPLITHOME_URL`.

```bash
cp -n .env.ejemplo .env
chmod 600 .env
# Edita .env antes de levantar Compose.
docker compose -p splithome up -d --build
docker compose -p splithome exec web python manage.py migrate
docker compose -p splithome exec web python manage.py createsuperuser
```

Abre http://127.0.0.1:8000/ o el puerto que elegiste. Con el SMTP vacío, los correos
locales aparecen en `docker compose -p splithome logs web`.

`seed_demo` agrega las casas para ensayar tarjeta y OXXO. Después,
`seed_roommates_demo` agrega Depa Laguna y Casa Magnolia. Ambos comandos ejecutados
nuevamente conservan los datos. Pasa `SPLITHOME_DEMO_PASSWORD` con al menos 12
caracteres por el entorno al ejecutarlos por primera vez. El procedimiento de entrada
sin eco está en la [guía de OCI](deploy/OCI.md#actualizar-una-instalación-existente-y-cargar-roomies).

Ejecuta `python manage.py actualizar_demo_depa304` después de cargar Roomies
para preparar el escenario principal. El comando conserva IDs, slugs,
contraseñas, invitaciones y liquidaciones existentes. Consulta la
[guía de demostración](deploy/DEMOSTRACION.md) para comprobar y aplicar las
identidades con `reconciliar_sofia_demo` y ensayar la exposición.


## Stripe

Usa las variables `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` y `SPLITHOME_URL`
del entorno correspondiente. La clave secreta debe ser de prueba. El webhook
`/stripe/webhook/` recibe eventos de Checkout usando el secreto del destino de Stripe
CLI en local o el del destino HTTPS en OCI. Consulta la
[guía de pruebas y recuperación de reservas](deploy/STRIPE.md).

En MXN, SplitHome acepta tarjeta de **$10.00 a $999,999.99** y OXXO de
**$10.00 a $10,000.00**. Las propuestas menores de $10.00 conservan el ajuste
de prueba con confirmación del acreedor. Los límites se validan sobre el abono,
así que una propuesta superior al máximo de OXXO se puede pagar por partes.
[Límites de tarjeta en Stripe](https://docs.stripe.com/currencies#minimum-and-maximum-charge-amounts)
· [Límites y resolución de OXXO](https://docs.stripe.com/payments/oxxo#payment-support).

La migración `gastos.0006_reservas_individuales` retira el índice único parcial
que limitaba las liquidaciones abiertas por casa. Conserva los registros y
referencias Stripe. El regreso a `0005` exige que ninguna casa tenga más de
una liquidación abierta. Consulta el
[procedimiento para actualizar y revertir en OCI](deploy/OCI.md#actualizar-liquidaciones-simultáneas).

Cada formulario incluye un UUID firmado que se convierte en el identificador de
la liquidación. Un reenvío del mismo formulario recupera esa operación aunque
ya haya terminado. Para iniciar otro abono del mismo importe, vuelve a abrir
**Liquidaciones** y usa la propuesta actualizada. La reserva y la validación de
capacidad se escriben bajo el bloqueo de la casa. Stripe responde fuera de ese
bloqueo y SplitHome vuelve a validar antes de aplicar el resultado.

## Pruebas

La suite incluye **206 pruebas** con PostgreSQL y una base de pruebas separada.
Cubre roles, permisos por objeto, aislamiento, repartos, estados, saldos, Webhook
simulado, archivos, filtros, exportación, caché e idempotencia concurrente. Los
presupuestos de consultas incluyen el panel, gastos, integrantes, saldos,
liquidaciones, categorías, exportación y listados de administración. **Mis casas**
usa cuatro consultas con membresías, incluida una carga por lotes de avatares.
El dashboard mantiene nueve y el listado de liquidaciones siete en los escenarios medidos. Las pruebas
automatizadas de Stripe no generan cargos.
Las regresiones de Checkout incluyen pagos parciales y completos, límites,
cancelaciones, cambios de método, reservas antiguas y confirmaciones concurrentes.
Las pruebas de plataforma también cubren CSRF, aislamiento, cierres concurrentes,
transferencia, protección de cuentas y webhooks tardíos en casas archivadas.
Las pruebas de categorías cubren permisos, aislamiento, CSRF, referencias
históricas y la carrera entre eliminación y alta de un gasto.

```bash
docker compose -p splithome exec web python manage.py check
docker compose -p splithome exec web python manage.py makemigrations --check --dry-run
docker compose -p splithome exec web python manage.py test
```

[GitHub Actions](https://github.com/soofigw/splithome/actions) levanta Compose,
aplica migraciones y ejecuta la suite en cada push y pull request.

## Producción, respaldo y revisión desplegada

El [procedimiento para OCI](deploy/OCI.md) cubre HTTPS, PostgreSQL, Redis, Gunicorn,
SMTP, `ADMINS`, healthcheck y respaldo diario. PostgreSQL y Redis quedan en la red
privada de Compose. Nginx reenvía al puerto local de Gunicorn. La política HSTS
se aplica al host de SplitHome y documenta los dos avisos de Django silenciados.

Construye desde un checkout limpio. La etiqueta OCI identifica el commit exacto
usado como contexto de construcción:

```bash
test -z "$(git status --porcelain)" || { echo "El checkout tiene cambios"; exit 1; }
revision="$(git rev-parse HEAD)"
docker buildx build --platform linux/amd64 --load -f Dockerfile.prod \
  --build-arg "VCS_REF=$revision" -t splithome-web:oci .
docker image inspect splithome-web:oci --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}'
```

Para verificar **el contenedor que está prestando servicio** en OCI, compara la
siguiente salida con el SHA de la ejecución verde en GitHub Actions:

```bash
cd /srv/splithome
web="$(sudo docker compose -p splithome -f compose.prod.yaml ps -q web)"
sudo docker inspect "$web" --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}'
```

Al actualizar, transfiere únicamente la imagen y recrea `web` con el mismo proyecto,
Compose y `.env`. Conserva la base y los volúmenes. El
[script de respaldo](deploy/respaldo.sh) guarda el dump y los tickets privados. Para
respaldarlos en un punto consistente, elige una ventana sin escrituras. Comprueba
la restauración en una base separada antes de restaurar datos en producción.
