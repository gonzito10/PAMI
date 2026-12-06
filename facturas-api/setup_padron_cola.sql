-- Ejecutar UNA vez en Supabase > SQL Editor > New query > Run (después de setup_seguridad.sql)
-- Cola de "Actualizar padrón": la página padron_pami.html inserta un pedido y GitHub Actions
-- entra a Efectores sin ventana, baja el padrón y lo guarda en la tabla padrones.

create table if not exists padron_cola (
  id         uuid primary key default gen_random_uuid(),
  medico_id  text not null,
  estado     text not null default 'pendiente',   -- pendiente | procesando | ok | error
  detalle    text,
  creado     timestamptz not null default now(),
  procesado  timestamptz
);
create index if not exists padron_cola_estado on padron_cola (estado, creado);

-- Solo el administrador logueado puede crear pedidos y ver su estado (igual que el resto de las tablas).
-- El worker usa la clave service_role, que no pasa por estas reglas.
alter table padron_cola enable row level security;
revoke all on padron_cola from anon;
grant select, insert on padron_cola to authenticated;
drop policy if exists "admin encola padron" on padron_cola;
create policy "admin encola padron" on padron_cola for insert to authenticated
  with check (es_admin() and estado = 'pendiente' and detalle is null);
drop policy if exists "admin lee padron" on padron_cola;
create policy "admin lee padron" on padron_cola for select to authenticated using (es_admin());
