from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from fastapi import HTTPException


ZONA = ZoneInfo("America/Guayaquil")
PASO = timedelta(minutes=30)
HORARIO_INICIAL = [["09:00", "12:00"], ["14:00", "17:00"]]
ESTADOS_ACTIVOS = ("reservada", "confirmada")


def instante(valor: datetime) -> str:
    return valor.astimezone(ZONA).isoformat(timespec="seconds")


def medianoche(fecha: date) -> datetime:
    return datetime.combine(fecha, time.min, ZONA)


class Agenda:
    def __init__(self, ruta: Path):
        self.ruta = ruta

    @contextmanager
    def conexion(self, escritura=False):
        cx = sqlite3.connect(self.ruta, timeout=8)
        cx.row_factory = sqlite3.Row
        cx.execute("PRAGMA foreign_keys = ON")
        try:
            with cx:
                if escritura:
                    cx.execute("BEGIN IMMEDIATE")
                yield cx
        finally:
            cx.close()

    def inicializar(self):
        self.ruta.parent.mkdir(parents=True, exist_ok=True)
        with self.conexion() as cx:
            cx.execute("PRAGMA journal_mode = WAL")
            cx.executescript("""
                CREATE TABLE IF NOT EXISTS citas (
                    id INTEGER PRIMARY KEY,
                    servicio TEXT NOT NULL,
                    referencia TEXT NOT NULL,
                    inicio TEXT NOT NULL,
                    fin TEXT NOT NULL,
                    estado TEXT NOT NULL CHECK (estado IN ('reservada', 'cancelada'))
                );
                CREATE INDEX IF NOT EXISTS citas_activas_inicio
                    ON citas (inicio) WHERE estado = 'reservada';
                CREATE TABLE IF NOT EXISTS servicios (
                    id TEXT PRIMARY KEY, nombre TEXT NOT NULL,
                    duracion_minutos INTEGER NOT NULL, activo INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS franjas (
                    dia INTEGER NOT NULL, apertura TEXT NOT NULL, cierre TEXT NOT NULL,
                    PRIMARY KEY (dia, apertura)
                );
                CREATE TABLE IF NOT EXISTS bloqueos (
                    id INTEGER PRIMARY KEY, inicio TEXT NOT NULL, fin TEXT NOT NULL, motivo TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS configuracion (clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
            """)
        with self.conexion(escritura=True) as cx:
            columnas = {fila["name"] for fila in cx.execute("PRAGMA table_info(citas)")}
            for nombre, tipo in [
                ("seguimiento", "TEXT"), ("contacto", "TEXT"),
                ("acepta_recordatorio", "INTEGER NOT NULL DEFAULT 0"),
            ]:
                if nombre not in columnas:
                    cx.execute(f"ALTER TABLE citas ADD COLUMN {nombre} {tipo}")
            if cx.execute("INSERT OR IGNORE INTO configuracion VALUES ('inicializada', '1')").rowcount:
                cx.executemany("INSERT INTO servicios VALUES (?, ?, ?, 1)", [
                    ("revision", "Revisión", 30), ("limpieza", "Limpieza", 45),
                ])
                cx.executemany("INSERT INTO franjas VALUES (?, ?, ?)", [
                    (dia, inicio, fin) for dia in range(5) for inicio, fin in HORARIO_INICIAL
                ])

    def servicios(self, incluir_inactivos=False):
        with self.conexion() as cx:
            registros = cx.execute("SELECT * FROM servicios ORDER BY activo DESC, nombre, id")
            return [
                dict(fila) | {"activo": bool(fila["activo"])} for fila in registros
                if incluir_inactivos or fila["activo"]
            ]

    def guardar_servicio(self, clave, nombre, minutos, activo):
        with self.conexion(escritura=True) as cx:
            cx.execute("""
                INSERT INTO servicios VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET nombre=excluded.nombre,
                    duracion_minutos=excluded.duracion_minutos, activo=excluded.activo
            """, (clave, nombre, minutos, activo))

    def franjas(self):
        dias = [[] for _ in range(7)]
        with self.conexion() as cx:
            for fila in cx.execute("SELECT * FROM franjas ORDER BY dia, apertura"):
                dias[fila["dia"]].append({"inicio": fila["apertura"], "fin": fila["cierre"]})
        return dias

    def actualizar_franjas(self, dia, franjas):
        with self.conexion(escritura=True) as cx:
            cx.execute("DELETE FROM franjas WHERE dia = ?", (dia,))
            cx.executemany("INSERT INTO franjas VALUES (?, ?, ?)", [
                (dia, apertura, cierre) for apertura, cierre in franjas
            ])

    def bloqueos(self, fecha, hasta):
        with self.conexion() as cx:
            return [dict(fila) for fila in cx.execute(
                "SELECT * FROM bloqueos WHERE inicio < ? AND fin > ? ORDER BY inicio",
                (instante(medianoche(hasta + timedelta(days=1))), instante(medianoche(fecha))),
            )]

    def bloquear(self, inicio, fin, motivo):
        with self.conexion(escritura=True) as cx:
            datos = (instante(fin), instante(inicio))
            if cx.execute(
                "SELECT 1 FROM citas WHERE estado='reservada' AND inicio < ? AND fin > ?", datos,
            ).fetchone():
                raise HTTPException(409, "Hay una cita en ese horario. Muévela antes de bloquearlo.")
            fila = cx.execute(
                "INSERT INTO bloqueos (inicio, fin, motivo) VALUES (?, ?, ?) RETURNING *",
                (datos[1], datos[0], motivo),
            ).fetchone()
            return dict(fila)

    def quitar_bloqueo(self, clave):
        with self.conexion(escritura=True) as cx:
            if not cx.execute("DELETE FROM bloqueos WHERE id=?", (clave,)).rowcount:
                raise HTTPException(404, "Bloqueo no encontrado.")

    @staticmethod
    def _duracion(cx, servicio):
        fila = cx.execute(
            "SELECT duracion_minutos FROM servicios WHERE id=? AND activo=1", (servicio,),
        ).fetchone()
        if fila is None:
            raise HTTPException(404, "Servicio no encontrado o inactivo.")
        return timedelta(minutes=fila[0])

    @staticmethod
    def _candidatos(cx, fecha, duracion):
        franjas = cx.execute("SELECT apertura, cierre FROM franjas WHERE dia=? ORDER BY apertura",
                            (fecha.weekday(),))
        for apertura, cierre in franjas:
            inicio = datetime.combine(fecha, time.fromisoformat(apertura), ZONA)
            limite = datetime.combine(fecha, time.fromisoformat(cierre), ZONA)
            while inicio + duracion <= limite:
                yield inicio
                inicio += PASO

    @staticmethod
    def _ocupados(cx, inicio, fin, excluir=0):
        return cx.execute("""
            SELECT inicio, fin FROM citas
                WHERE estado='reservada' AND inicio < :fin AND fin > :inicio AND id != :excluir
            UNION ALL SELECT inicio, fin FROM bloqueos WHERE inicio < :fin AND fin > :inicio
        """, {"inicio": instante(inicio), "fin": instante(fin), "excluir": excluir}).fetchall()

    def disponibilidad(self, fecha, servicio, excluir=0):
        with self.conexion() as cx:
            duracion = self._duracion(cx, servicio)
            inicio_dia = medianoche(fecha)
            ocupados = self._ocupados(cx, inicio_dia, inicio_dia + timedelta(days=1), excluir)
            ahora = datetime.now(ZONA)
            return [
                inicio for inicio in self._candidatos(cx, fecha, duracion)
                if inicio > ahora and not any(
                    fila["inicio"] < instante(inicio + duracion) and fila["fin"] > instante(inicio)
                    for fila in ocupados
                )
            ]

    @staticmethod
    def _mostrar(fila):
        if fila is None:
            raise HTTPException(404, "Cita no encontrada.")
        cita = dict(fila)
        seguimiento = cita.pop("seguimiento")
        if cita["estado"] != "cancelada" and seguimiento:
            cita["estado"] = seguimiento
        contacto = cita.pop("contacto")
        acepta_recordatorio = cita.pop("acepta_recordatorio")
        if contacto:
            cita["canal"] = "whatsapp" if contacto.startswith("wa:") else "simulador"
        if acepta_recordatorio:
            cita["recordatorio"] = True
        return cita

    def citas(self, fecha, hasta):
        with self.conexion() as cx:
            return [self._mostrar(fila) for fila in cx.execute(
                "SELECT * FROM citas WHERE inicio >= ? AND inicio < ? ORDER BY inicio, id",
                (instante(medianoche(fecha)), instante(medianoche(hasta + timedelta(days=1)))),
            )]

    def proximas(self, contacto):
        with self.conexion() as cx:
            return [self._mostrar(fila) for fila in cx.execute("""
                SELECT * FROM citas WHERE contacto=? AND estado='reservada'
                AND (seguimiento IS NULL OR seguimiento='confirmada')
                AND inicio > ? ORDER BY inicio LIMIT 5
            """, (contacto, instante(datetime.now(ZONA))))]

    def reservar(self, servicio, inicio, referencia, *, contacto=None, cita_id=None):
        inicio = inicio.astimezone(ZONA)
        with self.conexion(escritura=True) as cx:
            if cita_id is not None:
                original = cx.execute("SELECT * FROM citas WHERE id=?", (cita_id,)).fetchone()
                cita = self._mostrar(original)
                if contacto and original["contacto"] != contacto:
                    raise HTTPException(404, "Cita no encontrada.")
                if cita["estado"] not in ESTADOS_ACTIVOS:
                    raise HTTPException(409, "Esta cita ya no se puede mover.")
            duracion = self._duracion(cx, servicio)
            if inicio not in self._candidatos(cx, inicio.date(), duracion) or inicio <= datetime.now(ZONA):
                raise HTTPException(422, "Elige un horario futuro dentro de la jornada.")
            fin = inicio + duracion
            if self._ocupados(cx, inicio, fin, cita_id or 0):
                raise HTTPException(409, "El horario ya está ocupado.")
            datos = (servicio, referencia, instante(inicio), instante(fin))
            if cita_id is not None:
                fila = cx.execute("""
                    UPDATE citas SET servicio=?, referencia=?, inicio=?, fin=?
                    WHERE id=? RETURNING *
                """, (*datos, cita_id)).fetchone()
            else:
                fila = cx.execute("""
                    INSERT INTO citas (servicio, referencia, inicio, fin, estado, contacto)
                    VALUES (?, ?, ?, ?, 'reservada', ?) RETURNING *
                """, (*datos, contacto)).fetchone()
            return self._mostrar(fila)

    def cambiar_estado(self, cita_id, estado, *, contacto=None):
        with self.conexion(escritura=True) as cx:
            fila = cx.execute("SELECT * FROM citas WHERE id=?", (cita_id,)).fetchone()
            actual = self._mostrar(fila)
            if contacto and fila["contacto"] != contacto:
                raise HTTPException(404, "Cita no encontrada.")
            if actual["estado"] == estado:
                return actual
            if actual["estado"] not in ESTADOS_ACTIVOS:
                raise HTTPException(409, "La cita ya está cerrada.")
            if estado in {"atendida", "ausente"} and fila["inicio"] > instante(datetime.now(ZONA)):
                raise HTTPException(422, "Ese estado se registra desde la hora de la cita.")
            actualizado = cx.execute("""
                UPDATE citas SET estado=?, seguimiento=? WHERE id=? RETURNING *
            """, (
                "cancelada" if estado == "cancelada" else "reservada",
                None if estado in {"reservada", "cancelada"} else estado,
                cita_id,
            )).fetchone()
            return self._mostrar(actualizado)

    def autorizar_recordatorio(self, cita_id, contacto):
        with self.conexion(escritura=True) as cx:
            return bool(cx.execute("""
                UPDATE citas SET acepta_recordatorio=1 WHERE id=? AND contacto=?
                AND estado='reservada' AND inicio > ?
            """, (cita_id, contacto, instante(datetime.now(ZONA)))).rowcount)
