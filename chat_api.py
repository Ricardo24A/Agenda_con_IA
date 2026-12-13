from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StringConstraints

from asistente import AYUDA, rotulo


TextoChat = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
IdDemo = Annotated[str, StringConstraints(pattern=r"^[0-9a-f-]{36}$")]
Contacto = Annotated[str, StringConstraints(pattern=r"^(demo:[0-9a-f-]{36}|wa:[0-9]{7,16})$")]


class Mensaje(BaseModel):
    texto: TextoChat


class Control(BaseModel):
    humano: bool


def acciones_demo(estado):
    fase = estado.get("fase")
    if fase == "validar":
        return [{"valor": "sí", "texto": "Sí, confirmar"}, {"valor": "no", "texto": "No, volver"}]
    if fase == "turnos":
        opciones = estado["opciones"]
    elif fase == "citas":
        opciones = [cita["inicio"] for cita in estado["citas"]]
    else:
        opciones = []
    return [{"valor": str(i), "texto": rotulo(inicio)} for i, inicio in enumerate(opciones, 1)]


def rutas_chat(asistente, enviar):
    api = APIRouter()

    @api.get("/asistente/{identificador}")
    def historial(identificador: IdDemo):
        contacto = "demo:" + identificador
        estado = asistente.estado(contacto)
        return {"saludo": AYUDA, "mensajes": asistente.historial(contacto),
                "pendiente": estado.get("fase") == "humano", "acciones": acciones_demo(estado)}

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
