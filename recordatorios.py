"""Recordatorios con consentimiento y un registro por cita y horario."""

from datetime import datetime, timedelta
import logging
import os
import re

from fastapi import APIRouter, HTTPException

from agenda import ZONA, instante


logger = logging.getLogger(__name__)
VENTANA = timedelta(hours=24)


class Recordatorios:
    def __init__(self, agenda, canal):
        self.agenda = agenda
        self.canal = canal
        self.plantilla = os.getenv("AGENDA_WHATSAPP_RECORDATORIO_PLANTILLA", "").strip()
        self.idioma = os.getenv("AGENDA_WHATSAPP_RECORDATORIO_IDIOMA", "es").strip()
        if self.plantilla and not (
            re.fullmatch(r"[a-z0-9_]{1,256}", self.plantilla)
            and re.fullmatch(r"[a-z]{2,3}(?:_[A-Z]{2})?", self.idioma)
        ):
            raise ValueError("La plantilla o el idioma de recordatorios no son válidos.")

    def inicializar(self):
        with self.agenda.conexion() as cx:
            cx.execute("""
                CREATE TABLE IF NOT EXISTS recordatorios (
                    cita INTEGER NOT NULL REFERENCES citas(id), inicio TEXT NOT NULL,
                    estado TEXT NOT NULL, creado TEXT NOT NULL, PRIMARY KEY (cita, inicio)
                )
            """)

    @property
    def automaticos(self):
        return bool(self.canal.activo and self.plantilla)

    @staticmethod
    def _futuras(cx, ahora, limite):
        return cx.execute("""
            SELECT c.id, c.inicio, c.referencia, c.contacto, r.estado AS recordatorio
            FROM citas c LEFT JOIN recordatorios r ON c.id=r.cita AND c.inicio=r.inicio
            WHERE c.estado='reservada' AND c.acepta_recordatorio=1 AND c.contacto IS NOT NULL
                AND (c.seguimiento IS NULL OR c.seguimiento='confirmada')
                AND c.inicio > ? AND c.inicio <= ?
            ORDER BY c.inicio LIMIT 100
        """, (instante(ahora), instante(limite))).fetchall()

    def listar(self):
        ahora = datetime.now(ZONA)
        with self.agenda.conexion() as cx:
            filas = self._futuras(cx, ahora, ahora + timedelta(days=31))
        limite = instante(ahora + VENTANA)
        return {"automaticos": self.automaticos, "citas": [
            {
                "id": f["id"], "inicio": f["inicio"], "referencia": f["referencia"],
                "canal": "simulador" if f["contacto"].startswith("demo:") else "whatsapp",
                "estado": f["recordatorio"] or ("listo" if f["inicio"] <= limite else "programado"),
            }
            for f in filas
        ]}

    def simular(self, cita):
        ahora = datetime.now(ZONA)
        with self.agenda.conexion(escritura=True) as cx:
            fila = cx.execute("""
                SELECT inicio, contacto FROM citas WHERE id=? AND estado='reservada'
                AND (seguimiento IS NULL OR seguimiento='confirmada')
                AND acepta_recordatorio=1 AND contacto LIKE 'demo:%' AND inicio > ?
            """, (cita, instante(ahora))).fetchone()
            if not fila:
                raise HTTPException(404, "No hay una cita futura del simulador con recordatorio autorizado.")
            resultado = cx.execute(
                "INSERT OR IGNORE INTO recordatorios VALUES (?, ?, 'simulado', ?)",
                (cita, fila["inicio"], instante(ahora)),
            )
            if resultado.rowcount:
                inicio = datetime.fromisoformat(fila["inicio"])
                texto = f"Recordatorio de prueba: tu cita es el {inicio:%d/%m} a las {inicio:%H:%M}."
                cx.execute("""
                    INSERT INTO mensajes (contacto, origen, texto, creado)
                    VALUES (?, 'bot', ?, ?)
                """, (fila["contacto"], texto, instante(ahora)))
                cx.execute("UPDATE conversaciones SET actualizado=? WHERE contacto=?",
                           (instante(ahora), fila["contacto"]))

    def procesar(self):
        if not self.automaticos:
            return
        ahora = datetime.now(ZONA)
        with self.agenda.conexion(escritura=True) as cx:
            filas = self._futuras(cx, ahora + timedelta(minutes=10), ahora + VENTANA)
            candidatas = [
                f for f in filas if f["recordatorio"] is None and f["contacto"].startswith("wa:")
                and f["contacto"][3:] in self.canal.destinatarios
            ][:5]
        for fila in candidatas:
            condicion = (fila["id"], fila["inicio"])
            with self.agenda.conexion(escritura=True) as cx:
                vigente = cx.execute("""
                    SELECT 1 FROM citas WHERE id=? AND inicio=? AND estado='reservada'
                    AND (seguimiento IS NULL OR seguimiento='confirmada') AND acepta_recordatorio=1
                """, condicion).fetchone()
                if not vigente or not cx.execute(
                    "INSERT OR IGNORE INTO recordatorios VALUES (?, ?, 'enviando', ?)",
                    (*condicion, instante(datetime.now(ZONA))),
                ).rowcount:
                    continue
            inicio = datetime.fromisoformat(fila["inicio"])
            estado = "aceptado"
            try:
                self.canal.plantilla(fila["contacto"], self.plantilla, self.idioma,
                                     inicio.strftime("%d/%m/%Y"), inicio.strftime("%H:%M"))
            except HTTPException:
                # El proveedor pudo recibirlo aunque no respondiera. No duplicar un envío ambiguo.
                estado = "revisar"
                logger.warning("Meta no confirmó un recordatorio de prueba.")
            with self.agenda.conexion(escritura=True) as cx:
                cx.execute("UPDATE recordatorios SET estado=? WHERE cita=? AND inicio=?",
                           (estado, *condicion))


def rutas_recordatorios(recordatorios):
    api = APIRouter()

    @api.get("/recordatorios")
    def listar():
        return recordatorios.listar()

    @api.post("/recordatorios/{cita_id}/simular", status_code=204)
    def simular(cita_id: int):
        recordatorios.simular(cita_id)

    return api
