<p align="center">
  <a href="https://puntocero-production.up.railway.app">
    <img src="docs/images/hero-puntocero.png" alt="PuntoCero — Cobra con CoDi® en segundos con 0% de comisión" width="100%" />
  </a>
</p>

<p align="center">
  <a href="https://puntocero-production.up.railway.app"><img src="https://img.shields.io/badge/Demo_en_vivo-puntocero--production.up.railway.app-122b24?style=for-the-badge&logo=railway&logoColor=d5f482" alt="Demo en vivo" /></a>
  <img src="https://img.shields.io/badge/Comisi%C3%B3n-0%25_CoDi%C2%AE-d5f482?style=for-the-badge&labelColor=122b24" alt="0% comisión" />
  <img src="https://img.shields.io/badge/API-Pey_CoDi%C2%AE_Banxico-122b24?style=for-the-badge" alt="API Pey CoDi Banxico" />
  <img src="https://img.shields.io/badge/Plataformas-Android_APK_%C2%B7_iPhone_%C2%B7_PWA-122b24?style=for-the-badge" alt="Android iPhone PWA" />
  <img src="https://img.shields.io/badge/Pruebas-43%2F43_OK_(%2B_E2E_M%C3%B3vil)-2f6f3e?style=for-the-badge" alt="43/43 Pruebas OK" />
</p>

<p align="center">
  <a href="#-qu%C3%A9-es-puntocero">¿Qué es?</a> ·
  <a href="#-c%C3%B3mo-funciona">Cómo funciona</a> ·
  <a href="#-pantallas-reales-de-la-app">Pantallas reales</a> ·
  <a href="#-android-iphone-y-web">Android &amp; iPhone</a> ·
  <a href="#-integraci%C3%B3n-real-con-la-api-de-pey">API de Pey</a> ·
  <a href="#-gu%C3%ADa-t%C3%A9cnica-y-seguridad">Guía técnica</a>
</p>

---

## 💡 ¿Qué es PuntoCero?

**PuntoCero** convierte cualquier celular en una **caja de cobro digital con 0% de comisión**, pensada para el ritmo real del comercio popular en México: taquerías, verdulerías, tienditas, cafeterías y puestos de mercado.

En lugar de pagar **~4% por cada venta** a una terminal bancaria o perder clientes que no traen efectivo, el vendedor cobra con **CoDi® de Banxico (vía API de Pey)** y recibe el **100% de su dinero al instante en su banco** — incluso con las manos ocupadas o en zonas con señal inestable.

| Comparativa rápida | Terminal bancaria tradicional | **PuntoCero + CoDi® (Pey)** |
| :--- | :--- | :--- |
| 💸 **Comisión por cada $10,000 MXN vendidos** | ~$406 MXN perdidos (~4.06%) | **$0 MXN (te quedas con los $10,000)** |
| ⏱️ **Cuándo cae el dinero a tu cuenta** | 24 a 48 horas hábiles | **En segundos, directo a tu banco** |
| 📲 **Hardware extra necesario** | Lector Bluetooth + cargador | **Ninguno (solo tu celular)** |
| 🎙️ **Cobrar con las manos ocupadas** | No | **Sí — dictado por voz en español** |
| 📒 **Control de fiados del barrio** | Cuaderno de papel | **La Libretita digital con cobro en 1 toque** |
| 📶 **Si se va la señal en el puesto** | Se detiene la caja | **Guarda efectivo sin señal y sincroniza solo** |

---

## ⚡ Cómo funciona

<p align="center">
  <img src="docs/images/flujo-3-pasos.png" alt="Cómo funciona PuntoCero en 3 pasos simples" width="100%" />
</p>

---

## 📱 Pantallas reales de la app

