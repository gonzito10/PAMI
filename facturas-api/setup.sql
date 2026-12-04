-- Ejecutar UNA vez en Supabase > SQL Editor > New query > Run

alter table medicos add column if not exists cuit text;
alter table medicos add column if not exists factura_enviada_at timestamptz;

-- Cola de pedidos de factura (el botón 🧾 inserta acá; GitHub Actions los procesa)
create table if not exists facturas_cola (
  id          uuid primary key default gen_random_uuid(),
  medico_id   text not null,
  estado      text not null default 'pendiente',   -- pendiente | procesando | ok | error
  detalle     text,
  creado      timestamptz not null default now(),
  procesado   timestamptz
);
alter table facturas_cola enable row level security;

-- La app (clave anon) solo puede crear pedidos pendientes y leer su estado. No puede modificarlos ni borrarlos.
drop policy if exists "app encola" on facturas_cola;
create policy "app encola" on facturas_cola for insert to anon with check (estado = 'pendiente' and detalle is null);
drop policy if exists "app lee estado" on facturas_cola;
create policy "app lee estado" on facturas_cola for select to anon using (true);

-- (Opcional) Completar de una vez el CUIT vacío con los 11 números del usuario "UP..." (la app también tiene el botón 🆔 Completar CUIT)
update medicos
   set cuit = substring(usuario from '^\s*[Uu][Pp]\D*(\d{11})')
 where coalesce(cuit,'') = '' and usuario ~* '^\s*up\D*\d{11}';
