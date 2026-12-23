(function () {
  "use strict";
  var formulario = document.getElementById("formulario");
  var nombre = document.getElementById("nombre");
  var correo = document.getElementById("correo");
  var mensaje = document.getElementById("mensaje");
  var resultado = document.getElementById("resultado");

  var errores = {
    nombre: document.getElementById("error-nombre"),
    correo: document.getElementById("error-correo"),
    mensaje: document.getElementById("error-mensaje")
  };

  function validar() {
    var ok = true;
    errores.nombre.textContent = "";
    errores.correo.textContent = "";
    errores.mensaje.textContent = "";

    if (nombre.value.trim().length < 2) {
      errores.nombre.textContent = "Escribe un nombre de al menos 2 caracteres.";
      ok = false;
    }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(correo.value.trim())) {
      errores.correo.textContent = "Escribe un correo con formato válido.";
      ok = false;
    }
    if (mensaje.value.trim().length < 10) {
      errores.mensaje.textContent = "El mensaje debe tener al menos 10 caracteres.";
      ok = false;
    }
    return ok;
  }

  formulario.addEventListener("submit", function (evento) {
    evento.preventDefault();
    resultado.textContent = "";
    if (!validar()) {
      resultado.textContent = "Revisa los campos marcados.";
      return;
    }
    resultado.textContent = "Formulario válido: " + nombre.value.trim() + " <" + correo.value.trim() + ">.";
  });

  [nombre, correo, mensaje].forEach(function (campo) {
    campo.addEventListener("input", function () {
      if (resultado.textContent) {
        validar();
      }
    });
  });
})();