> Capturas directas de PuntoCero corriendo en vista móvil (`390×800`).

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/images/screen-caja.png" alt="Caja móvil y dictado por voz Manos con Masa" width="290" /><br />
      <strong>1. Caja rápida + Voz «Manos con Masa»</strong><br />
      <sub>Di <em>«ciento veinticinco pesos con cincuenta centavos de tacos al pastor»</em> o usa <code>+$10</code>, <code>+$50</code>, <code>+$100</code> con una mano.</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/images/screen-qr.png" alt="QR CoDi dinámico con Girar 180 grados y guía por banco" width="290" /><br />
      <strong>2. QR CoDi + Girar 180° + WhatsApp</strong><br />
      <sub>Voltea el QR y el monto hacia el cliente, comparte enlace por WhatsApp o abre la guía rápida de su banco.</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="docs/images/screen-libretita.png" alt="La Libretita de fiados digitales con CoDi Push" width="290" /><br />
      <strong>3. La Libretita (fiado digital)</strong><br />
      <sub>Anota clientes de confianza y cobra en 1 toque por <strong>CoDi Push</strong>, <strong>QR / WhatsApp</strong> o <strong>Efectivo</strong>. Se liquida solo al pagarse.</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/images/screen-corte.png" alt="Corte del día con ahorro en comisiones y ventas offline pendientes" width="290" /><br />
      <strong>4. Corte del día + Modo sin señal</strong><br />
      <sub>Suma efectivo, CoDi y tu <strong>ahorro real en comisiones</strong>. Si se fue la red, guarda en local (<code>Pendiente sync</code>) y sincroniza al reconectar.</sub>
    </td>
  </tr>
</table>

### ✨ Detalles hechos para la calle
- **Rescate 1-toque en CoDi Push:** si al cliente no le salta la alerta de su banco, el vendedor puede **Avisar por WhatsApp** (directo a su chat con los pasos de su banco) o pulsar **«¿No le llegó? Cobrar con QR»** sin perder la venta.
- **Guía rápida por banco integrada:** pasos cortos para **BBVA, Banco Azteca, Santander, Banorte, Banamex, HSBC y Scotiabank**, tanto en la caja como en la página pública `/pago/{token}`.
- **Confirmación que se oye y se siente:** cuando entra el pago, la pantalla cambia a verde, el celular vibra y anuncia en voz alta *«¡Cobro recibido!»*.
- **Nunca se pierde un pago tardío:** aunque el cliente autorice en el último segundo de vigencia, el webhook de Pey acredita el dinero en **Corte** automáticamente.

---

## 📲 Android, iPhone y Web

