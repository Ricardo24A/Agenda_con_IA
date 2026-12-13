"""Abre el panel local una vez que FastAPI está listo."""

import json
import socket
from threading import Event, Thread
from time import monotonic
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener
import webbrowser


HOST = "127.0.0.1"
PORT = 8000
URL = f"http://{HOST}:{PORT}"
HTTP = build_opener(ProxyHandler({}))


def agenda_lista():
    try:
        with HTTP.open(URL + "/salud", timeout=0.5) as respuesta:
            return json.load(respuesta) == {"aplicacion": "agenda-con-ia", "estado": "lista"}
    except HTTPError as error:
        # Las instalaciones con contraseña protegen también la ruta de salud.
        return error.code == 401 and error.headers.get("WWW-Authenticate", "").startswith(
            'Basic realm="Recepcion"'
        )
    except (OSError, ValueError):
        return False


def abrir():
    try:
        webbrowser.open(URL)
    except (webbrowser.Error, OSError):
        pass
    print(f"Panel disponible en {URL}", flush=True)


def iniciar():
    try:
        with socket.create_connection((HOST, PORT), timeout=0.5):
            ocupado = True
    except OSError:
        ocupado = False
    if ocupado:
        if agenda_lista():
            abrir()
            return 0
        print(f"El puerto {PORT} está en uso. Cierra la aplicación que lo ocupa y vuelve a intentar.")
        return 1

    try:
        import uvicorn
    except ModuleNotFoundError:
        print("Instala los requisitos primero con: python -m pip install -r requirements.txt")
        return 1

    detener = Event()

    def esperar_servidor():
        limite = monotonic() + 15
        while not detener.is_set() and monotonic() < limite:
            if agenda_lista():
                abrir()
                return
            detener.wait(0.2)
        if not detener.is_set():
            print(f"El servidor tarda en responder. Revisa esta ventana y prueba {URL}.", flush=True)

    Thread(target=esperar_servidor, daemon=True).start()
    print("Iniciando Agenda con IA. Mantén esta ventana abierta mientras uses el panel.", flush=True)
    try:
        uvicorn.run("app:app", host=HOST, port=PORT, access_log=False)
    finally:
        detener.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(iniciar())
