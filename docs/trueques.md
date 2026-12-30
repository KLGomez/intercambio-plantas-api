# Solicitudes y trueques

Todas las rutas requieren un token de Firebase y una cuenta activa. Aplicar la migración 0006_trades.sql después de 0004_calendar.sql. El módulo funciona con el inventario base y también con el álbum de 0005.

## Ejemplo de un canje

1. Bea pide dos gajos de Ana. La aplicación genera una clave por intento de solicitud y la conserva en caso de reintento. El servidor obtiene la titular de la ficha y comprueba el encuentro, las membresías, la visibilidad y el saldo.

   `POST /v1/trades`

   ```json
   {"request_key":"ejemplo-1","meeting_id":"g","item_id":"p","quantity":2}
   ```

2. El pedido queda pendiente sin reservar unidades. Ambas personas pueden ver el detalle en `GET /v1/trades/{id}`. La propiedad outgoing indica qué debe entregar quien consulta. El álbum de la contraparte se consulta en `GET /v1/trades/{id}/album?page=1` mientras esté abierta la negociación. Solo muestra las fichas disponibles en ese grupo.

3. Ana propone una maceta a cambio. Cualquiera de las dos puede reemplazar la propuesta completa indicando su revisión vigente. El servidor consolida cantidades de la misma ficha y valida todos los artículos antes de reemplazar las líneas.

   `PUT /v1/trades/{id}/proposal`

   ```json
   {"revision":1,"kind":"swap","lines":[{"item_id":"p","quantity":2},{"item_id":"m","quantity":1}]}
   ```

   Para una entrega solidaria, usar gift con fichas de una sola persona. En swap deben participar ambos titulares.

4. Cada persona envía `POST /v1/trades/{id}/accept` con `{"revision":2}`. Proponer no implica aceptar. La segunda aceptación reserva las dos partes en una sola operación. Una edición elimina las aceptaciones y aumenta la revisión. Ante HTTP 409, volver a leer el canje y revisar la propuesta antes de reintentar.

5. Para rechazar o cancelar, enviar `POST /v1/trades/{id}/cancel` con la revisión vigente. Antes de confirmar, la negativa de la titular del artículo solicitado queda registrada como rechazo. Después de confirmar, la cancelación devuelve solo las cantidades pendientes.

## Consultas y avisos

- `GET /v1/trades?page=1` devuelve hasta 20 canjes propios. Las revisiones de aceptación son relativas a quien consulta.
- `GET /v1/me/notifications` incluye los avisos de solicitud, propuesta, aceptación, confirmación y cierre.
- Tras una reprogramación, usar el flujo de reconfirmación del calendario para los canjes ya reservados.

Para ejecutar las pruebas específicas, usar `python -m pytest tests/test_trades.py -q` en el entorno del backend. Las pruebas utilizan SQLite temporal y cuentas ficticias.