| Plataforma | Cómo se usa | Qué incluye |
| :--- | :--- | :--- |
| 🤖 **Android (`.apk`)** | Instala `PuntoCero.apk` (`348 KB`, Android 7.0+) | App nativa **Trusted Web Activity (`mx.puntocero.app`)** verificada con `/.well-known/assetlinks.json`: abre **sin barra de navegador**, con splash `#122b24`, íconos adaptativos, micrófono y vibración. Código en [`android/`](android/). |
| 🍎 **iPhone (iOS)** | Abre en **Safari** → *Compartir (↑)* → **Agregar a inicio** | Pantalla completa sin barra de Safari, ícono 180×180, splash, respeto a **Notch / Dynamic Island** y Universal Links (`/.well-known/apple-app-site-association`). Además incluye proyecto nativo **SwiftUI** en [`ios/`](ios/) + CI [`macos-15`](.github/workflows/ios-build.yml) listo para TestFlight / App Store. |
| 🌐 **Web / PWA** | [`puntocero-production.up.railway.app`](https://puntocero-production.up.railway.app) | Funciona en cualquier celular o computadora, con Service Worker (`v7`) y cola offline de efectivo. |

---

## 🔌 Integración real con la API de Pey

PuntoCero usa la API de producción de **[Pey](https://docs.pey.mx)** (`https://api.pey.mx`) y ha sido probado con transferencias CoDi reales hacia **Banco Azteca Guardadito**:

```mermaid
flowchart LR
    V["📱 Comerciante<br/>(Android · iPhone · Web)"] -->|"1. Dicta o marca monto"| API["⚡ FastAPI<br/>(Railway + Docker)"]
    API -->|"2. POST /codi/qr · /codi/pn<br/>POST /bank-account"| PEY["🏦 API de Pey<br/>(api.pey.mx)"]
    PEY -->|"3. Solicitud CoDi®"| BANXICO["🇲🇽 Banxico / Banco<br/>del cliente"]
    BANXICO -->|"4. Cliente autoriza<br/>(0% comisión)"| PEY
    PEY -->|"5. Webhook HMAC<br/>Standard Webhooks"| API
    API -->|"6. Conciliación atómica<br/>+ RLS"| DB[("🗄️ Supabase<br/>PostgreSQL")]
    API -.->|"7. SSE tiempo real<br/>Verde + Voz + Corte"| V
```

| Flujo | Endpoint / Evento de Pey | Qué hace PuntoCero |
| :--- | :--- | :--- |
| **Alta de cuenta bancaria** | `POST /bank-account` · `GET /bank-account/{id}` | Registra la CLABE del comercio en Pey y guarda solo los últimos 4 dígitos. |
| **Cobro con QR CoDi** | `POST /codi/qr` | Genera QR dinámico de 600 s con referencia numérica y concepto sanitizado ASCII. |
| **Cobro Push a celular** | `POST /codi/pn` | Envía solicitud CoDi al celular de 10 dígitos y registra el folio oficial Banxico (`codiId`). |
| **Confirmación en vivo** | `POST /api/webhooks/pey`<br/>`bank.account.updated`<br/>`codi.qr.payment_received`<br/>`codi.pn.payment_received` | Valida firma criptográfica (**Standard Webhooks**), deduplica por `webhook-id` y `transactionId`, verifica monto y cuenta receptora, liquida el cobro y cierra el fiado en **La Libretita**. Los avisos no conciliables se guardan en `pey_webhook_rejections`. |

---

## 🛠️ Guía técnica y seguridad

<details>
<summary><strong>🗄️ Base de datos (6 tablas con RLS) y migraciones en Supabase</strong></summary>

| Tabla | Propósito | Acceso |
| :--- | :--- | :--- |
| `profiles` | Perfil del comercio vinculado a Supabase Auth | RLS `auth.uid() = id` |
| `transactions` | Cobros (`CODI`, `CODI_PUSH`, `CASH`), `request_id` idempotente, folio `codiId`, últimos 4 del celular, `credit_tab_id` y ahorro | RLS `auth.uid() = user_id` |
| `credit_tabs` | **La Libretita** (cliente, celular, monto, estado `OPEN` / `PAID` / `CANCELED`) | Solo backend por propietario |
| `bank_accounts` | Estado CoDi, titular, últimos 4 de CLABE e ID de cuenta en Pey | Solo backend |
| `pey_payments` | Conciliación y deduplicación única por `transaction_id` y `webhook_id` | Solo backend |
| `pey_webhook_rejections` | Auditoría de webhooks firmados que no coincidieron con un cobro | Solo backend |

**Seguridad aplicada:** cookies de sesión `HttpOnly` + `Secure` (`__Host-`) + `SameSite=Lax`, cabeceras `CSP`, `HSTS`, `X-Frame-Options: DENY`, `Permissions-Policy: camera=(), microphone=(self), geolocation=(), payment=()`, conexión PostgreSQL con verificación `verify-full` usando `supabase-ca.crt`, contenedor Docker con usuario no-root (`puntocero`) y validación en `/salud`.

**Migraciones SQL en orden ([`supabase/migrations/`](supabase/migrations/)):**
1. `20261119223456_initial_puntocero_auth_storage.sql`
2. `20261121162846_mobile_checkout_codi_accounts.sql`
3. `20261127120000_pey_webhook_rejections.sql`
4. `20261206190000_codi_push_and_libretita.sql`
5. Verificación automática de privilegios y RLS con [`supabase/check_rls.sql`](supabase/check_rls.sql).

</details>

<details>
<summary><strong>💻 Ejecución local, despliegue en Railway y MCP privado</strong></summary>

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app:create_app --factory --host 127.0.0.1 --port 8768 --env-file .env --no-access-log
```

**Variables principales:** `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `DATABASE_URL`, `PUBLIC_BASE_URL`, `AUTH_RECOVERY_SECRET`.  
- **Modo piloto (1 comercio real + demás en demo):** `MOCK_PAYMENT=false`, `PEY_PLATFORM_ENABLED=false`, `PUNTOCERO_PILOT_OWNER_ID=<UUID>`, `PEY_API_KEY`, `PEY_WEBHOOK_SECRET`.
- **Modo plataforma multi-comercio:** `MOCK_PAYMENT=false`, `PEY_PLATFORM_ENABLED=true`.
- **Android / iOS Links:** `ANDROID_PACKAGE_NAME`, `ANDROID_SHA256_FINGERPRINTS`, `IOS_BUNDLE_ID`, `APPLE_TEAM_ID`.
- **MCP privado opcional (`/mcp`):** configura `PUNTOCERO_MCP_USER_ID` y `PUNTOCERO_MCP_TOKEN_SHA256` para consultar `estado_cuenta_codi`, `resumen_ventas_hoy` y `estado_venta` vía Streamable HTTP.

</details>

<details>
<summary><strong>🧪 Suite de 43 pruebas automatizadas (+ E2E en navegador móvil)</strong></summary>

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Cobertura completa:
- **API y Webhooks:** `POST /bank-account`, `POST /codi/qr`, `POST /codi/pn`, conciliación `codi.qr.payment_received` y `codi.pn.payment_received`, rechazos auditados, idempotencia de efectivo y QR, sanitización de conceptos, aislamiento multi-usuario y redacción de PII en logs.
- **Auth y MCP:** cookies `HttpOnly`, rate limiting, recuperación de contraseña, Google OAuth PKCE y servidor `/mcp`.
- **Playwright E2E móvil (Chrome 360×780 y Safari iPhone 390×844):** QR vencido con pago tardío, **La Libretita** + Push, rescate Push → QR + WhatsApp `wa.me/52...`, **efectivo offline → reconexión → sincronización sin duplicados**, dictado por voz en español, **Girar QR 180°**, guía de bancos y banner instalable en iOS.

</details>

<details>
<summary><strong>📜 Declaración de componentes de terceros (Hackatón México 2026 — Sección 9)</strong></summary>

- **Librerías y plataformas de terceros:** Python 3.11, FastAPI, Uvicorn, SQLAlchemy, `psycopg`, Pydantic, `httpx`, `qrcode`, `standardwebhooks`, Tailwind CSS, Web Speech API / SpeechSynthesis, Android Browser Helper (`2.8.0`), SwiftUI / WebKit, Supabase (Auth y PostgreSQL), Railway y la API oficial de **Pey** (`api.pey.mx`).
- **Construido originalmente para PuntoCero en el hackatón:** toda la integración con CoDi® vía API de Pey (alta bancaria, QR CoDi, CoDi Push con folio `codiId`, verificación HMAC Standard Webhooks, conciliación atómica e idempotente y auditoría de rechazos), el esquema PostgreSQL con RLS, la PWA móvil, **La Libretita**, la cola offline de efectivo con sincronización, el parser de cobro por voz (*«Manos con Masa»*), **Girar QR 180°**, la guía bancaria, el rescate Push → WhatsApp/QR, las apps empaquetadas de Android (`android/`) e iOS (`ios/`), el endpoint MCP privado y las 43 pruebas automatizadas.

</details>

---

<p align="center">
  Hecho en México para el comercio popular · <strong>PuntoCero · 0% de comisión con CoDi®</strong>
</p>
