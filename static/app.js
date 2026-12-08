"use strict";

const byId = (id) => document.getElementById(id);
const form = byId("charge-form");
const amountOutput = byId("amount");
const chargeError = byId("charge-error");
const submitButton = byId("submit-charge");
const cashButton = byId("submit-cash");
const openPushButton = byId("open-push-dialog");
const openTabFromChargeButton = byId("open-tab-from-charge");
const voiceChargeButton = byId("voice-charge");
const pushDialog = byId("push-dialog");
const pushForm = byId("push-form");
const creditTabForm = byId("credit-tab-form");
const amountControls = form.querySelectorAll("[data-key], [data-add], #concept");
const paymentDialog = byId("payment-dialog");
const paymentTitle = byId("payment-title");
const paymentImage = byId("payment-qr");
const authForm = byId("auth-form");
const authName = byId("auth-name");
const authEmail = byId("auth-email");
const authPassword = byId("auth-password");
const authShowPassword = byId("auth-show-password");
const authSubmit = byId("auth-submit");
const authToggle = byId("auth-toggle");
const authRecover = byId("auth-recover");
const authGoogle = byId("auth-google");
const logoutButton = byId("log-out");
const logoutError = byId("logout-error");
const merchantNavigation = byId("merchant-nav");
const merchantNavButtons = merchantNavigation.querySelectorAll("[data-section]");
const bankForm = byId("bank-form");
const bankRefresh = byId("bank-refresh");
const money = new Intl.NumberFormat("es-MX", { style: "currency", currency: "MXN" });
const wholeNumber = new Intl.NumberFormat("es-MX");
const mexicoCity = "America/Mexico_City";
const businessDateFormat = new Intl.DateTimeFormat("es-MX", {
  day: "numeric",
  month: "long",
  timeZone: mexicoCity,
});
const timeFormat = new Intl.DateTimeFormat("es-MX", {
  hour: "2-digit",
  minute: "2-digit",
  timeZone: mexicoCity,
});
const maxAmountCents = 99_999_999;
const statusLabels = {
  PENDING: "Pendiente",
  COMPLETED: "Pagado",
  FAILED: "No completado",
  OFFLINE_PENDING: "Pendiente sync",
};
const OFFLINE_CASH_PREFIX = "puntocero.offline_cash.v1.";
const SPANISH_NUMBERS = {
  cero: 0, un: 1, uno: 1, una: 1, dos: 2, tres: 3, cuatro: 4, cinco: 5,
  seis: 6, siete: 7, ocho: 8, nueve: 9, diez: 10, once: 11, doce: 12,
  trece: 13, catorce: 14, quince: 15, dieciseis: 16, diecisiete: 17,
  dieciocho: 18, diecinueve: 19, veinte: 20, veintiun: 21, veintiuno: 21,
  veintiuna: 21, veintidos: 22, veintitres: 23, veinticuatro: 24,
  veinticinco: 25, veintiseis: 26, veintisiete: 27, veintiocho: 28, veintinueve: 29,
  treinta: 30, cuarenta: 40, cincuenta: 50, sesenta: 60, setenta: 70,
  ochenta: 80, noventa: 90, cien: 100, ciento: 100,
  doscientos: 200, doscientas: 200, trescientos: 300, trescientas: 300,
  cuatrocientos: 400, cuatrocientas: 400, quinientos: 500, quinientas: 500,
  seiscientos: 600, seiscientas: 600, setecientos: 700, setecientas: 700,
  ochocientos: 800, ochocientas: 800, novecientos: 900, novecientas: 900,
};

let amountInput = "";
let submitting = false;
let currentCharge = null;
let activeCustomerPhone = "";
let qrFlipped = false;
let offlineSyncBusy = false;
let speechRecognizer = null;
let voiceListening = false;
let watcher = null;
let cashAttempt = null;
// Conserva el request_id de un QR cuyo envío quedó en duda, para que reintentar recupere el mismo QR.
let codiAttempt = null;
let countdownTimer = null;
let lastDaily = null;
let codiConfig = null;
let configUnavailable = false;
let bankAccount = null;
let bankLoaded = false;
let bankBusy = false;
let bankNeedsCheck = false;
let spokenChargeId = null;
let historyRequest = 0;
let tabsRequest = 0;
let tabsBusy = false;
let creditTabsData = null;
let activeUser = null;
let sessionVersion = 0;
let authMode = "login";
let authBusy = false;
let sessionCheckQueued = false;

function centsFromInput(input) {
  const [whole = "", fraction = ""] = input.split(".");
  return Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
}

function updateChargeButton() {
  const showingCash = currentCharge?.payment_method === "CASH";
  const validAmount = centsFromInput(amountInput) >= 100;
  if (submitting) {
    submitButton.textContent = cashAttempt ? "QR CoDi" : "Generando QR…";
    cashButton.textContent = cashAttempt ? "Registrando…" : "Efectivo";
  } else if (currentCharge) {
    submitButton.textContent = showingCash ? "QR CoDi" : "Ver cobro";
    cashButton.textContent = showingCash ? "Ver venta" : "Efectivo";
  } else {
    submitButton.textContent = codiConfig?.codi_mode === "DEMO" ? "QR demo" : "QR CoDi";
    cashButton.textContent = cashAttempt ? "Reintentar efectivo" : "Efectivo";
  }
  submitButton.disabled = !activeUser || submitting || Boolean(cashAttempt) ||
    (currentCharge ? showingCash : !validAmount || codiConfig?.codi_available !== true);
  cashButton.disabled = !activeUser || submitting || (currentCharge ? !showingCash : !validAmount);
  openPushButton.disabled = !activeUser || submitting || Boolean(cashAttempt || currentCharge) ||
    !validAmount || codiConfig?.codi_available !== true;
  openTabFromChargeButton.disabled = !activeUser || submitting || Boolean(cashAttempt || currentCharge) || !validAmount;
  const locked = !activeUser || submitting || Boolean(currentCharge || cashAttempt);
  for (const control of amountControls) control.disabled = locked;
  if (voiceChargeButton) voiceChargeButton.disabled = locked;
  byId("discard-cash").hidden = !cashAttempt || submitting || Boolean(currentCharge);
}

function announce(message) {
  const region = byId("live-announcer");
  region.textContent = "";
  // Vaciar y volver a escribir garantiza que el lector de pantalla repita un aviso igual al anterior.
  setTimeout(() => { region.textContent = message; }, 50);
}

function showChargeError(message = "") {
  chargeError.textContent = message;
  chargeError.hidden = !message;
}

function renderAmount() {
  const [whole = "", fraction] = amountInput.split(".");
  const editingDecimal = fraction !== undefined;
  const display = editingDecimal
    ? "$" + wholeNumber.format(Number(whole)) + "." + fraction
    : money.format(centsFromInput(amountInput) / 100);

  amountOutput.textContent = display;
  amountOutput.toggleAttribute("data-long", display.length > 9);
  updateChargeButton();
}

function editAmount(key) {
  if (!activeUser || currentCharge || submitting || cashAttempt) return;
  let next = amountInput;

  if (key === "delete") {
    next = next.slice(0, -1);
  } else if (key === ".") {
    if (!next.includes(".")) next = (next || "0") + ".";
  } else if (next.includes(".")) {
    if (next.split(".")[1].length < 2) next += key;
  } else {
    next = next === "0" ? key : next + key;
  }

  if (centsFromInput(next) > maxAmountCents) {
    showChargeError("El máximo por cobro es " + money.format(maxAmountCents / 100) + ".");
    return;
  }

  amountInput = next;
  showChargeError();
  renderAmount();
}

function addAmount(cents) {
  if (!activeUser || currentCharge || submitting || cashAttempt) return;
  const next = centsFromInput(amountInput) + cents;
  if (next > maxAmountCents) {
    showChargeError("El máximo por cobro es " + money.format(maxAmountCents / 100) + ".");
    return;
  }

  amountInput = next % 100 ? (next / 100).toFixed(2) : String(next / 100);
  showChargeError();
  renderAmount();
}

async function getJSON(path, { timeout = 10000, ...options } = {}) {
  const version = sessionVersion;
  const response = await fetch(path, {
    cache: "no-store",
    signal: typeof AbortSignal.timeout === "function" ? AbortSignal.timeout(timeout) : undefined,
    ...options,
  });
  if (!response.ok) {
    if (response.status === 401 && version === sessionVersion && activeUser &&
        !path.startsWith("/api/auth/")) {
      setSession(null, { message: "Tu sesión venció. Vuelve a iniciar sesión.", focus: true });
    }
    const error = new Error("La solicitud no se completó");
    error.status = response.status;
    try {
      const payload = await response.json();
      if (typeof payload?.detail === "string") error.detail = payload.detail;
    } catch {
      // Sin cuerpo JSON legible.
    }
    throw error;
  }
  return response.json();
}

function postJSON(path, payload, { timeout } = {}) {
  return getJSON(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    timeout,
  });
}

function chargePath(id) {
  return "/api/charges/" + encodeURIComponent(id);
}

async function readMode() {
  if (!activeUser) return;
  const version = sessionVersion;
  const badge = byId("mode-chip");
  try {
    const config = await getJSON("/api/config");
    if (version !== sessionVersion) return;
    codiConfig = config;
    configUnavailable = false;
    const demo = config.codi_mode === "DEMO";
    badge.dataset.mode = demo ? "demo" : config.codi_available ? "live" : "blocked";
    badge.textContent = demo ? "QR en demo" : config.codi_available ? "CoDi activo" : "Sólo efectivo";
  } catch {
    if (version !== sessionVersion) return;
    codiConfig = null;
    configUnavailable = true;
    badge.dataset.mode = "offline";
    badge.textContent = "Sin conexión";
  }
  renderQrPolicy();
  renderBankAccount();
  updateChargeButton();
  if (creditTabsData) renderCreditTabs(creditTabsData);
}

function renderQrPolicy() {
  const canActivate = codiConfig?.codi_mode === "REAL" && !codiConfig.codi_available;
  let message = "";
  if (canActivate) message = "Los cobros con QR requieren una cuenta bancaria activa.";
  else if (codiConfig?.codi_mode === "DISABLED") message = "Por ahora puedes registrar ventas en efectivo.";
  else if (configUnavailable) message = "No se pudo consultar si puedes cobrar con QR.";
  byId("qr-hint").textContent = message;
  byId("qr-policy").hidden = !message;
  byId("qr-open-bank").hidden = !canActivate;
}

