"""Agenda local de un consultorio con un solo recurso disponible."""

from contextlib import asynccontextmanager, closing
from datetime import date, datetime, time, timedelta
from pathlib import Path
import sqlite3
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException
from pydantic import AwareDatetime, BaseModel, StringConstraints


ZONA = ZoneInfo("America/Guayaquil")
PASO = timedelta(minutes=30)
HORARIO = ((time(9), time(12)), (time(14), time(17)))
SERVICIOS = {
    "revision": ("Revisión", 30),
    "limpieza": ("Limpieza", 45),
}


class Reserva(BaseModel):
    servicio: str
    inicio: AwareDatetime
    referencia: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
    ]


def conectar(ruta: Path) -> sqlite3.Connection:
    conexion = sqlite3.connect(ruta, timeout=5)
    conexion.row_factory = sqlite3.Row
    return conexion


def inicializar(ruta: Path) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with closing(conectar(ruta)) as conexion, conexion:
        conexion.execute("""
            CREATE TABLE IF NOT EXISTS citas (
                id INTEGER PRIMARY KEY,
                servicio TEXT NOT NULL,
                referencia TEXT NOT NULL,
                inicio TEXT NOT NULL,
                fin TEXT NOT NULL,
                estado TEXT NOT NULL CHECK (estado IN ('reservada', 'cancelada'))
            )
        """)
        conexion.execute("""
            CREATE INDEX IF NOT EXISTS citas_activas_inicio
            ON citas (inicio) WHERE estado = 'reservada'
        """)


def duracion(servicio: str) -> timedelta:
    if servicio not in SERVICIOS:
        raise HTTPException(404, "Servicio no encontrado.")
    return timedelta(minutes=SERVICIOS[servicio][1])


def horarios_del_dia(fecha: date, duracion_cita: timedelta):
    if fecha.weekday() >= 5:
        return
    for apertura, cierre in HORARIO:
        inicio = datetime.combine(fecha, apertura, ZONA)
        limite = datetime.combine(fecha, cierre, ZONA)
        while inicio + duracion_cita <= limite:
            yield inicio
            inicio += PASO


def citas_del_dia(conexion: sqlite3.Connection, fecha: date) -> list[sqlite3.Row]:
    inicio = datetime.combine(fecha, time.min, ZONA)
    fin = inicio + timedelta(days=1)
    return conexion.execute(
        "SELECT * FROM citas WHERE inicio >= ? AND inicio < ? ORDER BY inicio, id",
        (inicio.isoformat(), fin.isoformat()),
    ).fetchall()


def crear_app(ruta: Path) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        inicializar(ruta)
        yield

    api = FastAPI(title="Agenda del consultorio · Prueba local", lifespan=lifespan)

    @api.get("/servicios")
    def listar_servicios():
        return [
            {"id": clave, "nombre": nombre, "duracion_minutos": minutos}
            for clave, (nombre, minutos) in SERVICIOS.items()
        ]

    @api.get("/disponibilidad")
    def disponibilidad(fecha: date, servicio: str):
        duracion_cita = duracion(servicio)
        with closing(conectar(ruta)) as conexion:
            ocupados = [
                (datetime.fromisoformat(cita["inicio"]), datetime.fromisoformat(cita["fin"]))
                for cita in citas_del_dia(conexion, fecha)
                if cita["estado"] == "reservada"
            ]
        ahora = datetime.now(ZONA)
        return {
            "fecha": fecha,
            "servicio": servicio,
            "horarios": [
                inicio
                for inicio in horarios_del_dia(fecha, duracion_cita)
                if inicio > ahora
                and not any(
                    inicio < fin_ocupado and inicio + duracion_cita > inicio_ocupado
                    for inicio_ocupado, fin_ocupado in ocupados
                )
            ],
        }

    @api.get("/citas")
    def listar_citas(fecha: date):
        with closing(conectar(ruta)) as conexion:
            return [dict(cita) for cita in citas_del_dia(conexion, fecha)]

    @api.post("/citas", status_code=201)
    def reservar(reserva: Reserva):
        duracion_cita = duracion(reserva.servicio)
        inicio = reserva.inicio.astimezone(ZONA)
        if inicio not in horarios_del_dia(inicio.date(), duracion_cita):
            raise HTTPException(422, "El inicio o la duración no encajan en el horario.")

        inicio_iso = inicio.isoformat()
        fin_iso = (inicio + duracion_cita).isoformat()
        with closing(conectar(ruta)) as conexion, conexion:
            # Serializa la verificación y la escritura incluso con dos solicitudes a la vez.
            conexion.execute("BEGIN IMMEDIATE")
            if inicio <= datetime.now(ZONA):
                raise HTTPException(422, "La cita debe ser futura.")
            cruce = conexion.execute(
                """
                SELECT 1 FROM citas
                WHERE estado = 'reservada' AND inicio < ? AND fin > ?
                LIMIT 1
                """,
                (fin_iso, inicio_iso),
            ).fetchone()
            if cruce is not None:
                raise HTTPException(409, "El horario ya está ocupado.")
            cursor = conexion.execute(
                """
                INSERT INTO citas (servicio, referencia, inicio, fin, estado)
                VALUES (?, ?, ?, ?, 'reservada')
                """,
                (reserva.servicio, reserva.referencia, inicio_iso, fin_iso),
            )
            return {
                "id": cursor.lastrowid,
                "servicio": reserva.servicio,
                "referencia": reserva.referencia,
                "inicio": inicio_iso,
                "fin": fin_iso,
                "estado": "reservada",
            }

    @api.post("/citas/{cita_id}/cancelar")
    def cancelar(cita_id: int):
        with closing(conectar(ruta)) as conexion, conexion:
            cita = conexion.execute(
                "UPDATE citas SET estado = 'cancelada' WHERE id = ? RETURNING *",
                (cita_id,),
            ).fetchone()
            if cita is None:
                raise HTTPException(404, "Cita no encontrada.")
            return dict(cita)

    return api


app = crear_app(Path(__file__).resolve().parent / "data" / "agenda.sqlite3")
