-- ═══════════════════════════════════════════════════════════════════════════════
-- SEGURIDAD: solo el administrador logueado puede leer o modificar datos.
-- Ejecutar UNA vez en Supabase > SQL Editor > New query > Run
-- (después de setup.sql y setup_padron.sql). Se puede volver a ejecutar sin problema.
--
-- ANTES de ejecutarlo:
--   1. Supabase > Authentication > Users > Add user > Create new user
--      (mail y contraseña del administrador; tildar "Auto Confirm User").
--   2. Cambiar el mail de abajo (línea "insert into admins") por ese mail.
--   3. Recomendado: Authentication > Sign In / Providers > desactivar "Allow new users to sign up".
--      (Aunque quede activado, una cuenta nueva no ve nada si su mail no está en "admins".)
--
-- El worker de GitHub Actions usa la clave service_role, que no pasa por estas reglas: sigue funcionando igual.
-- ═══════════════════════════════════════════════════════════════════════════════

-- ── 1. Lista de administradores ──────────────────────────────────────────────
create table if not exists admins (
  email  text primary key,
  creado timestamptz not null default now()
);
alter table admins enable row level security;     -- sin políticas: nadie la lee desde el navegador
revoke all on admins from anon, authenticated;

insert into admins (email) values ('CAMBIAR-POR-EL-MAIL-DEL-ADMINISTRADOR@ejemplo.com')
on conflict do nothing;
-- Para agregar un secretario: crear su usuario en Authentication y repetir el insert con su mail.

-- ¿El usuario logueado es administrador?
create or replace function es_admin() returns boolean
language sql stable security definer set search_path = public as $$
  select exists (
    select 1 from admins
    where lower(email) = lower(coalesce(auth.jwt() ->> 'email', ''))
  );
$$;
revoke all on function es_admin() from public;
grant execute on function es_admin() to anon, authenticated;

-- ── 2. Borrar las reglas viejas (las que dejaban leer todo con la clave pública) ──
do $$
declare r record;
begin
  for r in select policyname, tablename from pg_policies
           where schemaname = 'public'
             and tablename in ('medicos','padrones','config','facturas_cola','mails_cola')
  loop
    execute format('drop policy if exists %I on public.%I', r.policyname, r.tablename);
  end loop;
end $$;

-- ── 3. Reglas nuevas: todo solo para administradores logueados ───────────────
do $$
declare t text;
begin
  foreach t in array array['medicos','padrones','config','facturas_cola','mails_cola'] loop
    continue when to_regclass('public.' || t) is null;   -- tabla que todavía no existe
    execute format('alter table public.%I enable row level security', t);
    execute format('revoke all on public.%I from anon', t);
    execute format('grant select, insert, update, delete on public.%I to authenticated', t);
    execute format('create policy "solo admin" on public.%I for all to authenticated using (es_admin()) with check (es_admin())', t);
  end loop;
end $$;

-- La vista de estado de mails respeta las reglas de quien la consulta
do $$
begin
  if to_regclass('public.mails_estado') is not null then
    alter view mails_estado set (security_invoker = true);
    revoke all on mails_estado from anon;
    grant select on mails_estado to authenticated;
  end if;
end $$;

-- ── 4. Portal del padrón (portal_padron.html, sigue entrando solo con el usuario UP) ──
-- Devuelve únicamente el nombre del médico y su padrón. Nunca claves, mails ni datos de otros médicos.
create or replace function portal_padron(p_usuario text) returns json
language sql stable security definer set search_path = public as $$
  select json_build_object(
           'usuario',    trim(m.usuario),
           'nombre',     m.nombre,
           'filename',   p.filename,
           'filas',      p.filas,
           'updated_at', p.updated_at)
    from medicos m
    left join lateral (
      select filename, filas, updated_at from padrones
       where padrones.medico_id::text = m.id::text
       order by updated_at desc nulls last
       limit 1
    ) p on true
   where length(trim(coalesce(p_usuario, ''))) >= 4
     and lower(trim(m.usuario)) = lower(trim(p_usuario))
   limit 1;
$$;
revoke all on function portal_padron(text) from public;
grant execute on function portal_padron(text) to anon, authenticated;

-- ── 5. Comprobación (opcional): estas consultas, hechas SIN login, deben devolver 0 filas o error ──
--   En el navegador, abrir portal_padron.html y probar un usuario UP: debe mostrar el padrón.
--   En usuarios_pami.html: debe pedir mail y contraseña antes de mostrar los médicos.
