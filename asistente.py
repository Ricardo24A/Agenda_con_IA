"""Conversación de citas. El modelo sugiere datos; la agenda valida los cambios."""

from datetime import date, datetime, timedelta
import json
import os
import re
from threading import Lock
from unicodedata import normalize

import httpx
from fastapi import HTTPException

from agenda import ZONA, instante, ESTADOS_ACTIVOS


DIAS = ("lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo")
AYUDA = (
    "Soy el asistente de citas. Puedes pedirme una reserva, confirmar, reprogramar "
    "o cancelar una cita. Escribe «recepción» para hablar con una persona."
)


def normalizar(texto):
    return "".join(c for c in normalize("NFKD", texto.lower()) if not 0x300 <= ord(c) <= 0x36F)


def rotulo(inicio):
    dt = datetime.fromisoformat(inicio)
    return dt.strftime("%d/%m a las %H:%M")


def buscar_fecha(texto, hoy):
    encontrada = re.search(r"\b\d{4}-\d{2}-\d{2}\b", texto)
    if encontrada:
        try:
            return date.fromisoformat(encontrada.group())
        except ValueError:
            return None
    encontrada = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b", texto)
    if encontrada:
        dia, mes, anio = encontrada.groups()
        try:
            candidata = date(int(anio) if anio else hoy.year, int(mes), int(dia))
            return candidata.replace(year=hoy.year + 1) if not anio and candidata < hoy else candidata
        except ValueError:
            return None
    if "pasado manana" in texto:
        return hoy + timedelta(days=2)
    sin_periodo = re.sub(r"(por la|en la|de la) manana", "", texto)
    if re.search(r"\bmanana\b", sin_periodo):
        return hoy + timedelta(days=1)
    if re.search(r"\bhoy\b", texto):
        return hoy
    for numero, dia in enumerate(DIAS):
        if re.search(r"\b" + dia + r"\b", texto):
            dias = (numero - hoy.weekday()) % 7
            return hoy + timedelta(days=dias or (7 if "proximo" in texto else 0))
    return None


def extraer(texto, servicios, hoy):
    limpio = normalizar(texto)
    opcion = next((s["id"] for s in servicios if re.search(
        r"\b" + re.escape(normalizar(s["nombre"])) + r"\b", limpio
    )), None)
    fecha = buscar_fecha(limpio, hoy)
    periodo = "tarde" if "tarde" in limpio else "manana" if re.search(
        r"(por la|en la|de la) manana", limpio
    ) else None
    modelo = os.getenv("AGENDA_OLLAMA_MODEL", "").strip()
    if not modelo or (opcion and fecha):
        return opcion, fecha, periodo

    # El modelo devuelve sugerencias de catálogo y fecha. Nunca recibe herramientas de escritura.
    catalogo = {servicio["id"]: servicio["nombre"] for servicio in servicios}
    esquema = {
        "type": "object",
        "properties": {
            "servicio": {"type": ["string", "null"], "enum": [*catalogo, None]},
            "fecha": {"type": ["string", "null"]},
            "periodo": {"enum": ["tarde", "manana", None]},
        },
        "required": ["servicio", "fecha", "periodo"], "additionalProperties": False,
    }
    try:
        with httpx.Client(timeout=8, trust_env=False) as cliente:
            r = cliente.post("http://127.0.0.1:11434/api/chat", json={
                "model": modelo, "stream": False, "format": esquema, "options": {"temperature": 0},
                "messages": [
                    {"role": "system", "content": (
                        f"Extrae datos para una cita. Hoy es {hoy}, zona de Ecuador. "
                        f"Servicios permitidos: {json.dumps(catalogo, ensure_ascii=False)}. "
                        "Fecha en YYYY-MM-DD si es clara; null si falta. No inventes datos."
                    )},
                    {"role": "user", "content": texto},
                ],
            })
            r.raise_for_status()
        datos = json.loads(r.json()["message"]["content"])
        sugerida = datos.get("fecha")
        fecha = fecha or (date.fromisoformat(sugerida) if isinstance(sugerida, str) else None)
        servicio = datos.get("servicio")
        periodo_sugerido = datos.get("periodo")
        return (
            opcion or (servicio if isinstance(servicio, str) and servicio in catalogo else None),
            fecha,
            periodo or (periodo_sugerido if periodo_sugerido in ("tarde", "manana") else None),
        )
    except (httpx.HTTPError, KeyError, AttributeError, ValueError, TypeError):
        return opcion, fecha, periodo


