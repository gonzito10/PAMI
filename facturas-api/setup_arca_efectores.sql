-- ═══════════════════════════════════════════════════════════════════════════════
-- FACTURAS DE ARCA A EFECTORES (Gestión de Usuarios > ⋯ > Facturas ARCA → Efectores)
-- Ejecutar UNA vez en Supabase > SQL Editor > New query > pegar todo > Run
-- (después de setup_seguridad.sql y setup_disparo_inmediato.sql). Se puede volver a ejecutar.
-- ═══════════════════════════════════════════════════════════════════════════════

-- Facturas hechas a PAMI que el worker trajo de ARCA. Los datos salen del código QR del propio PDF.
create table if not exists facturas_arca (
  id               uuid primary key default gen_random_uuid(),
  medico_id        text not null,
  periodo          text not null check (periodo ~ '^20\d{2}-(0[1-9]|1[0-2])$'),   -- período facturado, AAAA-MM
  tipo             int  not null,                -- código de ARCA: 6 = Factura B, 11 = Factura C…
  punto_venta      int  not null,
  numero           int  not null,
  fecha            date not null,
  cae              text not null,
  importe          numeric(14,2) not null,
  pdf              text not null,                -- base64
  pdf_nombre       text,                         -- nombre original: PAMI pide no cambiarlo
  efectores_estado text,                         -- null | confirmando (hay que verificar) | cargada
  cargada_at       timestamptz,
  traida           timestamptz not null default now(),
  unique (medico_id, tipo, punto_venta, numero)
);
-- Cabecera, Detalle y Ventas: {"Cabecera": {"nombre": "…_CABECERA.txt", "b64": "…"}, …}
alter table facturas_arca add column if not exists txt jsonb;
create index if not exists facturas_arca_periodo on facturas_arca (periodo, medico_id);

-- Pedidos: 'traer' = bajar de ARCA las facturas a PAMI del período; 'cargar' = completar una en Efectores sin confirmar; 'confirmar' = presentarla.
create table if not exists arca_efectores_cola (
  id         uuid primary key default gen_random_uuid(),
  medico_id  text not null,
  periodo    text not null check (periodo ~ '^20\d{2}-(0[1-9]|1[0-2])$'),
  accion     text not null check (accion in ('traer', 'cargar', 'confirmar')),
  factura_id uuid references facturas_arca (id) on delete cascade,
  estado     text not null default 'pendiente',   -- pendiente | procesando | ok | sin_facturas | error
  detalle    text,
  creado     timestamptz not null default now(),
  procesado  timestamptz,
  check ((accion <> 'traer') = (factura_id is not null))
);
create index if not exists arca_efectores_cola_estado on arca_efectores_cola (estado, creado);
-- Presentar en dos pasos: 'cargar' completa todo en Efectores sin confirmar y guarda la imagen; 'confirmar' lo presenta.
alter table facturas_arca add column if not exists captura text;               -- jpg en base64: el recuadro de Efectores completado
alter table facturas_arca add column if not exists preparada_at timestamptz;
alter table arca_efectores_cola drop constraint if exists arca_efectores_cola_accion_check;
alter table arca_efectores_cola add constraint arca_efectores_cola_accion_check check (accion in ('traer', 'cargar', 'confirmar'));
alter table arca_efectores_cola drop constraint if exists arca_efectores_cola_check;
alter table arca_efectores_cola add constraint arca_efectores_cola_check check ((accion <> 'traer') = (factura_id is not null));
-- Una factura no puede tener dos cargas en curso a la vez (doble toque, dos pestañas)
drop index if exists arca_efectores_cola_una_carga;
create unique index arca_efectores_cola_una_carga on arca_efectores_cola (factura_id)
  where accion <> 'traer' and estado in ('pendiente', 'procesando');
notify pgrst, 'reload schema';

-- Solo el administrador logueado crea pedidos y ve las facturas; nadie puede escribir una factura desde la app.
alter table facturas_arca enable row level security;
alter table arca_efectores_cola enable row level security;
revoke all on facturas_arca, arca_efectores_cola from anon, authenticated;
grant select on facturas_arca to authenticated;
grant select, insert on arca_efectores_cola to authenticated;
drop policy if exists "admin lee facturas arca" on facturas_arca;
create policy "admin lee facturas arca" on facturas_arca for select to authenticated using (es_admin());
drop policy if exists "admin encola arca" on arca_efectores_cola;
create policy "admin encola arca" on arca_efectores_cola for insert to authenticated
  with check (es_admin() and estado = 'pendiente' and detalle is null and procesado is null);
drop policy if exists "admin lee cola arca" on arca_efectores_cola;
create policy "admin lee cola arca" on arca_efectores_cola for select to authenticated using (es_admin());

-- Avisar a GitHub apenas se crea el pedido (un aviso por tanda)
drop trigger if exists disparar_worker on arca_efectores_cola;
create trigger disparar_worker after insert on arca_efectores_cola for each statement execute function disparar_worker();
