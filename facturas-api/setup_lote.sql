-- ═══════════════════════════════════════════════════════════════════════════════
-- PADRONES EN LOTE (Gestión de Usuarios > seleccionar médicos > Actualizar / Enviar padrones)
-- Ejecutar UNA vez en Supabase > SQL Editor > New query > pegar todo > Run
-- (después de setup_padron_cola.sql y setup_disparo_inmediato.sql). Se puede volver a ejecutar.
-- ═══════════════════════════════════════════════════════════════════════════════

-- "Actualizar padrón" puede pedir que, al terminar, el padrón se mande por mail al médico
alter table padron_cola add column if not exists enviar_mail boolean not null default false;
alter table padron_cola add column if not exists formatos text;          -- 'xls,pdf' | 'xls' | 'pdf'

-- Mails cuyo Excel/PDF arma el servidor a partir del padrón guardado (tipo = 'padron_servidor')
alter table mails_cola add column if not exists formatos text;

-- La app solo puede crear pedidos nuevos y sin resultado (igual que antes), con o sin envío por mail
drop policy if exists "admin encola padron" on padron_cola;
create policy "admin encola padron" on padron_cola for insert to authenticated
  with check (es_admin() and estado = 'pendiente' and detalle is null);

-- Un solo aviso a GitHub por cada tanda de pedidos (antes era uno por médico: 50 médicos = 50 avisos)
do $$
declare t text;
begin
  foreach t in array array['padron_cola','facturas_cola','mails_cola'] loop
    continue when to_regclass('public.' || t) is null;
    execute format('drop trigger if exists disparar_worker on public.%I', t);
    execute format('create trigger disparar_worker after insert on public.%I for each statement execute function disparar_worker()', t);
  end loop;
end $$;
