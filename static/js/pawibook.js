/* Pawibook — interacciones del sitio */
(function () {
  "use strict";

  const $ = (sel, raiz) => (raiz || document).querySelector(sel);
  const $$ = (sel, raiz) => Array.from((raiz || document).querySelectorAll(sel));

  // ------------------------------------------------------------ modo oscuro
  // El script del <head> ya puso data-tema y data-oscuro (sin parpadeo). Aquí: el selector del menú, la barra del
  // navegador en el celular (theme-color) y el cambio del sistema cuando se eligió «Auto».
  const raizHtml = document.documentElement;
  const sistemaOscuro = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  const metaColor = $('meta[name="theme-color"]');
  const colorClaro = metaColor ? metaColor.content : "";
  function aplicarTema(tema) {
    raizHtml.setAttribute("data-tema", tema);
    const oscuro = tema === "oscuro" || (tema === "auto" && !!sistemaOscuro && sistemaOscuro.matches);
    raizHtml.toggleAttribute("data-oscuro", oscuro);
    if (metaColor) metaColor.content = oscuro ? "#0E1522" : colorClaro;
    $$("[data-tema-elegir]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.temaElegir === tema ? "true" : "false"));
  }
  aplicarTema(raizHtml.getAttribute("data-tema") || "claro");
  if (sistemaOscuro && sistemaOscuro.addEventListener) {
    sistemaOscuro.addEventListener("change", () => { if (raizHtml.getAttribute("data-tema") === "auto") aplicarTema("auto"); });
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-tema-elegir]");
    if (!b) return;
    try { localStorage.setItem("pawibook_tema", b.dataset.temaElegir); } catch (_) { /* solo por esta visita */ }
    aplicarTema(b.dataset.temaElegir);
  });

  // ------------------------------------------------------------ ver la contraseña (ojo)
  // Todo campo de contraseña lleva un ojo para verla mientras se escribe (salvo data-sin-ojo). Al enviar el
  // formulario vuelve a ocultarse, para que el navegador no la guarde como texto.
  const SVG_OJO = '<svg class="ico" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">';
  const OJO = SVG_OJO + '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>';
  const OJO_TACHADO = SVG_OJO + '<path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/></svg>';
  $$("input[type=password]:not([data-sin-ojo])").forEach((campo) => {
    const caja = document.createElement("span");
    caja.className = "campo-clave";
    campo.parentNode.insertBefore(caja, campo);
    caja.appendChild(campo);
    const boton = document.createElement("button");
    boton.type = "button";
    boton.className = "ver-clave";
    const pintar = (visible) => {
      boton.innerHTML = visible ? OJO_TACHADO : OJO;
      const texto = visible ? "Ocultar contraseña" : "Mostrar contraseña";
      boton.setAttribute("aria-label", texto);
      boton.title = texto;
      boton.setAttribute("aria-pressed", visible ? "true" : "false");
    };
    pintar(false);
    boton.addEventListener("click", () => {
      const ver = campo.type === "password";
      campo.type = ver ? "text" : "password";
      pintar(ver);
      campo.focus({ preventScroll: true });
    });
    caja.appendChild(boton);
    if (campo.form) campo.form.addEventListener("submit", () => { campo.type = "password"; pintar(false); });
  });

  // ------------------------------------------------------------ utilidades
  async function api(url, datos) {
    const opciones = { method: "POST", headers: { "Accept": "application/json" } };
    if (datos !== undefined) {
      opciones.headers["Content-Type"] = "application/json";
      opciones.body = JSON.stringify(datos);
    }
    const r = await fetch(url, opciones);
    if (r.status === 401) { location.href = "/login?next=" + encodeURIComponent(location.pathname); throw new Error("401"); }
    const json = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(json.detail || "Ocurrió un error");
    return json;
  }

  function toast(texto, tipo) {
    $$(".toast").forEach((t) => t.remove());
    const t = document.createElement("div");
    t.className = "toast" + (tipo === "error" ? " error" : "");
    t.setAttribute("role", "status");
    t.textContent = texto;
    document.body.appendChild(t);
    setTimeout(() => t.remove(), 4200);
  }
  window.pawToast = toast;

  // ------------------------------------------------------------ «Usar mi ubicación»
  // Primero la ubicación precisa (GPS). Si no llega a tiempo o no está disponible (bajo techo, PC sin GPS), se
  // pide la aproximada (wifi / red), que responde más rápido. Si la persona no dio permiso, se le dice cómo darlo.
  window.pawUbicar = function (listo) {
    if (!navigator.geolocation) return toast("Tu navegador no permite obtener la ubicación. Haz clic en el mapa.", "error");
    const exito = (pos) => listo(pos.coords.latitude, pos.coords.longitude);
    const fallo = (err) => toast(err && err.code === 1
      ? "No diste permiso para usar tu ubicación. Actívalo en el candado de la barra de direcciones o haz clic en el mapa."
      : "No pudimos obtener tu ubicación. Haz clic en el mapa.", "error");
    navigator.geolocation.getCurrentPosition(exito, (err) => {
      if (err && err.code === 1) return fallo(err);
      navigator.geolocation.getCurrentPosition(exito, fallo, { enableHighAccuracy: false, timeout: 12000, maximumAge: 300000 });
    }, { enableHighAccuracy: true, timeout: 8000, maximumAge: 60000 });
  };

  // flash del servidor
  const flash = $(".toast[data-flash]");
  if (flash) {
    setTimeout(() => flash.remove(), 4500);
    const x = $("button", flash);
    if (x) x.addEventListener("click", () => flash.remove());
  }

  // ------------------------------------------------------------ menú de perfil
  const selector = $(".selector");
  if (selector) {
    const boton = $("button", selector), menu = $(".menu", selector), lista = $(".menu-lista", menu);
    // Sombra abajo de la lista mientras quedan mascotas por ver (avisa que se puede deslizar)
    const sombra = () => {
      if (lista) lista.classList.toggle("hay-mas", lista.scrollTop + lista.clientHeight < lista.scrollHeight - 2);
    };
    if (lista) lista.addEventListener("scroll", sombra, { passive: true });
    // body.menu-abierto: en el celular la página no se mueve mientras el menú está abierto (pawibook.css)
    const mostrarMenu = (abierto) => {
      menu.classList.toggle("oculto", !abierto);
      boton.setAttribute("aria-expanded", abierto ? "true" : "false");
      document.body.classList.toggle("menu-abierto", abierto);
      if (abierto) { menu.scrollTop = 0; if (lista) lista.scrollTop = 0; sombra(); }
    };
    boton.addEventListener("click", (e) => {
      e.stopPropagation();
      mostrarMenu(menu.classList.contains("oculto"));
    });
    document.addEventListener("click", (e) => { if (!selector.contains(e.target)) mostrarMenu(false); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") mostrarMenu(false); });
  }

  // barra inferior del celular: si se desliza, que se vea la sección actual
  const tabbar = $(".tabbar");
  const tabActual = tabbar && $("a.activo", tabbar);
  if (tabActual && tabbar.scrollWidth > tabbar.clientWidth) {
    tabbar.scrollLeft = tabActual.offsetLeft - (tabbar.clientWidth - tabActual.offsetWidth) / 2;
  }

  // ------------------------------------------------------------ notificaciones push (push.py)
  // Solo con sesión y con la clave pública del servidor. El permiso se pide al tocar «Activar» (nunca solo).
  const clavePush = ($('meta[name="pawibook-push"]') || {}).content || "";
  const soportaPush = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  const esIOS = /iPhone|iPad|iPod/.test(navigator.userAgent);
  const instalada = (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) || navigator.standalone;
  let registroSW = null;
  const bytesClave = (b64) => {
    const s = atob((b64 + "=".repeat((4 - b64.length % 4) % 4)).replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from(s, (c) => c.charCodeAt(0));
  };
  const esAndroid = /Android/.test(navigator.userAgent);
  let avisoPush = null;  // por qué no se pudo activar la última vez (se muestra en la tarjeta)
  const AYUDA_BLOQUEO = esAndroid
    ? "Están bloqueadas para Pawibook. En Chrome: toca el ícono a la izquierda de la dirección (o ⋮ → Configuración → Configuración de sitios) → Notificaciones → Permitir. Si instalaste la app: mantén presionado su ícono → Información de la app → Notificaciones. Revisa también en los Ajustes del celular que Chrome tenga las notificaciones activadas."
    : "Están bloqueadas para Pawibook: toca el candado junto a la dirección → Notificaciones → Permitir, y vuelve a intentarlo.";
  // Para saber por qué falla en algunos equipos: solo la etapa y el tipo de error (nada personal)
  const informarPush = (etapa, err) => fetch("/api/push/error", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ etapa, error: String((err && err.name) || err || ""), mensaje: String((err && err.message) || "") }),
  }).catch(() => {});
  const conLimite = (promesa, ms) => Promise.race([promesa, new Promise((_, no) => setTimeout(() => no(new Error("tiempo agotado")), ms))]);
  async function pintarPush() {
    const cajas = $$("[data-push-caja]");
    if (!cajas.length) return;
    let texto = null, activa = false, puede = soportaPush && !!clavePush;
    if (!puede) {
      texto = esIOS && !instalada
        ? "En iPhone: toca Compartir → «Agregar a inicio», abre Pawibook desde ese ícono y actívalas ahí."
        : "Este navegador no permite notificaciones (pasa en los navegadores de Facebook, Instagram y otras apps). Abre pawibook.com en Chrome, Edge o Firefox.";
    } else if (Notification.permission === "denied") {
      texto = AYUDA_BLOQUEO;  // el botón sigue: después de permitirlas se puede volver a tocar sin recargar
    } else if (registroSW) {
      activa = !!(await registroSW.pushManager.getSubscription()) && Notification.permission === "granted";
      if (activa) texto = "Activadas en este navegador. Te avisaremos aunque Pawibook esté cerrado.";
    }
    if (avisoPush && !activa) texto = avisoPush;
    cajas.forEach((c) => {
      c.hidden = false;
      const estado = $("[data-push-estado]", c);
      if (estado.dataset.inicial === undefined) estado.dataset.inicial = estado.textContent;
      estado.textContent = texto || estado.dataset.inicial;
      estado.classList.toggle("texto-error", !!avisoPush && !activa);
      $('[data-push="activar"]', c).hidden = !puede || activa;
      $('[data-push="desactivar"]', c).hidden = !activa;
      c.classList.toggle("activa", activa);
    });
  }
  if (soportaPush && clavePush && document.body.hasAttribute("data-sesion")) {
    navigator.serviceWorker.register("/sw.js").then(async (r) => {
      registroSW = r;
      const sub = await r.pushManager.getSubscription();  // si ya estaba activa, el servidor la mantiene al día
      if (sub && Notification.permission === "granted") api("/api/push/suscribir", sub.toJSON()).catch(() => {});
      pintarPush();
      preguntarPush(!!sub && Notification.permission === "granted");
    }).catch((err) => { informarPush("registrar", err); pintarPush(); });
  } else {
    pintarPush();
    preguntarPush(false);
  }
  async function activarPush() {
    avisoPush = null;
    // El permiso se pide primero, mientras dura el toque (si se espera antes, el navegador puede negarlo solo)
    const permiso = await Notification.requestPermission();
    if (permiso !== "granted") {
      avisoPush = permiso === "denied" ? AYUDA_BLOQUEO
        : "No se activaron: cuando el navegador pregunte, toca «Permitir». Si no apareció la pregunta, busca una campanita tachada junto a la dirección y tócala.";
      informarPush("permiso", permiso);
      return;
    }
    let sub;
    try {
      const reg = registroSW || await conLimite(navigator.serviceWorker.ready, 10000);
      sub = await conLimite(reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytesClave(clavePush) }), 20000);
    } catch (err) {
      avisoPush = "Este navegador no pudo conectarse a su servicio de notificaciones (" + ((err && err.name) || "error") + "). "
        + (navigator.brave ? "En Brave: Configuración → Privacidad y seguridad → activa «Usar los servicios de Google para mensajería push»."
          : "Actualiza Chrome e inténtalo de nuevo. En celulares sin servicios de Google (algunos Huawei) no están disponibles.");
      informarPush("suscribir", err);
      return;
    }
    try {
      await api("/api/push/suscribir", sub.toJSON());
    } catch (err) {
      avisoPush = "No se pudo guardar en Pawibook: " + err.message;
      informarPush("guardar", err);
      return;
    }
    toast("¡Listo! Te avisaremos aunque Pawibook esté cerrado.");
  }
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-push]");
    if (!b) return;
    b.disabled = true;
    try {
      if (b.dataset.push === "activar") {
        await activarPush();
        if (avisoPush) toast("No se pudieron activar: mira el mensaje en la tarjeta.", "error");
      } else {
        const reg = registroSW || await conLimite(navigator.serviceWorker.ready, 10000);
        const sub = await reg.pushManager.getSubscription();
        if (sub) { await api("/api/push/desuscribir", { endpoint: sub.endpoint }).catch(() => {}); await sub.unsubscribe(); }
        toast("Listo: este navegador ya no recibirá avisos.");
      }
    } catch (err) {
      informarPush(b.dataset.push, err);
      toast("No se pudo cambiar. Inténtalo de nuevo.", "error");
    } finally {
      b.disabled = false;
      pintarPush();
    }
  });
  // ------------------------------------------------------------ preguntar una vez (por cuenta y equipo)
  // Al entrar sale «¿Te avisamos al instante?». Se guarda en el navegador, por cuenta: «aceptado» o «nunca» = no sale
  // más; «Ahora no» = vuelve a preguntar al iniciar sesión otra vez (o a los 7 días).
  function preguntarPush(yaActivas) {
    const dlg = $("#pregunta-push");
    const [cuenta, entrada = ""] = (document.body.dataset.sesion || "").split(".");
    if (!dlg || !cuenta || !dlg.showModal) return;
    const clave = "pawibook_push_pregunta_" + cuenta;
    const leer = () => { try { return localStorage.getItem(clave) || ""; } catch (_) { return "nunca"; } };
    const guardar = (v) => { try { localStorage.setItem(clave, v); } catch (_) {} };
    const luego = () => guardar("luego:" + Date.now() + ":" + entrada);
    if (yaActivas) { guardar("aceptado"); return; }
    const v = leer();
    if (v === "nunca" || v === "aceptado") return;
    if (v.startsWith("luego:")) {
      const [, cuando, quien] = v.split(":");
      if (quien === entrada && Date.now() - Number(cuando) < 7 * 864e5) return;
    }
    // Ni en formularios de entrada ni encima del recorrido guiado de Negocios
    if (/^(\/business)?\/(perfil\/nuevo|cuenta|familia\/unirse|admin|superadmin|verificar|restablecer)/.test(location.pathname)
        || $('link[href*="driver"]')) return;
    const iosSinApp = esIOS && !soportaPush;
    if (!iosSinApp && (!soportaPush || !clavePush || Notification.permission === "denied")) return;
    $(".pregunta-push-ios", dlg).hidden = !iosSinApp;
    $('[data-push-pregunta="activar"]', dlg).hidden = iosSinApp;
    $('[data-push-pregunta="luego"]', dlg).textContent = iosSinApp ? "Entendido" : "Ahora no";
    dlg.addEventListener("cancel", luego);  // Escape = «Ahora no»
    dlg.addEventListener("click", async (e) => {
      const b = e.target.closest("[data-push-pregunta]");
      if (!b) return;
      if (b.dataset.pushPregunta === "nunca") { guardar("nunca"); dlg.close(); return; }
      if (b.dataset.pushPregunta === "luego") { if (leer() !== "nunca") luego(); dlg.close(); return; }
      b.disabled = true;
      try { await activarPush(); } finally { b.disabled = false; pintarPush(); }
      if (!avisoPush) { guardar("aceptado"); dlg.close(); return; }
      // No se pudo: se explica ahí mismo. Si lo negó en el navegador no se insiste (queda la tarjeta en Notificaciones)
      if (Notification.permission === "denied") guardar("nunca"); else luego();
      const error = $(".pregunta-push-error", dlg);
      error.textContent = avisoPush;
      error.hidden = false;
      b.hidden = true;
      $('[data-push-pregunta="luego"]', dlg).textContent = "Cerrar";
    });
    setTimeout(() => { if (!document.querySelector("dialog[open]")) dlg.showModal(); }, 1200);
  }

  // Al cerrar sesión, este navegador deja de estar suscrito (el servidor borra su suscripción con la sesión)
  document.addEventListener("submit", (e) => {
    const f = e.target;
    if (registroSW && f.action && /\/logout$/.test(new URL(f.action, location.href).pathname)) {
      registroSW.pushManager.getSubscription().then((s) => s && s.unsubscribe()).catch(() => {});
    }
  });

  // ------------------------------------------------------------ confirmaciones
  document.addEventListener("submit", (e) => {
    const f = e.target;
    if (f.matches("form[data-confirmar]") && !confirm(f.dataset.confirmar)) e.preventDefault();
  });

  // ------------------------------------------------------------ un solo envío por formulario
  // Un doble toque (o tocar otra vez mientras sube una foto) no envía dos veces. Va en window para correr después
  // de los demás (confirmaciones y formularios que se envían con fetch, que cancelan el envío normal). Los botones
  // se desactivan un instante después, para que su name/value sí viaje con el formulario.
  window.addEventListener("submit", (e) => {
    const f = e.target;
    if (e.defaultPrevented || !(f instanceof HTMLFormElement) || (f.getAttribute("method") || "").toLowerCase() !== "post") return;
    if (f.dataset.enviando === "1") { e.preventDefault(); return; }
    f.dataset.enviando = "1";
    setTimeout(() => $$("button[type=submit], button:not([type]), input[type=submit]", f).forEach((b) => {
      b.disabled = true; b.classList.add("enviando");
    }), 0);
  });
  // Al volver con «Atrás» la página puede venir de la caché: se reactivan los botones
  window.addEventListener("pageshow", () => {
    $$("form[data-enviando]").forEach((f) => {
      delete f.dataset.enviando;
      $$(".enviando", f).forEach((b) => { b.disabled = false; b.classList.remove("enviando"); });
    });
  });

  // ------------------------------------------------------------ me gusta
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-like]");
    if (!b) return;
    e.preventDefault();
    try {
      const r = await api(`/api/publicacion/${b.dataset.like}/like`);
      b.classList.toggle("activa", r.me_gusta);
      b.setAttribute("aria-pressed", r.me_gusta ? "true" : "false");
      $(".n", b).textContent = r.total;
      if (r.me_gusta) { b.classList.add("pop"); setTimeout(() => b.classList.remove("pop"), 250); }
    } catch (err) { if (err.message !== "401") toast(err.message, "error"); }
  });

  // ------------------------------------------------------------ comentarios
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-abrir-comentarios]");
    if (!b) return;
    const pub = b.closest(".publicacion");
    const zona = $(".comentarios", pub);
    zona.classList.remove("oculto");
    const input = $(".form-comentario input", zona);
    if (input) input.focus();
  });

  document.addEventListener("click", (e) => {
    const b = e.target.closest(".ver-mas-coment");
    if (!b) return;
    $$(".comentario.oculto", b.closest(".comentarios")).forEach((c) => c.classList.remove("oculto"));
    b.remove();
  });

  document.addEventListener("submit", async (e) => {
    const f = e.target.closest(".form-comentario");
    if (!f) return;
    e.preventDefault();
    const input = $("input", f);
    const texto = input.value.trim();
    if (!texto) return;
    input.disabled = true;
    try {
      const r = await api(`/api/publicacion/${f.dataset.id}/comentar`, { texto });
      const c = document.createElement("div");
      c.className = "comentario";
      c.innerHTML = r.avatar; // marcado generado por el servidor (escapado)
      const burbuja = document.createElement("div");
      burbuja.className = "comentario-burbuja";
      const a = document.createElement("a");
      a.href = "/p/" + r.handle; a.textContent = r.autor;
      const p = document.createElement("p");
      if (r.html) p.innerHTML = r.html;  // escapado en el servidor, con los enlaces de @menciones y #hashtags
      else p.textContent = r.texto;
      burbuja.append(a, p);
      const pie = document.createElement("div");
      pie.className = "comentario-pie";
      const cuando = document.createElement("span");
      cuando.className = "tenue"; cuando.textContent = "ahora";
      const corazon = document.createElement("button");
      corazon.type = "button"; corazon.className = "corazon-coment";
      corazon.dataset.corazonComentario = r.id;
      corazon.setAttribute("aria-pressed", "false");
      corazon.setAttribute("aria-label", "Me encanta este comentario");
      const icono = $("[data-like] svg", f.closest(".publicacion"));
      if (icono) {
        const s = icono.cloneNode(true);
        s.setAttribute("width", "14"); s.setAttribute("height", "14");
        corazon.appendChild(s);
      }
      const n = document.createElement("span");
      n.className = "n";
      corazon.appendChild(n);
      const borrar = document.createElement("button");
      borrar.type = "button"; borrar.className = "borrar"; borrar.textContent = "Eliminar";
      borrar.dataset.borrarComentario = r.id;
      pie.append(cuando, corazon, borrar);
      const caja = document.createElement("div");
      caja.append(burbuja, pie);
      c.append(caja);
      f.parentElement.insertBefore(c, f);
      input.value = "";
      const contador = $(`[data-n-comentarios="${f.dataset.id}"]`);
      if (contador) contador.textContent = (parseInt(contador.textContent, 10) || 0) + 1;
    } catch (err) { if (err.message !== "401") toast(err.message, "error"); }
    input.disabled = false;
    input.focus();
  });

  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-borrar-comentario]");
    if (!b || !confirm("¿Eliminar este comentario?")) return;
    try {
      await api(`/api/comentario/${b.dataset.borrarComentario}/eliminar`);
      b.closest(".comentario").remove();
    } catch (err) { toast(err.message, "error"); }
  });

  // corazón en un comentario
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-corazon-comentario]");
    if (!b || b.disabled) return;
    e.preventDefault();
    b.disabled = true;
    try {
      const r = await api(`/api/comentario/${b.dataset.corazonComentario}/corazon`);
      b.classList.toggle("activa", r.corazon);
      b.setAttribute("aria-pressed", r.corazon ? "true" : "false");
      $(".n", b).textContent = r.total || "";
      if (r.corazon) { b.classList.add("pop"); setTimeout(() => b.classList.remove("pop"), 250); }
    } catch (err) { if (err.message !== "401") toast(err.message, "error"); }
    b.disabled = false;
  });

  // ------------------------------------------------------------ historias: subir
  // Pawibook Negocios: muestra el nombre de la foto elegida
  $$(".form-historia-negocio input[type=file]").forEach((inp) => inp.addEventListener("change", () => {
    const destino = $(".nombre-archivo", inp.closest("form"));
    if (destino) destino.textContent = inp.files[0] ? inp.files[0].name : "";
  }));

  const dlgHistoria = $("#dialogo-historia");
  if (dlgHistoria) {
    const archivo = $("input[type=file]", dlgHistoria);
    const vista = $(".historia-elegir img", dlgHistoria);
    const ayuda = $(".historia-elegir-texto", dlgHistoria);
    const compartir = $("button[type=submit]", dlgHistoria);
    document.addEventListener("click", (e) => {
      if (!e.target.closest("[data-nueva-historia]")) return;
      if (typeof dlgHistoria.showModal === "function") dlgHistoria.showModal();
      else dlgHistoria.setAttribute("open", "");
      const camara = $("[data-camara]", dlgHistoria);
      if (!archivo.files.length && (!camara || camara.hidden)) archivo.click();  // con cámara, elige en la ventana
    });
    $$("[data-cerrar]", dlgHistoria).forEach((b) => b.addEventListener("click", () => dlgHistoria.close()));
    archivo.addEventListener("change", () => {
      const f = archivo.files[0];
      if (vista.src) URL.revokeObjectURL(vista.src);
      if (f) vista.src = URL.createObjectURL(f);
      else vista.removeAttribute("src");
      vista.hidden = !f;
      ayuda.hidden = !!f;
      compartir.disabled = !f;
    });
    $("form", dlgHistoria).addEventListener("submit", () => {
      compartir.disabled = true;
      compartir.textContent = "Subiendo…";
    });
  }

  // ------------------------------------------------------------ historias: visor
  // Datos en #datos-historias (main.datos_historias). Cada historia dura DURACION en pantalla; tocar la mitad
  // izquierda vuelve, la derecha avanza y mantener presionado pausa. Los textos van siempre con textContent.
  const visor = $("#visor-historias");
  const datosHistorias = $("#datos-historias");
  if (visor && datosHistorias) {
    // Al nivel de <body>: dentro de la columna central quedaría debajo del botón de Pawi y de la barra superior.
    document.body.appendChild(visor);
    let grupos = [];
    try { grupos = JSON.parse(datosHistorias.textContent) || []; } catch (err) { grupos = []; }
    const DURACION = 6000;
    const marco = $(".visor-marco", visor), img = $(".visor-img", visor), barras = $(".visor-barras", visor);
    const autor = $(".visor-autor", visor), nombre = $(".visor-nombre", visor), avatarVisor = $(".visor-avatar", visor);
    const cuando = $(".visor-hace", visor), texto = $(".visor-texto", visor);
    const btnCorazon = $(".visor-corazon", visor), btnVistas = $(".visor-vistas", visor);
    const formBorrar = $(".visor-borrar", visor), panelVieron = $(".visor-vieron", visor);
    const btnPausa = $(".visor-pausa", visor), btnCerrar = $(".visor-cerrar", visor);
    let gi = 0, hi = 0, origen = null;
    let temporizador = null, inicio = 0, restante = DURACION, corriendo = false, cargada = false;
    const motivosPausa = new Set();

    const grupo = () => grupos[gi];
    const historia = () => grupos[gi].historias[hi];
    const primeraSinVer = (g) => Math.max(0, g.historias.findIndex((h) => !h.vista));

    function arrancar() {
      if (corriendo || !cargada || motivosPausa.size) return;
      corriendo = true;
      inicio = Date.now();
      temporizador = setTimeout(siguiente, restante);
    }
    function frenar() {
      if (!corriendo) return;
      clearTimeout(temporizador);
      restante = Math.max(0, restante - (Date.now() - inicio));
      corriendo = false;
    }
    function pausar(motivo, si) {
      if (si) motivosPausa.add(motivo); else motivosPausa.delete(motivo);
      const pausado = motivosPausa.size > 0;
      marco.classList.toggle("pausado", pausado);
      btnPausa.setAttribute("aria-label", pausado ? "Continuar" : "Pausar");
      if (pausado) frenar(); else arrancar();
    }

    function pintarBarras() {
      barras.textContent = "";
      grupo().historias.forEach((h, i) => {
        const b = document.createElement("span");
        b.className = "visor-barra" + (i < hi ? " llena" : i === hi ? " actual" : "");
        b.style.setProperty("--duracion", DURACION + "ms");
        b.appendChild(document.createElement("i"));
        barras.appendChild(b);
      });
    }

    function listo() {
      cargada = true;
      marco.classList.remove("cargando");
      arrancar();
    }

    function mostrar() {
      clearTimeout(temporizador);
      corriendo = false; cargada = false; restante = DURACION;
      motivosPausa.delete("vieron");
      const g = grupo(), h = historia();
      marco.classList.add("cargando");
      marco.classList.toggle("pausado", motivosPausa.size > 0);
      pintarBarras();
      panelVieron.hidden = true;
      btnVistas.setAttribute("aria-expanded", "false");
      // cabecera: el avatar se copia de la barra de historias (ya viene armado y escapado del servidor)
      nombre.textContent = g.nombre;
      autor.href = "/p/" + encodeURIComponent(g.handle);
      cuando.textContent = h.hace;
      avatarVisor.textContent = "";
      const original = document.querySelector(`[data-ver-historias="${g.perfil}"] .avatar`);
      if (original) {
        const copia = original.cloneNode(true);
        copia.style.width = copia.style.height = "34px";
        if (copia.classList.contains("avatar-emoji")) copia.style.fontSize = "18px";
        avatarVisor.appendChild(copia);
      }
      texto.textContent = h.texto;
      texto.hidden = !h.texto;
      // pie: corazón para los demás; vistas y eliminar para quien la publicó
      btnCorazon.hidden = g.mia;
      btnVistas.hidden = !g.mia;
      formBorrar.hidden = !g.mia;
      if (g.mia) {
        $("span", btnVistas).textContent = h.vistas === 1 ? "1 vista" : `${h.vistas} vistas`;
        formBorrar.action = `/historia/${h.id}/eliminar`;
      } else {
        btnCorazon.classList.toggle("activa", !!h.me_gusta);
        btnCorazon.setAttribute("aria-pressed", h.me_gusta ? "true" : "false");
      }
      img.alt = h.texto ? `Historia de ${g.nombre}: ${h.texto}` : `Historia de ${g.nombre}`;
      img.onload = listo;
      img.onerror = listo;  // si la foto no carga, igual avanza
      if (img.getAttribute("src") === h.imagen && img.complete) listo();
      else img.src = h.imagen;
      // vista (las propias no cuentan) y precarga de la siguiente
      if (!g.mia && !h.vista) {
        h.vista = true;
        api(`/api/historia/${h.id}/vista`).catch(() => {});
      }
      const prox = g.historias[hi + 1] || (grupos[gi + 1] && grupos[gi + 1].historias[0]);
      if (prox) (new Image()).src = prox.imagen;
    }

    function siguiente() {
      if (hi < grupo().historias.length - 1) hi++;
      else if (gi < grupos.length - 1) { gi++; hi = primeraSinVer(grupo()); }
      else { cerrar(); return; }
      mostrar();
    }
    function anterior() {
      if (hi > 0) hi--;
      else if (gi > 0) { gi--; hi = 0; }
      mostrar();
    }

    function abrir(perfilId, boton) {
      gi = grupos.findIndex((g) => String(g.perfil) === String(perfilId));
      if (gi < 0) return;
      hi = primeraSinVer(grupo());
      origen = boton;
      motivosPausa.clear();
      visor.hidden = false;
      document.body.classList.add("sin-scroll");
      mostrar();
      btnCerrar.focus();
    }
    function cerrar() {
      clearTimeout(temporizador);
      corriendo = false;
      visor.hidden = true;
      document.body.classList.remove("sin-scroll");
      grupos.forEach((g) => {  // el aro de quien ya se vio entero pasa a gris
        const b = document.querySelector(`[data-ver-historias="${g.perfil}"]`);
        if (b && !g.mia) b.classList.toggle("vista", g.historias.every((h) => h.vista));
      });
      if (origen) origen.focus();
    }

    document.addEventListener("click", (e) => {
      const b = e.target.closest("[data-ver-historias]");
      if (b) abrir(b.dataset.verHistorias, b);
    });
    btnCerrar.addEventListener("click", cerrar);
    visor.addEventListener("click", (e) => { if (e.target === visor) cerrar(); });
    btnPausa.addEventListener("click", () => pausar("boton", !motivosPausa.has("boton")));

    // tocar para avanzar/volver; mantener presionado para pausar (soltar después de una pausa no cambia de historia)
    let presionado = 0;
    $$(".visor-zona", visor).forEach((zona) => {
      zona.addEventListener("pointerdown", () => { presionado = Date.now(); pausar("mantener", true); });
      ["pointerup", "pointerleave", "pointercancel"].forEach((ev) =>
        zona.addEventListener(ev, () => pausar("mantener", false)));
      zona.addEventListener("click", () => {
        const largo = presionado && Date.now() - presionado > 350;
        presionado = 0;
        if (largo) return;
        if (zona.classList.contains("izq")) anterior(); else siguiente();
      });
    });

    document.addEventListener("keydown", (e) => {
      if (visor.hidden) return;
      if (e.key === "Escape") { e.preventDefault(); cerrar(); }
      else if (e.key === "ArrowRight") siguiente();
      else if (e.key === "ArrowLeft") anterior();
      else if (e.key === "Tab") {  // el foco no sale del visor
        const foco = $$("a[href], button:not([hidden])", visor).filter((x) => x.offsetParent !== null);
        if (!foco.length) return;
        const i = foco.indexOf(document.activeElement);
        if (e.shiftKey && i <= 0) { e.preventDefault(); foco[foco.length - 1].focus(); }
        else if (!e.shiftKey && i === foco.length - 1) { e.preventDefault(); foco[0].focus(); }
      }
    });
    document.addEventListener("visibilitychange", () => pausar("oculta", document.hidden));

    btnCorazon.addEventListener("click", async () => {
      const h = historia();
      btnCorazon.disabled = true;
      try {
        const r = await api(`/api/historia/${h.id}/corazon`);
        h.me_gusta = r.me_gusta;
        btnCorazon.classList.toggle("activa", r.me_gusta);
        btnCorazon.setAttribute("aria-pressed", r.me_gusta ? "true" : "false");
        if (r.me_gusta) { btnCorazon.classList.add("pop"); setTimeout(() => btnCorazon.classList.remove("pop"), 250); }
      } catch (err) { if (err.message !== "401") toast(err.message, "error"); }
      btnCorazon.disabled = false;
    });

    btnVistas.addEventListener("click", () => {
      if (!panelVieron.hidden) {
        panelVieron.hidden = true;
        btnVistas.setAttribute("aria-expanded", "false");
        pausar("vieron", false);
        return;
      }
      const h = historia();
      $("h3", panelVieron).textContent = h.vistas ? `La vieron ${h.vistas}` : "Todavía nadie la vio";
      const lista = $("ul", panelVieron);
      lista.textContent = "";
      (h.vieron || []).forEach((v) => {
        const li = document.createElement("li");
        li.textContent = v.nombre + (v.corazon ? " ❤️" : "");
        lista.appendChild(li);
      });
      panelVieron.hidden = false;
      btnVistas.setAttribute("aria-expanded", "true");
      pausar("vieron", true);
    });
  }

  // ------------------------------------------------------------ seguir
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-seguir]");
    if (!b) return;
    e.preventDefault();
    b.disabled = true;
    try {
      const r = await api(`/api/seguir/${b.dataset.seguir}`);
      b.classList.toggle("siguiendo", r.siguiendo);
      b.classList.toggle("btn-primario", !r.siguiendo);
      $(".txt", b).textContent = r.siguiendo ? "Siguiendo" : "Seguir";
      const n = $("[data-seguidores]");
      if (n && n.dataset.seguidores === b.dataset.seguir) n.textContent = r.seguidores;
    } catch (err) { if (err.message !== "401") toast(err.message, "error"); }
    b.disabled = false;
  });

  // ------------------------------------------------------------ pareja
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-interes]");
    if (!b || b.classList.contains("enviado")) return;
    b.disabled = true;
    try {
      const r = await api(`/api/pareja/interes/${b.dataset.interes}`);
      b.classList.add("enviado");
      $(".txt", b).textContent = r.estado === "match" ? "¡Es un match!" : "Interés enviado";
      toast(r.estado === "match" ? "🎉 ¡Match! Ambos se interesaron." : "💞 Le avisamos que te interesa conocerle.");
    } catch (err) { b.disabled = false; if (err.message !== "401") toast(err.message, "error"); }
  });

  // ------------------------------------------------------------ compartir (avisos de perdidos)
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-compartir]");
    if (!b) return;
    const url = b.dataset.compartir, titulo = b.dataset.titulo || document.title;
    if (navigator.share) {
      try { await navigator.share({ title: titulo, text: titulo, url }); } catch (err) { /* cancelado */ }
      return;
    }
    try { await navigator.clipboard.writeText(url); toast("Enlace copiado. ¡Compártelo en tus grupos del barrio!"); }
    catch (err) { window.prompt("Copia este enlace:", url); }
  });

  // ------------------------------------------------------------ compositor
  const compositor = $(".compositor");
  if (compositor) {
    const area = $("textarea", compositor);
    const archivo = $("input[type=file]", compositor);
    const vista = $(".vista-previa", compositor);
    area.addEventListener("input", () => { area.style.height = "auto"; area.style.height = Math.min(area.scrollHeight, 400) + "px"; });
    archivo.addEventListener("change", () => {
      const f = archivo.files[0];
      if (!f) return;
      if (f.size > 10 * 1024 * 1024) { toast("La imagen supera los 10 MB.", "error"); archivo.value = ""; return; }
      $("img", vista).src = URL.createObjectURL(f);
      vista.classList.remove("oculto");
    });
    $("button", vista).addEventListener("click", () => { archivo.value = ""; vista.classList.add("oculto"); });
  }

  // ------------------------------------------------------------ selector de emojis
  // Un botón 😊 junto a los campos donde se escribe (textareas y los que tienen data-emojis). Inserta el emoji
  // donde está el cursor. En los compositores el botón va en la barra de abajo, junto a "Foto".
  const EMOJIS = [
    ["Mascotas", "🐶 🐱 🐰 🐹 🐦 🐢 🐠 🦜 🐕 🐩 🦮 🐈 🐾 🦴 🐟 🥕 🎾 🧶 🏡 🛁 💉 🩺 🐴 🐷"],
    ["Caras", "😀 😃 😄 😁 😆 😂 🤣 😊 😍 🥰 😘 😎 🤩 🥳 😇 🙂 😉 😋 🤗 🤔 😴 🥺 😢 😭 😮 😱 😅 🙃"],
    ["Corazones", "❤️ 🧡 💛 💚 💙 💜 🤎 🖤 🤍 💕 💞 💖 💗 💓 💝 💘"],
    ["Gestos", "👍 👏 🙌 🙏 💪 👋 🤝 ✌️ 👌 🤞 ✨ 🌟 ⭐ 🔥 💯 ✅ 🎉 🎂 🎁 🎈"],
    ["Naturaleza", "🌳 🌲 🌴 🌸 🌼 🌻 🍀 🌞 🌈 ☀️ 🌧️ ❄️ 🏖️ 🏞️ ⛰️ 🌙"],
    ["Comida", "🍖 🍗 🥩 🍕 🍔 🍦 🍰 🍪 ☕ 🥤 🍎 🍉"],
  ];
  let panelEmojis = null, campoEmojis = null, botonEmojis = null;

  function cerrarEmojis() {
    if (panelEmojis) panelEmojis.classList.add("oculto");
    if (botonEmojis) botonEmojis.setAttribute("aria-expanded", "false");
    campoEmojis = botonEmojis = null;
  }

  function insertarEmoji(campo, emoji) {
    const max = campo.maxLength > 0 ? campo.maxLength : Infinity;
    if (campo.value.length + emoji.length > max) return;
    const ini = campo.selectionStart ?? campo.value.length, fin = campo.selectionEnd ?? campo.value.length;
    campo.value = campo.value.slice(0, ini) + emoji + campo.value.slice(fin);
    campo.focus();
    campo.setSelectionRange(ini + emoji.length, ini + emoji.length);
    campo.dispatchEvent(new Event("input", { bubbles: true }));  // contadores y alto automático
  }

  function crearPanelEmojis() {
    const p = document.createElement("div");
    p.className = "panel-emojis oculto";
    p.setAttribute("role", "dialog");
    p.setAttribute("aria-label", "Elegir emoji");
    EMOJIS.forEach(([grupo, lista]) => {
      const t = document.createElement("div");
      t.className = "panel-emojis-grupo";
      t.textContent = grupo;
      const rejilla = document.createElement("div");
      rejilla.className = "panel-emojis-rejilla";
      lista.split(" ").forEach((em) => {
        const b = document.createElement("button");
        b.type = "button"; b.textContent = em; b.setAttribute("aria-label", em);
        rejilla.appendChild(b);
      });
      p.append(t, rejilla);
    });
    p.addEventListener("mousedown", (e) => e.preventDefault());  // el campo no pierde el cursor
    p.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (b && campoEmojis) insertarEmoji(campoEmojis, b.textContent);
    });
    document.body.appendChild(p);
    return p;
  }

  function abrirEmojis(boton, campo) {
    panelEmojis = panelEmojis || crearPanelEmojis();
    if (botonEmojis === boton) { cerrarEmojis(); return; }
    campoEmojis = campo; botonEmojis = boton;
    // Dentro de una ventana modal (<dialog>) el panel tiene que ir en ella: lo de afuera queda tapado.
    const contenedor = boton.closest("dialog") || document.body;
    if (panelEmojis.parentElement !== contenedor) contenedor.appendChild(panelEmojis);
    boton.setAttribute("aria-expanded", "true");
    panelEmojis.classList.remove("oculto");
    panelEmojis.scrollTop = 0;
    const r = boton.getBoundingClientRect(), ancho = panelEmojis.offsetWidth, alto = panelEmojis.offsetHeight;
    const izquierda = Math.max(8, Math.min(r.right - ancho, window.innerWidth - ancho - 8));
    const arriba = r.bottom + 6 + alto > window.innerHeight && r.top - 6 - alto > 0 ? r.top - 6 - alto : r.bottom + 6;
    panelEmojis.style.left = izquierda + "px";
    panelEmojis.style.top = Math.max(8, arriba) + "px";
  }

  function agregarBotonEmojis(campo) {
    if (campo.dataset.emojisListo || campo.disabled || campo.readOnly) return;
    campo.dataset.emojisListo = "1";
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn-emoji";
    b.textContent = "😊";
    b.title = "Insertar emoji";
    b.setAttribute("aria-label", "Insertar emoji");
    b.setAttribute("aria-haspopup", "dialog");
    b.setAttribute("aria-expanded", "false");
    b.addEventListener("mousedown", (e) => e.preventDefault());
    b.addEventListener("click", (e) => { e.preventDefault(); abrirEmojis(b, campo); });
    const pie = campo.closest(".compositor") && $(".compositor-pie", campo.closest(".compositor"));
    if (pie) pie.insertBefore(b, pie.firstElementChild ? pie.firstElementChild.nextSibling : null);
    else campo.insertAdjacentElement("afterend", b);
  }

  $$("textarea:not([data-sin-emojis]), input[data-emojis]").forEach(agregarBotonEmojis);
  document.addEventListener("click", (e) => {
    if (panelEmojis && !panelEmojis.contains(e.target) && !e.target.closest(".btn-emoji")) cerrarEmojis();
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") cerrarEmojis(); });
  window.addEventListener("resize", cerrarEmojis);
  window.addEventListener("scroll", cerrarEmojis, { passive: true });

  // ------------------------------------------------------------ etiquetar (@menciones)
  // En los campos con data-menciones: al escribir «@» (y letras) sale una lista de mascotas y negocios
  // (/api/menciones: primero los propios y los que sigue la cuenta) y al elegir uno se escribe «@handle ».
  // En los compositores hay además un botón «@ Etiquetar». Los datos se pintan con textContent.
  const RE_MENCION = /(?:^|[^\p{L}\p{N}_@#/&])@([\p{L}\p{N}-]{0,30})$/u;
  const cacheMenc = new Map();
  let listaMenc = null, campoMenc = null, inicioMenc = -1, opcionesMenc = [], activaMenc = -1;
  let pedidoMenc = 0, esperaMenc = null;

  function crearListaMenciones() {
    const l = document.createElement("ul");
    l.className = "lista-menciones oculto";
    l.id = "lista-menciones";
    l.setAttribute("role", "listbox");
    l.setAttribute("aria-label", "Mascotas y negocios para etiquetar");
    l.addEventListener("mousedown", (e) => e.preventDefault());  // el campo no pierde el cursor
    l.addEventListener("click", (e) => {
      const li = e.target.closest("[data-i]");
      if (li) elegirMencion(+li.dataset.i);
    });
    document.body.appendChild(l);
    return l;
  }

  function cerrarMenciones() {
    if (listaMenc) listaMenc.classList.add("oculto");
    if (campoMenc) {
      campoMenc.setAttribute("aria-expanded", "false");
      campoMenc.removeAttribute("aria-activedescendant");
    }
    campoMenc = null; inicioMenc = -1; opcionesMenc = []; activaMenc = -1;
  }

  // «… @lu|» (cursor después) → { inicio de la @, texto buscado }; si no, null
  function consultaMencion(campo) {
    const pos = campo.selectionStart;
    if (pos == null || pos !== campo.selectionEnd) return null;
    const m = campo.value.slice(0, pos).match(RE_MENCION);
    return m ? { inicio: pos - m[1].length - 1, q: m[1] } : null;
  }

  async function buscarMenciones(campo) {
    const c = consultaMencion(campo);
    if (!c) { if (campoMenc === campo) cerrarMenciones(); return; }
    campoMenc = campo; inicioMenc = c.inicio;
    const clave = c.q.toLowerCase(), n = ++pedidoMenc;
    let perfiles = cacheMenc.get(clave);
    if (!perfiles) {
      try {
        const r = await fetch("/api/menciones?q=" + encodeURIComponent(clave), { headers: { Accept: "application/json" } });
        if (!r.ok) { if (n === pedidoMenc) cerrarMenciones(); return; }
        perfiles = (await r.json()).perfiles || [];
        cacheMenc.set(clave, perfiles);
      } catch (e) { return; }
    }
    if (n !== pedidoMenc || campoMenc !== campo) return;  // ya escribió otra cosa
    pintarMenciones(perfiles, clave);
  }

  function pintarMenciones(perfiles, clave) {
    listaMenc = listaMenc || crearListaMenciones();
    listaMenc.replaceChildren();
    opcionesMenc = perfiles;
    activaMenc = perfiles.length ? 0 : -1;
    if (!perfiles.length) {
      const li = document.createElement("li");
      li.className = "menciones-vacio";
      li.textContent = clave ? "No encontramos esa mascota o negocio." : "Escribe el nombre de una mascota o negocio.";
      listaMenc.appendChild(li);
    }
    perfiles.forEach((pf, i) => {
      const li = document.createElement("li");
      li.id = "mencion-op-" + i;
      li.dataset.i = i;
      li.setAttribute("role", "option");
      const figura = document.createElement("span");
      figura.className = "mencion-avatar";
      if (pf.foto) {
        const img = document.createElement("img");
        img.src = pf.foto; img.alt = ""; img.loading = "lazy";
        figura.appendChild(img);
      } else figura.textContent = pf.emoji || "🐾";
      const txt = document.createElement("span");
      txt.className = "mencion-txt";
      const nombre = document.createElement("b");
      nombre.textContent = pf.nombre;
      if (pf.verificado) {
        const v = document.createElement("span");
        v.className = "mencion-verif"; v.textContent = " ✓"; v.setAttribute("aria-label", "verificado");
        nombre.appendChild(v);
      }
      const sub = document.createElement("small");
      sub.textContent = "@" + pf.handle + (pf.sub ? " · " + pf.sub : "");
      txt.append(nombre, sub);
      li.append(figura, txt);
      listaMenc.appendChild(li);
    });
    const contenedor = campoMenc.closest("dialog") || document.body;
    if (listaMenc.parentElement !== contenedor) contenedor.appendChild(listaMenc);
    listaMenc.classList.remove("oculto");
    campoMenc.setAttribute("aria-expanded", "true");
    marcarMencion();
    colocarMenciones();
  }

  function marcarMencion() {
    $$("[role=option]", listaMenc).forEach((li, i) => {
      li.setAttribute("aria-selected", i === activaMenc ? "true" : "false");
      if (i === activaMenc) li.scrollIntoView({ block: "nearest" });
    });
    if (activaMenc >= 0) campoMenc.setAttribute("aria-activedescendant", "mencion-op-" + activaMenc);
    else campoMenc.removeAttribute("aria-activedescendant");
  }

  // Debajo del campo (o arriba si no cabe). En el celular cuenta el teclado abierto (visualViewport).
  function colocarMenciones() {
    if (!listaMenc || !campoMenc || listaMenc.classList.contains("oculto")) return;
    const r = campoMenc.getBoundingClientRect(), vv = window.visualViewport;
    const arribaVista = vv ? vv.offsetTop : 0, abajoVista = arribaVista + (vv ? vv.height : window.innerHeight);
    const ancho = Math.min(340, window.innerWidth - 16);
    listaMenc.style.width = ancho + "px";
    const alto = listaMenc.offsetHeight;
    const abajo = r.bottom + 4, arriba = r.top - 4 - alto;
    listaMenc.style.left = Math.max(8, Math.min(r.left, window.innerWidth - ancho - 8)) + "px";
    listaMenc.style.top = (abajo + alto > abajoVista - 8 && arriba > arribaVista + 8 ? arriba : abajo) + "px";
  }

  function elegirMencion(i) {
    const pf = opcionesMenc[i], campo = campoMenc;
    if (!pf || !campo) return;
    // «@lu|na» con el cursor en medio: se reemplaza la palabra entera
    const resto = campo.value.slice(campo.selectionStart).replace(/^[\p{L}\p{N}-]+/u, "");
    const insertar = "@" + pf.handle + (resto.startsWith(" ") ? "" : " ");
    const nuevo = campo.value.slice(0, inicioMenc) + insertar + resto;
    if (campo.maxLength > 0 && nuevo.length > campo.maxLength) { cerrarMenciones(); return; }
    const pos = inicioMenc + insertar.length + (resto.startsWith(" ") ? 1 : 0);
    campo.value = nuevo;
    campo.focus();
    campo.setSelectionRange(pos, pos);
    cerrarMenciones();
    campo.dispatchEvent(new Event("input", { bubbles: true }));  // contadores y alto automático
  }

  function teclaMenciones(e) {
    if (e.isComposing || !listaMenc || listaMenc.classList.contains("oculto") || campoMenc !== e.target) return;
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && opcionesMenc.length) {
      e.preventDefault();
      activaMenc = (activaMenc + (e.key === "ArrowDown" ? 1 : -1) + opcionesMenc.length) % opcionesMenc.length;
      marcarMencion();
    } else if ((e.key === "Enter" || e.key === "Tab") && activaMenc >= 0) {
      e.preventDefault();  // en un comentario, Enter elige y no envía
      elegirMencion(activaMenc);
    } else if (e.key === "Escape") {
      e.preventDefault();
      cerrarMenciones();
    }
  }

  function activarMenciones(campo) {
    if (campo.dataset.mencionesListo || campo.disabled || campo.readOnly) return;
    campo.dataset.mencionesListo = "1";
    campo.setAttribute("aria-autocomplete", "list");
    campo.setAttribute("aria-controls", "lista-menciones");
    campo.setAttribute("aria-expanded", "false");
    campo.addEventListener("input", () => {
      clearTimeout(esperaMenc);
      esperaMenc = setTimeout(() => buscarMenciones(campo), 120);
    });
    campo.addEventListener("keydown", teclaMenciones);
    campo.addEventListener("click", () => { if (campoMenc === campo) buscarMenciones(campo); });
    campo.addEventListener("blur", () => setTimeout(() => {
      if (campoMenc === campo && document.activeElement !== campo) cerrarMenciones();
    }, 150));
    const comp = campo.closest(".compositor"), pie = comp && $(".compositor-pie", comp);
    if (!pie) return;
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn btn-fantasma btn-chico btn-etiquetar";
    b.innerHTML = '@<span class="txt"> Etiquetar</span>';  // en el celular, solo «@»
    b.title = "Etiquetar a una mascota o negocio";
    b.setAttribute("aria-label", "Etiquetar a una mascota o negocio");
    b.addEventListener("mousedown", (e) => e.preventDefault());
    b.addEventListener("click", () => {
      const enfocado = document.activeElement === campo;
      const ini = enfocado ? campo.selectionStart : campo.value.length;
      const fin = enfocado ? campo.selectionEnd : ini;
      const antes = campo.value.slice(0, ini);
      const txt = (antes && !/\s$/.test(antes) ? " " : "") + "@";
      if (campo.maxLength > 0 && campo.value.length + txt.length > campo.maxLength) return;
      campo.value = antes + txt + campo.value.slice(fin);
      campo.focus();
      campo.setSelectionRange(ini + txt.length, ini + txt.length);
      campo.dispatchEvent(new Event("input", { bubbles: true }));
    });
    const emoji = $(".btn-emoji", pie), ancla = emoji || pie.firstElementChild;
    pie.insertBefore(b, ancla ? ancla.nextSibling : null);
  }

  $$("[data-menciones]").forEach(activarMenciones);

  // ------------------------------------------------------------ tomar la foto con la cámara
  // Junto a «Galería» va «Cámara» ([data-camara] dentro de [data-fotos]). En el celular abre directo la cámara del
  // teléfono (atributo capture); en la computadora, una ventana con la cámara web (getUserMedia) que deja la foto en
  // el mismo <input type=file>, como si se hubiera elegido de la galería: la vista previa y el envío son los de
  // siempre. Si el equipo no tiene cámara, el botón no aparece.
  const CAMARA_DEL_SISTEMA = /Android|iPhone|iPad|iPod/i.test(navigator.userAgent)
    || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);  // iPad con iPadOS
  const ERRORES_CAMARA = {
    NotAllowedError: "No diste permiso para usar la cámara. Actívalo en el candado de la barra de direcciones y vuelve a intentarlo, o usa «Galería».",
    SecurityError: "El navegador no deja usar la cámara aquí. Usa «Galería».",
    NotFoundError: "No encontramos una cámara en este equipo. Usa «Galería» para elegir una foto.",
    OverconstrainedError: "No encontramos una cámara en este equipo. Usa «Galería» para elegir una foto.",
    NotReadableError: "Otra aplicación está usando la cámara (por ejemplo, una videollamada). Ciérrala y vuelve a intentarlo.",
  };
  let dlgCamara = null, flujoCamara = null, inputCamara = null, fotoCamara = null, hayCamaraPC = null;
  let camaras = [], camaraActual = 0;

  function ponerArchivo(input, archivo) {
    const dt = new DataTransfer();
    dt.items.add(archivo);
    input.files = dt.files;
    input.dispatchEvent(new Event("change", { bubbles: true }));  // vista previa, nombre del archivo, etc.
  }

  function apagarCamara() {
    if (flujoCamara) flujoCamara.getTracks().forEach((t) => t.stop());
    flujoCamara = null;
  }

  function modoCamara(foto) {
    $("video", dlgCamara).hidden = foto;
    $("img", dlgCamara).hidden = !foto;
    $("[data-cam=tomar]", dlgCamara).hidden = foto;
    $("[data-cam=girar]", dlgCamara).hidden = foto || camaras.length < 2;
    $("[data-cam=repetir]", dlgCamara).hidden = !foto;
    $("[data-cam=usar]", dlgCamara).hidden = !foto;
    (foto ? $("[data-cam=usar]", dlgCamara) : $("[data-cam=tomar]", dlgCamara)).focus();
  }

  function crearDialogoCamara(icono) {
    const d = document.createElement("dialog");
    d.className = "modal dialogo-camara";
    d.setAttribute("aria-labelledby", "titulo-camara");
    // Solo textos fijos (nada que venga del usuario).
    d.innerHTML = `
      <div class="modal-cabecera"><h2 id="titulo-camara">Tomar una foto</h2>
        <button type="button" class="btn-icono" data-cerrar aria-label="Cerrar"><svg class="ico" width="20" height="20"
          viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"
          aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg></button></div>
      <div class="modal-cuerpo">
        <div class="camara-vista">
          <video playsinline muted></video>
          <img alt="La foto que tomaste" hidden>
          <p class="camara-estado" role="status"></p>
        </div>
      </div>
      <div class="modal-pie">
        <button type="button" class="btn btn-fantasma" data-cam="girar" hidden>Cambiar de cámara</button>
        <button type="button" class="btn btn-secundario" data-cam="repetir" hidden>Tomar otra</button>
        <button type="button" class="btn btn-primario" data-cam="tomar" disabled>${icono} Tomar foto</button>
        <button type="button" class="btn btn-primario" data-cam="usar" hidden>Usar esta foto</button>
      </div>`;
    document.body.appendChild(d);
    d.addEventListener("close", () => {
      apagarCamara();
      const img = $("img", d);
      if (img.src) { URL.revokeObjectURL(img.src); img.removeAttribute("src"); }
      fotoCamara = null;
    });
    $("[data-cerrar]", d).addEventListener("click", () => d.close());
    $("[data-cam=tomar]", d).addEventListener("click", tomarFoto);
    $("[data-cam=repetir]", d).addEventListener("click", () => modoCamara(false));
    $("[data-cam=usar]", d).addEventListener("click", () => {
      if (fotoCamara && inputCamara) ponerArchivo(inputCamara, fotoCamara);
      d.close();
    });
    $("[data-cam=girar]", d).addEventListener("click", () => {
      camaraActual = (camaraActual + 1) % camaras.length;
      encenderCamara();
    });
    return d;
  }

  async function encenderCamara() {
    apagarCamara();
    const video = $("video", dlgCamara), estado = $(".camara-estado", dlgCamara), tomar = $("[data-cam=tomar]", dlgCamara);
    tomar.disabled = true;
    estado.hidden = false;
    estado.textContent = "Encendiendo la cámara… Si el navegador te pregunta, toca «Permitir».";
    const pedido = { width: { ideal: 1920 }, height: { ideal: 1080 } };
    if (camaras[camaraActual]) pedido.deviceId = { exact: camaras[camaraActual] };
    let flujo;
    try {
      flujo = await navigator.mediaDevices.getUserMedia({ video: pedido, audio: false });
    } catch (e) {
      estado.textContent = ERRORES_CAMARA[e.name] || "No pudimos usar la cámara. Usa «Galería» para elegir una foto.";
      return;
    }
    if (!dlgCamara.open) { flujo.getTracks().forEach((t) => t.stop()); return; }  // la cerró mientras esperaba
    apagarCamara();
    flujoCamara = flujo;
    video.srcObject = flujo;
    const ajustes = flujo.getVideoTracks()[0].getSettings();
    video.classList.toggle("espejo", ajustes.facingMode !== "environment");  // como un espejo, igual que en las videollamadas
    try { await video.play(); } catch (e) { /* se reproduce solo */ }
    estado.hidden = true;
    tomar.disabled = false;
    if (!camaras.length) {  // con el permiso ya se ven todas las cámaras del equipo
      try {
        camaras = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "videoinput").map((d) => d.deviceId);
        camaraActual = Math.max(0, camaras.indexOf(ajustes.deviceId));
      } catch (e) { camaras = []; }
    }
    $("[data-cam=girar]", dlgCamara).hidden = camaras.length < 2 || !$("img", dlgCamara).hidden;
  }

  function tomarFoto() {
    const video = $("video", dlgCamara);
    if (!video.videoWidth) return;
    const lienzo = document.createElement("canvas");
    lienzo.width = video.videoWidth;
    lienzo.height = video.videoHeight;
    lienzo.getContext("2d").drawImage(video, 0, 0);  // la foto sale derecha (sin el efecto espejo de la vista)
    lienzo.toBlob((blob) => {
      if (!blob) return;
      fotoCamara = new File([blob], `foto-camara-${Date.now()}.jpg`, { type: "image/jpeg" });
      const img = $("img", dlgCamara);
      if (img.src) URL.revokeObjectURL(img.src);
      img.src = URL.createObjectURL(blob);
      modoCamara(true);
    }, "image/jpeg", 0.9);
  }

  function abrirCamara(input, boton) {
    const svg = $("svg", boton);
    dlgCamara = dlgCamara || crearDialogoCamara(svg ? svg.outerHTML : "📷");
    inputCamara = input;
    fotoCamara = null;
    modoCamara(false);
    dlgCamara.showModal();
    encenderCamara();
  }

  function hayCamara() {
    if (CAMARA_DEL_SISTEMA) return Promise.resolve(true);
    if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia
        || typeof DataTransfer === "undefined") return Promise.resolve(false);
    hayCamaraPC = hayCamaraPC || navigator.mediaDevices.enumerateDevices()
      .then((lista) => lista.some((d) => d.kind === "videoinput")).catch(() => false);
    return hayCamaraPC;
  }

  $$("[data-camara]").forEach((boton) => {
    const caja = boton.closest("[data-fotos]"), input = caja && $("input[type=file]", caja);
    if (!input) return;
    let directo = false;
    // «Galería» (o tocar el campo) abre las fotos guardadas: sin capture. «Cámara» lo pone solo para ese toque.
    input.addEventListener("click", () => { if (!directo) input.removeAttribute("capture"); directo = false; });
    boton.addEventListener("click", () => {
      if (CAMARA_DEL_SISTEMA) {
        directo = true;
        input.setAttribute("capture", "environment");  // la cámara de atrás: la que apunta a la mascota
        input.click();
      } else abrirCamara(input, boton);
    });
    hayCamara().then((si) => { boton.hidden = !si; });
  });
  document.addEventListener("click", (e) => {
    if (campoMenc && e.target !== campoMenc && !(listaMenc && listaMenc.contains(e.target))
        && !e.target.closest(".btn-etiquetar")) cerrarMenciones();
  });
  window.addEventListener("resize", colocarMenciones);
  window.addEventListener("scroll", colocarMenciones, { passive: true, capture: true });
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", colocarMenciones);
    window.visualViewport.addEventListener("scroll", colocarMenciones);
  }

  // ------------------------------------------------------------ vista previa de foto de perfil
  $$("input[type=file][data-preview]").forEach((input) => {
    input.addEventListener("change", () => {
      const f = input.files[0];
      const destino = document.getElementById(input.dataset.preview);
      if (!f || !destino) return;
      const url = URL.createObjectURL(f);
      if (destino.tagName === "IMG") { destino.src = url; destino.hidden = false; }
      else {
        const img = document.createElement("img");
        img.src = url; img.className = destino.className.replace("avatar-emoji", ""); img.id = destino.id;
        img.style.cssText = destino.style.cssText; img.style.background = "none";
        destino.replaceWith(img);
      }
    });
  });

  // ------------------------------------------------------------ contador de palabras
  $$("textarea[data-max-palabras]").forEach((t) => {
    const max = parseInt(t.dataset.maxPalabras, 10);
    const out = document.getElementById(t.dataset.contador);
    const actualizar = () => {
      const n = (t.value.match(/\S+/g) || []).length;
      out.textContent = `${n} / ${max} palabras`;
      out.classList.toggle("excedido", n > max);
    };
    t.addEventListener("input", actualizar);
    actualizar();
  });

  // ------------------------------------------------------------ editor de tags
  $$(".tags-editor").forEach((ed) => {
    const oculto = $("input[type=hidden]", ed);
    const lista = $(".chips", ed);
    const nuevo = $("input[type=text]", ed);
    const leer = () => oculto.value.split(",").map((s) => s.trim()).filter(Boolean);
    const escribir = (tags) => { oculto.value = tags.join(","); };
    const pintar = () => {
      const sel = new Set(leer());
      $$(".chip", lista).forEach((c) => c.classList.toggle("sel", sel.has(c.dataset.tag)));
      // tags personalizados que no están como chip
      sel.forEach((t) => {
        if (!$(`.chip[data-tag="${CSS.escape(t)}"]`, lista)) agregarChip(t, true);
      });
    };
    const agregarChip = (tag, sel) => {
      const c = document.createElement("button");
      c.type = "button"; c.className = "chip" + (sel ? " sel" : ""); c.dataset.tag = tag; c.textContent = "#" + tag;
      lista.appendChild(c);
    };
    lista.addEventListener("click", (e) => {
      const c = e.target.closest(".chip");
      if (!c) return;
      const tags = leer();
      const i = tags.indexOf(c.dataset.tag);
      if (i >= 0) tags.splice(i, 1); else tags.push(c.dataset.tag);
      escribir(tags); pintar();
    });
    nuevo.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== ",") return;
      e.preventDefault();
      const t = nuevo.value.trim().toLowerCase().replace(/^#/, "").slice(0, 25);
      if (!t) return;
      const tags = leer();
      if (!tags.includes(t)) tags.push(t);
      escribir(tags); nuevo.value = ""; pintar();
    });
    pintar();
  });

  // ------------------------------------------------------------ razas sugeridas según especie
  const especie = $("select[name=especie]");
  const razas = $("#lista-razas");
  if (especie && razas && window.PAW_RAZAS) {
    const llenar = () => {
      razas.innerHTML = "";
      (window.PAW_RAZAS[especie.value] || []).forEach((r) => {
        const o = document.createElement("option"); o.value = r; razas.appendChild(o);
      });
    };
    especie.addEventListener("change", llenar);
    llenar();
  }

  // ------------------------------------------------------------ selector de ubicación (Leaflet)
  // cerca: el centro ya es su zona (su punto o su ciudad), así que abre más cerca
  window.pawMapaSelector = function (idMapa, idLat, idLng, centro, cerca) {
    if (!window.L) return;
    const lat = document.getElementById(idLat), lng = document.getElementById(idLng);
    const tiene = lat.value && lng.value;
    const inicio = tiene ? [parseFloat(lat.value), parseFloat(lng.value)] : centro;
    const mapa = L.map(idMapa, { scrollWheelZoom: false }).setView(inicio, tiene ? 15 : (cerca ? 13 : 12));
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, attribution: "&copy; OpenStreetMap",
    }).addTo(mapa);
    let marca = tiene ? L.marker(inicio).addTo(mapa) : null;
    const fijar = (ll) => {
      lat.value = ll.lat.toFixed(5); lng.value = ll.lng.toFixed(5);
      if (marca) marca.setLatLng(ll); else marca = L.marker(ll).addTo(mapa);
    };
    mapa.on("click", (e) => fijar(e.latlng));
    const ubicar = document.querySelector(`[data-ubicar="${idMapa}"]`);
    if (ubicar) ubicar.addEventListener("click", () => {
      window.pawUbicar((la, ln) => { const ll = L.latLng(la, ln); fijar(ll); mapa.setView(ll, 15); });
    });
    const limpiar = document.querySelector(`[data-limpiar="${idMapa}"]`);
    if (limpiar) limpiar.addEventListener("click", () => {
      lat.value = ""; lng.value = ""; if (marca) { mapa.removeLayer(marca); marca = null; }
    });
    setTimeout(() => mapa.invalidateSize(), 200);
    return mapa;
  };

  // ------------------------------------------------------------ menú «Más» (<details class="menu-mas">)
  // Se cierra al tocar fuera o con Escape.
  document.addEventListener("click", (e) => {
    $$("details.menu-mas[open]").forEach((d) => { if (!d.contains(e.target)) d.open = false; });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    $$("details.menu-mas[open]").forEach((d) => { d.open = false; $("summary", d).focus(); });
  });

  // ------------------------------------------------------------ fotos del perfil: visor en grande
  (function () {
    const visor = $("#visor-fotos");
    if (!visor) return;
    const img = $("img", visor), contador = $(".visor-fotos-contador", visor), enlace = $(".visor-fotos-pie a", visor);
    let fotos = [], i = 0;
    function mostrar() {
      const f = fotos[i];
      img.src = f.dataset.foto;
      img.alt = f.getAttribute("aria-label") || "";
      contador.textContent = (i + 1) + " de " + fotos.length;
      enlace.href = f.dataset.enlace;
      $$(".visor-fotos-nav", visor).forEach((b) => { b.hidden = fotos.length < 2; });
    }
    const mover = (paso) => { i = (i + paso + fotos.length) % fotos.length; mostrar(); };
    $$("[data-galeria]").forEach((galeria) => galeria.addEventListener("click", (e) => {
      const boton = e.target.closest("[data-foto]");
      if (!boton) return;
      fotos = $$("[data-foto]", galeria);
      i = fotos.indexOf(boton);
      mostrar();
      visor.showModal();
    }));
    $(".ant", visor).addEventListener("click", () => mover(-1));
    $(".sig", visor).addEventListener("click", () => mover(1));
    $(".visor-fotos-cerrar", visor).addEventListener("click", () => visor.close());
    visor.addEventListener("click", (e) => { if (e.target === visor) visor.close(); });  // clic en el fondo
    visor.addEventListener("keydown", (e) => {
      if (e.key === "ArrowLeft") mover(-1);
      if (e.key === "ArrowRight") mover(1);
    });
    // Si la publicación está en esta misma página, se baja hasta ella en vez de recargar
    enlace.addEventListener("click", (e) => {
      const post = $("#post-" + fotos[i].dataset.post);
      if (!post) return;
      e.preventDefault();
      visor.close();
      post.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  })();

  // ------------------------------------------------------------ celular: botón ☰ que abre el menú lateral
  (function () {
    const cajon = $("#menu-lateral"), boton = $("[data-abrir-menu]"), velo = $(".velo-menu");
    if (!cajon || !boton || !velo) return;
    const abierto = () => cajon.classList.contains("abierta");
    function mostrar(si, devolverFoco) {
      cajon.classList.toggle("abierta", si);
      velo.classList.toggle("visible", si);
      document.body.classList.toggle("cajon-abierto", si);
      boton.setAttribute("aria-expanded", si ? "true" : "false");
      if (si) { const cerrar = $("[data-cerrar-menu]", cajon); if (cerrar) cerrar.focus(); }
      else if (devolverFoco) boton.focus();
    }
    boton.addEventListener("click", () => mostrar(!abierto(), true));
    velo.addEventListener("click", () => mostrar(false, true));
    $$("[data-cerrar-menu]", cajon).forEach((b) => b.addEventListener("click", () => mostrar(false, true)));
    // Al elegir una opción (también «Pregúntale a Pawi») se cierra sin quitarle el foco a lo que se abre
    cajon.addEventListener("click", (e) => { if (abierto() && e.target.closest("a")) mostrar(false, false); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && abierto()) mostrar(false, true); });
    window.addEventListener("resize", () => { if (abierto() && window.innerWidth > 860) mostrar(false, false); });
    window.addEventListener("pageshow", () => { if (abierto()) mostrar(false, false); });  // al volver con «Atrás»
  })();

  // ------------------------------------------------------------ encuadrar fotos de perfil y portada (Cropper.js)
  // Al elegir una foto en un input[data-recortar] (1 = círculo para el perfil, 3 = 3:1 para la portada) se abre una
  // ventana como la de WhatsApp o Facebook: un marco fijo y grande en el centro, y la foto se mueve y se acerca por
  // detrás, siempre cubriendo el marco (nunca quedan bordes vacíos). Lo que se sube es la foto ya encuadrada.
  // Sin la librería (si el CDN no carga) la foto se sube tal cual y el servidor la recorta al centro.
  (function () {
    const dialogo = $("#dialogo-recorte");
    if (!dialogo || !window.Cropper) return;
    const img = $(".recorte-area img", dialogo), barra = $(".recorte-zoom input", dialogo);
    const SALIDA = { "1": [800, 800], "3": [1800, 600] };
    const ACERCAR_MAX = 4;  // hasta 4 veces el tamaño mínimo
    let cropper = null, input = null, url = null, minimo = 1, propio = false, listo = false;

    function limpiar() {
      if (cropper) { cropper.destroy(); cropper = null; }
      if (url) { URL.revokeObjectURL(url); url = null; }
      img.removeAttribute("src");
      listo = false;
    }
    function cancelar() {
      if (input) input.value = "";  // sin foto elegida: queda la que tenía
      input = null;
      dialogo.close();
    }
    dialogo.addEventListener("close", limpiar);
    dialogo.addEventListener("cancel", (e) => { e.preventDefault(); cancelar(); });  // tecla Escape
    $$("[data-recorte-cancelar]", dialogo).forEach((b) => b.addEventListener("click", cancelar));

    // Que la foto cubra todo el marco: si quedó corrida, vuelve a su lugar (como en WhatsApp al soltar)
    function encajar() {
      if (!cropper || !listo) return;
      const caja = cropper.getCropBoxData(), lienzo = cropper.getCanvasData();
      let left = Math.min(lienzo.left, caja.left), top = Math.min(lienzo.top, caja.top);
      left = Math.max(left, caja.left + caja.width - lienzo.width);
      top = Math.max(top, caja.top + caja.height - lienzo.height);
      if (Math.abs(left - lienzo.left) > 0.5 || Math.abs(top - lienzo.top) > 0.5) cropper.setCanvasData({ left, top });
    }
    function preparar() {
      // Marco: lo más grande posible dentro de la ventana (con margen), centrado. Foto: la cubre justo y centrada.
      const area = cropper.getContainerData(), forma = Number(input.dataset.recortar === "1" ? 1 : 3);
      let ancho = area.width * 0.9, alto = ancho / forma;
      if (alto > area.height * 0.86) { alto = area.height * 0.86; ancho = alto * forma; }
      const caja = { left: (area.width - ancho) / 2, top: (area.height - alto) / 2, width: ancho, height: alto };
      cropper.setCropBoxData(caja);
      const foto = cropper.getImageData();
      minimo = Math.max(caja.width / foto.naturalWidth, caja.height / foto.naturalHeight);
      cropper.zoomTo(minimo);
      const lienzo = cropper.getCanvasData();
      cropper.setCanvasData({ left: caja.left + (caja.width - lienzo.width) / 2,
                              top: caja.top + (caja.height - lienzo.height) / 2 });
      barra.value = 0;
      listo = true;
    }

    // Se escucha en la fase de captura del documento: así la vista previa normal no ve la foto sin encuadrar.
    document.addEventListener("change", (e) => {
      const inp = e.target;
      if (!(inp instanceof HTMLInputElement) || !inp.matches("input[type=file][data-recortar]")) return;
      if (propio) return;  // es la foto ya encuadrada: que siga a la vista previa
      const archivo = inp.files && inp.files[0];
      if (!archivo || !/^image\/(jpeg|png|webp|gif|bmp)$/i.test(archivo.type)) return;
      e.stopPropagation();
      input = inp;
      const circulo = inp.dataset.recortar === "1";
      dialogo.classList.toggle("circulo", circulo);
      $("#titulo-recorte").textContent = circulo ? "Encuadra tu foto de perfil" : "Encuadra tu portada";
      url = URL.createObjectURL(archivo);
      img.onerror = () => { dialogo.close(); };  // formato que el navegador no abre: se sube tal cual
      img.src = url;
      dialogo.showModal();
      cropper = new window.Cropper(img, {
        aspectRatio: circulo ? 1 : 3, viewMode: 0, dragMode: "move", autoCropArea: 1, checkOrientation: false,
        cropBoxMovable: false, cropBoxResizable: false, toggleDragModeOnDblclick: false, guides: false,
        center: false, highlight: false, background: false, responsive: false, restore: false,
        ready: preparar,
        cropend: encajar,
        zoom(ev) {
          if (!listo) return;
          if (ev.detail.ratio < minimo || ev.detail.ratio > minimo * ACERCAR_MAX) {
            ev.preventDefault();
            const limite = ev.detail.ratio < minimo ? minimo : minimo * ACERCAR_MAX;
            if (Math.abs(ev.detail.oldRatio - limite) > 1e-6) setTimeout(() => { cropper.zoomTo(limite); }, 0);
            return;
          }
          barra.value = (ev.detail.ratio / minimo - 1) / (ACERCAR_MAX - 1);
          setTimeout(encajar, 0);
        },
      });
    }, true);

    barra.addEventListener("input", () => {
      if (cropper && listo) cropper.zoomTo(minimo * (1 + (ACERCAR_MAX - 1) * Number(barra.value)));
    });

    $("[data-recorte-usar]", dialogo).addEventListener("click", () => {
      if (!cropper || !input || !listo) return;
      encajar();
      const destino = input, [ancho, alto] = SALIDA[destino.dataset.recortar === "1" ? "1" : "3"];
      const lienzo = cropper.getCroppedCanvas({ width: ancho, height: alto, fillColor: "#fff",
                                                imageSmoothingEnabled: true, imageSmoothingQuality: "high" });
      lienzo.toBlob((blob) => {
        if (blob) {
          const lista = new DataTransfer();
          lista.items.add(new File([blob], "foto-encuadrada.jpg", { type: "image/jpeg" }));
          destino.files = lista.files;
          propio = true;
          destino.dispatchEvent(new Event("change", { bubbles: true }));  // actualiza la vista previa
          propio = false;
        }
        input = null;
        dialogo.close();
      }, "image/jpeg", 0.92);
    });
  })();

  // ------------------------------------------------------------ cambio rápido de foto (input[data-autoenviar])
  // Llega aquí la foto ya encuadrada (o la original si Cropper.js no cargó): se envía sola.
  document.addEventListener("change", (e) => {
    const inp = e.target;
    if (!(inp instanceof HTMLInputElement) || !inp.matches("input[type=file][data-autoenviar]")) return;
    if (!inp.files || !inp.files.length || !inp.form) return;
    inp.form.classList.add("subiendo");
    inp.form.submit();
  });

  // ------------------------------------------------------------ Pawi (asistente)
  const pawiBoton = $("#pawi-boton");
  const pawiPanel = $("#pawi-panel");
  if (pawiBoton && pawiPanel) {
    const mensajes = $(".pawi-mensajes", pawiPanel);
    const form = $(".pawi-form", pawiPanel);
    const area = $("textarea", form);
    const enviar = $("button[type=submit]", form);
    const sugerencias = $(".pawi-sugerencias", pawiPanel);
    const CLAVE = "pawi-historial";
    let historial = [];
    let ocupado = false;

    try { historial = JSON.parse(sessionStorage.getItem(CLAVE) || "[]"); } catch (e) { historial = []; }
    const guardar = () => { try { sessionStorage.setItem(CLAVE, JSON.stringify(historial.slice(-20))); } catch (e) { /* sin almacenamiento */ } };

    const md = (texto) => {
      if (window.marked && window.DOMPurify) {
        return DOMPurify.sanitize(marked.parse(texto, { breaks: true }));
      }
      const div = document.createElement("div"); div.textContent = texto;
      return div.innerHTML.replace(/\n/g, "<br>");
    };
    const burbuja = (rol, texto) => {
      const d = document.createElement("div");
      d.className = "msg " + (rol === "user" ? "msg-usuario" : "msg-pawi");
      if (rol === "user") d.textContent = texto; else d.innerHTML = md(texto);
      mensajes.appendChild(d);
      mensajes.scrollTop = mensajes.scrollHeight;
      return d;
    };
    const pintarHistorial = () => {
      $$(".msg:not([data-fijo]), .msg-estado, .msg-accion", mensajes).forEach((n) => n.remove());
      historial.forEach((m) => burbuja(m.role, m.content));
      sugerencias.classList.toggle("oculto", historial.length > 0);
    };

    const abrir = () => {
      pawiPanel.classList.remove("oculto"); pawiBoton.classList.add("oculto");
      pintarHistorial(); setTimeout(() => area.focus(), 50);
    };
    const cerrar = () => { pawiPanel.classList.add("oculto"); pawiBoton.classList.remove("oculto"); };
    pawiBoton.addEventListener("click", abrir);
    $$("[data-abrir-pawi]").forEach((b) => b.addEventListener("click", (e) => { e.preventDefault(); abrir(); }));
    $("[data-cerrar-pawi]", pawiPanel).addEventListener("click", cerrar);
    $("[data-limpiar-pawi]", pawiPanel).addEventListener("click", () => { historial = []; guardar(); pintarHistorial(); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !pawiPanel.classList.contains("oculto")) cerrar(); });

    sugerencias.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (b) { area.value = b.textContent.trim(); preguntar(); }
    });
    area.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); preguntar(); }
    });
    area.addEventListener("input", () => { area.style.height = "auto"; area.style.height = Math.min(area.scrollHeight, 120) + "px"; });
    form.addEventListener("submit", (e) => { e.preventDefault(); preguntar(); });

    async function preguntar() {
      const texto = area.value.trim();
      if (!texto || ocupado) return;
      ocupado = true; enviar.disabled = true;
      sugerencias.classList.add("oculto");
      area.value = ""; area.style.height = "auto";
      burbuja("user", texto);
      const previo = historial.slice(-12);
      historial.push({ role: "user", content: texto });
      guardar();

      const estado = document.createElement("div");
      estado.className = "msg-estado";
      estado.innerHTML = '<span class="puntos-carga"><span></span> <span></span> <span></span></span> <span class="t">Pensando…</span>';
      mensajes.appendChild(estado);
      mensajes.scrollTop = mensajes.scrollHeight;

      let respuesta = "", nodo = null;
      try {
        const r = await fetch("/api/asistente", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ mensaje: texto, historial: previo }),
        });
        if (r.status === 401) { location.href = "/login"; return; }
        if (r.status === 429) {
          // Límite de mensajes: se muestra el aviso, pero no entra al historial de la conversación
          const j = await r.json().catch(() => ({}));
          nodo = burbuja("assistant", j.detail || "Pawi necesita un respiro. Intenta en un momento.");
          return;
        }
        if (!r.ok || !r.body) throw new Error("Error " + r.status);
        const lector = r.body.getReader();
        const dec = new TextDecoder();
        let buffer = "";
        for (;;) {
          const { value, done } = await lector.read();
          if (done) break;
          buffer += dec.decode(value, { stream: true });
          let i;
          while ((i = buffer.indexOf("\n")) >= 0) {
            const linea = buffer.slice(0, i).trim();
            buffer = buffer.slice(i + 1);
            if (!linea) continue;
            let ev;
            try { ev = JSON.parse(linea); } catch (e) { continue; }
            if (ev.tipo === "estado") {
              $(".t", estado).textContent = ev.texto;
              if (!estado.isConnected) mensajes.appendChild(estado);
            } else if (ev.tipo === "texto") {
              respuesta += ev.delta;
              if (!nodo) { estado.remove(); nodo = burbuja("assistant", ""); }
              nodo.innerHTML = md(respuesta);
              mensajes.scrollTop = mensajes.scrollHeight;
            } else if (ev.tipo === "accion") {
              const a = document.createElement("a");
              a.className = "msg-accion"; a.href = ev.enlace; a.textContent = "✅ " + ev.texto + " · Ver calendario";
              mensajes.insertBefore(a, estado.isConnected ? estado : null);
            } else if (ev.tipo === "error") {
              respuesta = respuesta || ev.texto;
              if (!nodo) { estado.remove(); nodo = burbuja("assistant", ""); }
              nodo.innerHTML = md(respuesta);
            }
          }
        }
      } catch (err) {
        respuesta = respuesta || "No pude conectarme. Revisa tu conexión e inténtalo otra vez.";
        if (!nodo) nodo = burbuja("assistant", respuesta);
      } finally {
        estado.remove();
        if (respuesta) { historial.push({ role: "assistant", content: respuesta }); guardar(); }
        ocupado = false; enviar.disabled = false; area.focus();
      }
    }
  }
})();