class Asistente:
    def __init__(self, agenda):
        self.agenda = agenda
        # Una instancia local opera con un solo worker. Los bloqueos se comparten por conversación.
        self._locks = [Lock() for _ in range(32)]

    def inicializar(self):
        with self.agenda.conexion() as cx:
            cx.executescript("""
                CREATE TABLE IF NOT EXISTS conversaciones (
                    contacto TEXT PRIMARY KEY, estado TEXT NOT NULL,
                    pendiente INTEGER NOT NULL, actualizado TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS mensajes (
                    id INTEGER PRIMARY KEY, contacto TEXT NOT NULL REFERENCES conversaciones(contacto),
                    origen TEXT NOT NULL, texto TEXT NOT NULL, creado TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS mensajes_contacto ON mensajes(contacto, id);
            """)

    def bloqueo(self, contacto):
        return self._locks[hash(contacto) % len(self._locks)]

    def _guardar(self, contacto, estado, mensajes):
        ahora = instante(datetime.now(ZONA))
        with self.agenda.conexion(escritura=True) as cx:
            cx.execute("""
                INSERT INTO conversaciones VALUES (?, ?, ?, ?)
                ON CONFLICT(contacto) DO UPDATE SET estado=excluded.estado,
                    pendiente=excluded.pendiente, actualizado=excluded.actualizado
            """, (contacto, json.dumps(estado), estado.get("fase") == "humano", ahora))
            cx.executemany("""
                INSERT INTO mensajes (contacto, origen, texto, creado) VALUES (?, ?, ?, ?)
            """, [(contacto, origen, texto, ahora) for origen, texto in mensajes])
            cx.execute("""
                DELETE FROM mensajes WHERE contacto=? AND id NOT IN (
                    SELECT id FROM mensajes WHERE contacto=? ORDER BY id DESC LIMIT 50
                )
            """, (contacto, contacto))

    def historial(self, contacto):
        with self.agenda.conexion() as cx:
            return [dict(fila) for fila in cx.execute("""
                SELECT origen, texto, creado FROM mensajes WHERE contacto=? ORDER BY id
            """, (contacto,))]

    def estado(self, contacto):
        with self.agenda.conexion() as cx:
            fila = cx.execute("SELECT estado FROM conversaciones WHERE contacto=?", (contacto,)).fetchone()
        return json.loads(fila[0]) if fila else {}

    def bandeja(self):
        with self.agenda.conexion() as cx:
            return [
                dict(fila) | {"pendiente": bool(fila["pendiente"])}
                for fila in cx.execute("""
                    SELECT contacto, pendiente, actualizado FROM conversaciones
                    ORDER BY pendiente DESC, actualizado DESC LIMIT 100
                """)
            ]

    def recepcion(self, contacto, texto, enviar):
        with self.bloqueo(contacto):
            estado = self.estado(contacto)
            if estado.get("fase") != "humano":
                raise HTTPException(409, "Selecciona Tomar conversación antes de responder.")
            enviar(contacto, texto)
            self._guardar(contacto, estado, [("recepcion", texto)])

    def transferir(self, contacto, humano):
        with self.bloqueo(contacto):
            if not self.estado(contacto):
                with self.agenda.conexion() as cx:
                    if not cx.execute("SELECT 1 FROM conversaciones WHERE contacto=?", (contacto,)).fetchone():
                        raise HTTPException(404, "Conversación no encontrada.")
            self._guardar(contacto, {"fase": "humano"} if humano else {}, [])

    def procesar(self, contacto, mensaje):
        with self.bloqueo(contacto):
            estado = self.estado(contacto)
            estado, respuesta = self._procesar(contacto, estado, mensaje)
            mensajes = [("paciente", mensaje)]
            if respuesta:
                mensajes.append(("bot", respuesta))
            self._guardar(contacto, estado, mensajes)
            return respuesta

    def _procesar(self, contacto, estado, mensaje):
        texto = normalizar(mensaje.strip())
        fase = estado.get("fase")
        if fase == "humano":
            return estado, None
        pide_recepcion = bool(re.fullmatch(r"(?:recepcion|humano|persona)[.!?]*", texto) or re.search(
            r"\b(?:hablar|comunicarme|necesito|quiero|quisiera|pasame|derivame)\b"
            r".{0,34}\b(?:recepcion|humano|persona)\b", texto
        ))
        if pide_recepcion or re.search(r"\b(urgencia|dolor|sangrado|diagnostico)\b", texto):
            return {"fase": "humano"}, "Dejé tu mensaje para recepción. Para atención urgente, llama al consultorio."
        if texto in {"menu", "reiniciar", "volver"}:
            return {}, AYUDA
        if fase == "citas":
            return self._elegir_cita(estado, texto)
        if fase == "nombre":
            if not re.search(r"[a-z]", texto) or len(mensaje.strip()) > 80:
                return estado, "Escribe un nombre o referencia de hasta 80 caracteres."
            estado.update(fase="validar", referencia=mensaje.strip())
            return estado, self._confirmacion_turno(estado)
        if fase == "validar":
            return self._validar(contacto, estado, texto)
        if fase == "turnos" and texto.isdecimal():
            indice = int(texto) - 1
            if not 0 <= indice < len(estado["opciones"]):
                return estado, "Selecciona uno de los números ofrecidos."
            estado["inicio"] = estado["opciones"][indice]
            if estado.get("cita"):
                estado.update(fase="validar", accion="mover")
                return estado, self._confirmacion_turno(estado)
            estado.update(fase="nombre", accion="reservar")
            return estado, "¿A nombre de quién agendo la cita?"
        if fase not in {"solicitud", "turnos"}:
            operaciones = {
                "cancel": "cancelar", "reprogram": "mover",
                "mover": "mover", "confirm": "confirmar", "recordar": "recordar",
            }
            operacion = next((valor for clave, valor in operaciones.items() if clave in texto), None)
            if operacion:
                citas = self.agenda.proximas(contacto)
                if not citas:
                    return {}, "No encontré citas futuras de esta conversación. Escribe «reservar» para crear una."
                opciones = "\n".join(f"{i}. {rotulo(c['inicio'])}" for i, c in enumerate(citas, 1))
                return {"fase": "citas", "accion": operacion, "citas": citas}, "Elige el número de tu cita:\n" + opciones
            if re.search(r"\b(hola|buenas|ayuda|inicio)\b", texto) and len(texto.split()) <= 2:
                return {}, AYUDA
            if texto in {"servicios", "catalogo"}:
                catalogo = ", ".join(s["nombre"] for s in self.agenda.servicios())
                return {}, "Servicios disponibles: " + (catalogo or "consulta con recepción.")
        if not fase and not re.search(r"\b(cita|agendar|agenda|reservar|reserva|turno|quiero|quisiera)\b", texto):
            catalogo = self.agenda.servicios()
            if not any(normalizar(s["nombre"]) in texto for s in catalogo):
                return {}, AYUDA
        return self._ofrecer(estado, mensaje)

    def _elegir_cita(self, estado, texto):
        if not texto.isdecimal() or not 1 <= int(texto) <= len(estado["citas"]):
            return estado, "Elige el número de la cita que quieres gestionar."
        cita = estado["citas"][int(texto) - 1]
        accion = estado["accion"]
        datos = {"cita": cita["id"], "accion": accion, "servicio": cita["servicio"],
                 "referencia": cita["referencia"], "inicio": cita["inicio"]}
        if accion == "mover":
            return datos | {"fase": "solicitud"}, "¿Qué fecha te viene bien para mover la cita?"
        return datos | {"fase": "validar"}, (
            f"¿Quieres {accion} la cita del {rotulo(cita['inicio'])}? Responde sí o no."
        )

    def _ofrecer(self, estado, mensaje):
        servicios = self.agenda.servicios()
        hoy = datetime.now(ZONA).date()
        servicio, fecha, periodo = extraer(mensaje, servicios, hoy)
        if estado.get("cita"):
            servicio = estado["servicio"]
        else:
            servicio = servicio or estado.get("servicio")
        fecha = fecha or (date.fromisoformat(estado["fecha"]) if estado.get("fecha") else None)
        estado.update(fase="solicitud", servicio=servicio, fecha=fecha.isoformat() if fecha else None)
        if not servicio:
            disponibles = ", ".join(s["nombre"] for s in servicios)
            if not disponibles:
                return {}, "Por ahora no hay servicios disponibles. Escribe «recepción» para consultar."
            return estado, f"¿Para qué servicio? Por ahora tenemos {disponibles}."
        if not fecha or not 0 <= (fecha - hoy).days <= 365:
            estado["fecha"] = None
            return estado, "¿Para qué fecha? Puedes escribir un día o usar AAAA-MM-DD."
        if servicio not in {s["id"] for s in servicios}:
            return {}, "Ese servicio ya no está disponible. Escribe «recepción» para cambiar tu cita."
        estado["periodo"] = periodo or estado.get("periodo")
        horarios = self.agenda.disponibilidad(fecha, servicio, estado.get("cita", 0))
        if estado["periodo"] == "manana":
            horarios = [h for h in horarios if h.hour < 12]
        elif estado["periodo"] == "tarde":
            horarios = [h for h in horarios if h.hour >= 12]
        if estado.get("cita"):
            horarios = [h for h in horarios if instante(h) != estado.get("inicio")]
        opciones = [instante(h) for h in horarios[:3]]
        if not opciones:
            estado.update(fecha=None, periodo=None)
            return estado, "No encontré turnos en esa franja. Dime otra fecha u horario."
        estado.update(fase="turnos", opciones=opciones)
        salida = "\n".join(f"{i}. {rotulo(h)}" for i, h in enumerate(opciones, 1))
        return estado, "Estos turnos están disponibles:\n" + salida + "\nResponde con un número."

    @staticmethod
    def _confirmacion_turno(estado):
        accion = "mover la cita" if estado["accion"] == "mover" else "reservar"
        return f"¿Confirmas {accion} para {estado['referencia']} el {rotulo(estado['inicio'])}? Responde sí o no."

    def _validar(self, contacto, estado, texto):
        if texto in {"no", "n"}:
            return {}, "De acuerdo. Dejé la agenda como estaba."
        if texto not in {"si", "s", "confirmo", "acepto"}:
            return estado, "Responde sí para hacer el cambio, o no para salir."
        accion = estado["accion"]
        try:
            if accion in {"reservar", "mover"}:
                cita = self.agenda.reservar(
                    estado["servicio"], datetime.fromisoformat(estado["inicio"]), estado["referencia"],
                    contacto=contacto, cita_id=estado.get("cita"),
                )
                return {}, (
                    f"Cita {'reprogramada' if accion == 'mover' else 'reservada'} "
                    f"para el {rotulo(cita['inicio'])}. Escribe «recordar» si quieres un recordatorio."
                )
            if accion == "recordar":
                if self.agenda.autorizar_recordatorio(estado["cita"], contacto):
                    return {}, "Registré tu permiso para el recordatorio de esa cita."
                return {}, "Esa cita ya no está disponible."
            self.agenda.cambiar_estado(
                estado["cita"], "cancelada" if accion == "cancelar" else "confirmada", contacto=contacto,
            )
            return {}, "Cita cancelada." if accion == "cancelar" else "Asistencia confirmada."
        except HTTPException as error:
            if accion in {"reservar", "mover"} and error.status_code == 409:
                return {}, "Ese turno acaba de ocuparse. Escribe «reservar» o «reprogramar» para elegir otro."
            return {}, str(error.detail)
