"""Adaptador para el número de prueba de WhatsApp Cloud API."""

import hashlib
import hmac
import json
import logging
import os
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
import httpx


logger = logging.getLogger(__name__)


class WhatsApp:
    def __init__(self, asistente):
        self.asistente = asistente
        self.numero = os.getenv("AGENDA_WHATSAPP_NUMBER_ID", "").strip()
        self.token = os.getenv("AGENDA_WHATSAPP_TOKEN", "").strip()
        self.verificacion = os.getenv("AGENDA_WHATSAPP_VERIFY_TOKEN", "").strip()
        self.secreto = os.getenv("AGENDA_WHATSAPP_APP_SECRET", "").strip()
        self.version = os.getenv("AGENDA_WHATSAPP_GRAPH_VERSION", "").strip()
        self.destinatarios = {
            n.strip() for n in os.getenv("AGENDA_WHATSAPP_DESTINATARIOS", "").split(",") if n.strip()
        }
        self.activo = bool(self.numero)
        if self.activo and not (
            re.fullmatch(r"\d{5,30}", self.numero)
            and re.fullmatch(r"v\d{1,3}\.\d", self.version)
            and self.token and self.verificacion and self.secreto
            and 1 <= len(self.destinatarios) <= 5
            and all(re.fullmatch(r"[0-9]{7,16}", n) for n in self.destinatarios)
        ):
            raise ValueError("Completa la configuración del número de prueba y sus destinatarios.")

    def inicializar(self):
        with self.asistente.agenda.conexion() as cx:
            cx.executescript("""
                CREATE TABLE IF NOT EXISTS whatsapp_entrantes (
                    id TEXT PRIMARY KEY, contacto TEXT NOT NULL, texto TEXT NOT NULL,
                    estado TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS wa_estado ON whatsapp_entrantes(estado);
            """)

    def firma_valida(self, cuerpo, cabecera):
        firma = hmac.new(self.secreto.encode(), cuerpo, hashlib.sha256).hexdigest()
        return hmac.compare_digest(("sha256=" + firma).encode(), cabecera.encode())

    def encolar(self, datos):
        entrantes = []
        for entrada in datos.get("entry", []):
            for cambio in entrada.get("changes", []):
                info = cambio.get("value", {})
                if info.get("metadata", {}).get("phone_number_id") != self.numero:
                    continue
                for mensaje in info.get("messages", []):
                    remitente = mensaje.get("from")
                    clave = mensaje.get("id")
                    if mensaje.get("type") != "text" or remitente not in self.destinatarios:
                        continue
                    texto = mensaje.get("text", {}).get("body", "").strip()[:500]
                    if texto and isinstance(clave, str) and 1 <= len(clave) <= 256:
                        entrantes.append((clave, "wa:" + remitente, texto))
        if entrantes:
            with self.asistente.agenda.conexion(escritura=True) as cx:
                cx.executemany(
                    "INSERT OR IGNORE INTO whatsapp_entrantes VALUES (?, ?, ?, 'pendiente')", entrantes
                )

    def enviar(self, contacto, texto):
        if contacto.startswith("demo:"):
            return
        return self._enviar(contacto, {"type": "text", "text": {"body": texto}})

    def plantilla(self, contacto, plantilla, idioma, fecha, hora):
        return self._enviar(contacto, {
            "type": "template",
            "template": {
                "name": plantilla, "language": {"code": idioma},
                "components": [{"type": "body", "parameters": [
                    {"type": "text", "text": fecha}, {"type": "text", "text": hora},
                ]}],
            },
        })

    def _enviar(self, contacto, contenido):
        numero = contacto.removeprefix("wa:")
        if not self.activo or numero not in self.destinatarios:
            raise HTTPException(503, "El contacto no está habilitado para WhatsApp de prueba.")
        url = f"https://graph.facebook.com/{self.version}/{self.numero}/messages"
        try:
            with httpx.Client(timeout=10, trust_env=False) as cliente:
                respuesta = cliente.post(url, headers={"Authorization": f"Bearer {self.token}"}, json={
                    "messaging_product": "whatsapp", "recipient_type": "individual", "to": numero,
                } | contenido)
                respuesta.raise_for_status()
            return respuesta.json()["messages"][0]["id"]
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as error:
            raise HTTPException(502, "Meta no confirmó el envío. Revisa WhatsApp Manager.") from error

    def _reclamar(self):
        with self.asistente.agenda.conexion(escritura=True) as cx:
            fila = cx.execute("""
                UPDATE whatsapp_entrantes SET estado='procesando'
                WHERE rowid=(
                    SELECT rowid FROM whatsapp_entrantes WHERE estado='pendiente' ORDER BY rowid LIMIT 1
                ) RETURNING *
            """).fetchone()
        return fila

    def procesar(self):
        if not self.activo:
            return
        for _ in range(5):
            fila = self._reclamar()
            if fila is None:
                return
            estado = "procesado"
            try:
                texto = self.asistente.procesar(fila["contacto"], fila["texto"])
                if texto:
                    self.enviar(fila["contacto"], texto)
            except Exception as error:
                # Evita reejecutar acciones si la red falló luego de guardar una cita.
                estado = "revisar"
                logger.warning("Un mensaje de WhatsApp requiere revisión (%s).", type(error).__name__)
            with self.asistente.agenda.conexion(escritura=True) as cx:
                cx.execute(
                    "UPDATE whatsapp_entrantes SET estado=?, texto='' WHERE id=?",
                    (estado, fila["id"]),
                )

    def estado(self):
        with self.asistente.agenda.conexion() as cx:
            cuentas = dict(cx.execute("SELECT estado, COUNT(*) FROM whatsapp_entrantes GROUP BY estado"))
        return {"activo": self.activo, "pendientes": cuentas.get("pendiente", 0),
                "revisar": cuentas.get("revisar", 0) + cuentas.get("procesando", 0)}


def rutas_whatsapp(canal):
    api = APIRouter()

    @api.get("/integraciones")
    def integraciones():
        return {
            "whatsapp": canal.estado(),
            "ollama": bool(os.getenv("AGENDA_OLLAMA_MODEL", "").strip()),
        }

    @api.get("/webhooks/whatsapp", include_in_schema=False)
    def verificar(request: Request):
        if not canal.activo:
            raise HTTPException(404)
        params = request.query_params
        token = params.get("hub.verify_token", "")
        challenge = params.get("hub.challenge")
        if params.get("hub.mode") != "subscribe" or challenge is None or not hmac.compare_digest(
            token.encode(), canal.verificacion.encode()
        ):
            raise HTTPException(403)
        return PlainTextResponse(challenge)

    @api.post("/webhooks/whatsapp", include_in_schema=False)
    async def evento(request: Request):
        if not canal.activo:
            raise HTTPException(404)
        cuerpo = bytearray()
        async for trozo in request.stream():
            cuerpo.extend(trozo)
            if len(cuerpo) > 512_000:
                raise HTTPException(413)
        if not canal.firma_valida(cuerpo, request.headers.get("X-Hub-Signature-256", "")):
            raise HTTPException(403)
        try:
            canal.encolar(json.loads(cuerpo))
        except (AttributeError, TypeError, ValueError):
            raise HTTPException(400, "Evento inválido.") from None
        return {"recibido": True}

    return api
