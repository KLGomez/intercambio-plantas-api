# Modelo entidad-relación

Los diagramas muestran las relaciones principales de las [migraciones SQL](../migrations/). Las fechas se almacenan en segundos UTC. La zona horaria del grupo determina el calendario local.

## Comunidad

```mermaid
erDiagram
  profiles ||--o{ memberships : solicita
  groups ||--o{ memberships : admite
  memberships ||--o{ membership_events : registra
  groups ||--o{ meetings : organiza
  profiles ||--o{ favorites : guarda
  meetings ||--o{ favorites : figura
  profiles ||--o{ reports : informa
  groups ||--o{ reports : recibe
  profiles ||--o{ blocks : bloquea
  profiles ||--o{ blocks : destinatario
```

La clave de membresía es grupo y cuenta. Cada revisión tiene como máximo una decisión registrada. La regla de frecuencia pertenece al grupo y cada fecha concreta tiene su propia fila. Los encuentros externos se representan con grupos sin integración.

## Álbum e inventario

```mermaid
erDiagram
  profiles ||--o{ items : publica
  profiles ||--o{ photo_slots : dispone
  items o|--o| photo_slots : ocupa
  items ||--o{ item_groups : aparece
  groups ||--o{ item_groups : muestra
  item_groups ||--o{ item_terms : indexa
  items ||--o{ trade_lines : compromete
```

El álbum reúne las fichas del titular. Solo items conserva cantidades. item_groups identifica el par grupo y ficha, la fecha de alta, la última novedad y la versión revisada. La versión de contenido cambia al editar la ficha. Las reservas no alteran el orden de novedades.

La clave de photo_slots combina titular y número del 1 al 20. Una carga temporal todavía no tiene ficha. media_cleanup queda independiente de los espacios reutilizables para poder procesar archivos retirados.

## Canjes y comunicación

```mermaid
erDiagram
  meetings ||--o{ trades : incluye
  profiles ||--o{ trades : parte_A
  profiles ||--o{ trades : parte_B
  trades ||--o{ trade_lines : detalla
  items ||--o{ trade_lines : aporta
  trades ||--o{ messages : contiene
  profiles ||--o{ messages : escribe
  trades ||--o{ operations : registra
  profiles ||--o{ operations : ejecuta
  profiles ||--o{ notifications : recibe
```

Cada línea es única por canje y ficha. Guarda el nombre acordado para el historial. La referencia compuesta a ficha y titular evita comprometer inventario ajeno. Las columnas delivered y received separan la salida de la marca personal de recepción.

Las aceptaciones guardan números de revisión. La clave de operations combina actor e identificador de operación. notifications deduplica por destinatario y evento y solo guarda una referencia al recurso.
