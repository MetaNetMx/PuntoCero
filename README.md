# PuntoCero

Caja web para celular con registro de efectivo, cobros CoDi y un perfil por comercio. Las transacciones y el corte diario se guardan en Supabase Postgres. El corte usa el horario de Ciudad de México. Se puede agregar al inicio desde el navegador como PWA. La caja y el alta usan la API de PuntoCero, que también puede aprovechar una futura app móvil.

## Entrar y probar un cobro

1. Abre el mostrador en el navegador. En **Crear cuenta**, escribe tu nombre, tu correo y una contraseña nueva para PuntoCero. Para limitar el registro a ciertos dominios, configura `ALLOWED_EMAIL_DOMAINS` (por ejemplo `gmail.com,miempresa.mx`); vacío acepta cualquier correo.
2. Confirma el correo en el mismo navegador donde te registraste. Si el correo se solicita desde localhost, abre también el enlace en la misma computadora. En una instalación nueva, configura primero el remitente SMTP y la URL de confirmación que se describen abajo.
3. Inicia sesión, escribe un monto y toca **Efectivo** para registrar una venta ya cobrada en mano. Para probar CoDi con `MOCK_PAYMENT=true`, toca **Cobrar con QR**. La confirmación de demo aparece por separado en **Corte** y no mueve dinero.
4. En **Activar cobros** consulta el estado de la cuenta vinculada. Usa datos ficticios si estás probando el alta en modo demo.
5. Pulsa **Cerrar sesión**. El corte se vuelve a cargar desde Supabase la próxima vez que entres. Otra cuenta tiene su propio corte.

Mientras un QR está pendiente, la caja muestra cuánto falta para que venza, permite **Enviar cobro por WhatsApp** y **Cancelar este cobro** si el cliente decide pagar de otra forma. Si cierras el detalle y el pago llega, la confirmación se vuelve a abrir sola, el celular vibra y se anuncia en voz. Un pago autorizado al final de la vigencia del QR se sigue esperando dos minutos antes de marcar el cobro como no completado, y si Pey lo notifica aún después, el cobro pasa a pagado igual. En **Corte**, **Enviar corte** comparte el resumen del día.

Si olvidaste tu contraseña, pulsa **¿Olvidaste tu contraseña?** y abre el enlace del correo para crear una nueva. **Continuar con Google** muestra el selector de cuentas cuando el proveedor está habilitado. Elige el correo de tu cuenta para acceder a tu comercio existente.

La voz depende de la síntesis disponible en el navegador. Si el servidor queda desconectado, es necesario recuperar la conexión para consultar o confirmar cobros. Los cobros de la versión anterior guardados en SQLite no se asignan a ningún usuario nuevo.

## Tablas y reglas

| Tabla | Contenido | Llegada desde la app |
| --- | --- | --- |
| profiles | ID del usuario de Supabase Auth, nombre y fecha de alta. | Auth crea el perfil al registrar la cuenta. RLS permite leer el propio. |
| transactions | Propietario, importe en centavos, concepto, referencia, estado, fechas, QR y ahorro. | RLS deja leer al dueño las columnas del historial. El backend crea y actualiza cobros. |
| bank_accounts | Estado de activación, nombre del titular, últimos cuatro dígitos de la CLABE, fecha de consentimiento e ID de cuenta en Pey. | Solo el backend tiene acceso. El vendedor ve su estado en la caja. |
| pey_payments | Datos mínimos de conciliación y claves únicas para deduplicar avisos de Pey. | Solo el backend tiene acceso. |
| pey_webhook_rejections | Avisos firmados de Pey que no coincidieron con un cobro (monto o cuenta distintos): QR, transacción, monto y motivo. | Solo el backend inserta y lee. Revísala para conciliar a mano; el servidor registra un error en el log cada vez que agrega una fila. |

La condición de propiedad es auth.uid() = user_id en transacciones y auth.uid() = id en perfiles. Anon no tiene acceso a las tablas. El backend valida la sesión y aplica el filtro de propietario también a cada consulta, imagen de QR privado y stream SSE. El enlace para el cliente usa otro identificador aleatorio y solo presenta el monto y el QR. La contraseña del usuario la maneja Supabase Auth. Las cookies de sesión son HttpOnly.

## Ejecutar el SQL en Supabase

Aplica las migraciones antes de arrancar esta versión del servidor. Si la migración inicial ya está aplicada, empieza por la segunda.

1. Abre el proyecto en Supabase y elige **SQL Editor** en la barra lateral.
2. En una base nueva, pulsa **New query**, pega el contenido de la [migración inicial](supabase/migrations/20261119223456_initial_puntocero_auth_storage.sql) y pulsa **Run**. Esta migración crea las tablas originales, el rol del servidor y el disparador de perfiles.
3. En otra consulta pega el contenido de la [migración de la caja y cuentas CoDi](supabase/migrations/20261121162846_mobile_checkout_codi_accounts.sql) y pulsa **Run**. Conserva el historial previo y añade las cuentas vinculadas y el método de pago de cada venta.
4. En otra consulta pega la [migración de avisos sin conciliar](supabase/migrations/20261127120000_pey_webhook_rejections.sql) y pulsa **Run**. Aplícala **antes** de desplegar esta versión: `/salud` la comprueba, así que un despliegue sin ella no reemplaza a la versión que ya está en servicio.
5. En **Table Editor**, comprueba que `profiles`, `transactions`, `bank_accounts`, `pey_payments` y `pey_webhook_rejections` tienen RLS. Ejecuta [check_rls.sql](supabase/check_rls.sql) en otra consulta. El script revierte sus datos ficticios.

## Configurar Auth y la conexión

