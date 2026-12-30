# Intercambio de Plantas · Backend

API independiente con Python 3.13+, FastAPI y Pydantic. Ver el [modelo de datos](docs/modelo.md). La interfaz consume JSON por HTTP.

## Desarrollo local

Desde la raíz de este repositorio, con acceso a PyPI, ejecutá `uv sync`. En Windows, si ya están instaladas las dependencias en el entorno local, podés usar directamente los siguientes comandos de PowerShell.

```powershell
if (!(Test-Path local.sqlite)) { .\.venv\Scripts\python.exe -m api.local }
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m uvicorn api.local:app --port 8787 --reload
```

La inicialización aplica las migraciones sobre una base vacía. Conserva las bases existentes. Con una instalación nueva el listado devuelve `[]`. Las pruebas crean bases temporales independientes y cargan datos de ejemplo solo allí. Las variables opcionales `PLANTAS_DB` y `WEB_ORIGIN` cambian la ruta de SQLite y el origen permitido, respectivamente.

| Ruta | Uso |
| --- | --- |
| [GET /health](http://127.0.0.1:8787/health) | Estado del proceso |
| [GET /v1/meetings](http://127.0.0.1:8787/v1/meetings?zone=Sur) | Hasta tres encuentros próximos publicados, filtro opcional por zona exacta |
| [/docs](http://127.0.0.1:8787/docs) | Swagger UI |
| [/openapi.json](http://127.0.0.1:8787/openapi.json) | Contrato de la API |

## Identidad y permisos

Configurá `FIREBASE_PROJECT_ID` antes de iniciar Uvicorn y como variable del Worker. La web inicia sesión con Google o Facebook y envía el ID token de Firebase en `Authorization: Bearer <token>`. El backend usa los certificados públicos de Google. Sin proyecto configurado las rutas privadas con token devuelven 503. El listado público sigue disponible.

| Ruta | Alcance |
| --- | --- |
| PUT y GET /v1/me | Crear o editar alias y zona, consultar el perfil propio y las membresías |
| POST /v1/groups/{group}/membership | Solicitar ingreso con `{"accept_rules":true}` |
| DELETE /v1/groups/{group}/membership?revision=1 | Retirar una solicitud pendiente |
| GET /v1/groups/{group}/memberships | Revisar solicitudes del grupo. El parámetro status permite consultar otros estados |
| PATCH /v1/groups/{group}/memberships/{target} | Enviar status, revision y reason. Un conflicto devuelve 409 |
| PUT /v1/groups/{group}/memberships/{target}/role | Administración general asigna role y can_review con la revisión vigente |
| PUT /v1/accounts/{target}/active | Administración general suspende o reactiva una cuenta |
| GET /v1/me/notifications | Últimos 50 avisos propios |

Para el alta inicial, Katherine debe crear su perfil. Verificá su UID en Firebase y asigná el permiso directamente en la base correspondiente mediante una consulta parametrizada `UPDATE profiles SET admin=1 WHERE uid=? AND active=1 AND NOT EXISTS(SELECT 1 FROM profiles WHERE admin=1)`. Comprobá que se modificó exactamente una fila. Nunca otorgar permisos por alias o por orden de registro.

La administración puede delegar revisiones solo en organizadores aprobados. Al suspender o revocar la membresía se retira el rol. Solo la administración puede revertir un rechazo, suspensión o revocación. El reingreso es como miembro. Los motivos se guardan en el historial interno. La suspensión global de la aplicación se consulta en cada petición privada. La revocación externa de sesiones en Firebase no se comprueba antes de que venza el token.

Las bases locales creadas antes del módulo de acceso requieren aplicar una vez `migrations/0003_access.sql`. Las bases nuevas ya incluyen esta migración.

## Calendario del piloto

Todas las rutas de la tabla llevan el prefijo `/v1`. La administración general crea grupos. Los organizadores aprobados gestionan su propio calendario sin requerir permisos de revisión de ingresos.

| Ruta | Operación |
| --- | --- |
| POST /groups | Crear grupo con name, zone, integrated y recurrence |
| GET /groups/{group}/calendar | Ver fechas, borradores y revisiones |
| PATCH /groups/{group}/schedule | Actualizar recurrence con la revisión del grupo. Conserva las fechas existentes |
| POST /groups/{group}/meetings | Crear una fecha o una serie. Por defecto queda como borrador tentativo |
| POST /groups/{group}/meetings/{event}/publish | Publicar indicando revision |
| POST /groups/{group}/meetings/{event}/confirm | Confirmar la fecha tentativa indicando revision |
| POST /groups/{group}/meetings/{event}/reschedule | Enviar revision, starts, ends y reconfirm_by |
| POST /groups/{group}/meetings/{event}/cancel | Cancelar indicando revision |
| GET /me/reconfirmations | Consultar canjes propios que esperan respuesta |
| POST /trades/{trade}/reconfirm | Enviar accept y la revisión del encuentro recibida en la consulta anterior |

El calendario mensual usa la hora de Buenos Aires (UTC−3 fijo para el piloto). Enviar starts y ends en segundos Unix, place como lugar público y months de 1 a 12. La primera fecha de una serie debe coincidir con last_sunday o second_saturday. Con manual, cargar cada fecha por separado. Para encuentros externos se exige source, de uso interno. La consulta pública expone group_id para elegir el grupo y admite una zona exacta ignorando mayúsculas y tildes.

Reprogramar mantiene la reserva mientras responden ambas partes y envía avisos internos. Una negativa o cancelación libera el saldo pendiente. Al vencer el plazo ya no se aceptan respuestas. Ejecutar `python -m api.expire` desde el entorno local para liberar reservas vencidas. Falta programar su ejecución periódica en producción. La migración 0004_calendar.sql se aplica después de 0003_access.sql.

## Álbum y catálogo

Aplicar la migración 0005 después de 0004. Para desarrollo local instalar el grupo opcional con `uv sync --group photos`. La carpeta privada `.photos/` queda excluida de Git. Workers todavía no tiene un proveedor de fotos y rechaza las cargas con HTTP 503.

1. Enviar la imagen en el cuerpo de `POST /v1/me/photos` con Content-Type image/webp. Se admiten hasta 4 MiB, 4096 píxeles por lado y un solo fotograma. Guardar el upload_id durante los 15 minutos de vigencia.
2. Publicar con `POST /v1/me/album` y enviar upload_id, groups, category, unit, quantity, name y public. El nombre puede omitirse. La difusión pública es opcional. Reintentar con el mismo upload_id evita duplicar fichas.
3. Consultar `GET /v1/me/album`. Usar la versión como revision en `PATCH /v1/me/album/{item}` con status active, paused o archived. Para reemplazar una foto usar `PUT /v1/me/album/{item}/photo?revision=1`. Confirmar el archivo definitivo de la ficha en la interfaz antes de solicitarlo.
4. Consultar `GET /v1/groups/{group}/items` con q y page. Cada página contiene hasta 12 resultados. La foto privada se consulta agregando /{item}/photo a la ruta. El organizador revisa la ficha y la imagen antes de enviar decision y revision a `PATCH /v1/groups/{group}/items/{item}/review`. Las decisiones son approve, withdraw y hide.
5. La vista anónima `GET /v1/public/groups/{group}/items` permite consultar la miniatura en `/v1/public/groups/{group}/items/{photo}/thumbnail`. El identificador de foto requiere que el servidor vuelva a comprobar la aprobación en cada consulta.

Ejecutar `python -m api.cleanup` para liberar cargas vencidas y procesar hasta 100 borrados por ejecución. Un fallo de almacenamiento deja el archivo en la cola para reintentar cinco minutos después. Falta programar esta tarea y conectar Cloudinary.

## Cloudflare

`worker.py` adapta la misma aplicación a Workers y lee D1 mediante el enlace `DB`. Para probar el emulador, instalar Node.js y ejecutar `uv run --group cloudflare pywrangler dev`. Queda por validar el entorno de Workers, aplicar las migraciones a su base local y configurar el identificador real de D1 y el origen web antes de publicar. La base de Uvicorn es independiente de D1.
