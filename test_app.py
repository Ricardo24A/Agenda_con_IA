from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase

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
