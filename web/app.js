const $ = (selector, root = document) => root.querySelector(selector);
const ZONA = "America/Guayaquil";
const DIA = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"];
const ESTADOS = {
  reservada: "Reservada", confirmada: "Confirmada", atendida: "Atendida",
  ausente: "No asistió", cancelada: "Cancelada",
};
const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const esc = (valor) => String(valor ?? "").replace(/[&<>"']/g, (c) => ESC[c]);
const icono = (tipo) => `<svg class="icon" aria-hidden="true"><use href="#i-${tipo}"/></svg>`;
const buscarTexto = (valor) => String(valor).normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase().trim();
const cal = new Intl.DateTimeFormat("en-CA", {
  timeZone: ZONA, year: "numeric", month: "2-digit", day: "2-digit",
});
const fechaEC = () => {
  const partes = Object.fromEntries(cal.formatToParts(new Date()).map(({ type, value }) => [type, value]));
  return partes.year + "-" + partes.month + "-" + partes.day;
};
const fechaUTC = (fecha) => new Date(fecha + "T12:00:00Z");
const titulo = (fecha) => fechaUTC(fecha).toLocaleDateString("es-EC", {
  weekday: "long", day: "numeric", month: "long", timeZone: "UTC",
});
const mayuscula = (valor) => valor.charAt(0).toUpperCase() + valor.slice(1);
const hora = (valor) => valor.slice(11, 16);
function desplazar(fecha, dias) {
  const nueva = fechaUTC(fecha);
  nueva.setUTCDate(nueva.getUTCDate() + dias);
  return nueva.toISOString().slice(0, 10);
}

export async function api(url, method = "GET", datos) {
  let respuesta;
  try {
    respuesta = await fetch(url, {
      method, cache: "no-store", signal: AbortSignal.timeout(method === "GET" ? 8000 : 20000),
      ...(datos === undefined ? {} : {
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(datos),
      }),
    });
    marcarConexion("lista", "Piloto local");
  } catch (error) {
    if (error.name === "TimeoutError") {
      marcarConexion("error", "Sin respuesta");
      throw new Error(method === "GET" ? "El servidor local tardó en responder." :
        "El servidor tardó en responder. Actualiza la vista antes de repetir la acción.");
    }
    marcarConexion("error", "Sin conexión");
    throw new Error("El servidor local no está disponible. Abre Iniciar Agenda.cmd y vuelve a intentar.");
  }
  if (!respuesta.ok) {
    const { detail } = await respuesta.json().catch(() => ({}));
    const mensaje = typeof detail === "string" ? detail : detail?.[0]?.msg;
    throw new Error(mensaje || "No se pudo completar la operación.");
  }
  return respuesta.status === 204 ? null : respuesta.json();
}

function marcarConexion(estado, texto) {
  const indicador = $("#conexion");
  if (indicador.dataset.estado === estado && indicador.lastChild.textContent === " " + texto) return;
  indicador.dataset.estado = estado;
  indicador.lastChild.textContent = " " + texto;
}

let fecha = null;
let semanal = false;
let versionAgenda = 0;
let versionTurnos = 0;
let agendaCargada = false;
let citas = [];
let servicios = [];
let franjas = [];
let editor = null;
let idAviso;
const dialogo = $("#editor");
$("#fecha-portada").textContent = mayuscula(titulo(fechaEC()));

export function avisar(mensaje, error = false) {
  const aviso = $("#aviso");
  aviso.textContent = mensaje;
  aviso.dataset.error = error;
  aviso.hidden = false;
  clearTimeout(idAviso);
  idAviso = setTimeout(() => { aviso.hidden = true; }, 4500);
}

function ejecutar(tarea) {
  return Promise.resolve().then(tarea).catch((e) => avisar(e.message, true));
}

const inicioSemana = () => desplazar(fecha, -((fechaUTC(fecha).getUTCDay() + 6) % 7));

function renderSemana() {
  const lunes = inicioSemana();
  $("#semana").innerHTML = DIA.map((nombre, i) => {
    const dia = desplazar(lunes, i);
    const cerrado = !franjas[i]?.length;
    return `<button class="week-day" type="button" data-fecha="${dia}" data-cerrado="${cerrado}" aria-pressed="${dia === fecha}" aria-label="${esc(titulo(dia))}${cerrado ? ", sin atención" : ""}">${nombre.slice(0, 3)}<strong>${Number(dia.slice(8))}</strong></button>`;
  }).join("");
}

function renderCitas() {
  if (!agendaCargada) return;
  const nombres = new Map(servicios.map((s) => [s.id, s.nombre]));
  const { confirmada = 0, reservada = 0, cancelada = 0, atendida = 0, ausente = 0 } =
    citas.reduce((totales, cita) => {
      totales[cita.estado] = (totales[cita.estado] || 0) + 1;
      return totales;
    }, {});
  $("#stats").innerHTML = [
    ["calendar", "Citas del período", citas.length], ["check", "Confirmadas", confirmada],
    ["clock", "Por confirmar", reservada], ["box", "Cerradas", cancelada + atendida + ausente],
  ].map(([tipo, label, value]) => `<div class="stat"><span class="stat-icon ${tipo}">${icono(tipo)}</span>
    <div class="stat-data"><strong>${value}</strong><span>${label}</span></div></div>`).join("");
  const consulta = buscarTexto($("#buscar-cita").value);
  const filtro = $("#filtrar-estado").value;
  const visibles = citas.filter((cita) => (!filtro || cita.estado === filtro) && (
    !consulta || buscarTexto(cita.referencia + " " + (nombres.get(cita.servicio) || cita.servicio)).includes(consulta)
  ));
  const mostrar = (cita) => {
    const activa = cita.estado === "reservada" || cita.estado === "confirmada";
    const iniciada = new Date(cita.inicio) <= new Date();
    const accion = (estado, titulo, clase = "secondary") =>
      `<button class="${clase} small" type="button" data-estado="${estado}" data-cita="${cita.id}">${titulo}</button>`;
    const iniciales = cita.referencia.trim().split(/\s+/).slice(0, 2).map((v) => v[0]).join("").toUpperCase();
    return `<article class="appointment" data-estado="${cita.estado}">
      <div class="appointment-time"><strong>${hora(cita.inicio)}</strong><small>hasta ${hora(cita.fin)}</small></div>
      <div class="appointment-patient"><span class="patient-avatar" aria-hidden="true">${esc(iniciales)}</span><div>
      <strong>${esc(cita.referencia)}</strong><small>${esc(nombres.get(cita.servicio) || cita.servicio)}${cita.canal === "whatsapp" ? " · WhatsApp" : cita.canal === "simulador" ? " · Simulador" : ""}</small></div></div>
      <div class="actions"><span class="status ${cita.estado}">${ESTADOS[cita.estado]}</span>
        ${activa && !iniciada ? `<button class="secondary small" type="button" data-editar="${cita.id}">Mover</button>` : ""}
        ${cita.estado === "reservada" && !iniciada ? accion("confirmada", "Confirmar") : ""}
        ${activa && iniciada ? accion("atendida", "Atendida") + accion("ausente", "No asistió") : ""}
        ${activa ? accion("cancelada", "Cancelar", "danger") : ""}
      </div></article>`;
  };
  const cerrado = !semanal && !franjas[(fechaUTC(fecha).getUTCDay() + 6) % 7]?.length;
  const vacio = consulta || filtro
    ? '<div class="empty"><strong>No hay citas con esos filtros</strong><button class="small secondary" type="button" data-limpiar>Limpiar filtros</button></div>'
    : `<div class="empty"><span class="empty-icon">${icono(cerrado ? "block" : "calendar")}</span>
      <strong>${cerrado ? "Consultorio cerrado este día" : "No hay citas en este período"}</strong>
      <p>${cerrado ? "Selecciona otro día para agendar." : "Crea una cita o elige un turno en Disponibilidad."}</p>
      ${cerrado ? "" : '<button class="small secondary" type="button" data-nueva>Crear cita</button>'}</div>`;
  const dias = [...new Set(visibles.map((cita) => cita.inicio.slice(0, 10)))];
  $("#citas").innerHTML = (semanal ? dias.map((dia) =>
    `<section class="day-group"><h3>${esc(mayuscula(titulo(dia)))}</h3>${visibles.filter((cita) => cita.inicio.startsWith(dia)).map(mostrar).join("")}</section>`
  ).join("") : visibles.map(mostrar).join("")) || vacio;
}

export async function cargarAgenda(nueva = fecha) {
  const actual = ++versionAgenda;
  agendaCargada = false;
  versionTurnos++;
  $("#citas").innerHTML = '<p class="empty">Cargando citas…</p>';
  $("#bloqueos").innerHTML = "";
  $("#turnos-rapidos").replaceChildren();
  try {
    const inicial = !nueva;
    if (inicial) {
      const horarios = await api("/horarios");
      if (actual !== versionAgenda) return;
      nueva = siguienteDiaAtencion(horarios);
    }
    fecha = nueva || fechaEC();
    const desde = semanal ? inicioSemana() : fecha;
    const hasta = semanal ? desplazar(desde, 6) : fecha;
    $("#selector-fecha").value = fecha;
    $("#fecha-titulo").textContent = semanal ? "Semana del " + titulo(desde) : mayuscula(titulo(fecha));
    $("#vista-dia").setAttribute("aria-pressed", String(!semanal));
    $("#vista-semana").setAttribute("aria-pressed", String(semanal));
    $("#anterior").setAttribute("aria-label", semanal ? "Semana anterior" : "Día anterior");
    $("#siguiente").setAttribute("aria-label", semanal ? "Semana siguiente" : "Día siguiente");
    $("#stats").setAttribute("aria-label", semanal ? "Resumen semanal" : "Resumen del día");
    const [lista, bloqueos, catalogo, horarios] = await Promise.all([
      api("/citas?fecha=" + desde + "&hasta=" + hasta), api("/bloqueos?fecha=" + fecha),
      api("/servicios?todos=true"), api("/horarios"),
    ]);
    if (actual !== versionAgenda) return;
    citas = lista;
    servicios = catalogo;
    franjas = horarios;
    const jornada = franjas[(fechaUTC(fecha).getUTCDay() + 6) % 7];
    const horas = jornada.map((tramo) => tramo.inicio + "–" + tramo.fin).join(" y ");
    $("#fecha-subtitulo").textContent = (inicial && fecha !== fechaEC() ? "Próximo día de atención" :
      fecha === fechaEC() ? "Hoy" : "Día seleccionado") + " · " + (horas || "Cerrado");
    renderSemana();
    agendaCargada = true;
    renderCitas();
    $("#bloqueos").innerHTML = bloqueos.map((b) => `<div class="simple-row">
      <div><strong>${esc(b.motivo)}</strong><p class="muted">${hora(b.inicio)}–${hora(b.fin)}</p></div>
      <button type="button" class="secondary small" data-desbloquear="${b.id}">Quitar</button></div>`).join("") ||
      '<p class="empty left">Sin bloqueos en la fecha seleccionada.</p>';
    const select = $("#servicio-disponible");
    const previo = select.value;
    select.replaceChildren(...servicios.filter((s) => s.activo).map((s) => new Option(s.nombre, s.id)));
    if ([...select.options].some((opcion) => opcion.value === previo)) select.value = previo;
    if (!select.options.length) select.add(new Option("Sin servicios activos", ""));
    await cargarTurnosRapidos();
  } catch (error) {
    if (actual !== versionAgenda) return;
    $("#stats").replaceChildren();
    $("#citas").innerHTML = `<div class="empty"><strong>No se pudo cargar la agenda</strong>
      <p>${esc(error.message)}</p><button class="secondary small" type="button" data-reintentar>Reintentar</button></div>`;
  }
}

function siguienteDiaAtencion(horarios) {
  const hoy = fechaEC();
  const reloj = new Intl.DateTimeFormat("en-GB", {
    timeZone: ZONA, hourCycle: "h23", hour: "2-digit", minute: "2-digit",
  }).format(new Date());
  for (let i = 0; i < 7; i++) {
    const dia = desplazar(hoy, i);
    const jornada = horarios[(fechaUTC(dia).getUTCDay() + 6) % 7];
    if (jornada.some((tramo) => i || tramo.fin > reloj)) return dia;
  }
  return hoy;
}

export async function ejemploReserva() {
  const [catalogo, horarios] = await Promise.all([api("/servicios"), api("/horarios")]);
  const servicio = catalogo.find(({ id }) => id === "limpieza") || catalogo[0];
  if (!servicio) throw new Error("Configura al menos un servicio activo para probar una reserva.");
  const base = siguienteDiaAtencion(horarios);
  for (let i = 0; i < 14; i++) {
    const dia = desplazar(base, i);
    if (!horarios[(fechaUTC(dia).getUTCDay() + 6) % 7].length) continue;
    const datos = await api("/disponibilidad?" + new URLSearchParams({ fecha: dia, servicio: servicio.id }));
    if (datos.horarios.length) return `Quiero reservar ${servicio.nombre} el ${dia}`;
  }
  throw new Error("No encontré turnos en los próximos días. Revisa el horario y los bloqueos.");
}

async function cargarTurnosRapidos() {
  const revision = ++versionTurnos;
  const caja = $("#turnos-rapidos");
  const servicio = $("#servicio-disponible").value;
  caja.innerHTML = '<p class="muted">Consultando turnos…</p>';
  if (!servicio) {
    caja.innerHTML = '<p class="muted">Activa un servicio en Configuración.</p>';
    return;
  }
  try {
    const datos = await api("/disponibilidad?" + new URLSearchParams({ fecha, servicio }));
    if (revision !== versionTurnos) return;
    const seleccion = datos.horarios.slice(0, 6);
    caja.innerHTML = seleccion.length
      ? seleccion.map((inicio) => `<button type="button" class="secondary small turno" data-turno="${esc(inicio)}" aria-label="Reservar a las ${hora(inicio)}">${hora(inicio)}</button>`).join("") +
        (datos.horarios.length > seleccion.length ? '<p class="meta">Más opciones al crear una cita.</p>' : "")
      : '<p class="muted">No hay turnos disponibles para esta fecha.</p>';
  } catch (error) {
    if (revision === versionTurnos) caja.innerHTML = `<p class="error">${esc(error.message)}</p>`;
  }
}

function renderServicios() {
  $("#servicios").innerHTML = servicios.map((s) => `<div class="simple-row">
    <div><strong>${esc(s.nombre)}</strong><p class="muted">${s.duracion_minutos} min · ${s.activo ? "Activo" : "Inactivo"}</p></div>
    <button type="button" class="secondary small" data-servicio="${esc(s.id)}">Editar</button></div>`).join("") ||
    '<p class="empty left">Todavía no hay servicios.</p>';
}

function nuevoTramo(inicio = "09:00", fin = "12:00") {
  const fila = document.createElement("div");
  fila.className = "range";
  fila.innerHTML = `<label>Desde<input type="time" name="desde" value="${esc(inicio)}" required></label>
    <label>Hasta<input type="time" name="hasta" value="${esc(fin)}" required></label>
    <button type="button" class="icon-button" aria-label="Quitar tramo" data-quitar-tramo>×</button>`;
  $("#tramos").append(fila);
}

function renderTramos() {
  $("#tramos").replaceChildren();
  (franjas[Number($("#form-horarios select").value)] || []).forEach((f) => nuevoTramo(f.inicio, f.fin));
}

async function cargarConfig() {
  [servicios, franjas] = await Promise.all([api("/servicios?todos=true"), api("/horarios")]);
  renderServicios();
  renderTramos();
}

export const vistas = {
  agenda: ["Agenda", cargarAgenda],
  configuracion: ["Configuración", cargarConfig],
};
export function cambiarVista() {
  const hash = location.hash.slice(1);
  const vista = Object.hasOwn(vistas, hash) ? hash : "agenda";
  document.querySelectorAll("main .content > section").forEach((seccion) => {
    seccion.hidden = seccion.id !== "vista-" + vista;
  });
  for (const enlace of document.querySelectorAll("[data-view]")) {
    if (enlace.dataset.view === vista) enlace.setAttribute("aria-current", "page");
    else enlace.removeAttribute("aria-current");
  }
  $("#crumb").textContent = vistas[vista][0];
  return ejecutar(() => vistas[vista][1]());
}

export function abrirEditor(tituloDialogo, campos, guardar) {
  editor = { guardar };
  $("#editor-titulo").textContent = tituloDialogo;
  $("#editor-campos").innerHTML = campos;
  $("#editor-error").textContent = "";
  $("#editor-submit").disabled = false;
  dialogo.showModal();
}

async function slots(cita, preseleccion = cita?.inicio) {
  const control = editor;
  const version = control.version = (control.version || 0) + 1;
  const form = $("#form-editor");
  const fechaCita = form.elements.fecha.value;
  const servicio = form.elements.servicio.value;
  const select = form.elements.inicio;
  select.replaceChildren(new Option("Buscando horarios…", ""));
  $("#editor-submit").disabled = true;
  $("#editor-error").textContent = "";
  if (!fechaCita || !servicio) {
    select.replaceChildren(new Option("Elige fecha y servicio", ""));
    return;
  }
  try {
    const params = new URLSearchParams({ fecha: fechaCita, servicio, excluir: cita?.id || 0 });
    const resultado = await api("/disponibilidad?" + params);
    if (editor !== control || control.version !== version || !dialogo.open) return;
    select.replaceChildren(new Option(resultado.horarios.length ? "Elige una hora" : "Sin horarios disponibles", ""));
    for (const inicio of resultado.horarios) {
      select.add(new Option(hora(inicio), inicio, false, inicio === preseleccion));
    }
    $("#editor-submit").disabled = !resultado.horarios.length;
  } catch (e) {
    if (editor !== control || control.version !== version || !dialogo.open) return;
    select.replaceChildren(new Option("Horario no disponible", ""));
    $("#editor-error").textContent = e.message;
  }
}

async function editarCita(cita, sugerencia) {
  if (dialogo.open) return;
  const activos = await api("/servicios");
  if (dialogo.open) return;
  if (!activos.length) throw new Error("Activa un servicio en Configuración para poder reservar.");
  const elegido = cita?.servicio || sugerencia?.servicio || $("#servicio-disponible").value || activos[0].id;
  const opciones = activos.map((s) => `<option value="${esc(s.id)}" ${s.id === elegido ? "selected" : ""}>${esc(s.nombre)} · ${s.duracion_minutos} min</option>`);
  abrirEditor(cita ? "Reprogramar cita" : "Nueva cita", `
    <label>Nombre o referencia<input name="referencia" required maxlength="80" value="${esc(cita?.referencia)}" placeholder="Nombre de prueba"></label>
    <label>Servicio<select name="servicio" required><option value="">Selecciona un servicio</option>${opciones.join("")}</select></label>
    <label>Fecha<input type="date" name="fecha" required min="${fechaEC()}" value="${(cita?.inicio || sugerencia?.inicio)?.slice(0, 10) || (fecha && fecha >= fechaEC() ? fecha : siguienteDiaAtencion(franjas.length ? franjas : await api("/horarios")))}"></label>
    <label>Hora (Ecuador)<select name="inicio" required></select></label>`,
  async (datos) => {
    await api(cita ? "/citas/" + cita.id : "/citas", cita ? "PUT" : "POST", {
      referencia: datos.referencia, servicio: datos.servicio, inicio: datos.inicio,
    });
    await cargarAgenda(datos.fecha);
    return cita ? "Cita reprogramada." : "Cita guardada.";
  });
  const form = $("#form-editor");
  for (const campo of ["fecha", "servicio"]) form.elements[campo].addEventListener("change", () => slots(cita));
  await slots(cita, sugerencia?.inicio || cita?.inicio);
}

function editarBloqueo() {
  abrirEditor("Bloquear horario", `
    <label>Motivo<input name="motivo" required maxlength="80" placeholder="Ej. Reunión"></label>
    <label>Fecha<input type="date" required name="fecha" value="${fecha || fechaEC()}"></label>
    <div class="range"><label>Desde<input type="time" required name="desde" value="09:00"></label>
    <label>Hasta<input type="time" required name="hasta" value="10:00"></label></div>`,
  async (datos) => {
    const tiempo = (hora) => datos.fecha + "T" + hora + ":00-05:00";
    await api("/bloqueos", "POST", { motivo: datos.motivo, inicio: tiempo(datos.desde), fin: tiempo(datos.hasta) });
    await cargarAgenda(datos.fecha);
    return "Bloqueo guardado.";
  });
}

function editarServicio(servicio) {
  abrirEditor(servicio ? "Editar servicio" : "Nuevo servicio", `
    <label>Nombre<input name="nombre" required maxlength="80" value="${esc(servicio?.nombre)}"></label>
    <label>Duración en minutos<input type="number" name="duracion" required min="15" max="240" value="${servicio?.duracion_minutos || 30}"></label>
    <label class="check"><input name="activo" type="checkbox" ${servicio?.activo === false ? "" : "checked"}> Visible para nuevas reservas</label>`,
  async (datos) => {
    const clave = servicio?.id || "s-" + crypto.randomUUID().slice(0, 23);
    await api("/servicios/" + clave, "PUT", {
      nombre: datos.nombre, duracion_minutos: Number(datos.duracion), activo: datos.activo === "on",
    });
    await cargarConfig();
    return "Servicio guardado.";
  });
}

$("#form-editor").addEventListener("submit", async (e) => {
  e.preventDefault();
  const submit = $("#editor-submit");
  if (submit.disabled) return;
  submit.disabled = true;
  editor.busy = true;
  $("#editor-error").textContent = "";
  try {
    const mensaje = await editor.guardar(Object.fromEntries(new FormData(e.currentTarget)));
    dialogo.close();
    avisar(mensaje);
  } catch (error) {
    $("#editor-error").textContent = error.message;
  } finally {
    editor.busy = false;
    submit.disabled = false;
  }
});
dialogo.addEventListener("click", (e) => {
  if (e.target.closest("[data-close]") && !editor?.busy) dialogo.close();
});
dialogo.addEventListener("cancel", (e) => {
  if (editor?.busy) e.preventDefault();
});
$("#form-horarios select").replaceChildren(...DIA.map((nombre, i) => new Option(nombre, i)));
$("#form-horarios select").addEventListener("change", renderTramos);
$("#nuevo-tramo").addEventListener("click", () => nuevoTramo());
$("#tramos").addEventListener("click", (e) => {
  if (e.target.closest("[data-quitar-tramo]")) e.target.closest(".range").remove();
});
$("#form-horarios").addEventListener("submit", (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  ejecutar(async () => {
    const datos = [...form.querySelectorAll(".range")].map((fila) => ({
      inicio: $('input[name="desde"]', fila).value, fin: $('input[name="hasta"]', fila).value,
    }));
    await api("/horarios/" + form.elements.dia.value, "PUT", datos);
    await cargarConfig();
    avisar("Horario actualizado.");
  });
});
$("#servicios").addEventListener("click", (e) => {
  const boton = e.target.closest("[data-servicio]");
  if (boton) editarServicio(servicios.find((s) => s.id === boton.dataset.servicio));
});
$("#nuevo-servicio").addEventListener("click", () => editarServicio());
$("#nueva-cita").addEventListener("click", () => ejecutar(() => editarCita()));
$("#nuevo-bloqueo").addEventListener("click", editarBloqueo);
$("#hoy").addEventListener("click", () => ejecutar(() => cargarAgenda(fechaEC())));
$("#anterior").addEventListener("click", () => ejecutar(() => cargarAgenda(desplazar(fecha || fechaEC(), semanal ? -7 : -1))));
$("#siguiente").addEventListener("click", () => ejecutar(() => cargarAgenda(desplazar(fecha || fechaEC(), semanal ? 7 : 1))));
for (const [selector, modo] of [["#vista-dia", false], ["#vista-semana", true]]) {
  $(selector).addEventListener("click", () => {
    semanal = modo;
    ejecutar(() => cargarAgenda());
  });
}
$("#selector-fecha").addEventListener("change", (e) => ejecutar(() => cargarAgenda(e.target.value)));
$("#semana").addEventListener("click", (e) => {
  const boton = e.target.closest("[data-fecha]");
  if (boton) ejecutar(() => cargarAgenda(boton.dataset.fecha));
});
$("#citas").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (b?.hasAttribute("data-reintentar")) ejecutar(() => cargarAgenda());
  if (b?.hasAttribute("data-nueva")) ejecutar(() => editarCita());
  if (b?.hasAttribute("data-limpiar")) {
    $("#buscar-cita").value = "";
    $("#filtrar-estado").value = "";
    renderCitas();
  }
  if (b?.dataset.editar) ejecutar(() => editarCita(citas.find((c) => c.id === Number(b.dataset.editar))));
  if (!b?.dataset.estado) return;
  if (b.dataset.estado === "cancelada" && !window.confirm("¿Cancelar esta cita y liberar el turno?")) return;
  ejecutar(async () => {
    b.disabled = true;
    try {
      await api("/citas/" + b.dataset.cita, "PATCH", { estado: b.dataset.estado });
      await cargarAgenda();
      avisar("Estado actualizado.");
    } finally {
      b.disabled = false;
    }
  });
});
$("#buscar-cita").addEventListener("input", renderCitas);
$("#filtrar-estado").addEventListener("change", renderCitas);
$("#servicio-disponible").addEventListener("change", cargarTurnosRapidos);
$("#turnos-rapidos").addEventListener("click", (e) => {
  const boton = e.target.closest("[data-turno]");
  if (boton) ejecutar(() => editarCita(null, { inicio: boton.dataset.turno, servicio: $("#servicio-disponible").value }));
});
$("#bloqueos").addEventListener("click", (e) => {
  const b = e.target.closest("[data-desbloquear]");
  if (b) ejecutar(async () => {
    await api("/bloqueos/" + b.dataset.desbloquear, "DELETE");
    await cargarAgenda();
    avisar("Bloqueo quitado.");
  });
});
window.addEventListener("hashchange", cambiarVista);
