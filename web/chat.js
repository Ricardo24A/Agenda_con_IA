import { api, avisar, cambiarVista, ejemploReserva, vistas } from "./app.js";
import "./recordatorios.js";

const $ = (selector) => document.querySelector(selector);
const crearId = () => {
  const nuevo = crypto.randomUUID();
  try { localStorage.setItem("agenda-chat-demo", nuevo); } catch { /* La sesión puede vivir en memoria. */ }
  return nuevo;
};
const guardarId = () => {
  let actual;
  try { actual = localStorage.getItem("agenda-chat-demo"); } catch { return crearId(); }
  if (actual && /^[0-9a-f-]{36}$/.test(actual)) return actual;
  return crearId();
};
let identificador = guardarId();
let demosEnCurso = false;
let contacto = "";
let bandeja = [];
let revisionVista = 0;

function renderMensajes(panel, mensajes, saludo) {
  panel.replaceChildren();
  const items = saludo ? [{ origen: "bot", texto: saludo }, ...mensajes] : mensajes;
  for (const mensaje of items) {
    const burbuja = document.createElement("div");
    burbuja.className = "bubble " + (mensaje.origen === "paciente" ? "patient" : "staff");
    const nombre = document.createElement("small");
    nombre.textContent = { paciente: "Paciente", recepcion: "Recepción", bot: "Asistente" }[mensaje.origen] || "Agenda";
    const texto = document.createElement("p");
    texto.textContent = mensaje.texto;
    burbuja.append(nombre, texto);
    panel.append(burbuja);
  }
  if (!items.length) {
    const vacio = document.createElement("p");
    vacio.className = "empty";
    vacio.textContent = "Aún no hay mensajes.";
    panel.append(vacio);
  }
  panel.scrollTop = panel.scrollHeight;
}

async function cargarSimulador() {
  const id = identificador;
  const datos = await api("/asistente/" + id);
  if (id !== identificador) return;
  renderMensajes($("#sim-mensajes"), datos.mensajes, datos.saludo);
  $("#sim-estado").textContent = datos.pendiente ? "En atención de recepción" : "Asistente de prueba";
  const acciones = $("#sim-acciones");
  acciones.replaceChildren(...datos.acciones.map(({ valor, texto }) => {
    const boton = document.createElement("button");
    boton.type = "button";
    boton.className = "secondary small turno";
    boton.textContent = texto;
    boton.dataset.respuesta = valor;
    return boton;
  }));
  acciones.hidden = !datos.acciones.length;
}

async function simular(texto) {
  if (!texto.trim() || demosEnCurso) return;
  demosEnCurso = true;
  const boton = $("#sim-enviar");
  boton.disabled = true;
  $("#sim-nuevo").disabled = true;
  $("#sim-acciones").setAttribute("aria-busy", "true");
  $("#sim-texto").value = texto;
  try {
    await api("/asistente/" + identificador, "POST", { texto });
    $("#sim-texto").value = "";
    await cargarSimulador();
  } catch (error) {
    avisar(error.message, true);
  } finally {
    demosEnCurso = false;
    boton.disabled = false;
    $("#sim-nuevo").disabled = false;
    $("#sim-acciones").removeAttribute("aria-busy");
    if (!$("#vista-simulador").hidden) $("#sim-texto").focus();
  }
}

function nombreContacto(clave) {
  return clave.startsWith("wa:") ? "WhatsApp +" + clave.slice(3) : "Simulación " + clave.slice(5, 13);
}

