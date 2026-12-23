(function () {
  "use strict";
  var estado = document.getElementById("estado");
  var lista = document.getElementById("lista");

  fetch("assets/datos.json")
    .then(function (respuesta) {
      if (!respuesta.ok) {
        throw new Error("HTTP " + respuesta.status);
      }
      return respuesta.json();
    })
    .then(function (datos) {
      lista.innerHTML = "";
      datos.forEach(function (elemento) {
        var li = document.createElement("li");
        li.dataset.id = String(elemento.id);
        li.textContent = elemento.nombre + " — " + elemento.categoria + " (" + elemento.valor + ")";
        lista.appendChild(li);
      });
      estado.textContent = "Cargados " + datos.length + " elementos desde assets/datos.json.";
    })
    .catch(function (error) {
      estado.textContent = "Error al cargar los datos: " + error.message;
    });
})();
