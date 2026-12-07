# PuntoCero

Terminal punto de venta (POS) web móvil y PWA con **0% de comisión** diseñada para el comercio popular, micronegocios de barrio y emprendedores en transición a lo digital en México. Integra **CoDi® de Banxico** a través de la API de **Pey** (`https://api.pey.mx`), registro de efectivo incluso sin señal, **La Libretita** de fiados digitales, cobro por voz (*«Manos con Masa»*) y corte diario automático en horario de Ciudad de México.

Demo pública en producción: `https://puntocero-production.up.railway.app`

## Capacidades principales

- **Caja móvil de 1 mano:** teclado rápido (`+$10`, `+$50`, `+$100`) y captura de monto con validación en centavos.
- **Cobro por voz (*«Manos con Masa»*):** dictado en español de México (`es-MX` vía Web Speech API) que interpreta montos hablados y conceptos (ej. *«ciento veinticinco pesos con cincuenta centavos de tacos al pastor»*) sin ensuciar la pantalla.
- **QR CoDi real vía Pey (`POST /codi/qr`):** genera el QR dinámico de Banxico, cuenta regresiva de 10 minutos, botón **Girar QR 180° para el cliente** (mostrando también el monto derecho hacia el mostrador), enlace público `/pago/{token}`, envío directo por **WhatsApp (`wa.me`)** y guía rápida **«¿Cómo pagar con tu banco?»** (BBVA, Banco Azteca, Santander, Banorte, Banamex/HSBC/Scotiabank).
- **CoDi Push directo al celular (`POST /codi/pn`):** envía la solicitud de cobro a un celular de 10 dígitos, guarda el folio oficial de Banxico (`codiId`), incluye botón **Avisar por WhatsApp** directo al chat del cliente y rescate en 1 toque **«¿No le llegó? Cobrar con QR»** sin perder la venta.
- **La Libretita (fiado digital):** agenda cuentas pendientes por cliente y celular (mostrando solo los últimos 4 dígitos), permite cobrarlas con **CoDi Push**, **QR / WhatsApp** o **Efectivo**, y liquida automáticamente el adeudo al recibirse el webhook firmado de Pey.
- **Efectivo sin conexión (cola local + sync automático):** si el puesto se queda sin datos, las ventas en efectivo se guardan localmente por usuario con `request_id` idempotente, se muestran como `Pendiente sync` en **Corte** y se sincronizan automáticamente al volver la señal sin duplicarse.
- **Confirmación instantánea y Corte diario:** escucha SSE (`/api/charges/{id}/stream`) con respaldo por polling, confirmación visual en pantalla verde, vibración, anuncio hablado en `es-MX`, ahorro estimado en comisiones (vs. 4.06% de terminal bancaria tradicional) y resumen compartible por WhatsApp.

## Integración con la API de Pey (CoDi®)

| Flujo | Endpoint / Webhook de Pey | Uso en PuntoCero |
| --- | --- | --- |
| Alta bancaria del comercio | `POST /bank-account` · `GET /bank-account/{id}` | Registra la CLABE del comercio (guardando solo los últimos 4 dígitos) y consulta su activación CoDi. |
| Cobro con QR CoDi | `POST /codi/qr` | Genera el `qrString` dinámico con referencia numérica, concepto sanitizado ASCII y vigencia de 600 s. |
| Cobro Push a celular | `POST /codi/pn` | Envía notificación push CoDi a 10 dígitos y registra el folio Banxico (`codiId`) / `transactionId`. |
| Conciliación en tiempo real | `POST /api/webhooks/pey` (`bank.account.updated`, `codi.qr.payment_received`, `codi.pn.payment_received`) | Verifica firma criptográfica con **Standard Webhooks**, deduplica por `webhook-id`/`transactionId`, valida monto y cuenta receptora, liquida el cobro y cierra la cuenta en **La Libretita**. Los avisos no conciliables se auditan en `pey_webhook_rejections`. |

## Entrar y probar un cobro

1. Abre el mostrador en el navegador. Inicia sesión con tu cuenta (o crea una en **Crear cuenta** si tienes SMTP configurado).
2. En **Caja**, escribe un monto (o toca **🎙️ Dictar** para dictar monto y concepto por voz) y elige:
   - **Efectivo** para registrar una venta en mano (funciona incluso sin internet y sincroniza al reconectar).
   - **QR CoDi** (o **QR demo** en modo evaluación) para mostrar el QR, girarlo 180°, abrir la guía de bancos o compartirlo por WhatsApp.
   - **Cobrar a celular (Push)** para enviar una solicitud CoDi Push a 10 dígitos, con aviso por WhatsApp y respaldo 1-toque a QR.
   - **Fiar en Libretita** para enviar el monto directo a **La Libretita**.
3. En **Libretita**, anota cuentas fiadas y cóbralas con **CoDi Push**, **QR / WhatsApp** o **Efectivo**.
4. En **Corte**, consulta el total de ventas reales del día (horario CDMX), efectivo, CoDi (QR + Push), ahorro estimado en comisiones y pulsa **Enviar corte** para compartir el resumen.
5. En **Activar**, consulta o vincula la cuenta bancaria CLABE para cobros reales.

Un pago autorizado al final de la vigencia del QR o Push mantiene un margen de gracia de 2 minutos antes de mostrarse como no completado; si Pey notifica el pago incluso después, el webhook lo acredita igualmente en **Corte** para que ningún dinero recibido se pierda.

## Tablas y seguridad (RLS en Supabase Postgres)

