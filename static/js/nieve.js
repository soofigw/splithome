(() => {
  const lienzo = document.querySelector('canvas.nieve');
  const contexto = lienzo?.getContext('2d');
  if (!contexto) return;

  const movimientoReducido = matchMedia('(prefers-reduced-motion: reduce)');
  const pantallaPequena = matchMedia('(max-width: 767px)');
  // Descarta la preferencia de la versión que tenía un interruptor manual.
  try { localStorage.removeItem('splithome-nieve-desactivada'); } catch {}
  const capas = [
    { radio: 1.25, velocidad: 15, opacidad: .46, suavidad: .38 },
    { radio: 2.15, velocidad: 24, opacidad: .72, suavidad: .48 },
    { radio: 4.00, velocidad: 37, opacidad: .62, suavidad: .76 },
  ];
  const dibujos = capas.map(({ suavidad }) => {
    const dibujo = document.createElement('canvas');
    dibujo.width = dibujo.height = 24;
    const pincel = dibujo.getContext('2d');
    const degradado = pincel.createRadialGradient(12, 12, 0, 12, 12, 12);
    degradado.addColorStop(0, '#f3fff7');
    degradado.addColorStop(1 - suavidad, '#e7fff4');
    degradado.addColorStop(1, '#e7fff400');
    pincel.fillStyle = degradado;
    pincel.fillRect(0, 0, 24, 24);
    return dibujo;
  });

  let cuadro = null;
  let tiempoAnterior = null;
  let ancho = 0;
  let alto = 0;
  let copos = [];

  function ajustar() {
    ancho = lienzo.clientWidth;
    alto = lienzo.clientHeight;
    if (movimientoReducido.matches || !ancho || !alto) return;
    const escala = Math.min(devicePixelRatio || 1, 1.5);
    lienzo.width = Math.round(ancho * escala);
    lienzo.height = Math.round(alto * escala);
    contexto.setTransform(escala, 0, 0, escala, 0, 0);
    const cantidad = pantallaPequena.matches ? 30 : 72;
    copos = Array.from({ length: cantidad }, (_, indice) => {
      const nivel = indice < cantidad * .48 ? 0 : indice < cantidad * .84 ? 1 : 2;
      const capa = capas[nivel];
      return {
        x: Math.random() * ancho, y: Math.random() * alto,
        radio: capa.radio * (.72 + Math.random() * .65),
        velocidad: capa.velocidad * (.70 + Math.random() * .60),
        opacidad: capa.opacidad * (.65 + Math.random() * .35),
        fase: Math.random() * 2 * Math.PI, nivel,
      };
    });
  }

  function dibujar(tiempo) {
    const paso = tiempoAnterior === null ? 0 : Math.min((tiempo - tiempoAnterior) / 1000, .05);
    tiempoAnterior = tiempo;
    contexto.clearRect(0, 0, ancho, alto);
    for (const copo of copos) {
      copo.y += copo.velocidad * paso;
      copo.x += Math.sin(tiempo / 1200 + copo.fase) * (5 + copo.nivel * 4) * paso;
      if (copo.y > alto + copo.radio) {
        copo.y = -copo.radio;
        copo.x = Math.random() * ancho;
      }
      if (copo.x > ancho + copo.radio) copo.x = -copo.radio;
      if (copo.x < -copo.radio) copo.x = ancho + copo.radio;
      contexto.globalAlpha = copo.opacidad;
      contexto.drawImage(dibujos[copo.nivel], copo.x - copo.radio, copo.y - copo.radio, copo.radio * 2, copo.radio * 2);
    }
    cuadro = requestAnimationFrame(dibujar);
  }

  function actualizar() {
    const permitido = !movimientoReducido.matches;
    lienzo.classList.toggle('nieve-activa', permitido);
    if (permitido && !document.hidden) {
      if (cuadro === null) {
        if (!copos.length) ajustar();
        cuadro = requestAnimationFrame(dibujar);
      }
    } else if (cuadro !== null) {
      cancelAnimationFrame(cuadro);
      cuadro = null;
      tiempoAnterior = null;
    }
  }

  document.addEventListener('visibilitychange', actualizar);
  movimientoReducido.addEventListener('change', actualizar);
  new ResizeObserver(ajustar).observe(lienzo);
  actualizar();
})();
