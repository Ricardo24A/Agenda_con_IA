import hashlib
import hmac
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from agenda import Agenda
from app import crear_app
from asistente import Asistente
from whatsapp import WhatsApp


class WhatsAppTests(TestCase):
    def test_firma_lista_de_prueba_y_evento_repetido(self):
        configuracion = {
            "AGENDA_WHATSAPP_NUMBER_ID": "12345",
            "AGENDA_WHATSAPP_TOKEN": "ficticio",
            "AGENDA_WHATSAPP_VERIFY_TOKEN": "verificador",
            "AGENDA_WHATSAPP_APP_SECRET": "secreto-local",
            "AGENDA_WHATSAPP_GRAPH_VERSION": "v99.0",
            "AGENDA_WHATSAPP_DESTINATARIOS": "593000000001",
            "AGENDA_PANEL_PASSWORD": "prueba-de-recepcion",
        }
        url = "/webhooks/whatsapp"
        with patch.dict("os.environ", configuracion), TemporaryDirectory() as directorio:
            ruta = Path(directorio) / "agenda.sqlite3"
            with patch.object(WhatsApp, "enviar") as enviar, TestClient(crear_app(ruta)) as cliente:
                self.assertEqual(cliente.get("/").status_code, 401)
                self.assertEqual(cliente.get("/integraciones", auth=(
                    "recepcion", configuracion["AGENDA_PANEL_PASSWORD"],
                )).status_code, 200)
                challenge = cliente.get(url, params={
                    "hub.mode": "subscribe", "hub.verify_token": "verificador", "hub.challenge": "123",
                })
                self.assertEqual(challenge.text, "123")
                cuerpo = json.dumps({"entry": [{"changes": [{"value": {
                    "metadata": {"phone_number_id": "12345"},
                    "messages": [
                        {"id": "permitido", "type": "text", "from": "593000000001", "text": {"body": "Hola"}},
                        {"id": "ajeno", "type": "text", "from": "593000000099", "text": {"body": "Hola"}},
                    ],
                }}]}]}).encode()
                firma = hmac.new(b"secreto-local", cuerpo, hashlib.sha256).hexdigest()
                self.assertEqual(cliente.post(url, content=cuerpo).status_code, 403)
                for _ in range(2):
                    self.assertEqual(cliente.post(url, content=cuerpo, headers={
                        "X-Hub-Signature-256": "sha256=" + firma,
                    }).status_code, 200)
                asistente = Asistente(Agenda(ruta))
                WhatsApp(asistente).procesar()
                self.assertEqual(len(asistente.historial("wa:593000000001")), 2)
                self.assertEqual(asistente.historial("wa:593000000099"), [])
                enviar.assert_called_once()
