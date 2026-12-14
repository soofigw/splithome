# Stripe Checkout de prueba

En el Dashboard de Stripe selecciona un sandbox de tu propia cuenta y habilita tarjeta
y OXXO en sus métodos de pago. Usa una cuenta compatible con OXXO para Checkout en MXN.
No hay Stripe Connect ni transferencias a integrantes. La aplicación rechaza las
claves live y confirma únicamente cobros verificados directamente en el sandbox.
La comprobación se ejecuta con el webhook firmado o al consultar Checkout desde
la cuenta de la persona que paga.

## Probar con Stripe CLI desde el Mac

En una terminal:

```bash
brew install stripe/stripe-cli/stripe
stripe login
stripe listen --events checkout.session.completed,checkout.session.async_payment_succeeded,checkout.session.async_payment_failed,checkout.session.expired --forward-to http://127.0.0.1:8131/stripe/webhook/
```

Usa el sandbox correcto al iniciar sesión. Si tienes varios sandboxes, selecciona el
mismo proyecto en Stripe CLI y en el Dashboard. Deja abierto `stripe listen`. Coloca
en el `.env` local la clave secreta `sk_test_…` de ese sandbox y el `whsec_…` que
imprime esa sesión de CLI. El secreto del CLI es independiente del destino en OCI.

```dotenv
STRIPE_SECRET_KEY=<clave sk_test_ del sandbox>
STRIPE_WEBHOOK_SECRET=<whsec_ que imprime stripe listen>
SPLITHOME_URL=http://127.0.0.1:8131
```

```bash
docker compose -p splithome up -d --build web
docker compose -p splithome exec web python manage.py migrate
docker compose -p splithome exec web python manage.py test
```

Las pruebas de Django simulan las peticiones salientes a Stripe y verifican la firma
de los cuerpos con el SDK. Una ejecución de `stripe trigger` crea objetos de muestra
sin una reserva propia. Para probar el flujo completo, inicia Checkout desde SplitHome.

## Demostración con datos ficticios

1. Crea una casa aprobada con dos cuentas, una categoría y un gasto de $100 MXN.
   Registra a la persona administradora como pagadora y a la otra cuenta como único
   participante. Aprueba el gasto. Entra como deudor y abre **Liquidaciones**.
2. **Tarjeta rechazada.** Pulsa **Tarjeta** y escribe `4000 0000 0000 0002`, una fecha
   futura y un CVC ficticio. Stripe debe rechazar el intento. Regresa a SplitHome y
   verifica que el saldo sigue pendiente. El botón **Continuar o reintentar Checkout**
   abre la misma sesión mientras Stripe la mantenga abierta.
3. **Tarjeta aprobada.** En esa sesión usa `4242 4242 4242 4242`, fecha futura y CVC
   ficticio. En la terminal del CLI busca `checkout.session.completed` con HTTP 200.
   Consulta el historial y comprueba el abono y el correo de confirmación.
4. **OXXO pendiente.** Aprueba otro gasto de importe equivalente para generar una nueva
   deuda. Abre OXXO para un abono e introduce `pendiente@example.com` en el formulario de Stripe.
   Después de generar el cupón, vuelve a SplitHome. Comprueba el estado **Pendiente**
   y el saldo intacto. Comprueba que la propuesta disponible descontó el
   importe del cupón y abre otro abono con tarjeta dentro del límite restante.
   En el sandbox, un correo de prueba ordinario simula el pago
   después de unos tres minutos. Comprueba `checkout.session.async_payment_succeeded`
   y el saldo actualizado. Para simular falla, repite con
   `expire_immediately@example.com`. No lleves el cupón a una tienda.
5. Un importe inferior a $10 MXN usa un **ajuste de prueba** que solicita el deudor
   y confirma el acreedor en la aplicación. Tarjeta admite importes en el rango de
   $10.00 a $999,999.99 MXN y OXXO de $10.00 a $10,000.00 MXN, sujetos a la
   disponibilidad del sandbox y las restricciones del medio de pago.

## Recuperar una reserva

Tras una interrupción, usa **Continuar o reintentar Checkout**. Conserva la misma
liquidación y clave de idempotencia. Si se cerró la ventana de creación y no hay ID de
sesión vinculado, busca en el sandbox la sesión cuyo metadato `liquidacion` coincide
con el UUID local. También puedes revisar los registros de la API por la clave
`splithome-checkout-<UUID>`. Si encuentras la sesión, valida y vincula:

```bash
docker compose -p splithome exec web python manage.py recuperar_checkout UUID_DE_LIQUIDACION cs_test_ID
```

En OCI añade `-f compose.prod.yaml` al comando de Compose. Si la sesión ya terminó,
vuelve a consultarla en **Liquidaciones** o reenvía su evento firmado desde el
Dashboard al destino correspondiente. Para cancelar o cambiar un Checkout
abandonado, SplitHome consulta la sesión, solicita su expiración si sigue abierta y
vuelve a confirmar en Stripe si quedó cerrada sin cobro. Una reserva incierta
sigue ocupando su parte de la deuda y del saldo por recibir hasta verificar su resultado. Un cupón OXXO
emitido sigue pendiente aunque se cierre la página de Checkout. Su confirmación
puede consultarse en Stripe y el webhook de falla definitiva libera la reserva.