- Activa **Email** y **Confirm email** en Supabase Auth. En **Authentication → URL Configuration**, establece la URL del mostrador como **Site URL** y agrega el origen con /auth/confirm a **Redirect URLs**. Ejemplo local: http://127.0.0.1:8768/auth/confirm.
- El correo de recuperación usa `{{ .ConfirmationURL }}` de Supabase y el destino `/auth/confirm?recovery_request=…`. Configura `AUTH_RECOVERY_SECRET` con una clave aleatoria de al menos 32 bytes, compartida por todas las instancias del servidor. La clave permite abrir los enlaces de recuperación en otro navegador. Al cambiarla, los enlaces que ya fueron enviados perderán validez.
- Para habilitar **Continuar con Google**, registra un cliente OAuth de tipo web en Google Auth Platform. Agrega el origen de PuntoCero y el callback `https://<proyecto>.supabase.co/auth/v1/callback`. Luego ingresa las credenciales de ese cliente en el proveedor Google de Supabase. [Guía de Supabase para Google](https://supabase.com/docs/guides/auth/social-sign-in/auth-google).
- En **Authentication → Emails → SMTP Settings**, configura un remitente verificado y un proveedor SMTP. El correo predeterminado de Supabase solo entrega a miembros del equipo del proyecto. Consulta la [guía de SMTP de Supabase](https://supabase.com/docs/guides/auth/auth-smtp).
- El servidor necesita SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY y DATABASE_URL. Toma el host y puerto de **Connect → Session pooler** y usa una conexión postgresql+psycopg con el rol puntocero_backend. En un proyecto nuevo el rol empieza sin permiso de login; un administrador debe aprovisionar una credencial aleatoria por separado. Guarda la conexión en un gestor de secretos o un archivo .env privado.
- La app valida el certificado y el nombre del servidor de PostgreSQL con la [CA de Supabase](https://supabase.com/docs/guides/platform/ssl-enforcement). El certificado público va incluido en el repo.

Desde la carpeta PuntoCero, con Python 3.11 o superior, instala las dependencias y ejecuta Uvicorn con la configuración privada.

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app:create_app --factory --host 127.0.0.1 --port 8768 --env-file .env --no-access-log
~~~

En Railway usa el Dockerfile, un dominio HTTPS, **/salud** como comprobación de arranque y las variables privadas del servidor. Los datos persisten en Supabase.

## Activar cobros reales con Pey

1. Para un piloto, usa las credenciales del negocio titular y configura `PUNTOCERO_PILOT_OWNER_ID` con el UUID de su usuario de Supabase. Mantén `PEY_PLATFORM_ENABLED=false`. Los demás comercios siguen en demo. Para incorporar comercios con credenciales de la plataforma, confirma con Pey el acuerdo y configura `PEY_PLATFORM_ENABLED=true` con `PUNTOCERO_PILOT_OWNER_ID` vacío. [Términos de Pey](https://pey.mx/legal/terminos-api)
2. Configura `PUBLIC_BASE_URL` con el origen HTTPS y registra `/api/webhooks/pey` como destino de los avisos en la API key del negocio. Guarda `PEY_API_KEY` y `PEY_WEBHOOK_SECRET` en el gestor de secretos del servidor. Activa el modo real con `MOCK_PAYMENT=false` cuando los datos estén configurados. [Guía de webhooks de Pey](https://docs.pey.mx/docs/tutorials/getting-started/set-up-webhooks/)
3. En **Activar cobros**, el vendedor captura el titular y la CLABE de su propia cuenta. La activación la valida Pey y puede tardar hasta cinco días hábiles. PuntoCero conserva solo los últimos cuatro dígitos de la CLABE y genera QR reales con el identificador de la cuenta activa. [Registro de cuentas en Pey](https://docs.pey.mx/docs/tutorials/getting-started/create-an-api-key/)

`PUNTOCERO_REAL_OWNER_ID` sirve para conciliar avisos de la versión anterior, que generaba QR para un único propietario. No habilita QR nuevos por sí mismo.

## Conectar el MCP privado

El endpoint `/mcp` usa Streamable HTTP y exige un token Bearer. Permite consultar `estado_cuenta_codi`, `resumen_ventas_hoy` y `estado_venta` para el UUID de un único usuario de Supabase configurado por quien administra PuntoCero. Usa la referencia numérica que aparece al cobrar o en el Corte para consultar una venta. El MCP lee las confirmaciones que ya constan en la base de datos.

1. Genera un token aleatorio para conservarlo en el entorno del cliente. Este ejemplo imprime únicamente el hash que se configura en el servidor.

   ~~~powershell
   $env:PUNTOCERO_MCP_TOKEN = python -c "from secrets import token_urlsafe; print(token_urlsafe(32))"
   python -c "import hashlib, os; print(hashlib.sha256(os.environ['PUNTOCERO_MCP_TOKEN'].encode()).hexdigest())"
   ~~~

2. Configura `PUNTOCERO_MCP_USER_ID` con el UUID del comercio autorizado y `PUNTOCERO_MCP_TOKEN_SHA256` con el hash. Reinicia el servidor. Sin ambas variables el endpoint queda deshabilitado.
3. Desde el entorno que contiene `PUNTOCERO_MCP_TOKEN`, registra el servidor en Codex. Sustituye el dominio por el de tu mostrador HTTPS.

   ~~~powershell
   codex mcp add puntocero --url https://tu-dominio.example/mcp --bearer-token-env-var PUNTOCERO_MCP_TOKEN
   ~~~

## Verificar y cambiar estilos

~~~powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
~~~

La hoja de Tailwind compilada va incluida. Para regenerarla usa npm ci y npm run build:css.
