# Agenda con IA

Piloto web para un consultorio pequeño con una recepcionista y una agenda compartida. FastAPI sirve el panel web, la API y el asistente. SQLite conserva la información en la computadora que ejecuta el piloto.

## Iniciar en Windows

Abre **Iniciar Agenda.cmd** con doble clic. Cuando el panel esté listo, aparecerá en tu navegador. Mantén abierta la ventana de inicio mientras uses la plataforma. Si cierras esa ventana o reinicias Windows, abre el archivo otra vez.

Desde PowerShell en la carpeta del proyecto, con Python 3.13:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Si los requisitos ya están instalados, ejecuta `python -m uvicorn app:app --host 127.0.0.1 --port 8000`. Abre [el panel web](http://127.0.0.1:8000/) o [la documentación de la API](http://127.0.0.1:8000/docs). La base local está en `data/agenda.sqlite3` y se conserva al reiniciar. Las bases, los entornos locales y los archivos de credenciales están excluidos del repositorio.

## Probar por módulos

1. **Agenda.** Elige un turno en **Disponibilidad** o pulsa **Nueva cita**. Usa el buscador y los filtros en Día o Semana. Reprograma o cancela desde la lista. La jornada de ejemplo es de lunes a viernes, de 09:00 a 12:00 y de 14:00 a 17:00, en hora de Ecuador. Al entrar fuera de la jornada se muestra el siguiente día de atención.
2. **Configuración.** Edita la duración de un servicio, cambia las horas de atención o agrega un bloqueo desde Agenda. Verifica que el horario desaparece de la disponibilidad.
3. **Simulador.** Pulsa **Nueva prueba de reserva** para buscar el próximo día con turnos. Elige una hora, escribe un nombre ficticio y pulsa **Sí, confirmar**. Consulta la cita en Agenda. Desde el mismo chat puedes usar «confirmar», «cancelar» o «reprogramar».
4. **Conversaciones.** Escribe «recepción» en el simulador. Abre la bandeja, responde como recepción y revisa la respuesta en el simulador con **Actualizar**. Usa **Devolver al asistente** para retomar el flujo automático.
5. **Recordatorios.** Reserva una cita desde el simulador y escribe «recordar». Elige la cita y confirma. En Recordatorios pulsa **Simular envío** y verifica el mensaje en el simulador.
6. **WhatsApp de prueba.** Configura los valores de Meta descritos abajo y repite el mismo flujo desde un destinatario verificado.

## Modelo local opcional

El simulador funciona con reglas en español desde el primer arranque. Si Ollama está instalado, configura `$env:AGENDA_OLLAMA_MODEL` con el nombre de un modelo descargado y reinicia FastAPI. Cuando faltan datos en una solicitud, el asistente puede usar ese modelo como apoyo para interpretar el servicio, la fecha o el horario. El backend siempre valida la disponibilidad y exige confirmación antes de guardar un cambio.

## Número de prueba de WhatsApp

Crea una app con el caso de uso de WhatsApp y agrega tus teléfonos de prueba según la [guía oficial de Meta](https://developers.facebook.com/documentation/business-messaging/whatsapp/get-started/). Define estas variables en la sesión local que inicia Uvicorn.

| Variable | Valor |
| --- | --- |
| `AGENDA_PANEL_PASSWORD` | Contraseña que elijas para el usuario `recepcion`, con al menos 12 caracteres. |
| `AGENDA_WHATSAPP_NUMBER_ID` | ID del número de prueba de Meta. |
| `AGENDA_WHATSAPP_TOKEN` | Token temporal del entorno de prueba. |
| `AGENDA_WHATSAPP_VERIFY_TOKEN` | Cadena aleatoria propia para verificar el webhook. |
| `AGENDA_WHATSAPP_APP_SECRET` | Secreto de la aplicación de Meta para verificar firmas. |
| `AGENDA_WHATSAPP_GRAPH_VERSION` | Versión indicada en el ejemplo de Meta para tu app, en formato `vXX.X`. |
| `AGENDA_WHATSAPP_DESTINATARIOS` | Entre uno y cinco números verificados, separados por coma, con código de país y sin el símbolo `+`. |
| `AGENDA_WHATSAPP_RECORDATORIO_PLANTILLA` | Opcional. Nombre de una plantilla de utilidad aprobada con dos parámetros de texto, fecha y hora. |
| `AGENDA_WHATSAPP_RECORDATORIO_IDIOMA` | Opcional. Código de idioma exacto de la plantilla. El valor inicial es `es`. |

Inicia Uvicorn con `--host 127.0.0.1 --port 8000 --no-access-log` y comparte con Meta la URL HTTPS temporal que termina en `/webhooks/whatsapp`. Suscribe el campo `messages` y usa el token de verificación que elegiste. El panel pide el usuario `recepcion` y la contraseña configurada. El callback valida la firma de Meta y solo procesa mensajes de los destinatarios de prueba autorizados. Inicia el primer intercambio con el mensaje de prueba de Meta.

Con una plantilla configurada, el servidor procesa recordatorios dentro de las 24 horas previas a una cita de WhatsApp cuando hay permiso del destinatario. El proceso requiere que la computadora y el servidor estén activos. La lista de recordatorios indica si Meta aceptó el envío o si requiere revisión.

Durante el piloto usa citas ficticias y mantén la API local mientras pruebas la interfaz. La plataforma opera con una agenda y un proceso de Uvicorn.

## Pruebas y commits

```powershell
python -m unittest -v
```

Las pruebas usan bases temporales y un proveedor de WhatsApp simulado. Separamos el historial por cambios verificables con mensajes como `feat(agenda): agregar reprogramación`, `fix(chat): conservar el turno elegido` y `docs(piloto): explicar la prueba local`.
