-- ═══════════════════════════════════════════════════════════════════════════════
-- DISPARO INMEDIATO: cuando la app crea un pedido (padrón, factura o mail), Supabase le avisa a
-- GitHub y el workflow arranca enseguida. Sin esto, depende del cron "cada 5 minutos" de GitHub,
-- que en la práctica corre cada varias horas.
--
-- ANTES de ejecutarlo:
--   1. GitHub > tu foto > Settings > Developer settings > Personal access tokens > Fine-grained tokens
--      > Generate new token.
--        - Repository access: Only select repositories > PAMI
--        - Permissions > Repository permissions > Actions: Read and write   (ninguno más)
--        - Expiration: la más larga que te deje (cuando vence, hay que repetir este paso)
--   2. Copiar el token (empieza con github_pat_) y pegarlo abajo en lugar de PEGAR-ACA-EL-TOKEN
--      (aparece UNA sola vez, en la línea "tok text := ...").
--   3. Supabase > SQL Editor > New query > pegar todo > Run.
-- El token queda guardado cifrado en Supabase Vault; nadie lo ve desde la app.
-- Se puede volver a ejecutar (por ejemplo, con un token nuevo).
-- ═══════════════════════════════════════════════════════════════════════════════

create extension if not exists pg_net;

-- Guardar (o reemplazar) el token en Vault
do $$
declare tok text := trim('PEGAR-ACA-EL-TOKEN');
begin
  if tok not like 'github_pat_%' and tok not like 'ghp_%' then
    raise exception 'Falta pegar el token de GitHub (tiene que empezar con github_pat_)';
  end if;
  if exists (select 1 from vault.secrets where name = 'github_token') then
    perform vault.update_secret((select id from vault.secrets where name = 'github_token'), tok);
  else
    perform vault.create_secret(tok, 'github_token');
  end if;
end $$;

-- Lanza el workflow facturas.yml (como el botón "Run workflow" de GitHub)
create or replace function disparar_worker() returns trigger
language plpgsql security definer set search_path = public as $$
declare tok text;
begin
  select decrypted_secret into tok from vault.decrypted_secrets where name = 'github_token';
  if tok like 'github_pat_%' or tok like 'ghp_%' then
    perform net.http_post(
      url     := 'https://api.github.com/repos/gonzito10/PAMI/actions/workflows/facturas.yml/dispatches',
      headers := jsonb_build_object(
                   'Authorization', 'Bearer ' || tok,
                   'Accept', 'application/vnd.github+json',
                   'User-Agent', 'pami-supabase',
                   'Content-Type', 'application/json'),
      body    := '{"ref":"main"}'::jsonb);
  end if;
  return null;
end $$;
revoke all on function disparar_worker() from public, anon, authenticated;

-- Un aviso por cada pedido nuevo (si llegan varios juntos, GitHub los procesa en la misma corrida)
do $$
declare t text;
begin
  foreach t in array array['padron_cola','facturas_cola','mails_cola'] loop
    continue when to_regclass('public.' || t) is null;
    execute format('drop trigger if exists disparar_worker on public.%I', t);
    execute format('create trigger disparar_worker after insert on public.%I for each row execute function disparar_worker()', t);
  end loop;
end $$;

-- Comprobación (opcional), después de tocar "Actualizar padrón":
--   select status_code, content from net._http_response order by created desc limit 3;
--   204 = GitHub aceptó el aviso. 401/403/404 = revisar el token y sus permisos.
--   select left(decrypted_secret, 11) from vault.decrypted_secrets where name = 'github_token';
--   tiene que decir github_pat_ (si dice PEGAR-ACA-, el token no se guardó).
