# PuntoCero

Mostrador CoDi con un perfil por comercio. Las transacciones y el corte diario se guardan en Supabase Postgres. El corte usa el horario de Ciudad de México.

## Entrar y probar un cobro

1. Abre el mostrador en el navegador. En **Crear cuenta**, escribe tu nombre, tu Gmail y una contraseña nueva para PuntoCero.
2. Confirma el correo en el mismo navegador donde te registraste. Si el correo se solicita desde localhost, abre también el enlace en la misma computadora. En una instalación nueva, configura primero el remitente SMTP y la URL de confirmación que se describen abajo.
3. Inicia sesión, pulsa **+$100**, **+$50** y **Generar QR**. Con MOCK_PAYMENT=true verás el cobro simulado de $150.00, con $6.09 de ahorro estimado y una venta en tu corte.
4. Pulsa **Cerrar sesión**. El corte se vuelve a cargar desde Supabase la próxima vez que entres. Otra cuenta tiene su propio corte.

La voz depende de la síntesis disponible en el navegador. Si el servidor queda desconectado, es necesario recuperar la conexión para consultar o confirmar cobros. Los cobros de la versión anterior guardados en SQLite no se asignan a ningún usuario nuevo.

## Tablas y reglas

| Tabla | Contenido | Llegada desde la app |
| --- | --- | --- |
| profiles | ID del usuario de Supabase Auth, nombre y fecha de alta. | Auth crea el perfil al registrar la cuenta. RLS permite leer el propio. |
| transactions | Propietario, importe en centavos, concepto, referencia, estado, fechas, QR y ahorro. | RLS deja leer al dueño las columnas del historial. El backend crea y actualiza cobros. |
| pey_payments | Datos mínimos de conciliación y claves únicas para deduplicar avisos de Pey. | Solo el backend tiene acceso. |

La condición de propiedad es auth.uid() = user_id en transacciones y auth.uid() = id en perfiles. Anon no tiene acceso a las tablas. El backend valida la sesión y aplica el filtro de propietario también a cada consulta, imagen de QR privado y stream SSE. El enlace para el cliente usa otro identificador aleatorio y solo presenta el monto y el QR. La contraseña del usuario la maneja Supabase Auth. Las cookies de sesión son HttpOnly.

## Ejecutar el SQL en Supabase

La migración ya está aplicada en el proyecto PuntoCero. Usa estos pasos en una base nueva.

1. Abre el proyecto en Supabase y elige **SQL Editor** en la barra lateral.
2. Pulsa **New query** y copia el contenido completo del [archivo de migración](supabase/migrations/20261119223456_initial_puntocero_auth_storage.sql) en el editor.
3. Pulsa **Run**. Esta migración se aplica una vez y crea las tablas, los permisos, el rol del servidor y el disparador de perfiles.
4. En **Table Editor**, elige el esquema **public** y comprueba que aparezcan profiles, transactions y pey_payments con RLS activado. En otra consulta puedes ejecutar [check_rls.sql](supabase/check_rls.sql). Espera el resultado **OK: perfiles, aislamiento y permisos de PuntoCero**. El script revierte sus datos ficticios.

## Configurar Auth y la conexión

- Activa **Email** y **Confirm email** en Supabase Auth. En **Authentication → URL Configuration**, establece la URL del mostrador como **Site URL** y agrega el origen con /auth/confirm a **Redirect URLs**. Ejemplo local: http://127.0.0.1:8768/auth/confirm.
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

Configura PUBLIC_BASE_URL con el origen HTTPS, PEY_API_KEY, PEY_WEBHOOK_SECRET y PUNTOCERO_REAL_OWNER_ID con el UUID de la cuenta de comercio autorizada. Registra /api/webhooks/pey como destino del webhook. Al poner MOCK_PAYMENT=false, solo esa cuenta crea cobros reales y las demás conservan la simulación. [Guía de Pey](https://docs.pey.mx/docs/tutorials/getting-started/set-up-webhooks/)

## Verificar y cambiar estilos

~~~powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
~~~

La hoja de Tailwind compilada va incluida. Para regenerarla usa npm ci y npm run build:css.
