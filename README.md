# Agenda del consultorio

Primer paso del piloto. Es una agenda local para un solo recurso de atención y usa datos de prueba. Los horarios de demostración en Ecuador son de lunes a viernes, de 09:00 a 12:00 y de 14:00 a 17:00. Los servicios de ejemplo son revisión de 30 minutos y limpieza de 45 minutos.

## Iniciar en Windows

Abre PowerShell en esta carpeta. Con Python 3.13 puedes usar estos comandos.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Si FastAPI y Uvicorn ya están instalados en tu Python, puedes arrancar directamente con `python -m uvicorn app:app --host 127.0.0.1 --port 8000`. Abre [la consola interactiva](http://127.0.0.1:8000/docs) mientras el servidor esté activo. La base local se crea en `data/agenda.sqlite3`.

## Probar una cita

1. Ejecuta **GET /disponibilidad** con una fecha futura de lunes a viernes en formato `AAAA-MM-DD` y el servicio `limpieza`.
2. Copia un valor de `horarios` y envía **POST /citas** con este cuerpo. Reemplaza el valor de `inicio` por el horario que copiaste.

   ```json
   {
     "servicio": "limpieza",
     "inicio": "2030-01-07T09:00:00-05:00",
     "referencia": "Paciente de prueba"
   }
   ```

3. Ejecuta **GET /citas** con la misma fecha y comprueba que aparece la reserva. Repite el **POST /citas** y comprueba que devuelve `409` porque el horario ya está ocupado.
4. Pasa el ID de la cita a **POST /citas/{cita_id}/cancelar**. Vuelve a consultar la disponibilidad y verifica que el horario reaparece.

## Pruebas automatizadas

Ejecuta `python -m unittest -v` desde esta carpeta con el entorno que tiene instalados los requisitos. Las pruebas crean bases de datos temporales y cubren persistencia, solapamientos, solicitudes simultáneas, cancelación y horarios inválidos.

El siguiente paso del piloto es conectar un chat de prueba a estas mismas operaciones de agenda.
