-- Ejecutar UNA vez en Supabase > SQL Editor > New query > Run
-- Cola de mails de padrón (la página padron_pami.html inserta acá; GitHub Actions los envía y borra los adjuntos)

create table if not exists mails_cola (
  id         uuid primary key default gen_random_uuid(),
  medico_id  text not null,
  tipo       text not null default 'padron',
  adjuntos   jsonb,                                  -- [{nombre, tipo, b64}] se borra al enviar
  estado     text not null default 'pendiente',      -- pendiente | procesando | ok | error
  detalle    text,
  creado     timestamptz not null default now(),
  procesado  timestamptz
);
alter table mails_cola enable row level security;

-- La app (clave anon) solo puede CREAR pedidos. No puede leerlos: los adjuntos tienen datos de afiliados.
drop policy if exists "app encola mails" on mails_cola;
create policy "app encola mails" on mails_cola for insert to anon
  with check (estado = 'pendiente' and detalle is null and tipo = 'padron');

-- Vista sin adjuntos para que la app vea si se envió o falló
create or replace view mails_estado as
  select id, medico_id, estado, detalle, creado from mails_cola;
grant select on mails_estado to anon;
