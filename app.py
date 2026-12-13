import asyncio
from contextlib import asynccontextmanager
from datetime import date, time
import logging
import os
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Path as PathParam
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints
from starlette.concurrency import run_in_threadpool

from acceso import proteger_panel
from agenda import Agenda, ZONA
from asistente import Asistente
from chat_api import rutas_chat
from recordatorios import Recordatorios, rutas_recordatorios
from whatsapp import WhatsApp, rutas_whatsapp


Texto = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Clave = Annotated[str, StringConstraints(pattern=r"^[a-z0-9-]{1,40}$")]


class Reserva(BaseModel):
    servicio: Clave
    inicio: AwareDatetime
    referencia: Texto


class Servicio(BaseModel):
    nombre: Texto
    duracion_minutos: int = Field(ge=15, le=240)
    activo: bool = True


class Franja(BaseModel):
    inicio: time
    fin: time


class Bloqueo(BaseModel):
    inicio: AwareDatetime
    fin: AwareDatetime
    motivo: Texto


class Estado(BaseModel):
    estado: Literal["reservada", "confirmada", "atendida", "ausente", "cancelada"]


def rango(fecha: date, hasta: date | None) -> date:
    fin = hasta or fecha
    if not 0 <= (fin - fecha).days <= 30:
        raise HTTPException(422, "El rango debe abarcar entre 1 y 31 días.")
    return fin


def crear_app(ruta: Path) -> FastAPI:
    agenda = Agenda(ruta)
    asistente = Asistente(agenda)
    canal = WhatsApp(asistente)
    recordatorios = Recordatorios(agenda, canal)
    password = os.getenv("AGENDA_PANEL_PASSWORD", "")
    if canal.activo and not password:
        raise ValueError("Configura AGENDA_PANEL_PASSWORD para activar WhatsApp.")
    finalizar = asyncio.Event()

    async def procesar_whatsapp():
        while not finalizar.is_set():
            try:
                await run_in_threadpool(canal.procesar)
                await run_in_threadpool(recordatorios.procesar)
            except Exception:
                logging.getLogger(__name__).exception("Falló el procesamiento de la cola de WhatsApp.")
            try:
                await asyncio.wait_for(finalizar.wait(), timeout=2)
            except TimeoutError:
                pass

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        agenda.inicializar()
        asistente.inicializar()
        canal.inicializar()
        recordatorios.inicializar()
        finalizar.clear()
        tarea = asyncio.create_task(procesar_whatsapp()) if canal.activo else None
        try:
            yield
        finally:
            finalizar.set()
            if tarea:
                await tarea

    api = FastAPI(title="Agenda del consultorio", lifespan=lifespan)
    proteger_panel(api, password)
    web = Path(__file__).resolve().parent / "web"
    api.mount("/web", StaticFiles(directory=web), name="web")
    api.include_router(rutas_chat(asistente, canal.enviar))
    api.include_router(rutas_whatsapp(canal))
    api.include_router(rutas_recordatorios(recordatorios))

    @api.get("/", include_in_schema=False)
    def panel():
        return FileResponse(web / "index.html")

    @api.get("/salud", include_in_schema=False)
    def salud():
        return {"aplicacion": "agenda-con-ia", "estado": "lista"}

    @api.get("/servicios")
    def servicios(todos: bool = False):
        return agenda.servicios(todos)

    @api.put("/servicios/{clave}", status_code=204)
    def guardar_servicio(clave: Clave, servicio: Servicio):
        agenda.guardar_servicio(clave, servicio.nombre, servicio.duracion_minutos, servicio.activo)

    @api.get("/horarios")
    def horarios():
        return agenda.franjas()

    @api.put("/horarios/{dia}", status_code=204)
    def guardar_horarios(dia: Annotated[int, PathParam(ge=0, le=6)], franjas: list[Franja]):
        valores = []
        for franja in franjas:
            if any(t.tzinfo or t.second or t.microsecond for t in (franja.inicio, franja.fin)):
                raise HTTPException(422, "Ingresa horas locales con precisión de minutos.")
            if franja.inicio >= franja.fin:
                raise HTTPException(422, "La apertura debe ser anterior al cierre.")
            valores.append((franja.inicio.isoformat(timespec="minutes"), franja.fin.isoformat(timespec="minutes")))
        valores.sort()
        if any(anterior[1] > siguiente[0] for anterior, siguiente in zip(valores, valores[1:])):
            raise HTTPException(422, "Los tramos de atención se cruzan.")
        agenda.actualizar_franjas(dia, valores)

    @api.get("/bloqueos")
    def bloqueos(fecha: date, hasta: date | None = None):
        return agenda.bloqueos(fecha, rango(fecha, hasta))

    @api.post("/bloqueos", status_code=201)
    def bloquear(bloqueo: Bloqueo):
        if bloqueo.fin <= bloqueo.inicio:
            raise HTTPException(422, "El fin del bloqueo debe ser posterior al inicio.")
        if any(t.second or t.microsecond for t in (bloqueo.inicio, bloqueo.fin)):
            raise HTTPException(422, "Usa horas con precisión de minutos.")
        return agenda.bloquear(bloqueo.inicio, bloqueo.fin, bloqueo.motivo)

    @api.delete("/bloqueos/{bloqueo_id}", status_code=204)
    def quitar_bloqueo(bloqueo_id: int):
        agenda.quitar_bloqueo(bloqueo_id)

    @api.get("/disponibilidad")
    def disponibilidad(fecha: date, servicio: str, excluir: int = 0):
        return {"fecha": fecha, "servicio": servicio, "horarios": agenda.disponibilidad(fecha, servicio, excluir)}

    @api.get("/citas")
    def listar_citas(fecha: date, hasta: date | None = None):
        return agenda.citas(fecha, rango(fecha, hasta))

    @api.post("/citas", status_code=201)
    def reservar(reserva: Reserva):
        return agenda.reservar(reserva.servicio, reserva.inicio, reserva.referencia)

    @api.put("/citas/{cita_id}")
    def mover(cita_id: int, reserva: Reserva):
        return agenda.reservar(reserva.servicio, reserva.inicio, reserva.referencia, cita_id=cita_id)

    @api.patch("/citas/{cita_id}")
    def estado(cita_id: int, cambio: Estado):
        return agenda.cambiar_estado(cita_id, cambio.estado)

    @api.post("/citas/{cita_id}/cancelar")
    def cancelar(cita_id: int):
        return agenda.cambiar_estado(cita_id, "cancelada")

    return api


app = crear_app(Path(__file__).resolve().parent / "data" / "agenda.sqlite3")
