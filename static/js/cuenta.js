(() => {
  const panel = document.querySelector(".cuenta-panel");
  const icons = document.getElementById("iconos-cuenta");
  if (!panel || !icons) return;

  for (const input of panel.querySelectorAll('input[type="email"],input[type="password"],input[name="login"]')) {
    const password = input.type === "password";
    const field = document.createElement("div");
    field.className = "campo-cuenta";
    input.before(field);
    field.append(input, icons.content.querySelector(password ? "[data-candado]" : "[data-correo]").cloneNode(true));
    if (!password) continue;

    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.textContent = "Mostrar";
    toggle.setAttribute("aria-label", "Mostrar contraseña");
    if (input.id) toggle.setAttribute("aria-controls", input.id);
    toggle.addEventListener("click", () => {
      const visible = input.type === "password";
      input.type = visible ? "text" : "password";
      toggle.textContent = visible ? "Ocultar" : "Mostrar";
      toggle.setAttribute("aria-label", visible ? "Ocultar contraseña" : "Mostrar contraseña");
    });
    field.append(toggle);
  }
})();
