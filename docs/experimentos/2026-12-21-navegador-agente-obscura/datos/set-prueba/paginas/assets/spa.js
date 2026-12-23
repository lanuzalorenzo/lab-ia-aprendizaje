(function () {
  "use strict";
  var app = document.getElementById("app");
  var iniciada = false;
  var RETARDO_MS = 1800;

  function crearElementos() {
    var elementos = [];
    for (var i = 1; i <= 900; i += 1) {
      elementos.push({
        id: i,
        etiqueta: "Elemento " + i,
        grupo: i % 3 === 0 ? "control" : "muestra",
        peso: ((i * 37) % 97) + 1
      });
    }
    elementos.sort(function (a, b) {
      return b.peso - a.peso;
    });
    return elementos;
  }

  var DATOS = crearElementos();

  function rutaActual() {
    var ruta = (window.location.hash || "#/inicio").replace(/^#/, "");
    return ruta === "/elementos" || ruta === "/acerca" ? ruta : "/inicio";
  }

  function enlazarRutas() {
    Array.prototype.forEach.call(document.querySelectorAll("button[data-ruta]"), function (boton) {
      boton.addEventListener("click", function () {
        window.location.hash = boton.dataset.ruta;
      });
    });
  }

  function render() {
    if (!iniciada) {
      return;
    }
    var ruta = rutaActual();
    app.innerHTML = "";
    var titulo = document.createElement("h2");

    if (ruta === "/elementos") {
      titulo.textContent = "Elementos renderizados en cliente (" + DATOS.length + ")";
      app.appendChild(titulo);
      var lista = document.createElement("ul");
      lista.id = "lista-spa";
      DATOS.forEach(function (item) {
        var li = document.createElement("li");
        li.textContent = item.etiqueta + " · " + item.grupo + " · peso " + item.peso;
        lista.appendChild(li);
      });
      app.appendChild(lista);
    } else if (ruta === "/acerca") {
      titulo.textContent = "Acerca de esta SPA";
      app.appendChild(titulo);
      var p = document.createElement("p");
      p.textContent = "Aplicación sintética con arranque simulado de 1,8 segundos, datos generados en memoria y tres rutas gestionadas con hash.";
      app.appendChild(p);
      var p2 = document.createElement("p");
      p2.textContent = "Ruta activa: " + ruta;
      app.appendChild(p2);
    } else {
      titulo.textContent = "Inicio de la SPA";
      app.appendChild(titulo);
      var p3 = document.createElement("p");
      p3.textContent = "La aplicación ha terminado su arranque lento. Usa las rutas de arriba para navegar sin recargar el documento.";
      app.appendChild(p3);
      var resumen = document.createElement("p");
      resumen.textContent = "Total de elementos disponibles: " + DATOS.length + ". Ruta activa: " + ruta;
      app.appendChild(resumen);
    }
    app.dataset.ruta = ruta;
  }

  window.addEventListener("hashchange", render);
  enlazarRutas();

  window.setTimeout(function () {
    iniciada = true;
    render();
  }, RETARDO_MS);
})();
