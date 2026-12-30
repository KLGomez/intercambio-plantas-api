# Conversaciones y avisos internos

Las rutas requieren sesión. Cada conversación corresponde a un trueque. El servidor vuelve a comprobar el estado de las dos cuentas, la membresía de ambas en el grupo, los bloqueos y la fecha de cierre. Los roles administrativos por sí solos no dan acceso.

## Conversación

- `POST /v1/trades/{id}/messages` recibe texto plano de 1 a 300 caracteres y una clave única por mensaje, autor y canje. Ejemplo de cuerpo JSON: `{"body":"Llevo dos gajos con raíz","request_key":"envio-12"}`. Los reintentos conservan la clave. Si cambia el texto con la misma clave, la API devuelve 409. El límite inicial es de diez mensajes por cuenta en 60 segundos. Ante 429, respetar Retry-After.
- `GET /v1/trades/{id}/messages` devuelve los últimos 50 mensajes en orden cronológico. Para recuperar la página anterior, usar el valor de before como parámetro de consulta. Un valor nulo indica el final de la paginación.
- `PUT /v1/trades/{id}/block` bloquea a la contraparte en todos los grupos. `DELETE` retira solo el bloqueo propio. Se conservan las reservas y el bloqueo de la otra persona, si existe.

Mostrar el texto sin interpretar HTML. Las respuestas indican server_time y expires_at en segundos UTC. Al vencer el plazo o recibir un 404, vaciar la conversación y cerrar la vista. Excluir mensajes de la caché offline y de IndexedDB.

## Avisos

Consultar `GET /v1/me/notifications?page=1&unread=true` para ver hasta 50 avisos pendientes. Omitir unread para incluir los leídos. Marcar cada aviso con `PUT /v1/me/notifications/{event_id}/read`. El primer registro de lectura se conserva. Al marcar avisos mientras se filtra por pendientes, actualizar la primera página para evitar saltos. Los avisos de chat incluyen la referencia del canje y nunca el texto.

## Vencimiento y limpieza

Aplicar la migración 0007_chat.sql. La conversación deja de estar disponible al cancelar o rechazar el canje o al cumplirse 48 horas desde el fin del encuentro, aunque falle la limpieza. Si se cambia la fecha, se conserva el cierre de los chats que ya vencieron.

La configuración de Workers programa la limpieza a las 06:00 UTC. En local, ejecutar `python -m api.purge_chat` desde la raíz del backend. Cada ejecución borra hasta diez lotes de 500 mensajes, conserva los acuerdos y puede repetirse. Verificar el disparador programado y la conexión a D1 antes de desplegar.
