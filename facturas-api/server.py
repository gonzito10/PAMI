"""API: POST /api/ultima-factura {medico_id}. Lee CUIT, clave AFIP y mail desde Supabase (service key,
solo en el servidor), así la clave nunca pasa por el navegador y el mail siempre es el del médico.
Ejecutar: uvicorn server:app --host 0.0.0.0 --port 8000
Variables: SUPABASE_URL, SUPABASE_SERVICE_KEY, ALLOWED_ORIGIN, SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS"""
import os, re, time, uuid
from concurrent.futures import ThreadPoolExecutor
import requests
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import arca_core

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=[os.environ["ALLOWED_ORIGIN"]],
                   allow_methods=["GET", "POST"], allow_headers=["*"])
pool = ThreadPoolExecutor(max_workers=2)
jobs, ultimo = {}, {}


class Pedido(BaseModel):
    medico_id: str


def leer_medico(mid):
    r = requests.get(os.environ["SUPABASE_URL"] + "/rest/v1/medicos",
        params={"id": "eq." + mid, "select": "nombre,cuit,clave_afip,mail"},
        headers={"apikey": os.environ["SUPABASE_SERVICE_KEY"],
                 "Authorization": "Bearer " + os.environ["SUPABASE_SERVICE_KEY"]}, timeout=15)
    rows = r.json() if r.ok else []
    return rows[0] if rows else None


def correr(job_id, m):
    try:
        arca_core.procesar(re.sub(r"\D", "", m["cuit"]), m["clave_afip"], m["mail"].strip(), m["nombre"])
        jobs[job_id] = {"estado": "ok", "detalle": f"Factura enviada a {m['mail'].strip()}"}
    except ValueError as e:
        jobs[job_id] = {"estado": "error", "detalle": str(e)}
    except Exception:
        jobs[job_id] = {"estado": "error", "detalle": "No se pudo completar. Reintentá más tarde."}


@app.post("/api/ultima-factura")
def pedir(p: Pedido):
    m = leer_medico(p.medico_id)
    if not m: raise HTTPException(404, "Médico no encontrado")
    if len(re.sub(r"\D", "", m.get("cuit") or "")) != 11: raise HTTPException(400, "CUIT del médico inválido o vacío")
    if not m.get("clave_afip"): raise HTTPException(400, "El médico no tiene Clave AFIP")
    if "@" not in (m.get("mail") or ""): raise HTTPException(400, "El médico no tiene mail válido")
    if time.time() - ultimo.get(p.medico_id, 0) < 60: raise HTTPException(429, "Esperá un minuto antes de reintentar")
    ultimo[p.medico_id] = time.time()
    jid = uuid.uuid4().hex
    jobs[jid] = {"estado": "procesando", "detalle": ""}
    pool.submit(correr, jid, m)
    return {"job_id": jid}


@app.get("/api/ultima-factura/{job_id}")
def estado(job_id: str):
    if job_id not in jobs: raise HTTPException(404, "No existe")
    return jobs[job_id]
