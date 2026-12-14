(() => {
  const formatPesos = new Intl.NumberFormat("es-MX");

  function toCentavos(value) {
    if (!/^[0-9]{1,16}(?:[.,][0-9]{1,2})?$/.test(value)) return null;
    const [pesos, decimals = ""] = value.split(/[.,]/);
    return BigInt(pesos) * 100n + BigInt(decimals.padEnd(2, "0"));
  }

  function decimalPart(centavos) {
    return String(centavos % 100n).padStart(2, "0");
  }

  document.querySelectorAll("[data-importe-pago]").forEach((form) => {
    const maximo = BigInt(form.dataset.maximo);
    const deuda = BigInt(form.dataset.deuda);
    const input = form.querySelector("input");
    const grupo = form.querySelector("[data-porcentajes]");
    const saldo = form.querySelector("[data-saldo]");
    const estimate = saldo.querySelector("output");

    const update = () => {
      const amount = toCentavos(input.value);
      if (amount === null || amount <= 0n || amount > maximo) {
        estimate.textContent = "—";
        return;
      }
      const remaining = deuda - amount;
      estimate.textContent = `$${formatPesos.format(remaining / 100n)}.${decimalPart(remaining)} MXN`;
    };

    grupo.querySelectorAll("[data-porcentaje]").forEach((button) => {
      button.addEventListener("click", () => {
        const amount = (maximo * BigInt(button.dataset.porcentaje) + 50n) / 100n;
        input.value = `${amount / 100n}.${decimalPart(amount)}`;
        update();
      });
    });
    input.addEventListener("input", update);
    saldo.hidden = false;
    grupo.hidden = false;
    grupo.classList.add("d-flex", "flex-wrap", "gap-1");
    update();
  });
})();
