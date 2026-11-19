# PuntoCero

Terminal de cobro para mostrador. Introduce un monto, genera un QR y recibe la confirmación de pago en pantalla y por voz. El corte diario usa el horario de Ciudad de México.

## Ejecutar la demostración

Desde la carpeta `PuntoCero`, con Python 3.11 o superior:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8768
```

1. Abre [el mostrador](http://127.0.0.1:8768/).
2. Pulsa `+$100` y `+$50`, y después **Generar QR**.
3. La demo confirma el cobro en unos 3 segundos. Debes ver `$150.00` cobrados y `$6.09` de ahorro estimado. El sonido depende de la síntesis de voz disponible en el navegador y el sistema.
4. Abre el corte para ver la venta. Detener y volver a iniciar el servidor conserva las transacciones.

La demo está activa por omisión. Se ejecuta con el servidor local y simula cobros sin conectarse a Pey. Si el navegador pierde conexión con el servidor, muestra el estado sin conexión cuando el service worker ya está instalado. El navegador no puede crear ni confirmar cobros hasta recuperar la conexión.

## Desplegar el mostrador en Railway

1. Crea un servicio con el `Dockerfile` de esta carpeta. Mantén una sola réplica y configura `/salud` como comprobación de arranque.
2. Conecta un volumen persistente en `/data`. En Railway el contenedor requiere ese montaje para iniciar. Ahí guarda `puntocero.sqlite3`.
3. Genera un dominio HTTPS y establece `PUBLIC_BASE_URL` en el origen asignado. Guarda una contraseña única de caracteres ASCII en `POS_ACCESS_PASSWORD` en Variables. El usuario del mostrador es `puntocero`.
4. Mantén `MOCK_PAYMENT=true` para comprobar el acceso y el flujo de caja antes de registrar el webhook o aceptar pagos. El despliegue parte con una base de datos nueva. Los archivos `.env` y las ventas locales quedan fuera de la imagen y del envío.

## Configurar cobros reales

1. En Pey, crea una API key ligada a una cuenta de cobro CoDi activa. Registra `https://tu-dominio.example/api/webhooks/pey` como destino del webhook de esa llave y guarda su secreto. Consulta la [guía de Pey](https://docs.pey.mx/docs/tutorials/getting-started/set-up-webhooks/).
2. Configura las variables de `.env.example` en tu entorno de despliegue o crea una copia local como `.env`. Establece `MOCK_PAYMENT=false`, `PEY_API_KEY`, `PEY_WEBHOOK_SECRET`, `POS_ACCESS_PASSWORD` y la `PUBLIC_BASE_URL` HTTPS de la app. Para la contraseña del mostrador usa caracteres ASCII. Si usas `.env` localmente, agrega `--env-file .env` al comando de Uvicorn.
3. Sirve la app detrás de HTTPS y monta `PUNTOCERO_DB_PATH` sobre almacenamiento persistente. El navegador pide usuario `puntocero` y la contraseña del mostrador. El enlace público de cada cobro muestra el QR para el cliente.

La API de PuntoCero devuelve `payment_url` como enlace propio al QR. Pey firma sus notificaciones con Standard Webhooks. La app coteja el QR y el importe al confirmar el pago. El historial de demostración se mantiene separado del real. El ahorro mostrado es una estimación comparativa de 4.06% del importe.

## Verificar y cambiar estilos

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

La hoja de Tailwind compilada va incluida. Si cambias clases de Tailwind en el mostrador, regenera la hoja con `npm ci` y `npm run build:css` desde esta carpeta. Node.js solo se usa para esta compilación.