function finishMessage(charge) {
  if (charge.status === "FAILED") {
    return charge.is_mock
      ? "El cobro de prueba se canceló."
      : "No se confirmó el pago. Si el cliente sí pagó, el cobro aparecerá como pagado en Corte.";
  }
  if (charge.payment_method === "CASH") {
    return charge.offline_pending
      ? "Guardado sin señal en este dispositivo. Se sincronizará automáticamente al volver tu internet."
      : "La venta quedó registrada en el corte de hoy.";
  }
  if (charge.is_mock) return "El cobro de demostración quedó registrado.";
  return "El pago quedó registrado.";
}

function visiblePaymentURL(value) {
  if (typeof value !== "string" || !value) return null;
  try {
    const url = new URL(value, location.origin);
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch {
    return null;
  }
}

function secondsUntil(isoDate) {
  const deadline = Date.parse(isoDate || "");
  return Number.isNaN(deadline) ? null : Math.ceil((deadline - Date.now()) / 1000);
}

function qrIsExpired(charge) {
  if (charge.qr_expired) return true;
  const remaining = charge.is_mock ? null : secondsUntil(charge.expires_at);
  return remaining !== null && remaining <= 0;
}

function renderCountdown() {
  const element = byId("payment-countdown");
  const charge = currentCharge;
  const remaining = charge && charge.status === "PENDING" && !charge.is_mock ? secondsUntil(charge.expires_at) : null;
  if (remaining === null || remaining <= 0) {
    element.hidden = true;
    element.textContent = "";
    element.removeAttribute("data-urgent");
    return;
  }
  const minutes = Math.floor(remaining / 60);
  const label = charge.payment_method === "CODI_PUSH" ? "La notificación vence en " : "El QR vence en ";
  element.textContent = label + minutes + ":" + String(remaining % 60).padStart(2, "0");
  element.toggleAttribute("data-urgent", remaining <= 60);
  element.hidden = false;
}

function stopCountdown() {
  clearInterval(countdownTimer);
  countdownTimer = null;
}

function startCountdown() {
  stopCountdown();
  if (!currentCharge || currentCharge.status !== "PENDING" || currentCharge.is_mock) return;
  countdownTimer = setInterval(() => {
    if (!currentCharge || currentCharge.status !== "PENDING") return stopCountdown();
    const wasExpired = paymentDialog.dataset.expired === "true";
    if (qrIsExpired(currentCharge) !== wasExpired) renderPayment(currentCharge);
    else renderCountdown();
  }, 1000);
  renderCountdown();
}

function renderPayment(charge) {
  const isCash = charge.payment_method === "CASH";
  const isPush = charge.payment_method === "CODI_PUSH";
  const isPending = charge.status === "PENDING";
  const isPaid = charge.status === "COMPLETED";
  const expired = isPending && qrIsExpired(charge);
  const showQr = isPending && !expired && !isPush;
  const qrPath = chargePath(charge.id) + "/qr";
  const paymentLink = byId("payment-link");
  const paymentURL = visiblePaymentURL(charge.payment_url);

  paymentDialog.dataset.status = charge.status;
  paymentDialog.dataset.expired = String(expired);
  paymentTitle.textContent = isPaid
    ? isCash
      ? (charge.offline_pending ? "Efectivo guardado sin señal" : "Efectivo registrado")
      : charge.is_mock ? "Cobro de prueba registrado" : "¡Cobro recibido!"
    : isPending
      ? expired
        ? (isPush ? "Notificación vencida" : "QR vencido")
        : isPush
          ? (charge.is_mock ? "CoDi Push de prueba" : "Notificación enviada")
          : (charge.is_mock ? "QR de demostración" : "Escanear QR")
      : "Cobro no completado";
  byId("payment-amount").textContent = money.format(charge.amount) + " MXN";
  byId("payment-reference").textContent = "Referencia " + charge.reference +
    (isPush && charge.customer_phone_last4 ? " · Cel. ••••" + charge.customer_phone_last4 : "") +
    (isPush && charge.codi_folio ? " · Folio " + charge.codi_folio.slice(-6) : "");
  const description = byId("payment-description");
  if (!isPending) {
    description.textContent = finishMessage(charge);
  } else if (expired) {
    description.textContent = "Si el cliente ya autorizó el pago, espera unos segundos: se confirmará aquí.";
  } else if (charge.is_mock) {
    description.textContent = isPush
      ? "La notificación CoDi Push de prueba se confirma en unos 3 segundos."
      : "La simulación se confirma en unos 3 segundos.";
  } else if (isPush) {
    description.textContent = "Notificación CoDi enviada al banco del cliente. En cuanto la autorice, se confirmará aquí.";
  } else {
    description.textContent = "Escanea desde una app bancaria compatible con CoDi.";
  }

  byId("payment-visual").hidden = !showQr;
  if (showQr && paymentImage.getAttribute("src") !== qrPath) paymentImage.src = qrPath;
  if (!showQr) paymentImage.removeAttribute("src");
  renderQrFlip();

  byId("success-mark").hidden = !isPaid;
  byId("payment-pending").hidden = !isPending;
  if (isPending) byId("waiting-label").textContent = expired ? "Verificando un posible pago" : "Esperando pago";
  renderCountdown();

  const saving = byId("payment-saving");
  saving.hidden = !isPaid || isCash;
  saving.textContent = saving.hidden ? "" : "Ahorro estimado: " + money.format(charge.commission_saved);

  byId("payment-share").hidden = !showQr || !paymentURL;
  if (paymentURL) {
    paymentLink.href = paymentURL;
    const shareMsg = "Pago de " + money.format(charge.amount) + " con CoDi (ref. " + charge.reference +
      "). Abre el enlace para ver el QR: " + paymentURL;
    byId("share-payment").href = whatsappURL(shareMsg, activeCustomerPhone);
  }
  const showPushRescue = isPush && isPending;
  byId("push-rescue").hidden = !showPushRescue;
  if (showPushRescue) {
    const phoneForWa = activeCustomerPhone && charge.customer_phone_last4 && activeCustomerPhone.endsWith(charge.customer_phone_last4)
      ? activeCustomerPhone
      : "";
    const pushMsg = [
      "Te envié un cobro CoDi de " + money.format(charge.amount) + " MXN (Ref. " + charge.reference + ").",
      "Si no te apareció la alerta, abre tu app bancaria → CoDi® → Mensajes de cobro / Cobros pendientes (BBVA, Santander, Banorte, Banco Azteca, Banamex) y autoriza el pago.",
      "Tip: si tienes CoDi en varios bancos, revisa el último donde lo activaste.",
    ].join("\n");
    byId("share-push-guide").href = whatsappURL(pushMsg, phoneForWa);
  }
  byId("fallback-push-qr").disabled = submitting || codiConfig?.codi_available !== true;
  byId("bank-guide").hidden = !(isPending && !isCash);
  byId("finish-payment").hidden = isPending;
  byId("cancel-payment").hidden = !isPending || isCash;
}

function renderQrFlip() {
  const visual = byId("payment-visual");
  const flipButton = byId("flip-qr");
  const customerAmount = byId("qr-customer-amount");
  const showFlip = Boolean(
    currentCharge && currentCharge.payment_method === "CODI" &&
    currentCharge.status === "PENDING" && !qrIsExpired(currentCharge),
  );
  if (!showFlip) qrFlipped = false;
  visual.classList.toggle("is-flipped", showFlip && qrFlipped);
  flipButton.hidden = !showFlip;
  flipButton.setAttribute("aria-pressed", String(showFlip && qrFlipped));
  flipButton.textContent = qrFlipped ? "↻ Volver QR a mi vista" : "↻ Girar QR 180° para el cliente";
  customerAmount.hidden = !(showFlip && qrFlipped);
  customerAmount.textContent = showFlip && qrFlipped ? money.format(currentCharge.amount) + " MXN" : "";
}

function toggleQrFlip() {
  if (!currentCharge || currentCharge.payment_method !== "CODI" || currentCharge.status !== "PENDING") return;
  qrFlipped = !qrFlipped;
  renderQrFlip();
}

function whatsappURL(message, phone10 = "") {
  const clean = /^\d{10}$/.test(phone10) ? "52" + phone10 : "";
  return "https://wa.me/" + clean + "?text=" + encodeURIComponent(message);
}

function openWhatsApp(message, phone10 = "") {
  const target = whatsappURL(message, phone10);
  const popup = window.open(target, "_blank", "noopener,noreferrer");
  if (!popup) {
    const link = document.createElement("a");
    link.href = target;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.click();
  }
}

function shareText(text, url, title) {
  const message = url ? text + " " + url : text;
  const isMobile = /Android|iPhone|iPad|iPod/i.test(navigator.userAgent || "");
  if (isMobile && typeof navigator.share === "function") {
    navigator.share(url ? { title, text, url } : { title, text }).catch((err) => {
      if (err && err.name === "AbortError") return;
      openWhatsApp(message);
    });
    return;
  }
  openWhatsApp(message);
}

async function fallbackPushToQr() {
  if (!activeUser || !currentCharge || currentCharge.payment_method !== "CODI_PUSH" || currentCharge.status !== "PENDING" || submitting) return;
  const previous = currentCharge;
  const fallbackButton = byId("fallback-push-qr");
  const cancelButton = byId("cancel-payment");
  submitting = true;
  fallbackButton.disabled = true;
  cancelButton.disabled = true;
  fallbackButton.textContent = "Generando QR…";
  const version = sessionVersion;
  try {
    try {
      const canceled = await postJSON(chargePath(previous.id) + "/cancel", {});
      if (version !== sessionVersion) return;
      if (canceled && canceled.status === "COMPLETED") {
        updateCurrentCharge(canceled);
        return;
      }
    } catch {
      // Si ya había vencido, continuamos generando el QR para no perder la venta.
    }
    if (version !== sessionVersion) return;
    const qrCharge = previous.credit_tab_id
      ? await postJSON("/api/credit-tabs/" + encodeURIComponent(previous.credit_tab_id) + "/charge-qr", {
          request_id: cashRequestId(),
        }, { timeout: 25000 })
      : await postJSON("/api/charges", {
          amount: previous.amount,
          concept: previous.concept || "Venta PuntoCero",
          request_id: cashRequestId(),
        }, { timeout: 25000 });
    if (version !== sessionVersion) return;
    stopWatching();
    stopCountdown();
    qrFlipped = false;
    byId("bank-guide").open = false;
    currentCharge = qrCharge;
    renderPayment(qrCharge);
    if (qrCharge.status === "PENDING") {
      watchCharge(qrCharge.id);
      startCountdown();
    }
    if (qrCharge.status === "COMPLETED") announcePayment(qrCharge);
    announce("Cambiado a cobro con QR CoDi");
    refreshSales();
    if (qrCharge.credit_tab_id) refreshCreditTabs();
  } catch (error) {
    if (version !== sessionVersion) return;
    byId("payment-description").textContent = error.detail || "No se pudo generar el QR de respaldo. Intenta de nuevo.";
  } finally {
    if (version === sessionVersion) {
      submitting = false;
      fallbackButton.textContent = "¿No le llegó? Cobrar con QR";
      fallbackButton.disabled = codiConfig?.codi_available !== true;
      cancelButton.disabled = false;
      updateChargeButton();
    }
  }
}

function shareSales() {
  if (!lastDaily) return;
  const lines = [
    "Corte PuntoCero · " + businessDateFormat.format(new Date()),
    "Ventas cobradas: " + money.format(lastDaily.total_ventas),
    "Efectivo: " + money.format(lastDaily.total_efectivo),
    "QR CoDi: " + money.format(lastDaily.total_codi),
    "Cobros exitosos: " + wholeNumber.format(lastDaily.transacciones_exitosas),
    "Ahorro estimado en comisiones: " + money.format(lastDaily.total_ahorrado_comisiones),
  ];
  shareText(lines.join("\n"), null, "Corte PuntoCero");
}

function openPayment() {
  if (!currentCharge) return;
  renderPayment(currentCharge);
  if (!paymentDialog.open) {
    paymentDialog.showModal();
    paymentTitle.focus();
  }
}

function announcePayment(charge) {
  if (spokenChargeId === charge.id || !("speechSynthesis" in window)) return;
  if (!("SpeechSynthesisUtterance" in window)) return;

  spokenChargeId = charge.id;
  const cents = Math.round(Number(charge.amount) * 100);
  const pesos = Math.floor(cents / 100);
  const change = cents % 100;
  const notice = charge.payment_method === "CASH"
    ? "¡Efectivo recibido: " : charge.is_mock ? "¡Cobro de prueba recibido: " : "¡Cobro recibido: ";
  const text = notice + pesos + (pesos === 1 ? " peso" : " pesos") +
    (change ? " con " + change + (change === 1 ? " centavo" : " centavos") : "") + "!";
  try {
    const message = new SpeechSynthesisUtterance(text);
    message.lang = "es-MX";
    const voices = window.speechSynthesis.getVoices();
    const mexicanVoice = voices.find((voice) => voice.lang.toLowerCase().replace("_", "-") === "es-mx");
    if (mexicanVoice) message.voice = mexicanVoice;
    window.speechSynthesis.speak(message);
  } catch {
    // El navegador o el dispositivo pueden tener la voz desactivada.
  }
}

function stopWatching() {
  if (!watcher) return;
  watcher.source?.close();
  clearTimeout(watcher.timer);
  watcher = null;
}

function updateCurrentCharge(updatedCharge) {
  if (!activeUser || !currentCharge || currentCharge.id !== updatedCharge.id) return;

  const finished = currentCharge.status === "PENDING" && updatedCharge.status !== "PENDING";
  if (currentCharge.status !== "PENDING" && updatedCharge.status === "PENDING") return;

  currentCharge = updatedCharge;
  renderPayment(updatedCharge);
  updateChargeButton();
  if (finished) {
    stopWatching();
    stopCountdown();
    if (updatedCharge.status === "COMPLETED") {
      // El vendedor pudo cerrar el diálogo mientras esperaba: el pago debe verse aunque no esté mirando.
      if (!paymentDialog.open && document.visibilityState === "visible") paymentDialog.showModal();
      if (typeof navigator.vibrate === "function") navigator.vibrate([180, 90, 180]);
      announce("Pago recibido: " + money.format(updatedCharge.amount));
      announcePayment(updatedCharge);
    }
    if (paymentDialog.open) paymentTitle.focus();
    refreshSales();
    if (updatedCharge.credit_tab_id) refreshCreditTabs();
  }
}

async function pollCharge(activeWatcher) {
  if (watcher !== activeWatcher) return;

  try {
    const charge = await getJSON(chargePath(activeWatcher.id));
    if (watcher !== activeWatcher) return;
    activeWatcher.failures = 0;
    updateCurrentCharge(charge);
    if (watcher === activeWatcher) {
      activeWatcher.timer = setTimeout(() => pollCharge(activeWatcher), 2000);
    }
  } catch (error) {
    if (watcher !== activeWatcher) return;
    if (error.status === 404 || error.status === 401) {
      stopWatching();
      byId("waiting-label").textContent = "No podemos seguir este cobro. Revisa Corte.";
      return;
    }
    activeWatcher.failures = (activeWatcher.failures || 0) + 1;
    byId("waiting-label").textContent = activeWatcher.failures >= 5
      ? "Sin conexión. Si el cliente pagó, se verá en Corte al reconectar."
      : "Reconectando…";
    activeWatcher.timer = setTimeout(() => pollCharge(activeWatcher), activeWatcher.failures >= 5 ? 6000 : 3000);
  }
}

function watchCharge(id) {
  stopWatching();
  const activeWatcher = { id, source: null, timer: null, failures: 0 };
  watcher = activeWatcher;
  if (!("EventSource" in window)) {
    pollCharge(activeWatcher);
    return;
  }

  const source = new EventSource(chargePath(id) + "/stream");
  activeWatcher.source = source;
  const fallBackToPolling = () => {
    if (watcher !== activeWatcher || !activeWatcher.source) return;
    source.close();
    activeWatcher.source = null;
    clearTimeout(activeWatcher.timer);
    byId("waiting-label").textContent = "Reconectando…";
    pollCharge(activeWatcher);
  };
  // El servidor manda un evento cada 15 s. Si pasan 35 s sin noticias, el stream quedó colgado
  // (por ejemplo, al cambiar de wifi a datos) y se pasa a consultar el estado directamente.
  const armWatchdog = (milliseconds) => {
    clearTimeout(activeWatcher.timer);
    activeWatcher.timer = setTimeout(fallBackToPolling, milliseconds);
  };
  armWatchdog(8000);

  source.addEventListener("charge", (event) => {
    if (watcher !== activeWatcher || !activeWatcher.source) return;
    armWatchdog(35000);
    try {
      updateCurrentCharge(JSON.parse(event.data));
    } catch {
      fallBackToPolling();
    }
  });
  source.addEventListener("ping", () => {
    if (watcher === activeWatcher && activeWatcher.source) armWatchdog(35000);
  });
  source.addEventListener("error", () => {
    // Mientras reconecta solo (el servidor cierra el stream cada 5 min), lo cubre el watchdog.
    if (source.readyState === EventSource.CLOSED) fallBackToPolling();
  });
}

async function checkChargeNow() {
  if (!activeUser || !currentCharge || currentCharge.status !== "PENDING") return;
  try {
    updateCurrentCharge(await getJSON(chargePath(currentCharge.id)));
  } catch {
    // El watcher sigue intentando por su cuenta.
  }
}

async function cancelCharge() {
  if (!activeUser || !currentCharge || currentCharge.status !== "PENDING" || submitting) return;
  const message = currentCharge.is_mock
    ? "¿Cancelar este cobro de prueba?"
    : "¿Cancelar este cobro? Si el cliente ya pagó, el pago se registrará igual en Corte.";
  if (!window.confirm(message)) return;
  const cancelButton = byId("cancel-payment");
  cancelButton.disabled = true;
  try {
    updateCurrentCharge(await postJSON(chargePath(currentCharge.id) + "/cancel", {}));
  } catch {
    byId("payment-description").textContent = "No se pudo cancelar. Revisa tu conexión e inténtalo otra vez.";
  } finally {
    cancelButton.disabled = false;
  }
}

function offlineCashKey(userId) {
  return OFFLINE_CASH_PREFIX + userId;
}

function readOfflineCashQueue(userId = activeUser?.id) {
  if (!userId) return [];
  try {
    const raw = window.localStorage.getItem(offlineCashKey(userId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((item) => (
      item && typeof item.request_id === "string" && item.request_id.length >= 16 &&
      typeof item.amount === "number" && Number.isFinite(item.amount) && item.amount >= 1 &&
      typeof item.concept === "string" && typeof item.created_at === "string"
    ));
  } catch {
    return [];
  }
}

function writeOfflineCashQueue(items, userId = activeUser?.id) {
  if (!userId) return;
  try {
    if (!items.length) window.localStorage.removeItem(offlineCashKey(userId));
    else window.localStorage.setItem(offlineCashKey(userId), JSON.stringify(items));
  } catch {
    // Almacenamiento lleno o restringido.
  }
}

function enqueueOfflineCash(attempt) {
  if (!activeUser) return null;
  const queue = readOfflineCashQueue();
  const existing = queue.find((item) => item.request_id === attempt.request_id);
  const entry = existing || {
    request_id: attempt.request_id,
    amount: attempt.amount,
    concept: (attempt.concept || "Venta en efectivo").slice(0, 40),
    created_at: new Date().toISOString(),
  };
  if (!existing) {
    queue.push(entry);
    writeOfflineCashQueue(queue);
  }
  renderOfflineSyncBar();
  return entry;
}

function offlinePendingAsTransactions() {
  return readOfflineCashQueue().slice().reverse().map((item) => ({
    id: "offline-" + item.request_id,
    amount: item.amount,
    concept: item.concept || "Venta en efectivo",
    reference: "Local",
    status: "OFFLINE_PENDING",
    payment_method: "CASH",
    is_mock: false,
    created_at: item.created_at,
    completed_at: item.created_at,
  }));
}

function renderOfflineSyncBar() {
  const bar = byId("offline-sync-bar");
  const text = byId("offline-sync-text");
  const button = byId("sync-offline-now");
  const badge = byId("sales-badge");
  const queue = activeUser ? readOfflineCashQueue() : [];
  const count = queue.length;

  badge.textContent = String(count);
  badge.hidden = count === 0;
  bar.hidden = count === 0;
  if (count > 0) {
    const total = queue.reduce((sum, item) => sum + item.amount, 0);
    text.textContent = (count === 1 ? "1 venta en efectivo sin sincronizar (" : count + " ventas en efectivo sin sincronizar (") +
      money.format(total) + ")";
    button.disabled = offlineSyncBusy;
    button.textContent = offlineSyncBusy ? "Sincronizando…" : "Sincronizar";
  }
  if (activeUser && (lastDaily || count > 0)) {
    renderTransactions(lastDaily ? lastDaily.transactions : []);
  }
}

async function syncOfflineCashQueue({ userTriggered = false } = {}) {
  if (!activeUser || offlineSyncBusy) return;
  const userId = activeUser.id;
  const initialQueue = readOfflineCashQueue(userId);
  if (!initialQueue.length) {
    renderOfflineSyncBar();
    return;
  }
  if (navigator.onLine === false && !userTriggered) {
    renderOfflineSyncBar();
    return;
  }

  offlineSyncBusy = true;
  renderOfflineSyncBar();
  const version = sessionVersion;
  let remaining = initialQueue.slice();
  let syncedCount = 0;

  try {
    while (remaining.length > 0) {
      const next = remaining[0];
      try {
        await postJSON("/api/cash-sales", {
          amount: next.amount,
          concept: next.concept,
          request_id: next.request_id,
        }, { timeout: 10000 });
        if (version !== sessionVersion) return;
        remaining = readOfflineCashQueue(userId).filter((item) => item.request_id !== next.request_id);
        writeOfflineCashQueue(remaining, userId);
        syncedCount += 1;
      } catch (error) {
        if (version !== sessionVersion) return;
        if (error.status === 409 || error.status === 422) {
          remaining = readOfflineCashQueue(userId).filter((item) => item.request_id !== next.request_id);
          writeOfflineCashQueue(remaining, userId);
          continue;
        }
        break;
      }
    }
  } finally {
    if (version === sessionVersion) {
      offlineSyncBusy = false;
      renderOfflineSyncBar();
    }
  }

  if (version === sessionVersion && syncedCount > 0) {
    announce(syncedCount === 1 ? "1 venta en efectivo sincronizada" : syncedCount + " ventas en efectivo sincronizadas");
    refreshSales();
  }
}

function renderTransactions(transactions) {
  const list = byId("transaction-list");
  const status = byId("history-status");
  const combined = [...offlinePendingAsTransactions(), ...(transactions || [])];
  const fragment = document.createDocumentFragment();

  for (const transaction of combined) {
    const item = document.createElement("li");
    const summary = document.createElement("div");
    summary.className = "transaction-main";
    const name = document.createElement("span");
    name.className = "transaction-name";
    name.textContent = transaction.concept || "Cobro CoDi";
    const time = document.createElement("span");
    time.className = "transaction-time";
    const happenedAt = new Date(transaction.completed_at || transaction.created_at);
    const method = transaction.payment_method === "CASH"
      ? (transaction.status === "OFFLINE_PENDING" ? "Efectivo sin señal" : "Efectivo")
      : transaction.payment_method === "CODI_PUSH"
        ? (transaction.is_mock ? "Push demo" : "CoDi Push") +
          (transaction.customer_phone_last4 ? " ••••" + transaction.customer_phone_last4 : "")
        : transaction.is_mock ? "QR demo" : "QR CoDi";
    const details = [method];
    if (!Number.isNaN(happenedAt.getTime())) details.push(timeFormat.format(happenedAt));
    if (transaction.reference) details.push("Ref. " + transaction.reference);
    time.textContent = details.join(" · ");
    summary.append(name, time);

    const result = document.createElement("div");
    result.className = "transaction-result";
    const amount = document.createElement("span");
    amount.className = "transaction-money";
    amount.textContent = money.format(transaction.amount);
    const resultStatus = document.createElement("span");
    resultStatus.className = "transaction-status";
    resultStatus.dataset.status = transaction.status;
    resultStatus.textContent = statusLabels[transaction.status] || "Por confirmar";
    result.append(amount, resultStatus);
    item.append(summary, result);
    fragment.append(item);
  }

  list.replaceChildren(fragment);
  list.hidden = combined.length === 0;
  status.hidden = combined.length > 0;
  status.textContent = "Aún no hay movimientos hoy.";
}

async function refreshSales() {
  if (!activeUser) return;
  const request = ++historyRequest;
  const refreshButton = byId("refresh-sales");
  refreshButton.disabled = true;
  try {
    const daily = await getJSON("/api/transactions");
    if (request !== historyRequest) return;
    byId("business-day").textContent = businessDateFormat.format(new Date());
    byId("total-sales").textContent = money.format(daily.total_ventas);
    byId("total-cash").textContent = money.format(daily.total_efectivo);
    byId("total-codi").textContent = money.format(daily.total_codi);
    byId("total-saved").textContent = money.format(daily.total_ahorrado_comisiones);
    byId("total-paid").textContent = wholeNumber.format(daily.transacciones_exitosas);
    lastDaily = daily;
    byId("share-sales").disabled = false;
    const demo = byId("demo-total");
    demo.hidden = !daily.transacciones_simuladas;
    demo.textContent = demo.hidden ? "" : "QR simulados: " + money.format(daily.total_simulado) +
      " · " + daily.transacciones_simuladas + (daily.transacciones_simuladas === 1 ? " prueba" : " pruebas");
    renderTransactions(daily.transactions);
  } catch {
    if (request !== historyRequest) return;
    if (readOfflineCashQueue().length > 0) {
      renderTransactions(lastDaily ? lastDaily.transactions : []);
    } else {
      const status = byId("history-status");
      status.hidden = false;
      status.textContent = "No se pudo actualizar el corte. Puedes volver a intentarlo.";
    }
  } finally {
    if (request === historyRequest) refreshButton.disabled = false;
  }
}

function cashRequestId() {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
}

async function createSale(method) {
  if (!activeUser || submitting || authBusy) return;
  const isCash = method === "CASH";
  if (currentCharge) {
    if ((currentCharge.payment_method === "CASH") === isCash) openPayment();
    return;
  }
  if (!isCash && (cashAttempt || codiConfig?.codi_available !== true)) return;

  const cents = centsFromInput(amountInput);
  if (cents < 100) return;

  const payload = { amount: cents / 100, concept: byId("concept").value.trim() };
  if (isCash && !cashAttempt) cashAttempt = { ...payload, request_id: cashRequestId() };
  if (!isCash && (!codiAttempt || codiAttempt.amount !== payload.amount || codiAttempt.concept !== payload.concept)) {
    // Un monto o concepto distinto es otro cobro; el mismo, tras un corte de red, recupera el QR ya creado.
    codiAttempt = { ...payload, request_id: cashRequestId() };
  }
  submitting = true;
  showChargeError();
  updateChargeButton();

  const version = sessionVersion;
  const finishOfflineCash = () => {
    const queued = enqueueOfflineCash(cashAttempt);
    if (!queued) return false;
    const localCharge = {
      id: "offline-" + queued.request_id,
      amount: queued.amount,
      concept: queued.concept,
      reference: "Local",
      status: "COMPLETED",
      commission_saved: 0,
      payment_method: "CASH",
      is_mock: false,
      offline_pending: true,
      created_at: queued.created_at,
      completed_at: queued.created_at,
    };
    cashAttempt = null;
    activeCustomerPhone = "";
    currentCharge = localCharge;
    openPayment();
    announcePayment(localCharge);
    announce("Venta en efectivo guardada sin señal. Se sincronizará al reconectar.");
    return true;
  };

  if (isCash && navigator.onLine === false) {
    finishOfflineCash();
    submitting = false;
    updateChargeButton();
    return;
  }

  try {
    // Generar el QR incluye una llamada a Pey: en 3G puede tardar más que una consulta normal.
    const charge = isCash
      ? await postJSON("/api/cash-sales", cashAttempt)
      : await postJSON("/api/charges", codiAttempt, { timeout: 25000 });
    if (version !== sessionVersion) return;
    cashAttempt = null;
    codiAttempt = null;
    activeCustomerPhone = "";
    currentCharge = charge;
    openPayment();
    if (charge.status === "PENDING") {
      watchCharge(charge.id);
      startCountdown();
    }
    if (charge.status === "COMPLETED") announcePayment(charge);
    refreshSales();
  } catch (error) {
    if (version !== sessionVersion) return;
    if (!isCash && error.status) codiAttempt = null;
    let message = "No se pudo generar el QR. Revisa tu conexión e inténtalo de nuevo.";
    if (isCash) {
      if ([400, 409, 422].includes(error.status)) {
        cashAttempt = null;
        message = "Revisa el monto y el concepto en Caja, y confirma en Corte si la venta ya se registró.";
      } else if (!error.status || error.status >= 500) {
        if (finishOfflineCash()) return;
        message = "No se pudo confirmar el registro. Usa Reintentar efectivo para verificar la misma venta.";
      } else {
        message = "No se pudo confirmar el registro. Usa Reintentar efectivo para verificar la misma venta.";
      }
    } else if (error.status === 422) {
      message = "Revisa que el monto sea de al menos $1.00 y el concepto tenga hasta 40 caracteres.";
    } else if (error.status === 409) {
      message = "Tu cuenta todavía no está disponible para CoDi. Consulta Activar cobros.";
      readMode();
    } else if (error.status === 429) {
      message = "Generaste muchos cobros en poco tiempo. Espera un minuto e inténtalo de nuevo.";
    } else if (!error.status) {
      message = "Se perdió la conexión. Toca QR CoDi otra vez: si el QR ya se había creado, recuperarás el mismo.";
    }
    showChargeError(message);
  } finally {
    if (version === sessionVersion) {
      submitting = false;
      updateChargeButton();
    }
  }
}

function clearCharge() {
  stopWatching();
  stopCountdown();
  currentCharge = null;
  activeCustomerPhone = "";
  qrFlipped = false;
  if (speechRecognizer) {
    try { speechRecognizer.abort(); } catch {}
    speechRecognizer = null;
  }
  setVoiceListening(false);
  cashAttempt = null;
  codiAttempt = null;
  spokenChargeId = null;
  submitting = false;
  amountInput = "";
  form.reset();
  byId("concept-details").open = false;
  byId("bank-guide").open = false;
  showChargeError();
  showVoiceStatus();
  renderAmount();
  if (paymentDialog.open) paymentDialog.close();
  paymentImage.removeAttribute("src");
  byId("payment-link").removeAttribute("href");
  byId("share-payment").removeAttribute("href");
  byId("share-push-guide").removeAttribute("href");
  for (const id of ["payment-amount", "payment-description", "payment-reference", "payment-saving"]) {
    byId(id).textContent = "";
  }
}

function nextCharge() {
  clearCharge();
  form.querySelector(".keypad button").focus({ preventScroll: true });
}

function stripAccents(text) {
  return String(text || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "");
}

function showVoiceStatus(message = "", error = false) {
  const el = byId("voice-status");
  if (!el) return;
  el.textContent = message;
  el.hidden = !message;
  el.classList.toggle("error", error);
}

function setVoiceListening(active) {
  voiceListening = active;
  if (!voiceChargeButton) return;
  voiceChargeButton.setAttribute("aria-pressed", String(active));
  voiceChargeButton.textContent = active ? "⏹️ Escuchando" : "🎙️ Dictar";
}

function consumeSpanishInteger(tokens, startIndex) {
  let i = startIndex;
  let total = 0;
  let current = 0;
  let consumed = false;
  while (i < tokens.length) {
    const word = tokens[i];
    if (word === "y") {
      if (consumed && i + 1 < tokens.length && (tokens[i + 1] in SPANISH_NUMBERS || tokens[i + 1] === "mil")) {
        i += 1;
        continue;
      }
      break;
    }
    if (word === "mil") {
      total += (current || 1) * 1000;
      current = 0;
      consumed = true;
      i += 1;
      continue;
    }
    if (word === "cientos" && current > 0 && current < 10) {
      current *= 100;
      consumed = true;
      i += 1;
      continue;
    }
    if (word in SPANISH_NUMBERS) {
      current += SPANISH_NUMBERS[word];
      consumed = true;
      i += 1;
      continue;
    }
    break;
  }
  return consumed ? { value: total + current, nextIndex: i } : null;
}

function parseSpanishVoiceCharge(rawTranscript) {
  const cleaned = String(rawTranscript || "").replace(/[¡!¿?]/g, " ").trim();
  if (!cleaned) return null;
  const origTokens = cleaned.split(/\s+/);
  const normTokens = origTokens.map((tok) => stripAccents(tok).toLowerCase().replace(/^[^a-z0-9$]+|[^a-z0-9.,]+$/g, ""));

  let i = 0;
  const leadingFillers = new Set(["cobra", "cobrar", "cobrale", "pon", "ponle", "registra", "registrar", "son", "serian", "cobro", "venta", "pago", "dame"]);
  while (i < normTokens.length && leadingFillers.has(normTokens[i])) {
    i += 1;
    if (i < normTokens.length && normTokens[i] === "de") i += 1;
  }
  if (i >= normTokens.length) return null;

  let pesos = null;
  let centavos = 0;
  let hasCents = false;

  const numMatch = normTokens[i].match(/^\$?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?$/);
  if (numMatch) {
    pesos = Number(numMatch[1].replace(/,/g, ""));
    if (numMatch[2] !== undefined) {
      centavos = Number(numMatch[2].padEnd(2, "0"));
      hasCents = true;
    }
    i += 1;
  } else {
    const parsedInt = consumeSpanishInteger(normTokens, i);
    if (!parsedInt) return null;
    pesos = parsedInt.value;
    i = parsedInt.nextIndex;
  }

  if (i < normTokens.length && ["peso", "pesos", "mxn"].includes(normTokens[i])) i += 1;

  if (!hasCents && i < normTokens.length && (normTokens[i] === "con" || normTokens[i] === "punto")) {
    const nextIdx = i + 1;
    if (nextIdx < normTokens.length) {
      if (/^\d{1,2}$/.test(normTokens[nextIdx])) {
        centavos = normTokens[i] === "punto" && normTokens[nextIdx].length === 1
          ? Number(normTokens[nextIdx]) * 10
          : Number(normTokens[nextIdx]);
        i = nextIdx + 1;
        if (i < normTokens.length && ["centavo", "centavos"].includes(normTokens[i])) i += 1;
      } else {
        const parsedCents = consumeSpanishInteger(normTokens, nextIdx);
        if (parsedCents && parsedCents.value >= 0 && parsedCents.value <= 99) {
          centavos = parsedCents.value;
          i = parsedCents.nextIndex;
          if (i < normTokens.length && ["centavo", "centavos"].includes(normTokens[i])) i += 1;
        }
      }
    }
  }

  const totalCents = pesos * 100 + centavos;
  if (!Number.isFinite(totalCents) || totalCents < 100 || totalCents > maxAmountCents) return null;

  if (i < normTokens.length && ["de", "por", "para", "concepto", "en"].includes(normTokens[i])) i += 1;
  let concept = origTokens.slice(i).join(" ").replace(/\s+/g, " ").trim().slice(0, 40);
  if (concept) concept = concept.charAt(0).toUpperCase() + concept.slice(1);
  return { cents: totalCents, concept };
}

function applyVoiceTranscript(transcript) {
  const parsed = parseSpanishVoiceCharge(transcript);
  if (!parsed) {
    showVoiceStatus('No entendí el monto en "' + transcript + '". Di por ejemplo: "ciento veinte pesos de tacos".', true);
    return false;
  }
  amountInput = parsed.cents % 100 ? (parsed.cents / 100).toFixed(2) : String(parsed.cents / 100);
  if (parsed.concept) {
    byId("concept").value = parsed.concept;
    byId("concept-details").open = true;
  }
  showChargeError();
  renderAmount();
  const label = "Dictado: " + money.format(parsed.cents / 100) + (parsed.concept ? " · " + parsed.concept : "") +
    " — elige QR CoDi o Efectivo.";
  showVoiceStatus(label);
  announce(label);
  return true;
}

function toggleVoiceCharge() {
  if (!activeUser || submitting || currentCharge || cashAttempt) return;
  if (voiceListening && speechRecognizer) {
    try { speechRecognizer.stop(); } catch {}
    return;
  }
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (typeof Recognition !== "function") {
    showVoiceStatus("Tu navegador no soporta dictado por voz. Prueba en Chrome.", true);
    return;
  }
  const recognizer = new Recognition();
  speechRecognizer = recognizer;
  recognizer.lang = "es-MX";
  recognizer.interimResults = false;
  recognizer.maxAlternatives = 1;
  recognizer.continuous = false;

  recognizer.onstart = () => {
    setVoiceListening(true);
    showVoiceStatus('Escuchando… di por ejemplo: "ciento veinticinco pesos de tacos".');
  };
  recognizer.onresult = (event) => {
    const transcript = event?.results?.[0]?.[0]?.transcript || "";
    if (transcript) applyVoiceTranscript(transcript);
  };
  recognizer.onerror = (event) => {
    const code = event?.error || "";
    if (code === "not-allowed" || code === "service-not-allowed") {
      showVoiceStatus("Permite el acceso al micrófono para dictar cobros por voz.", true);
    } else if (code === "no-speech") {
      showVoiceStatus("No escuché voz. Toca Dictar e inténtalo de nuevo.", true);
    } else if (code !== "aborted") {
      showVoiceStatus("No se pudo escuchar el cobro. Intenta de nuevo o usa el teclado.", true);
    }
  };
  recognizer.onend = () => {
    if (speechRecognizer === recognizer) speechRecognizer = null;
    setVoiceListening(false);
  };
  try {
    recognizer.start();
  } catch {
    speechRecognizer = null;
    setVoiceListening(false);
    showVoiceStatus("No se pudo iniciar el micrófono. Intenta de nuevo.", true);
  }
}

function cleanMxPhone(value) {
  let digits = String(value || "").replace(/\D/g, "");
  if (digits.length === 12 && digits.startsWith("52")) digits = digits.slice(2);
  return digits;
}

function showPushError(message = "") {
  const el = byId("push-error");
  el.textContent = message;
  el.hidden = !message;
}

function openPushModal() {
  if (!activeUser || submitting || currentCharge || codiConfig?.codi_available !== true) return;
  const cents = centsFromInput(amountInput);
  if (cents < 100) return;
  pushForm.reset();
  showPushError();
  byId("push-dialog-amount").textContent = money.format(cents / 100) + " MXN";
  if (!pushDialog.open) pushDialog.showModal();
  byId("push-phone").focus();
}

async function submitDirectPush(event) {
  event.preventDefault();
  if (!activeUser || submitting) return;
  const cents = centsFromInput(amountInput);
  if (cents < 100) return;
  const phone = cleanMxPhone(byId("push-phone").value);
  if (!/^\d{10}$/.test(phone)) {
    showPushError("Ingresa un número celular válido de 10 dígitos.");
    byId("push-phone").focus();
    return;
  }
  const submitPushButton = byId("submit-push");
  submitting = true;
  submitPushButton.disabled = true;
  submitPushButton.textContent = "Enviando notificación…";
  showPushError();
  updateChargeButton();
  const version = sessionVersion;
  try {
    const charge = await postJSON("/api/charges/push", {
      amount: cents / 100,
      phone_number: phone,
      concept: byId("concept").value.trim(),
      request_id: cashRequestId(),
    }, { timeout: 25000 });
    if (version !== sessionVersion) return;
    if (pushDialog.open) pushDialog.close();
    activeCustomerPhone = phone;
    currentCharge = charge;
    openPayment();
    if (charge.status === "PENDING") {
      watchCharge(charge.id);
      startCountdown();
    }
    if (charge.status === "COMPLETED") announcePayment(charge);
    refreshSales();
  } catch (error) {
    if (version !== sessionVersion) return;
    showPushError(error.detail || "No se pudo enviar la notificación CoDi. Intenta de nuevo o cobra con QR.");
  } finally {
    if (version === sessionVersion) {
      submitting = false;
      submitPushButton.disabled = false;
      submitPushButton.textContent = "Enviar notificación CoDi";
      updateChargeButton();
    }
  }
}

function showTabMessage(message = "", error = false) {
  const el = byId("tab-message");
  el.textContent = message;
  el.hidden = !message;
  el.classList.toggle("error", error);
}

function openTabFromCaja() {
  if (!activeUser || submitting || currentCharge) return;
  const cents = centsFromInput(amountInput);
  if (cents < 100) return;
  byId("tab-amount").value = (cents / 100).toFixed(2);
  byId("tab-concept").value = byId("concept").value.trim();
  showTabMessage();
  selectSection("libretita");
  byId("tab-customer").focus();
}

function renderCreditTabs(data) {
  const openList = byId("open-tabs-list");
  const paidList = byId("paid-tabs-list");
  const paidDetails = byId("paid-tabs-details");
  const statusEl = byId("tabs-status");
  const badge = byId("tab-badge");
  const openTabs = (data.tabs || []).filter((tab) => tab.status === "OPEN");
  const paidTabs = (data.tabs || []).filter((tab) => tab.status === "PAID");

  byId("tabs-open-total").textContent = "Por cobrar: " + money.format(data.open_total || 0);
  badge.textContent = String(openTabs.length);
  badge.hidden = openTabs.length === 0;

  const canCodi = codiConfig?.codi_available === true;
  const openFrag = document.createDocumentFragment();
  for (const tab of openTabs) {
    const li = document.createElement("li");
    li.className = "tab-card";
    li.dataset.status = tab.status;

    const top = document.createElement("div");
    top.className = "tab-card-top";
    const title = document.createElement("span");
    title.className = "tab-card-title";
    title.textContent = tab.customer_name;
    const amt = document.createElement("span");
    amt.className = "tab-card-amount";
    amt.textContent = money.format(tab.amount);
    top.append(title, amt);

    const meta = document.createElement("span");
    meta.className = "tab-card-meta";
    const createdAt = new Date(tab.created_at);
    const metaParts = ["Cel. ••••" + tab.phone_last4];
    if (tab.concept) metaParts.push(tab.concept);
    if (!Number.isNaN(createdAt.getTime())) metaParts.push(businessDateFormat.format(createdAt));
    meta.textContent = metaParts.join(" · ");

    const actions = document.createElement("div");
    actions.className = "tab-card-actions";

    const pushBtn = document.createElement("button");
    pushBtn.type = "button";
    pushBtn.className = "button button-primary";
    pushBtn.textContent = data.is_mock ? "Push demo" : "Cobrar Push";
    pushBtn.disabled = tabsBusy || !canCodi;
    pushBtn.addEventListener("click", () => chargeCreditTab(tab, "push"));

    const qrBtn = document.createElement("button");
    qrBtn.type = "button";
    qrBtn.className = "button button-secondary";
    qrBtn.textContent = "QR / WhatsApp";
    qrBtn.disabled = tabsBusy || !canCodi;
    qrBtn.addEventListener("click", () => chargeCreditTab(tab, "qr"));

    const cashBtn = document.createElement("button");
    cashBtn.type = "button";
    cashBtn.className = "button button-subtle";
    cashBtn.textContent = "Efectivo";
    cashBtn.disabled = tabsBusy;
    cashBtn.addEventListener("click", () => payCreditTabCash(tab));

    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.className = "text-button";
    cancelBtn.textContent = "Anular";
    cancelBtn.disabled = tabsBusy;
    cancelBtn.addEventListener("click", () => cancelCreditTab(tab));

    actions.append(pushBtn, qrBtn, cashBtn, cancelBtn);
    li.append(top, meta, actions);
    openFrag.append(li);
  }
  openList.replaceChildren(openFrag);
  openList.hidden = openTabs.length === 0;
  statusEl.hidden = openTabs.length > 0;
  statusEl.textContent = "No tienes cuentas fiadas pendientes.";

  const paidFrag = document.createDocumentFragment();
  for (const tab of paidTabs) {
    const li = document.createElement("li");
    li.className = "tab-card";
    li.dataset.status = "PAID";
    const top = document.createElement("div");
    top.className = "tab-card-top";
    const title = document.createElement("span");
    title.className = "tab-card-title";
    title.textContent = tab.customer_name + " ✓";
    const amt = document.createElement("span");
    amt.className = "tab-card-amount";
    amt.textContent = money.format(tab.amount);
    top.append(title, amt);
    const meta = document.createElement("span");
    meta.className = "tab-card-meta";
    meta.textContent = "Pagado · Cel. ••••" + tab.phone_last4 + (tab.concept ? " · " + tab.concept : "");
    li.append(top, meta);
    paidFrag.append(li);
  }
  paidList.replaceChildren(paidFrag);
  paidDetails.hidden = paidTabs.length === 0;
  byId("paid-tabs-summary").textContent = "Cuentas liquidadas (" + paidTabs.length + ")";
}

async function refreshCreditTabs() {
  if (!activeUser) return;
  const request = ++tabsRequest;
  const refreshBtn = byId("refresh-tabs");
  refreshBtn.disabled = true;
  try {
    const data = await getJSON("/api/credit-tabs");
    if (request !== tabsRequest) return;
    creditTabsData = data;
    renderCreditTabs(data);
  } catch {
    if (request !== tabsRequest) return;
    const statusEl = byId("tabs-status");
    statusEl.hidden = false;
    statusEl.textContent = "No se pudo cargar La Libretita. Intenta actualizar.";
  } finally {
    if (request === tabsRequest) refreshBtn.disabled = false;
  }
}

async function createCreditTab(event) {
  event.preventDefault();
  if (!activeUser || tabsBusy) return;
  const customer = byId("tab-customer").value.trim();
  const phone = cleanMxPhone(byId("tab-phone").value);
  const rawAmount = byId("tab-amount").value.trim().replace(",", ".");
  const amount = Number(rawAmount);
  const concept = byId("tab-concept").value.trim();

  if (!customer) {
    showTabMessage("Escribe el nombre del cliente.", true);
    byId("tab-customer").focus();
    return;
  }
  if (!/^\d{10}$/.test(phone)) {
    showTabMessage("Ingresa un número celular válido de 10 dígitos.", true);
    byId("tab-phone").focus();
    return;
  }
  if (!Number.isFinite(amount) || amount < 1 || amount > 999999.99) {
    showTabMessage("Ingresa un monto válido de al menos $1.00.", true);
    byId("tab-amount").focus();
    return;
  }

  tabsBusy = true;
  const submitBtn = byId("tab-submit");
  submitBtn.disabled = true;
  submitBtn.textContent = "Guardando…";
  showTabMessage();
  try {
    await postJSON("/api/credit-tabs", {
      customer_name: customer,
      phone,
      amount: Number(amount.toFixed(2)),
      concept,
    });
    creditTabForm.reset();
    showTabMessage("Fiado anotado en La Libretita.");
    announce("Fiado anotado para " + customer);
    await refreshCreditTabs();
  } catch (error) {
    showTabMessage(error.detail || "No se pudo anotar el fiado. Revisa los datos.", true);
  } finally {
    tabsBusy = false;
    submitBtn.disabled = false;
    submitBtn.textContent = "Anotar fiado";
    if (creditTabsData) renderCreditTabs(creditTabsData);
  }
}

async function chargeCreditTab(tab, kind) {
  if (!activeUser || tabsBusy || submitting) return;
  tabsBusy = true;
  showTabMessage();
  if (creditTabsData) renderCreditTabs(creditTabsData);
  const version = sessionVersion;
  try {
    const endpoint = "/api/credit-tabs/" + encodeURIComponent(tab.id) + (kind === "push" ? "/charge-push" : "/charge-qr");
    const charge = await postJSON(endpoint, { request_id: cashRequestId() }, { timeout: 25000 });
    if (version !== sessionVersion) return;
    activeCustomerPhone = "";
    currentCharge = charge;
    openPayment();
    if (charge.status === "PENDING") {
      watchCharge(charge.id);
      startCountdown();
    }
    if (charge.status === "COMPLETED") announcePayment(charge);
    refreshSales();
    refreshCreditTabs();
  } catch (error) {
    if (version !== sessionVersion) return;
    showTabMessage(error.detail || "No se pudo iniciar el cobro. Intenta de nuevo.", true);
  } finally {
    if (version === sessionVersion) {
      tabsBusy = false;
      if (creditTabsData) renderCreditTabs(creditTabsData);
    }
  }
}

async function payCreditTabCash(tab) {
  if (!activeUser || tabsBusy) return;
  if (!window.confirm("¿Registrar que " + tab.customer_name + " pagó " + money.format(tab.amount) + " en efectivo?")) return;
  tabsBusy = true;
  showTabMessage();
  if (creditTabsData) renderCreditTabs(creditTabsData);
  try {
    const result = await postJSON("/api/credit-tabs/" + encodeURIComponent(tab.id) + "/pay-cash", {
      request_id: cashRequestId(),
    });
    showTabMessage("Cuenta de " + tab.customer_name + " liquidada en efectivo.");
    if (result.charge) announcePayment(result.charge);
    refreshSales();
    await refreshCreditTabs();
  } catch (error) {
    showTabMessage(error.detail || "No se pudo registrar el pago en efectivo.", true);
  } finally {
    tabsBusy = false;
    if (creditTabsData) renderCreditTabs(creditTabsData);
  }
}

async function cancelCreditTab(tab) {
  if (!activeUser || tabsBusy) return;
  if (!window.confirm("¿Anular la cuenta fiada de " + tab.customer_name + " (" + money.format(tab.amount) + ")?")) return;
  tabsBusy = true;
  showTabMessage();
  try {
    await postJSON("/api/credit-tabs/" + encodeURIComponent(tab.id) + "/cancel", {});
    await refreshCreditTabs();
  } catch (error) {
    showTabMessage(error.detail || "No se pudo anular la cuenta.", true);
  } finally {
    tabsBusy = false;
    if (creditTabsData) renderCreditTabs(creditTabsData);
  }
}

function selectSection(section, focus = false) {
  if (!activeUser) return;
  for (const button of merchantNavButtons) {
    const selected = button.dataset.section === section;
    byId(button.dataset.section).hidden = !selected;
    if (selected) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  if (section === "banco") {
    loadBankAccount();
  } else {
    bankForm.reset();
    showBankError();
    if (section === "ventas") refreshSales();
    if (section === "libretita") refreshCreditTabs();
  }
  if (focus) byId(section).querySelector("h1, h2").focus({ preventScroll: true });
}

function showBankError(message = "") {
  const element = byId("bank-message");
  element.textContent = message;
  element.hidden = !message;
}

function renderBankAccount() {
  const demo = codiConfig?.codi_mode === "DEMO";
  const canLink = demo || codiConfig?.codi_mode === "REAL";
  const state = bankAccount?.status;
  const canRetry = state === "ERROR" && bankAccount.can_retry === true;
  let title = "Consultando disponibilidad…";
  let description = "";
  if (configUnavailable) {
    title = "No se pudo consultar el servicio";
    description = "Revisa tu conexión y vuelve a intentarlo.";
  } else if (codiConfig?.codi_mode === "DISABLED") {
    title = "CoDi no está disponible";
    description = "Puedes seguir registrando ventas en efectivo desde Caja.";
  } else if (canLink && !bankLoaded && !bankBusy) {
    title = "No conocemos el estado de tu cuenta";
    description = "Consulta el estado para continuar.";
  } else if (canLink && bankLoaded && !bankAccount) {
    title = demo ? "Vinculación de prueba" : "Vincula la cuenta que recibirá tus cobros";
    description = demo
      ? "Usa datos ficticios. Los QR de prueba no mueven dinero."
      : "Necesitas la CLABE y el nombre con el que aparece la cuenta en tu banco.";
  } else if (canLink && state === "ACTIVE") {
    title = demo ? "Cuenta de prueba vinculada" : "Cuenta activa";
    description = demo ? "Ya puedes generar QR de prueba en Caja." : "Ya puedes recibir pagos con QR CoDi.";
  } else if (canLink && state === "ERROR") {
    title = "Hay un problema con la vinculación";
    description = canRetry
      ? "Revisa los datos e intenta vincularla otra vez."
      : "Consulta el estado antes de intentar registrar la cuenta otra vez.";
  } else if (canLink && state === "REGISTERING") {
    title = "Registro pendiente";
    description = "Pey aún no confirma el alta. Consulta el estado. Si sigue pendiente, contacta a soporte antes de intentar otro registro.";
  } else if (canLink && bankAccount) {
    title = "Activación pendiente";
    description = "Pey está validando la cuenta. Mientras tanto puedes registrar ventas en efectivo.";
  }

  byId("bank-status").dataset.state = canLink ? state || "" : "";
  byId("bank-status-title").textContent = title;
  const details = byId("bank-status-description");
  details.textContent = description;
  details.hidden = !description;
  const identity = byId("bank-identity");
  const lastFour = bankAccount?.clabe_last4;
  identity.textContent = canLink && typeof lastFour === "string" && /^\d{4}$/.test(lastFour)
    ? "CLABE terminación " + lastFour : "";
  identity.hidden = !identity.textContent;
  bankForm.hidden = !canLink || !bankLoaded || (Boolean(bankAccount) && !canRetry);
  byId("bank-submit").disabled = bankBusy || bankNeedsCheck;
  byId("bank-submit").textContent = bankBusy ? "Vinculando…" : "Vincular cuenta";
  byId("bank-consent-text").textContent = demo
    ? "Acepto registrar estos datos de prueba en PuntoCero."
    : "Autorizo compartir el nombre del titular y la CLABE con Pey para registrar esta cuenta y recibir cobros CoDi.";
  byId("bank-clabe-help").textContent = demo
    ? "CLABE ficticia para la prueba: 999000000000000001." : "Ingresa los 18 dígitos de la cuenta receptora.";
  bankRefresh.hidden = !bankNeedsCheck && !configUnavailable && (!canLink || (bankLoaded && !bankAccount));
  bankRefresh.disabled = bankBusy;
  bankRefresh.textContent = bankBusy ? "Consultando…" : "Consultar estado";
  byId("bank-back").hidden = !canLink || state !== "ACTIVE";
}

async function loadBankAccount(refresh = false) {
  if (!activeUser || bankBusy) return;
  const version = sessionVersion;
  bankBusy = true;
  showBankError();
  renderBankAccount();
  try {
    const accountStatus = refresh && codiConfig?.codi_mode === "REAL"
      ? await postJSON("/api/bank-account/refresh", {})
      : await getJSON("/api/bank-account");
    if (version !== sessionVersion) return;
    bankAccount = accountStatus.account;
    bankLoaded = true;
    bankNeedsCheck = false;
    if (refresh) readMode();
  } catch {
    if (version !== sessionVersion) return;
    if (configUnavailable) readMode();
    showBankError("No se pudo consultar la cuenta. Intenta de nuevo.");
  } finally {
    if (version === sessionVersion) {
      bankBusy = false;
      renderBankAccount();
    }
  }
}

async function linkBankAccount(event) {
  event.preventDefault();
  if (!activeUser || bankBusy || bankNeedsCheck || bankForm.hidden) return;
  const clabeInput = byId("bank-clabe");
  const clabe = clabeInput.value.replace(/\s/g, "");
  const holderInput = byId("bank-holder");
  const holderName = holderInput.value.trim();
  if (!/^\d{18}$/.test(clabe)) {
    showBankError("La CLABE debe tener 18 dígitos.");
    clabeInput.focus();
    return;
  }
  if (holderName.length < 2) {
    showBankError("Escribe el nombre del titular como aparece en el banco.");
    holderInput.focus();
    return;
  }
  const version = sessionVersion;
  bankBusy = true;
  showBankError();
  renderBankAccount();
  try {
    const result = await postJSON("/api/bank-account", {
      holder_name: holderName,
      clabe,
      entity: byId("bank-entity").value,
      consent: byId("bank-consent").checked,
    });
    if (version !== sessionVersion) return;
    bankAccount = result.account;
    bankLoaded = true;
    bankForm.reset();
    readMode();
  } catch (error) {
    if (version !== sessionVersion) return;
    if (error.status === 400 || error.status === 422) {
      showBankError("Revisa la CLABE, el nombre y la autorización para vincular la cuenta.");
    } else {
      bankNeedsCheck = true;
      showBankError("No se pudo confirmar el registro. Consulta el estado antes de volver a enviarlo.");
    }
  } finally {
    if (version === sessionVersion) {
      bankBusy = false;
      renderBankAccount();
    }
  }
}

function setAuthMessage(message = "", error = false) {
  const element = byId("auth-message");
  element.textContent = message;
  element.hidden = !message;
  element.classList.toggle("error", error);
}

function setAuthBusy(busy) {
  authBusy = busy;
  for (const button of [authSubmit, authToggle, authRecover, authGoogle, logoutButton]) {
    button.disabled = busy;
  }
  if (!busy && sessionCheckQueued) {
    sessionCheckQueued = false;
    queueMicrotask(syncSession);
  }
}

function setPasswordVisible(visible) {
  const label = visible ? "Ocultar" : "Mostrar";
  authPassword.type = visible ? "text" : "password";
  authShowPassword.textContent = label;
  authShowPassword.setAttribute("aria-label", label + " contraseña");
}

function setAuthMode(mode, focus = false) {
  authMode = mode;
  const signup = mode === "signup";
  const recover = mode === "recover";
  const reset = mode === "reset";
  const [title, description, submit] = {
    login: ["Inicia sesión", "Abre tu terminal con tu correo y tu contraseña de PuntoCero.", "Iniciar sesión"],
    signup: ["Crea tu cuenta", "Usa tu correo y crea una contraseña de al menos 8 caracteres para PuntoCero.", "Crear mi cuenta"],
    recover: ["Recupera tu contraseña", "Escribe el correo de tu cuenta para recibir un enlace de recuperación.", "Enviar enlace"],
    reset: ["Crea una nueva contraseña", "Elige una contraseña de al menos 8 caracteres.", "Guardar contraseña"],
  }[mode];
  byId("auth-title").textContent = title;
  byId("auth-description").textContent = description;
  byId("auth-name-field").hidden = !signup;
  authName.disabled = !signup;
  authName.required = signup;
  byId("auth-email-field").hidden = reset;
  authEmail.disabled = reset;
  authEmail.required = !reset;
  byId("auth-password-field").hidden = recover;
  byId("auth-password-field").querySelector("label").textContent = reset ? "Nueva contraseña" : "Contraseña de PuntoCero";
  authPassword.disabled = recover;
  authPassword.required = !recover;
  authPassword.value = "";
  setPasswordVisible(false);
  authPassword.autocomplete = signup || reset ? "new-password" : "current-password";
  if (signup || reset) authPassword.setAttribute("minlength", "8");
  else authPassword.removeAttribute("minlength");
  authRecover.hidden = recover || reset;
  authGoogle.hidden = recover || reset;
  authSubmit.textContent = submit;
  authToggle.textContent = mode === "login" ? "Crear cuenta" : "Volver a iniciar sesión";
  if (focus) (reset ? authPassword : signup ? authName : authEmail).focus();
}

function setSession(user, { message = "", error = false, focus = false } = {}) {
  sessionVersion += 1;
  historyRequest += 1;
  activeUser = user;
  codiConfig = null;
  configUnavailable = false;
  bankAccount = null;
  bankLoaded = false;
  bankBusy = false;
  bankNeedsCheck = false;
  bankForm.reset();
  showBankError();
  renderBankAccount();
  renderQrPolicy();
  clearCharge();

  const signedIn = Boolean(user);
  const modeBadge = byId("mode-chip");
  modeBadge.hidden = !signedIn;
  modeBadge.textContent = "Conectando";
  delete modeBadge.dataset.mode;
  byId("merchant-nav").hidden = !signedIn;
  byId("merchant-view").hidden = !signedIn;
  byId("account-bar").hidden = !signedIn;
  byId("auth-view").hidden = signedIn;
  byId("account-name").textContent = user?.name || "";
  byId("account-email").textContent = user?.email || "";
  logoutError.textContent = "";
  logoutError.hidden = true;

  byId("business-day").textContent = "Hoy";
  byId("total-sales").textContent = "—";
  byId("total-cash").textContent = "—";
  byId("total-codi").textContent = "—";
  byId("total-saved").textContent = "—";
  byId("total-paid").textContent = "—";
  byId("demo-total").textContent = "";
  byId("demo-total").hidden = true;
  lastDaily = null;
  byId("share-sales").disabled = true;
  byId("history-status").textContent = "Cargando movimientos…";
  byId("history-status").hidden = false;
  byId("transaction-list").replaceChildren();
  byId("transaction-list").hidden = true;
  tabsRequest += 1;
  creditTabsData = null;
  tabsBusy = false;
  creditTabForm.reset();
  showTabMessage();
  byId("tab-badge").hidden = true;
  byId("tabs-open-total").textContent = "Por cobrar: $0.00";
  byId("open-tabs-list").replaceChildren();
  byId("open-tabs-list").hidden = true;
  byId("paid-tabs-list").replaceChildren();
  byId("paid-tabs-details").hidden = true;
  if (pushDialog.open) pushDialog.close();

  authForm.reset();
  setAuthMode("login");
  setAuthMessage(message, error);
  if (signedIn) {
    selectSection("cobrar");
    renderOfflineSyncBar();
    readMode();
    refreshSales();
    refreshCreditTabs();
    syncOfflineCashQueue();
    if (focus) byId("charge-title").focus();
  } else {
    renderOfflineSyncBar();
    window.speechSynthesis?.cancel();
    if (focus) authEmail.focus();
  }
}

function confirmationMessage() {
  const url = new URL(location.href);
  const success = url.searchParams.get("confirmed") === "1";
  const failed = url.searchParams.get("confirmation") === "error";
  const google = url.searchParams.get("google");
  const recovery = url.searchParams.get("recovery");
  if (success || failed || google || recovery === "error") {
    url.searchParams.delete("confirmed");
    url.searchParams.delete("confirmation");
    url.searchParams.delete("google");
    if (recovery === "error") url.searchParams.delete("recovery");
    history.replaceState(history.state, "", url);
  }
  if (recovery === "1") return { recoveryMode: "reset" };
  if (recovery === "error") return { recoveryMode: "recover", message: "El enlace venció o ya se usó. Solicita uno nuevo.", error: true };
  if (google === "1") return { publish: true, focus: true };
  if (google === "error") return { message: "No se completó el acceso con Google. Vuelve a intentarlo.", error: true };
  if (success) return { message: "Correo confirmado. Ya puedes iniciar sesión.", publish: true };
  if (failed) {
    return {
      message: "El enlace pudo vencer o abrirse en otro navegador. Intenta iniciar sesión o vuelve a solicitar el registro.",
      error: true,
    };
  }
  return {};
}

function closeRecoveryForm() {
  const url = new URL(location.href);
  url.searchParams.delete("recovery");
  history.replaceState(history.state, "", url);
  setAuthMode("login", true);
}

async function checkSession({ publish = false, recoveryMode, ...options } = {}) {
  if (authBusy) return;
  setAuthBusy(true);
  try {
    const { user } = await getJSON("/api/auth/session");
    setSession(user, options);
    if (recoveryMode && !user) setAuthMode(recoveryMode, true);
    if (publish && user) sessionChannel?.postMessage("changed");
  } catch {
    setSession(null, { message: "No se pudo consultar tu sesión. Intenta iniciar sesión.", error: true });
  } finally {
    setAuthBusy(false);
  }
}

function authFailure(status, isSignup) {
  if (status === 401 || status === 403) {
    return "Revisa tu correo y contraseña. Si apenas te registraste, confirma primero el enlace en tu correo.";
  }
  if (status === 409) return "Ya hay una cuenta con ese correo. Intenta iniciar sesión.";
  if (status === 429) return "Hay demasiados intentos. Espera un momento y vuelve a intentarlo.";
  if (status === 400 || status === 422) {
    return isSignup ? "Revisa el nombre, el correo y la contraseña." : "Revisa el correo y la contraseña.";
  }
  return "No se pudo conectar con PuntoCero. Intenta de nuevo en un momento.";
}

function openSessionChannel() {
  try {
    return "BroadcastChannel" in window ? new BroadcastChannel("puntocero.auth") : null;
  } catch {
    return null;
  }
}

const sessionChannel = openSessionChannel();

function syncSession() {
  if (authBusy) {
    sessionCheckQueued = true;
    return;
  }
  setSession(null, { message: "Comprobando tu sesión…" });
  checkSession(confirmationMessage());
}

async function submitAuth(event) {
  event.preventDefault();
  if (authBusy) return;
  const email = authEmail.value.trim().toLowerCase();
  const password = authPassword.value;
  if (authMode === "recover") return requestRecovery(email);
  if (authMode === "reset") return saveNewPassword(password);
  const isSignup = authMode === "signup";
  const name = authName.value.trim();
  if (isSignup && (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) || name.length < 2 || [...password].length < 8)) {
    setAuthMessage("Ingresa tu nombre, tu correo y una contraseña de al menos 8 caracteres.", true);
    return;
  }
  if (isSignup && new TextEncoder().encode(password).length > 72) {
    setAuthMessage("La contraseña es demasiado larga. Prueba con menos caracteres.", true);
    return;
  }

  setAuthBusy(true);
  setAuthMessage(isSignup ? "Creando cuenta…" : "Iniciando sesión…");
  try {
    const result = await postJSON(
      isSignup ? "/api/auth/signup" : "/api/auth/login",
      isSignup ? { name, email, password } : { email, password },
    );
    if (result.user) {
      setSession(result.user, { focus: true });
      sessionChannel?.postMessage("changed");
    } else if (isSignup && result.confirmation_required) {
      setAuthMode("login");
      setAuthMessage("Revisa tu correo y abre el enlace de confirmación en este navegador. Después podrás entrar a PuntoCero.");
    } else {
      setAuthMessage("No se pudo iniciar sesión. Intenta de nuevo.", true);
    }
  } catch (error) {
    setAuthMessage(authFailure(error.status, isSignup), true);
  } finally {
    setAuthBusy(false);
  }
}

async function requestRecovery(email) {
  setAuthBusy(true);
  setAuthMessage("Solicitando el enlace…");
  try {
    await postJSON("/api/auth/recover", { email });
    setAuthMessage("Si ese correo está registrado, recibirás un enlace para crear una nueva contraseña. Si no lo ves, revisa Correo no deseado.");
  } catch (error) {
    setAuthMessage(authFailure(error.status, false), true);
  } finally {
    setAuthBusy(false);
  }
}

async function saveNewPassword(password) {
  if ([...password].length < 8) {
    setAuthMessage("Usa una contraseña de al menos 8 caracteres.", true);
    return;
  }
  if (new TextEncoder().encode(password).length > 72) {
    setAuthMessage("La contraseña es demasiado larga. Prueba con menos caracteres.", true);
    return;
  }
  setAuthBusy(true);
  setAuthMessage("Guardando contraseña…");
  try {
    await postJSON("/api/auth/reset", { password });
    closeRecoveryForm();
    setAuthMessage("Contraseña actualizada. Ya puedes iniciar sesión.");
  } catch (error) {
    if (error.status === 401) {
      closeRecoveryForm();
      setAuthMode("recover", true);
      setAuthMessage("El enlace venció. Solicita uno nuevo.", true);
    } else if (error.status === 400 || error.status === 422) {
      setAuthMessage("Elige una contraseña distinta y más segura.", true);
    } else {
      setAuthMessage(authFailure(error.status, false), true);
    }
  } finally {
    setAuthBusy(false);
  }
}

async function signInWithGoogle() {
  if (authBusy) return;
  setAuthBusy(true);
  setAuthMessage("Abriendo el selector de Google…");
  try {
    const { url } = await postJSON("/api/auth/google", {});
    location.assign(url);
  } catch (error) {
    const message = error.status === 409
      ? "El acceso con Google aún no está disponible. Puedes recuperar tu contraseña por correo."
      : authFailure(error.status, false);
    setAuthMessage(message, true);
  } finally {
    setAuthBusy(false);
  }
}

async function logOut() {
  if (authBusy || !activeUser) return;
  setAuthBusy(true);
  logoutError.hidden = true;
  try {
    await postJSON("/api/auth/logout", {});
    setSession(null, { message: "Sesión cerrada.", focus: true });
    sessionChannel?.postMessage("changed");
  } catch {
    logoutError.textContent = "No se pudo cerrar sesión. Intenta de nuevo.";
    logoutError.hidden = false;
  } finally {
    setAuthBusy(false);
  }
}

authForm.addEventListener("submit", submitAuth);
authShowPassword.addEventListener("click", () => setPasswordVisible(authPassword.type === "password"));
authGoogle.addEventListener("click", signInWithGoogle);
authRecover.addEventListener("click", () => {
  setAuthMode("recover", true);
  setAuthMessage();
});
authToggle.addEventListener("click", () => {
  if (authMode === "reset") closeRecoveryForm();
  else setAuthMode(authMode === "login" ? "signup" : "login", true);
  setAuthMessage();
});
logoutButton.addEventListener("click", logOut);
sessionChannel?.addEventListener("message", syncSession);

for (const button of form.querySelectorAll("[data-key]")) {
  button.addEventListener("click", () => editAmount(button.dataset.key));
}
for (const button of form.querySelectorAll("[data-add]")) {
  button.addEventListener("click", () => addAmount(Number(button.dataset.add)));
}

document.addEventListener("keydown", (event) => {
  if (!activeUser || event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || paymentDialog.open || pushDialog.open) return;
  if (event.target instanceof Element && event.target.closest("input, textarea, select, [contenteditable]")) return;

  if (/^\d$/.test(event.key) || [".", ",", "Backspace"].includes(event.key)) {
    event.preventDefault();
    const key = event.key === "Backspace" ? "delete" : event.key === "," ? "." : event.key;
    editAmount(key);
  } else if (event.key === "Enter" && event.target === document.body && !submitButton.disabled) {
    event.preventDefault();
    form.requestSubmit();
  }
});

form.addEventListener("submit", (event) => {
  event.preventDefault();
  createSale("CODI");
});
cashButton.addEventListener("click", () => createSale("CASH"));
openPushButton.addEventListener("click", openPushModal);
openTabFromChargeButton.addEventListener("click", openTabFromCaja);
byId("close-push-dialog").addEventListener("click", () => pushDialog.close());
pushForm.addEventListener("submit", submitDirectPush);
creditTabForm.addEventListener("submit", createCreditTab);
byId("refresh-tabs").addEventListener("click", refreshCreditTabs);
byId("brand-home").addEventListener("click", (event) => {
  if (!activeUser) return;
  event.preventDefault();
  selectSection("cobrar", true);
});
for (const button of merchantNavButtons) {
  button.addEventListener("click", () => selectSection(button.dataset.section, true));
}
byId("qr-open-bank").addEventListener("click", () => selectSection("banco", true));
byId("bank-back").addEventListener("click", () => selectSection("cobrar", true));
bankForm.addEventListener("submit", linkBankAccount);
bankRefresh.addEventListener("click", () => loadBankAccount(true));
byId("close-payment").addEventListener("click", () => paymentDialog.close());
paymentDialog.addEventListener("close", () => {
  if (currentCharge) {
    const trigger = currentCharge.payment_method === "CASH" ? cashButton : submitButton;
    trigger.focus({ preventScroll: true });
  }
});
byId("finish-payment").addEventListener("click", nextCharge);
byId("cancel-payment").addEventListener("click", cancelCharge);
byId("fallback-push-qr").addEventListener("click", fallbackPushToQr);
byId("flip-qr").addEventListener("click", toggleQrFlip);
byId("voice-charge").addEventListener("click", toggleVoiceCharge);
byId("sync-offline-now").addEventListener("click", () => syncOfflineCashQueue({ userTriggered: true }));
byId("refresh-sales").addEventListener("click", refreshSales);
byId("share-sales").addEventListener("click", shareSales);
byId("discard-cash").addEventListener("click", () => {
  if (!cashAttempt || submitting) return;
  if (!window.confirm("¿Descartar esta venta? Revisa en Corte si ya quedó registrada antes de cobrarla otra vez.")) return;
  cashAttempt = null;
  showChargeError();
  updateChargeButton();
  selectSection("ventas", true);
});

document.addEventListener("visibilitychange", () => {
  // Android congela la pestaña en segundo plano: al volver, el estado puede haber cambiado.
  if (document.visibilityState !== "visible" || !activeUser) return;
  checkChargeNow();
  syncOfflineCashQueue();
  if (!byId("ventas").hidden) refreshSales();
  if (!byId("libretita").hidden) refreshCreditTabs();
});

window.addEventListener("offline", () => {
  if (!activeUser) return;
  const badge = byId("mode-chip");
  badge.dataset.mode = "offline";
  badge.textContent = "Sin conexión";
  renderOfflineSyncBar();
});
window.addEventListener("online", () => {
  if (activeUser) {
    readMode();
    syncOfflineCashQueue();
    refreshSales();
    refreshCreditTabs();
    if (!byId("banco").hidden) loadBankAccount();
  }
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) syncSession();
});

function initIosInstallBanner() {
  const banner = byId("ios-install-banner");
  const dismiss = byId("dismiss-ios-banner");
  if (!banner || !dismiss) return;
  const ua = navigator.userAgent || "";
  const isIos = /iPhone|iPad|iPod/i.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const isStandalone = window.navigator.standalone === true ||
    (typeof window.matchMedia === "function" && window.matchMedia("(display-mode: standalone)").matches);
  const isNativeWrapper = ua.includes("PuntoCeroiOS");
  let dismissed = false;
  try {
    dismissed = window.localStorage.getItem("puntocero.ios_install_dismissed") === "1";
  } catch {
    dismissed = false;
  }
  banner.hidden = !(isIos && !isStandalone && !isNativeWrapper && !dismissed);
  dismiss.addEventListener("click", () => {
    banner.hidden = true;
    try {
      window.localStorage.setItem("puntocero.ios_install_dismissed", "1");
    } catch {
      // Sin almacenamiento persistente disponible.
    }
  });
}

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/service-worker.js").catch(() => {});
}
initIosInstallBanner();
renderAmount();
checkSession(confirmationMessage());
