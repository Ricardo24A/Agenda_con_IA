from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from uuid import uuid4

from fastapi.testclient import TestClient

from app import ZONA, crear_app


class AgendaTests(TestCase):
    def setUp(self):
        temporal = TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        self.ruta = Path(temporal.name) / "agenda.sqlite3"
        self.cliente = self.enterContext(TestClient(crear_app(self.ruta)))
        self.fecha = datetime.now(ZONA).date() + timedelta(days=1)
        while self.fecha.weekday() >= 5:
            self.fecha += timedelta(days=1)
        self.inicio = f"{self.fecha}T09:00:00-05:00"

    def reservar(self, inicio=None, servicio="limpieza"):
        return self.cliente.post(
            "/citas",
            json={
                "servicio": servicio,
                "inicio": inicio or self.inicio,
                "referencia": "Paciente de prueba",
            },
        )

    def horarios(self):
        respuesta = self.cliente.get(
            "/disponibilidad", params={"fecha": str(self.fecha), "servicio": "limpieza"}
        )
        self.assertEqual(respuesta.status_code, 200)
        return respuesta.json()["horarios"]

    def test_reservar_y_listar_persiste_al_reiniciar(self):
        creada = self.reservar()
        self.assertEqual(creada.status_code, 201)
        self.assertEqual(creada.json()["fin"], f"{self.fecha}T09:45:00-05:00")
        with TestClient(crear_app(self.ruta)) as nuevo_cliente:
            agenda = nuevo_cliente.get("/citas", params={"fecha": str(self.fecha)})
        self.assertEqual(agenda.json(), [creada.json()])
        self.assertNotIn(self.inicio, self.horarios())

    def test_cruce_parcial_y_horario_siguiente(self):
        self.assertEqual(self.reservar().status_code, 201)
        self.assertEqual(self.reservar(f"{self.fecha}T09:30:00-05:00", "revision").status_code, 409)
        self.assertEqual(self.reservar(f"{self.fecha}T10:00:00-05:00", "revision").status_code, 201)

    def test_dos_reservas_simultaneas_solo_crean_una_cita(self):
        barrera = Barrier(2, timeout=5)

        def intentar():
            barrera.wait()
            return self.reservar().status_code

        with ThreadPoolExecutor(max_workers=2) as hilos:
            intentos = [hilos.submit(intentar) for _ in range(2)]
        self.assertCountEqual([intento.result() for intento in intentos], [201, 409])

    def test_cancelar_libera_el_horario(self):
        cita_id = self.reservar().json()["id"]
        for _ in range(2):
            respuesta = self.cliente.post(f"/citas/{cita_id}/cancelar")
            self.assertEqual(respuesta.status_code, 200)
            self.assertEqual(respuesta.json()["estado"], "cancelada")
        self.assertIn(self.inicio, self.horarios())
        self.assertEqual(self.reservar().status_code, 201)

    def test_rechaza_servicios_y_horarios_invalidos(self):
        self.assertEqual(self.reservar(servicio="inexistente").status_code, 404)
        # Una limpieza de 45 minutos sobrepasaría el cierre de las 12:00.
        self.assertEqual(self.reservar(f"{self.fecha}T11:30:00-05:00").status_code, 422)
        self.assertEqual(self.reservar(f"{self.fecha}T09:00:00").status_code, 422)
        pasada = self.fecha - timedelta(days=7)
        self.assertEqual(self.reservar(f"{pasada}T09:00:00-05:00").status_code, 422)

    def test_reprogramar_no_libera_la_cita_si_el_nuevo_turno_esta_ocupado(self):
        primera = self.reservar().json()
        ocupada = f"{self.fecha}T10:00:00-05:00"
        self.assertEqual(self.reservar(ocupada).status_code, 201)
        url = f"/citas/{primera['id']}"
        cambios = {"inicio": ocupada, "referencia": "La misma cita", "servicio": "limpieza"}
        self.assertEqual(self.cliente.put(url, json=cambios).status_code, 409)
        self.assertNotIn(self.inicio, self.horarios())
        cambios["inicio"] = f"{self.fecha}T11:00:00-05:00"
        movida = self.cliente.put(url, json=cambios)
        self.assertEqual(movida.status_code, 200)
        self.assertEqual(movida.json()["id"], primera["id"])
        self.assertIn(self.inicio, self.horarios())

    def test_configurar_tramos_servicios_y_bloquear(self):
        dia = self.fecha.weekday()
        self.assertEqual(self.cliente.put(f"/horarios/{dia}", json=[
            {"inicio": "09:00", "fin": "11:00"},
            {"inicio": "10:30", "fin": "11:30"},
        ]).status_code, 422)
        self.assertEqual(self.cliente.put(f"/horarios/{dia}", json=[
            {"inicio": "09:00", "fin": "11:00"},
        ]).status_code, 204)
        self.assertEqual(self.cliente.put("/servicios/control", json={
            "nombre": "Control", "duracion_minutos": 30,
        }).status_code, 204)
        bloqueo = self.cliente.post("/bloqueos", json={
            "inicio": self.inicio, "fin": f"{self.fecha}T09:30:00-05:00", "motivo": "Reunión",
        })
        self.assertEqual(bloqueo.status_code, 201)
        self.assertEqual(self.reservar(servicio="control").status_code, 409)
        self.assertEqual(self.cliente.delete(f"/bloqueos/{bloqueo.json()['id']}").status_code, 204)
        cita = self.reservar(servicio="control")
        self.assertEqual(cita.status_code, 201)
        self.assertEqual(self.cliente.patch(f"/citas/{cita.json()['id']}", json={
            "estado": "confirmada",
        }).json()["estado"], "confirmada")

    def test_simulador_reserva_solo_al_confirmar_y_puede_cancelar(self):
        chat = f"/asistente/{uuid4()}"

        def enviar(texto):
            respuesta = self.cliente.post(chat, json={"texto": texto})
            self.assertEqual(respuesta.status_code, 200)
            return respuesta.json()["respuesta"]

        def citas():
            return self.cliente.get("/citas", params={"fecha": str(self.fecha)}).json()

        self.assertIn("09:00", enviar(f"Quisiera una limpieza el {self.fecha}"))
        opciones = self.cliente.get(chat).json()["acciones"]
        self.assertEqual(opciones[0]["valor"], "1")
        self.assertIn("09:00", opciones[0]["texto"])
        self.assertIn("nombre", enviar("1"))
        self.assertEqual(self.cliente.get(chat).json()["acciones"], [])
        self.assertIn("Confirma", enviar("Paciente demo de recepción"))
        self.assertEqual([a["valor"] for a in self.cliente.get(chat).json()["acciones"]], ["sí", "no"])
        self.assertEqual(citas(), [])
        self.assertIn("Cita reservada", enviar("sí"))
        self.assertEqual(citas()[0]["canal"], "simulador")
        self.assertIn("número", enviar("recordar"))
        enviar("1")
        self.assertIn("permiso", enviar("sí"))
        self.assertTrue(citas()[0]["recordatorio"])
        fila = self.cliente.get("/recordatorios").json()["citas"][0]
        recordatorio = f"/recordatorios/{fila['id']}/simular"
        for _ in range(2):
            self.assertEqual(self.cliente.post(recordatorio).status_code, 204)
        mensajes = self.cliente.get(chat).json()["mensajes"]
        self.assertEqual(sum(m["texto"].startswith("Recordatorio de prueba") for m in mensajes), 1)
        self.assertEqual(self.cliente.get("/recordatorios").json()["citas"][0]["estado"], "simulado")
        self.assertIn("número", enviar("quiero cancelar"))
        self.assertIn("cancelar", enviar("1"))
        self.assertIn("cancelada", enviar("sí"))
        self.assertEqual(citas()[0]["estado"], "cancelada")

    def test_reprogramacion_por_chat_conserva_la_misma_cita(self):
        chat = f"/asistente/{uuid4()}"

        def enviar(texto):
            return self.cliente.post(chat, json={"texto": texto}).json()["respuesta"]

        for entrada in (f"Quiero una revisión el {self.fecha}", "1", "Caso ficticio", "sí"):
            enviar(entrada)
        anterior = self.cliente.get("/citas", params={"fecha": str(self.fecha)}).json()[0]
        otro_dia = self.fecha + timedelta(days=7)
        self.assertIn("número", enviar("reprogramar"))
        self.assertIn("fecha", enviar("1"))
        self.assertIn("turnos", enviar(str(otro_dia)))
        self.assertIn("Confirma", enviar("1"))
        self.assertIn("reprogramada", enviar("sí"))
        movida = self.cliente.get("/citas", params={"fecha": str(otro_dia)}).json()[0]
        self.assertEqual(movida["id"], anterior["id"])

    def test_simulador_deriva_a_recepcion_y_permite_responder(self):
        id_demo = uuid4()
        chat = f"/asistente/{id_demo}"
        r = self.cliente.post(chat, json={"texto": "Necesito recepción"})
        self.assertTrue(r.json()["pendiente"])
        contacto = self.cliente.get("/conversaciones").json()[0]["contacto"]
        r = self.cliente.post(f"/conversaciones/{contacto}/responder", json={"texto": "Te atiende recepción."})
        self.assertEqual(r.status_code, 204)
        historial = self.cliente.get(chat).json()["mensajes"]
        self.assertEqual(historial[-1]["origen"], "recepcion")
        r = self.cliente.post(f"/conversaciones/{contacto}/control", json={"humano": False})
        self.assertEqual(r.status_code, 204)
        self.assertFalse(self.cliente.get("/conversaciones").json()[0]["pendiente"])