| Tabla | Contenido | Acceso |
| --- | --- | --- |
| `profiles` | ID de Supabase Auth, nombre y fecha de alta. | RLS `auth.uid() = id`. |
| `transactions` | Propietario, importe en centavos, concepto, referencia, método (`CODI`, `CODI_PUSH`, `CASH`), `request_id`, folio Banxico, `customer_phone_last4`, `credit_tab_id`, estado y ahorro. | RLS `auth.uid() = user_id`. |
| `credit_tabs` | Cuentas fiadas de **La Libretita** (cliente, celular, concepto, monto, estado `OPEN`/`PAID`/`CANCELED`, último cobro). | Solo backend con validación estricta por propietario. |
| `bank_accounts` | Estado CoDi, titular, últimos 4 dígitos de CLABE, consentimiento e ID en Pey. | Solo backend. |
| `pey_payments` | Conciliación y deduplicación única por `transaction_id` y `webhook_id`. | Solo backend. |
| `pey_webhook_rejections` | Evidencia de webhooks firmados rechazados (monto o cuenta distinta) para revisión manual. | Solo backend. |

`anon` no tiene acceso a las tablas. Las sesiones usan cookies `HttpOnly`, `Secure` (`__Host-`), `SameSite=Lax`, cabeceras `CSP`, `HSTS`, `X-Frame-Options: DENY` y `Permissions-Policy: camera=(), microphone=(self), geolocation=(), payment=()`.

## Migraciones SQL en Supabase

Aplica las migraciones en orden en **Supabase → SQL Editor** antes de desplegar:

1. [20261119223456_initial_puntocero_auth_storage.sql](supabase/migrations/20261119223456_initial_puntocero_auth_storage.sql) — tablas iniciales, rol `puntocero_backend` y trigger de perfiles.
2. [20261121162846_mobile_checkout_codi_accounts.sql](supabase/migrations/20261121162846_mobile_checkout_codi_accounts.sql) — caja móvil, efectivo idempotente y `bank_accounts`.
3. [20261127120000_pey_webhook_rejections.sql](supabase/migrations/20261127120000_pey_webhook_rejections.sql) — auditoría de avisos firmados no conciliables.
4. [20261206190000_codi_push_and_libretita.sql](supabase/migrations/20261206190000_codi_push_and_libretita.sql) — soporte `CODI_PUSH` y tabla `credit_tabs` (**La Libretita**).
5. Ejecuta [supabase/check_rls.sql](supabase/check_rls.sql) para verificar RLS y privilegios (la prueba revierte sus datos). El endpoint `/salud` valida que todas las tablas y columnas existan antes de promover un despliegue.

## Configuración y ejecución local

Variables requeridas: `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `DATABASE_URL` (PostgreSQL con `psycopg` y CA de Supabase incluida en `supabase-ca.crt`), `PUBLIC_BASE_URL` y `AUTH_RECOVERY_SECRET`.

- **Modo piloto (1 comercio real + demás en demo):** `MOCK_PAYMENT=false`, `PEY_PLATFORM_ENABLED=false`, `PUNTOCERO_PILOT_OWNER_ID=<UUID>`, `PEY_API_KEY`, `PEY_WEBHOOK_SECRET`.
- **Modo plataforma multi-comercio:** `MOCK_PAYMENT=false`, `PEY_PLATFORM_ENABLED=true` (con `PUNTOCERO_PILOT_OWNER_ID` vacío).
- **MCP privado opcional (`/mcp`):** configura `PUNTOCERO_MCP_USER_ID` y `PUNTOCERO_MCP_TOKEN_SHA256` (Streamable HTTP con herramientas `estado_cuenta_codi`, `resumen_ventas_hoy` y `estado_venta`).

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app:create_app --factory --host 127.0.0.1 --port 8768 --env-file .env --no-access-log
~~~

En Railway se despliega con el `Dockerfile` (usuario no-root `puntocero`) y `/salud` como healthcheck.

## Pruebas automatizadas

~~~powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
~~~

Incluye **39 pruebas automatizadas**: API CoDi QR, CoDi Push, La Libretita, webhooks firmados y rechazos, autenticación Supabase, MCP privado, y 4 pruebas E2E en navegador Chrome móvil (360×780) con Playwright (QR vencido + pago tardío, La Libretita + Push, rescate Push → QR + enlace WhatsApp, efectivo sin señal → sincronización automática, dictado por voz, girar QR 180° y guía bancaria).

## Declaración de componentes de terceros (Hackatón México 2026 — Sección 9)

- **Librerías y plataformas de terceros:** Python 3.11, FastAPI, Uvicorn, SQLAlchemy, psycopg, Pydantic, httpx, `qrcode`, `standardwebhooks`, Tailwind CSS (compilado estáticamente), Web Speech API / SpeechSynthesis del navegador, Supabase (Auth y PostgreSQL), Railway (hosting Docker) y la API de **Pey** (`api.pey.mx`) para CoDi®.
- **Construido para PuntoCero en el hackatón:** toda la integración con la API de Pey (alta de cuentas bancarias, generación de QR CoDi, envío de CoDi Push, verificación HMAC Standard Webhooks, conciliación atómica e idempotente), el diseño de base de datos con RLS, la PWA móvil, **La Libretita**, la cola de efectivo offline con sincronización, el parser de voz en español (*«Manos con Masa»*), el modo Girar QR 180°, la guía bancaria, el endpoint MCP privado y la suite de 39 pruebas automatizadas.
