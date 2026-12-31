-- Ver lo cargado en Efectores antes de confirmar. Ejecutar en Supabase > SQL Editor > New query > Run
-- (después de setup_arca_efectores.sql). Se puede volver a ejecutar.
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
