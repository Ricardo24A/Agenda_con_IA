"""El panel se protege con una cuenta de recepción al habilitar WhatsApp."""

from base64 import b64encode
import hmac
from urllib.parse import urlsplit

from fastapi.responses import JSONResponse


def proteger_panel(api, password):
    if not password:
        return
    if len(password) < 12:
        raise ValueError("AGENDA_PANEL_PASSWORD requiere al menos 12 caracteres.")
    esperado = b64encode(("recepcion:" + password).encode())

    @api.middleware("http")
    async def autenticar(request, siguiente):
        if request.url.path == "/webhooks/whatsapp":
            return await siguiente(request)
        tipo, _, valor = request.headers.get("authorization", "").partition(" ")
        if tipo.lower() != "basic" or not hmac.compare_digest(valor.encode(), esperado):
            return JSONResponse(
                {"detail": "Inicia sesión para entrar a recepción."}, status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="Recepcion", charset="UTF-8"'},
            )
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origen = request.headers.get("origin")
            if origen and urlsplit(origen).netloc.lower() != request.headers.get("host", "").lower():
                return JSONResponse({"detail": "Origen no permitido."}, status_code=403)
        return await siguiente(request)
