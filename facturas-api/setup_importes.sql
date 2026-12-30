-- ═══════════════════════════════════════════════════════════════════════════════
-- IMPORTE A FACTURAR A PAMI (Gestión de Usuarios > ⋯ > Importe a facturar)
-- Ejecutar UNA vez en Supabase > SQL Editor > New query > pegar todo > Run
-- (después de setup_seguridad.sql y setup_disparo_inmediato.sql). Se puede volver a ejecutar.
-- ═══════════════════════════════════════════════════════════════════════════════

-- Cada pedido: un médico y un período. El worker entra a Efectores y completa el importe liquidado.
create table if not exists importes_cola (
  id         uuid primary key default gen_random_uuid(),
  medico_id  text not null,
  periodo    text not null check (periodo ~ '^20\d{2}-(0[1-9]|1[0-2])$'),   -- AAAA-MM
  estado     text not null default 'pendiente',   -- pendiente | procesando | ok | sin_facturacion | error
  importe    numeric(14,2),
  detalle    text,
  creado     timestamptz not null default now(),
  procesado  timestamptz
);
create index if not exists importes_cola_estado on importes_cola (estado, creado);

-- Solo el administrador logueado crea pedidos y ve el resultado; nadie puede escribir un importe desde la app.
alter table importes_cola enable row level security;
revoke all on importes_cola from anon, authenticated;
grant select, insert on importes_cola to authenticated;
drop policy if exists "admin encola importe" on importes_cola;
create policy "admin encola importe" on importes_cola for insert to authenticated
  with check (es_admin() and estado = 'pendiente' and importe is null and detalle is null and procesado is null);
drop policy if exists "admin lee importe" on importes_cola;
create policy "admin lee importe" on importes_cola for select to authenticated using (es_admin());

-- Avisar a GitHub apenas se crea el pedido
drop trigger if exists disparar_worker on importes_cola;
create trigger disparar_worker after insert on importes_cola for each statement execute function disparar_worker();
