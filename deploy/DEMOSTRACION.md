# Guía de demostración de SplitHome · Depa 304

Depa 304 conserva la ruta `/o/depa-laguna/` y el UUID de la casa original.
Casa Magnolia sirve para comparar roles y probar el aislamiento. Las casas Demo
Tarjeta y Demo OXXO conservan su historial. La guía parte de los datos
verificados localmente. Para grabar en el sitio publicado, el escenario debe
estar disponible allí y el webhook público del sandbox debe funcionar.

## Preparación

- En local usa [http://127.0.0.1:8131/](http://127.0.0.1:8131/) y abre
  `/cuentas/login/` en perfiles de navegador separados. Durante la grabación
  abre las mismas rutas en el dominio publicado. Mantén la barra de direcciones
  visible para mostrar HTTPS.
- Lleva un perfil para Sofía, otro para Valeria y otro para Diego. Usa uno aparte
  para Andrea, Camila y la cuenta de plataforma. Las ventanas de incógnito de
  un mismo perfil pueden compartir cookies.
- Usa los correos de la tabla. En producción, `soofigw@gmail.com` conserva la
  contraseña y verificación de la cuenta que aceptó la invitación. En local,
  donde el correo se asignó al perfil de ensayo, conserva la contraseña de
  ese perfil y completa la verificación normal de allauth si aún está
  pendiente. Si el backend local es de consola, el enlace aparece en los
  logs de `web`. Mantén las contraseñas y los enlaces de verificación fuera de cámara.
- Realiza la prueba de salida **antes** de abrir Checkout. Termina las pruebas
  que cambien saldos y anula los gastos creados para ensayar antes de grabar pagos.
  El comando preserva las modificaciones de una demostración anterior.
- Ensaya localmente los avisos de gastos y pagos con el backend de correo de
  consola cuando participen cuentas `gmail.test`. Usa un buzón real bajo tu
  control para la confirmación de correo y la invitación de Sofía.

| Cuenta | Depa 304 | Casa Magnolia |
|---|---|---|
| `soofigw@gmail.com` · Sofía Gutiérrez | Administradora | Sin acceso inicial. Se incorpora como miembro por invitación |
| `valeriamtz@gmail.test` · Valeria Martínez | Miembro, paga con tarjeta | Sin membresía |
| `diegosh@gmail.test` · Diego Ramírez | Miembro, paga con OXXO | Sin membresía |
| `andrealopez@gmail.test` · Andrea López | Miembro en cero | Sin membresía |
| `camilatg@gmail.test` · Camila Torres | Sin membresía | Administradora |
| `danielhr@gmail.test` · Daniel Herrera | Sin membresía | Miembro |
| `marianafl@gmail.test` · Mariana Flores | Sin membresía | Miembro |
| `sofiagtzh20@gmail.com` · Administración de plataforma | Sin membresía necesaria | Sin membresía necesaria |

Para administrar la plataforma, entra desde `/cuentas/login/` con
`sofiagtzh20@gmail.com`. El inicio de sesión habitual abre `/plataforma/`, y
el menú del panel incluye Django Admin. La cuenta `soofigw@gmail.com` usa
**Configuración** dentro de las casas donde tiene el rol de administradora.

### Demostración de aprobación y cierre

1. Con una cuenta normal registra una casa de práctica en `/casas/nueva/`.
   Quedará pendiente. En otra sesión, abre **Plataforma → Aprobar casas**,
   entra al detalle de la solicitud y usa **Aprobar** con un motivo. El estado
   pasa a Aprobada y aparece quién hizo el cambio en **Auditoría de la casa**.
2. Con la administradora de la casa de práctica, entra a **Configuración**.
   Muestra nombre, descripción, integrantes y transferencia. Indica el motivo
   y pulsa **Solicitar cierre**. Muestra el estado **Pendiente**. Puedes ensayar
   la cancelación con su motivo y presentar otra solicitud cuando corresponda.
3. Con la cuenta global, abre **Plataforma → Cierres**, elige la solicitud
   y usa **Aprobar cierre y archivar**. En la sesión de casa, abre el resumen y
   muestra el aviso de solo lectura. Si hay un checkout abierto, saldos no
   liquidados, gastos sin resolver o invitaciones vigentes, el cierre se bloquea.
4. Si quieres demostrar la eliminación física, usa otra casa de práctica
   con una sola membresía administrativa, sin invitaciones, categorías ni
   operaciones financieras. En el panel, escribe el slug exacto al usar
   **Eliminar casa vacía**. La resolución se conserva en **Cierres** al elegir
   **Todos**, aunque la URL original de la casa devuelva 404.

CasaTec puede servir para el recorrido de archivo si cumple las reglas de
cierre. Usa una casa de práctica para ensayar cambios antes de grabar.

### Reconciliar la cuenta de Sofía

Con Depa 304 y sus 37 gastos previamente cargados, corre esta comprobación
en la instalación que ya tiene la cuenta real verificada y separada del seed:

```bash
docker compose -p splithome exec -T web python manage.py reconciliar_sofia_demo \
  --correo-plataforma sofiagtzh20@gmail.com --correo-sofia soofigw@gmail.com --verificar
```

Adapta la invocación de Compose a cada instalación. Si la comprobación termina
correctamente, repite el comando sin `--verificar`. En el Mac, donde el correo
real ya se había asignado al perfil local del seed, la primera ejecución usa
también `--adoptar-local`. Esa opción retira el alias de ensayo y conserva la
verificación real tal como esté. El comando conserva la cuenta y membresía
real cuando ya existe y conserva las invitaciones aceptadas. Si detecta una
liquidación abierta, un reparto con ambas identidades o una liquidación entre
ellas, revierte la operación y reporta el conflicto.

Después, entra con `soofigw@gmail.com` y abre `/o/depa-laguna/integrantes/` y
`/o/depa-laguna/saldos/`. Debe aparecer una sola Sofía. En `/admin/` usa la
cuenta distinta `sofiagtzh20@gmail.com` con su nombre de usuario Django.

## 1. Bienvenida, organizaciones, correo y aislamiento

1. Abre `/`. Explica el problema en 30 segundos. Una persona adelanta dinero
   para renta o compras y la casa necesita saber cuánto corresponde a cada quien.
2. Con **Sofía**, abre `/casas/` y entra a **Depa 304**. En el selector solo
   debe aparecer la tarjeta de Depa 304 con su rol, saldo e integrantes, junto
   con la tarjeta de registro. Abrir `/o/casa-magnolia/` en ese perfil devuelve
   **404** antes de aceptar la invitación.
3. Con **Camila**, que solo pertenece a Magnolia, abre el gasto de pizza de
   Depa 304 en
   `/o/depa-laguna/gastos/4ff8167e-2101-5cc3-a9a3-25a31897190d/`.
   El resultado esperado es **404**. Obtén otro 404 en la descarga privada
   `/o/depa-laguna/gastos/4ff8167e-2101-5cc3-a9a3-25a31897190d/ticket/`
   desde ese perfil.
4. Para el ensayo con un buzón real, confirma primero `soofigw@gmail.com`
   mediante allauth. En el perfil de **Camila**, abre `/o/casa-magnolia/invitar/`,
   escribe `soofigw@gmail.com`, selecciona **Miembro** y pulsa **Enviar invitación**.
   Abre el enlace `/invitaciones/<token>/` desde el correo en el perfil de
   **Sofía**, inicia sesión y pulsa **Aceptar invitación**. En `/casas/` deben
   aparecer ambas casas. El enlace vuelve a mostrarse como utilizado si se abre
   otra vez. Para repetir, Sofía puede salir desde `/o/casa-magnolia/salir/`
   mientras cumpla las reglas de salida y Camila puede generar una invitación nueva.
5. Con **Sofía**, abre `/o/casa-magnolia/integrantes/` para mostrar su rol de
   miembro. Luego abre directamente `/o/casa-magnolia/categorias/`. Debe
   devolver **403**. En `/o/depa-laguna/categorias/`, su acceso como
   administradora se conserva. En Magnolia, Camila sí tiene acceso a categorías.
6. Si el profesor pide ver aprobación de casas, una cuenta autenticada puede
   abrir **Registrar otra casa** desde **Mis casas**. La nueva casa queda
   pendiente. En otro perfil, la cuenta de plataforma abre **Aprobar casas**
   y ejecuta **Aprobar organizaciones seleccionadas** en Django admin.

## 2. Gastos, repartos y tickets

| Gasto | Ruta de detalle | Qué mostrar |
|---|---|---|
| Pizza del viernes · $680.00 | `/o/depa-laguna/gastos/4ff8167e-2101-5cc3-a9a3-25a31897190d/` | Partes iguales, cuatro cuotas de $170.00. Valeria pagó. Muestra la miniatura, conceptos y sello sin validez fiscal. |
| Internet de diciembre · $550.00 | `/o/depa-laguna/gastos/3aff1ca5-5ddf-5473-86af-3b3b7dff1a7b/` | 25 %, 25 %, 20 % y 30 %. Muestra que las cuotas suman $550.00. |
| Gas LP de diciembre · $650.00 | `/o/depa-laguna/gastos/c931e2fd-fc80-537b-9b21-48c63b9b6d5c/` | Montos exactos de $150.00, $150.00, $150.00 y $200.00. |
| Reparación de la fuga bajo la tarja · $1,148.40 | `/o/depa-laguna/gastos/9bd2b483-36d4-5bed-be2b-d6e43c78b1d0/` | Reparto entre tres personas. Sofía pagó. El recibo separa materiales y visita. |
| Adaptador para la cocina | `/o/depa-laguna/gastos/10054602-bece-5c62-8f91-9265fef46250/` | **Devuelto** con motivo e historial. |
| Juego de vasos para el depa | `/o/depa-laguna/gastos/58cfcc42-85af-5501-83d3-60dd1f8dbdfe/` | **En revisión**. |
| Extensión duplicada | `/o/depa-laguna/gastos/f387a779-7391-562e-a38a-ad7f32b933d3/` | **Anulado**. Su historial permanece visible. |
| Taquetes para la repisa del pasillo · $86.50 | `/o/depa-laguna/gastos/170fe834-b489-573f-82a8-0083162ca5c4/` | **Borrador** de Valeria para ensayar validaciones y transiciones. |

Para mostrar la **subida de un archivo**, abre
`/o/depa-laguna/gastos/nuevo/` y elige un JPEG, PNG, WebP o PDF válido.
Completa categoría, fecha, importe, pagador, modalidad y participantes. Pulsa
**Guardar gasto** y muestra el ticket en el detalle. Déjalo como borrador o
anúlalo antes del pago de demostración. Para mostrar un archivo rechazado,
intenta enviar un formato distinto antes de guardar un gasto válido.

Para ensayar la administración de categorías, entra como administradora en una
casa de práctica. Crea una categoría sin gastos, abre **Editar** y selecciona
**Eliminar categoría → Confirmar eliminación**. En una categoría con gastos, la
edición explica el bloqueo. Desmarca **Disponible para nuevos gastos** para
desactivarla y vuelve a marcarlo para reactivarla. El detalle, los repartos y
los comprobantes de los gastos existentes se conservan.

### Ensayo guiado con el borrador de Valeria

1. Con Valeria, abre **Taquetes para la repisa del pasillo** y pulsa
   **Editar gasto**. Incluye a Sofía, Valeria y Diego, con Andrea fuera del
   reparto. Selecciona **Porcentajes** y escribe 40, 35 y 24. **Guardar gasto**
   debe rechazar el 99 %. Después selecciona **Montos exactos** e introduce
   40.00, 30.00 y 16.49. Debe rechazar el centavo faltante.
2. Selecciona **Partes iguales**, guarda y abre el detalle. Las cuotas deben
   ser **$28.84, $28.83 y $28.83**, sin importar a quién se asigne el centavo
   extra. El saldo de la casa sigue igual mientras el gasto esté en borrador.
3. Pulsa **Enviar a revisión**. Como miembro no tienes **Aprobar**. En el
   perfil de Sofía abre el mismo detalle y pulsa **Aprobar**. El historial
   identifica a Valeria como autora del envío y a Sofía como aprobadora.
   Para mostrar **Devuelto**, usa el adaptador ya devuelto. Si quieres
   devolver un gasto en vivo y mostrar el aviso, usa un gasto de una cuenta
   con buzón controlado, ya que el sistema envía ese aviso al autor.
4. Como Sofía pulsa **Editar gasto** en el gasto aprobado. Mantén **$86.50**
   y deja solo a Sofía y Valeria como participantes. Escribe como motivo
   «Diego no usará la repisa» y guarda. Consulta **Saldos** para ver el recálculo.
5. Vuelve al detalle, escribe «Compra de ensayo» como motivo y pulsa **Anular**.
   El saldo recupera sus importes iniciales. Muestra los cambios de estado y
   la corrección en **Historial**. Tras el ensayo, usa otro borrador si
   necesitas repetir el recorrido. El comando conserva el gasto anulado.

## 3. Dashboard, búsqueda, paginación y CSV

- Abre `/o/depa-laguna/?anio=2026`. Muestra los tres meses de la gráfica.
  Los importes aprobados del escenario intacto son **$11,584.30 en octubre**,
  **$14,691.13 en noviembre** y **$15,273.85 en diciembre**. El desglose
  distingue **Pagó** de **Le corresponde**. Los saldos se calculan sobre
  toda la actividad y las liquidaciones confirmadas.
- Abre `/o/depa-laguna/gastos/?q=reparacion` para encontrar **Reparación de la fuga bajo la tarja**.
  Para combinar filtros, usa **Estado**, **Pagador** y **Fechas** en el listado.
- Para probar paginación con filtros intactos, usa
  `/o/depa-laguna/gastos/?q=&categoria=&estado=&pagador=&desde=2026-12-01&hasta=2026-12-31`.
  Diciembre tiene más de 12 gastos. Pulsa **Siguiente** y comprueba que la
  página 2 conserva el rango. La categoría o el estado pueden reducir los
  resultados a una sola página.
- En `/o/depa-laguna/?anio=2026&mes=12` pulsa **Exportar CSV**. La ruta
  directa es `/o/depa-laguna/gastos/exportar/?anio=2026&mes=12`. Abre el
  archivo en una hoja de cálculo. Busca fecha, descripción, categoría, pagador,
  importe, estado y modalidad. El CSV contiene todos los estados de ese periodo.
  Para conciliar con el indicador del panel, suma únicamente **Aprobado**.

## 4. Salida, propuestas y pagos en la misma casa

Ve a `/o/depa-laguna/saldos/` y
`/o/depa-laguna/liquidaciones/`. En el escenario intacto, a Sofía le deben
**$5,729.57 MXN**, Valeria debe **$4,859.62**, Diego debe **$869.95** y Andrea
está en cero. Con tres integrantes con saldo pendiente, bastan dos pagos.
El ajuste manual histórico cancelado conserva el estado Fallida y no abona.

1. **Salida con deuda.** Con Valeria abre `/o/depa-laguna/salir/` y pulsa
   **Confirmar salida** antes de abrir Checkout. Debe mostrar que primero
   tiene que liquidar su saldo.
2. **Salida con saldo cero.** Con Andrea abre la misma ruta y pulsa
   **Confirmar salida**. Debe volver a **Mis casas** y perder acceso a
   Depa 304. La renta y el historial todavía conservan su participación.
3. **Tarjeta rechazada.** Con Valeria, en **Liquidaciones**, elige
   **Tarjeta** en su propuesta de **$4,859.62**. En Stripe Test Mode usa
   `4000 0000 0000 0002`, una fecha futura y CVC ficticio. El saldo no cambia.
4. **OXXO pendiente.** Con el Checkout de Valeria aún abierto, entra con Diego
   en **Liquidaciones** de la misma casa y pulsa **OXXO** en su propuesta.
   En el sandbox usa `pendiente@example.com` para generar y descargar el
   cupón. Al volver a SplitHome, muestra **Pendiente**, la deuda intacta y el
   importe reservado.
   No uses el cupón en una tienda.
5. **Tarjeta aprobada.** Con la referencia OXXO pendiente, vuelve a SplitHome
   con Valeria y pulsa **Continuar o reintentar Checkout**. En la misma sesión
   usa `4242 4242 4242 4242` con fecha futura y CVC ficticio. En el historial
   debe aparecer **Confirmada** después de `checkout.session.completed`. Al
   actualizar **Saldos**, Valeria queda en cero y la reserva de Diego sigue abierta
   hasta que Stripe confirme su resultado.
6. **OXXO confirmado.** El sandbox normalmente simula el pago en unos minutos.
   Después de `checkout.session.async_payment_succeeded`, actualiza el
   historial y muestra que Sofía, Valeria y Diego están en cero. Verifica los
   eventos en Stripe CLI en local o en el destino público del sandbox cuando
   hagas la revisión de OCI.

### Ensayo de abonos, cambios y cancelación

Usa un escenario aislado con una deuda de al menos $40 MXN y el sandbox de Stripe.
Si quieres conservar el recorrido anterior intacto, practica en una casa local
de ensayo.

1. **Abono.** Desde la cuenta deudora abre **Liquidaciones**. En su propuesta,
   pulsa **25 %**, **50 %**, **75 %** o **100 %**, o escribe un importe con hasta
   dos decimales. Contrasta la deuda total y el saldo restante estimado. Prueba
   un importe mayor a la propuesta o inferior a $10.00 MXN y comprueba que se
   rechaza. Con un abono válido elige **Tarjeta**, confirma en el sandbox y
   verifica que el historial registra solo el abono y aparece una nueva propuesta.
2. **Cambio de método e importe.** Abre el Checkout de tarjeta para el saldo
   restante, vuelve a SplitHome sin pagar y abre **Cambiar importe o método de pago**.
   Selecciona **OXXO** e indica un importe válido entre $10.00 y $10,000.00 MXN.
   Pulsa **Cerrar Checkout anterior y abrir otro**. El Checkout nuevo debe
   mostrar el importe elegido. El anterior debe quedar **Cancelada** o
   **Expirada** en el historial y su enlace dejará de aceptar pagos. Antes de
   generar un cupón, puedes repetir la operación de OXXO a tarjeta.
3. **Cancelación.** Vuelve de un Checkout abierto sin pagar y pulsa **Cancelar
   liquidación → Confirmar cancelación**. Tras verificarse en Stripe, debe
   desaparecer la reserva y reaparecer la propuesta. El saldo no cambia.
4. **Referencia vigente y pagos simultáneos.** Genera un cupón OXXO por una
   parte de la deuda. El panel muestra **Pendiente**, permite **Consultar
   estado en Stripe** y resta el cupón de **Disponible para nuevos pagos**.
   Abre un abono con tarjeta desde la propuesta actualizada. Si el receptor
   todavía tiene capacidad de cobro, otra persona también puede abonar.

Los saldos y los pagos confirmados se conservan. Para repetir el video después
de pagar ambos, registra gastos nuevos en la casa o usa una base local separada
de ensayo. Volver a ejecutar la actualización no cancela pagos ni recrea deudas.

## 5. Video de 8 minutos y exposición

| Tiempo | En pantalla |
|---|---|
| 0:00–0:30 | Problema y alcance individual. |
| 0:30–1:30 | Correo real, invitación aceptada y 404 con Camila. |
| 1:30–4:00 | Repartos, validaciones, flujo con historial, corrección, anulación y salida. |
| 4:00–4:40 | Sofía con dos roles, selector y 403 en Magnolia. |
| 4:40–6:10 | Checkout público de tarjeta y confirmación por el webhook. Deja la comprobación del cupón OXXO preparada para la sesión si excede el tiempo. |
| 6:10–7:20 | Ticket y miniatura, búsqueda, panel y CSV. |
| 7:20–8:00 | Modelos en Django admin y salida de `check --deploy`. |

Para la sesión individual, prepara el diagrama del [README](../README.md#modelo-de-datos)
y los archivos `gastos/repartos.py`, `gastos/servicios.py`,
`organizaciones/mixins.py`, `gastos/dashboard.py` y `gastos/liquidaciones.py`.
Practica explicar por qué se guardan centavos enteros, cómo se distingue un 403
de un 404 y qué impide el pago doble. Ten a mano el resultado de GitHub Actions
y la evidencia de restauración. El video no necesita mostrar la ejecución de
pruebas. Entrega el repositorio privado con acceso del profesor, el sitio
publicado y el enlace de YouTube no listado.
