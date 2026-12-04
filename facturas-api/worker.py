"""Procesa los pedidos pendientes de facturas_cola (lo ejecuta GitHub Actions cada 5 minutos).
Por cada pedido: lee CUIT/clave/mail del médico en Supabase, baja su última factura emitida de ARCA
y se la envía por mail. NO imprime datos sensibles (los logs de Actions son públicos si el repo es público).

  python worker.py --check     -> escribe has_work=true|false en $GITHUB_OUTPUT
  python worker.py             -> procesa hasta MAX_POR_CORRIDA pedidos"""
import os, re, sys
from datetime import datetime, timedelta, timezone
import requests

URL = os.environ["SUPABASE_URL"].rstrip("/") + "/rest/v1"
KEY = os.environ["SUPABASE_SERVICE_KEY"]
H = {"apikey": KEY, "Authorization": "Bearer " + KEY, "Content-Type": "application/json", "Prefer": "return=representation"}
MAX_POR_CORRIDA = 10
ahora = lambda: datetime.now(timezone.utc)
iso = lambda d: d.isoformat().replace("+00:00", "Z")


def get(tabla, **params):
    r = requests.get(f"{URL}/{tabla}", headers=H, params=params, timeout=30); r.raise_for_status(); return r.json()


def patch(tabla, filtros, cambios):
    r = requests.patch(f"{URL}/{tabla}", headers=H, params=filtros, json=cambios, timeout=30); r.raise_for_status(); return r.json()


def pendientes():
    return get("facturas_cola", select="id,medico_id", estado="eq.pendiente", order="creado.asc", limit=MAX_POR_CORRIDA)


def main():
    if "--check" in sys.argv:
        hay = bool(pendientes())
        with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as f:
            f.write(f"has_work={'true' if hay else 'false'}\n")
        print("pedidos pendientes:", hay); return

    import arca_core  # recién acá (necesita Playwright)

    # pedidos que quedaron "procesando" hace más de 1 hora (corrida interrumpida)
    patch("facturas_cola", {"estado": "eq.procesando", "creado": "lt." + iso(ahora() - timedelta(hours=1))},
          {"estado": "error", "detalle": "Interrumpido. Reintentá.", "procesado": iso(ahora())})

    for p in pendientes():
        # tomar el pedido (si otro proceso ya lo tomó, no devuelve filas)
        if not patch("facturas_cola", {"id": "eq." + p["id"], "estado": "eq.pendiente"}, {"estado": "procesando"}):
            continue

        def cerrar(estado, detalle):
            patch("facturas_cola", {"id": "eq." + p["id"]}, {"estado": estado, "detalle": detalle, "procesado": iso(ahora())})

        try:
            # anti-abuso: no repetir si ya se envió hace menos de 10 minutos
            reciente = get("facturas_cola", select="id", medico_id="eq." + p["medico_id"], estado="eq.ok",
                           procesado="gt." + iso(ahora() - timedelta(minutes=10)), limit=1)
            if reciente:
                cerrar("error", "Ya se envió hace menos de 10 minutos."); continue

            m = (get("medicos", select="nombre,cuit,usuario,clave_afip,mail", id="eq." + p["medico_id"]) or [None])[0]
            if not m: cerrar("error", "Médico no encontrado."); continue
            cuit = re.sub(r"\D", "", m.get("cuit") or "")
            if len(cuit) != 11:   # si no hay CUIT cargado: los 11 números que siguen a "UP" en el usuario
                cuit = re.sub(r"\D", "", re.sub(r"^\s*up", "", m.get("usuario") or "", flags=re.I))[:11]
            if len(cuit) != 11: cerrar("error", "CUIT del médico inválido o vacío."); continue
            if not m.get("clave_afip"): cerrar("error", "El médico no tiene Clave AFIP."); continue
            if "@" not in (m.get("mail") or ""): cerrar("error", "El médico no tiene mail válido."); continue

            arca_core.procesar(cuit, m["clave_afip"], m["mail"].strip(), m["nombre"])
            patch("medicos", {"id": "eq." + p["medico_id"]}, {"factura_enviada_at": iso(ahora())})
            cerrar("ok", "Factura enviada a " + m["mail"].strip())
            print("pedido", p["id"], "ok")
        except ValueError as e:                      # errores esperados (clave incorrecta, sin facturas…)
            cerrar("error", str(e)); print("pedido", p["id"], "error controlado")
        except Exception as e:                       # no imprimir el detalle: puede contener datos sensibles
            cerrar("error", "Error inesperado. Reintentá más tarde."); print("pedido", p["id"], "error:", type(e).__name__)


if __name__ == "__main__":
    main()
