const formulario = document.getElementById("formulario-gasto");
const modalidad = formulario.elements.modalidad;
const ayuda = document.getElementById("ayuda-reparto");
const filas = formulario.querySelectorAll("[data-participante]");
const instrucciones = {
  iguales: "Selecciona a las personas entre quienes se dividirá el importe.",
  porcentajes: "Indica un porcentaje por persona. La suma debe ser 100 %.",
  exactos: "Indica un monto en MXN por persona. La suma debe coincidir con el importe.",
};

function mostrarValores() {
  ayuda.textContent = instrucciones[modalidad.value];
  for (const fila of filas) {
    const seleccionado = fila.querySelector('input[type="checkbox"]').checked;
    const valor = fila.querySelector("[data-valor]");
    const visible = modalidad.value !== "iguales" && seleccionado;
    const campo = valor.querySelector("input");
    valor.hidden = !visible && !valor.querySelector(".invalid-feedback");
    campo.disabled = valor.hidden;
  }
}

formulario.addEventListener("change", mostrarValores);
mostrarValores();

const guardar = formulario.querySelector("[data-guardar-gasto]");
const textoGuardar = guardar.textContent;
let enviando = false;

formulario.addEventListener("submit", evento => {
  if (enviando) {
    evento.preventDefault();
    return;
  }
  enviando = true;
  guardar.disabled = true;
  guardar.textContent = "Guardando…";
});

window.addEventListener("pageshow", () => {
  enviando = false;
  guardar.disabled = false;
  guardar.textContent = textoGuardar;
});
