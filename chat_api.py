from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StringConstraints

from asistente import AYUDA


TextoChat = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
IdDemo = Annotated[str, StringConstraints(pattern=r"^[0-9a-f-]{36}$")]
Contacto = Annotated[str, StringConstraints(pattern=r"^(demo:[0-9a-f-]{36}|wa:[0-9]{7,16})$")]


class Mensaje(BaseModel):
    texto: TextoChat


class Control(BaseModel):
    humano: bool


def rutas_chat(asistente, enviar):
    api = APIRouter()

    @api.get("/asistente/{identificador}")
    def historial(identificador: IdDemo):
        return {"saludo": AYUDA, "mensajes": asistente.historial("demo:" + identificador)}

    @api.post("/asistente/{identificador}")
    def mensaje(identificador: IdDemo, cuerpo: Mensaje):
        contacto = "demo:" + identificador
        respuesta = asistente.procesar(contacto, cuerpo.texto)
        return {"respuesta": respuesta, "pendiente": asistente.estado(contacto).get("fase") == "humano"}

    @api.get("/conversaciones")
    def conversaciones():
        return asistente.bandeja()

    @api.get("/conversaciones/{contacto}")
    def leer(contacto: Contacto):
        return asistente.historial(contacto)

    @api.post("/conversaciones/{contacto}/control", status_code=204)
    def controlar(contacto: Contacto, control: Control):
        asistente.transferir(contacto, control.humano)

    @api.post("/conversaciones/{contacto}/responder", status_code=204)
    def responder(contacto: Contacto, mensaje: Mensaje):
        asistente.recepcion(contacto, mensaje.texto, enviar)

    return api
