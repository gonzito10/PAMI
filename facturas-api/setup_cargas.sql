-- ═══════════════════════════════════════════════════════════════════════════════
-- MARCA "FACTURACIÓN CARGADA EN EFECTORES" (Gestión de Usuarios > columna Carga en Efectores)
-- Ejecutar UNA vez en Supabase > SQL Editor > New query > pegar todo > Run
-- (después de setup_seguridad.sql). Se puede volver a ejecutar.
-- ═══════════════════════════════════════════════════════════════════════════════

-- Una fila = el usuario marcó a ese médico como cargado en ese período. Desmarcar borra la fila.
create table if not exists cargas_efectores (
  medico_id text not null,
  periodo   text not null check (periodo ~ '^20\d{2}-(0[1-9]|1[0-2])$'),   -- AAAA-MM
  marcada   timestamptz not null default now(),
  primary key (medico_id, periodo)
);

-- Solo el administrador logueado ve, pone y saca marcas.
alter table cargas_efectores enable row level security;
revoke all on cargas_efectores from anon, authenticated;
grant select, insert, delete on cargas_efectores to authenticated;
drop policy if exists "solo admin" on cargas_efectores;
create policy "solo admin" on cargas_efectores for all to authenticated using (es_admin()) with check (es_admin());
notify pgrst, 'reload schema';