async function cargarBandeja() {
  const revision = ++revisionVista;
  const lista = await api("/conversaciones");
  if (revision !== revisionVista) return;
  bandeja = lista;
  const panel = $("#conversaciones-lista");
  panel.replaceChildren();
  if (!bandeja.some((item) => item.contacto === contacto)) contacto = bandeja[0]?.contacto || "";
  for (const item of bandeja) {
    const boton = document.createElement("button");
    boton.type = "button";
    boton.className = "thread";
    boton.dataset.contacto = item.contacto;
    boton.setAttribute("aria-pressed", String(item.contacto === contacto));
    const nombre = document.createElement("strong");
    nombre.textContent = nombreContacto(item.contacto);
    const estado = document.createElement("small");
    estado.textContent = item.pendiente ? "Atención de recepción" : "Con el asistente";
    boton.append(nombre, estado);
    panel.append(boton);
  }
  if (!lista.length) {
    const vacio = document.createElement("p");
    vacio.className = "empty";
    vacio.textContent = "Inicia una conversación desde el simulador.";
    panel.append(vacio);
  }
  $("#conversacion-activa").hidden = !contacto;
  if (!contacto) return;
  const clave = contacto;
  const item = bandeja.find((c) => c.contacto === clave);
  const historial = await api("/conversaciones/" + encodeURIComponent(clave));
  if (revision !== revisionVista || clave !== contacto) return;
  $("#conversacion-nombre").textContent = nombreContacto(clave);
  $("#control-bot").textContent = item.pendiente ? "Devolver al asistente" : "Tomar conversación";
  $("#recepcion-form").hidden = !item.pendiente;
  renderMensajes($("#bandeja-mensajes"), historial);
}

async function conAviso(tarea) {
  try {
    await tarea();
  } catch (error) {
    avisar(error.message, true);
  }
}

vistas.simulador = ["Simulador", cargarSimulador];
vistas.conversaciones = ["Conversaciones", cargarBandeja];
$("#sim-form").addEventListener("submit", (evento) => {
  evento.preventDefault();
  simular($("#sim-texto").value);
});
$("#sim-sugerencias").addEventListener("click", (evento) => {
  const reserva = evento.target.closest("[data-reserva]");
  if (reserva && !demosEnCurso) {
    reserva.disabled = true;
    conAviso(async () => {
      try {
        const texto = await ejemploReserva();
        if (demosEnCurso) return;
        identificador = crearId();
        await simular(texto);
      } finally {
        reserva.disabled = false;
      }
    });
  }
  const sugerencia = evento.target.closest("[data-texto]");
  if (sugerencia) simular(sugerencia.dataset.texto);
});
$("#sim-acciones").addEventListener("click", (evento) => {
  const opcion = evento.target.closest("[data-respuesta]");
  if (opcion) simular(opcion.dataset.respuesta);
});
$("#sim-nuevo").addEventListener("click", () => {
  identificador = crearId();
  $("#sim-acciones").hidden = true;
  $("#sim-texto").value = "";
  $("#sim-estado").textContent = "Asistente de prueba";
  conAviso(cargarSimulador);
});
$("#sim-refrescar").addEventListener("click", () => conAviso(cargarSimulador));
$("#bandeja-refrescar").addEventListener("click", () => conAviso(cargarBandeja));
$("#conversaciones-lista").addEventListener("click", (evento) => {
  const boton = evento.target.closest("[data-contacto]");
  if (!boton) return;
  contacto = boton.dataset.contacto;
  $("#recepcion-texto").value = "";
  conAviso(cargarBandeja);
});
$("#control-bot").addEventListener("click", () => conAviso(async () => {
  const item = bandeja.find(({ contacto: id }) => id === contacto);
  if (!item) return;
  await api("/conversaciones/" + encodeURIComponent(contacto) + "/control", "POST", { humano: !item.pendiente });
  await cargarBandeja();
}));
$("#recepcion-form").addEventListener("submit", (evento) => {
  evento.preventDefault();
  const form = evento.currentTarget;
  const boton = form.querySelector("button");
  if (boton.disabled || !contacto) return;
  boton.disabled = true;
  conAviso(async () => {
    try {
      await api("/conversaciones/" + encodeURIComponent(contacto) + "/responder", "POST", {
        texto: $("#recepcion-texto").value,
      });
      $("#recepcion-texto").value = "";
      await cargarBandeja();
    } finally {
      boton.disabled = false;
    }
  });
});
cambiarVista();
