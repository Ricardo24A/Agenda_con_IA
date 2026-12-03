import { api, avisar, vistas } from "./app.js";

const $ = (selector) => document.querySelector(selector);
const etiquetas = {
  listo: "Listo para enviar", programado: "Programado", simulado: "Simulado",
  aceptado: "Aceptado por Meta", enviando: "Enviando", revisar: "Requiere revisión",
};

async function cargarRecordatorios() {
  const [agenda, integraciones] = await Promise.all([api("/recordatorios"), api("/integraciones")]);
  $("#recordatorios-meta").textContent = !integraciones.whatsapp.activo
    ? "Número de prueba de Meta sin conectar"
    : agenda.automaticos ? "Plantilla automática configurada" : "Conectado · falta plantilla";
  $("#recordatorios-ia").textContent = integraciones.ollama ? "Modelo local configurado" : "Comprensión por reglas";
  $("#recordatorios-cola").textContent =
    integraciones.whatsapp.pendientes + " pendientes · " + integraciones.whatsapp.revisar + " por revisar";
  const lista = $("#recordatorios-lista");
  lista.replaceChildren();
  for (const cita of agenda.citas) {
    const fila = document.createElement("div");
    fila.className = "simple-row";
    const encabezado = document.createElement("div");
    const titulo = document.createElement("strong");
    titulo.textContent = cita.referencia;
    const detalle = document.createElement("p");
    detalle.className = "muted";
    const fecha = new Date(cita.inicio).toLocaleString("es-EC", {
      timeZone: "America/Guayaquil", dateStyle: "medium", timeStyle: "short",
    });
    detalle.textContent = fecha + " · " + etiquetas[cita.estado];
    encabezado.append(titulo, detalle);
    fila.append(encabezado);
    if (cita.canal === "simulador" && cita.estado !== "simulado") {
      const boton = document.createElement("button");
      boton.type = "button";
      boton.className = "secondary small";
      boton.textContent = "Simular envío";
      boton.dataset.simular = String(cita.id);
      fila.append(boton);
    }
    lista.append(fila);
  }
  if (!agenda.citas.length) {
    const vacio = document.createElement("div");
    vacio.className = "empty";
    vacio.textContent = "No hay citas próximas con un recordatorio autorizado.";
    lista.append(vacio);
  }
}
vistas.recordatorios = ["Recordatorios", cargarRecordatorios];

$("#recordatorios-refrescar").addEventListener("click", () =>
  cargarRecordatorios().catch((error) => avisar(error.message, true)));
$("#recordatorios-lista").addEventListener("click", async (evento) => {
  const boton = evento.target.closest("[data-simular]");
  if (!boton || boton.disabled) return;
  boton.disabled = true;
  try {
    await api("/recordatorios/" + boton.dataset.simular + "/simular", "POST");
    await cargarRecordatorios();
    avisar("Recordatorio visible en el simulador.");
  } catch (error) {
    avisar(error.message, true);
    boton.disabled = false;
  }
});
