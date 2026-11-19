"use strict";

const byId = (id) => document.getElementById(id);
const form = byId("charge-form");
const amountOutput = byId("amount");
const chargeError = byId("charge-error");
const submitButton = byId("submit-charge");
const submitLabel = byId("submit-label");
const amountControls = form.querySelectorAll("[data-key], [data-add], #concept");
const paymentDialog = byId("payment-dialog");
const paymentTitle = byId("payment-title");
const paymentImage = byId("payment-qr");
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
const recentChargeKey = "puntocero.active-charge";
const statusLabels = {
  PENDING: "Pendiente",
  COMPLETED: "Pagado",
  FAILED: "No completado",
};

let amountInput = "";
let submitting = false;
let restoring = false;
let currentCharge = null;
let watcher = null;
let mockPayment = null;
let currentChargeIsMock = null;
let spokenChargeId = null;
let historyRequest = 0;

function centsFromInput(input) {
  const [whole = "", fraction = ""] = input.split(".");
  return Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
}

function updateChargeButton() {
  if (submitting) {
    submitLabel.textContent = "Generando…";
  } else if (restoring) {
    submitLabel.textContent = "Recuperando cobro…";
  } else if (currentCharge) {
    submitLabel.textContent =
      currentCharge.status === "PENDING" ? "Ver cobro activo" : "Ver último cobro";
  } else {
    submitLabel.textContent = "Generar QR";
  }
  submitButton.disabled = submitting || restoring ||
    (!currentCharge && centsFromInput(amountInput) < 100);
  const locked = submitting || restoring || Boolean(currentCharge);
  for (const control of amountControls) control.disabled = locked;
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
  if (currentCharge || submitting || restoring) return;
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
  if (currentCharge || submitting || restoring) return;
  const next = centsFromInput(amountInput) + cents;
  if (next > maxAmountCents) {
    showChargeError("El máximo por cobro es " + money.format(maxAmountCents / 100) + ".");
    return;
  }

  amountInput = next % 100 ? (next / 100).toFixed(2) : String(next / 100);
  showChargeError();
  renderAmount();
}

async function getJSON(path, options = {}) {
  const response = await fetch(path, {
    cache: "no-store",
    signal: typeof AbortSignal.timeout === "function" ? AbortSignal.timeout(10000) : undefined,
    ...options,
  });
  if (!response.ok) {
    const error = new Error("La solicitud no se completó");
    error.status = response.status;
    throw error;
  }
  return response.json();
}

function chargePath(id) {
  return "/api/charges/" + encodeURIComponent(id);
}

async function readMode() {
  const badge = byId("mode-chip");
  try {
    const config = await getJSON("/api/config");
    mockPayment = config.mock_payment === true;
    badge.dataset.mode = mockPayment ? "demo" : "live";
    badge.textContent = mockPayment ? "Modo demo" : "CoDi en vivo";
  } catch {
    badge.dataset.mode = "offline";
    badge.textContent = "Sin conexión";
  }
}

function saveRecentCharge(charge) {
  try {
    if (charge) {
      sessionStorage.setItem(recentChargeKey, JSON.stringify({
        id: charge.id,
        mock: currentChargeIsMock,
        spoken: spokenChargeId === charge.id,
      }));
    } else {
      sessionStorage.removeItem(recentChargeKey);
    }
  } catch {
    // La confirmación funciona aunque el navegador bloquee sessionStorage.
  }
}

function readRecentCharge() {
  try {
    return JSON.parse(sessionStorage.getItem(recentChargeKey));
  } catch {
    return null;
  }
}

function finishMessage(charge) {
  if (charge.status === "FAILED") return "No se confirmó el pago.";
  if (currentChargeIsMock) return "El cobro de demostración quedó registrado.";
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

function renderPayment(charge) {
  const isPending = charge.status === "PENDING";
  const isPaid = charge.status === "COMPLETED";
  const qrPath = chargePath(charge.id) + "/qr";
  const paymentLink = byId("payment-link");
  const paymentURL = visiblePaymentURL(charge.payment_url);

  paymentDialog.dataset.status = charge.status;
  paymentTitle.textContent = isPaid
    ? "Cobro recibido"
    : isPending
      ? currentChargeIsMock ? "QR de demostración" : "Escanear QR"
      : "Cobro no completado";
  byId("payment-amount").textContent = money.format(charge.amount) + " MXN";
  byId("payment-reference").textContent = "Referencia " + charge.reference;
  const description = byId("payment-description");
  if (!isPending) {
    description.textContent = finishMessage(charge);
  } else if (currentChargeIsMock) {
    description.textContent = "La simulación se confirma en unos 3 segundos.";
  } else if (currentChargeIsMock === false) {
    description.textContent = "Escanea desde una app bancaria compatible con CoDi.";
  } else {
    description.textContent = "Consulta el estado del cobro en esta pantalla.";
  }

  byId("payment-visual").hidden = !isPending;
  if (isPending && paymentImage.getAttribute("src") !== qrPath) paymentImage.src = qrPath;
  if (!isPending) paymentImage.removeAttribute("src");

  byId("success-mark").hidden = !isPaid;
  byId("payment-pending").hidden = !isPending;
  if (isPending) byId("waiting-label").textContent = "Esperando pago";

  const saving = byId("payment-saving");
  saving.hidden = !isPaid;
  saving.textContent = isPaid ? "Ahorro estimado: " + money.format(charge.commission_saved) : "";

  paymentLink.hidden = !isPending || !paymentURL;
  if (paymentURL) paymentLink.href = paymentURL;
  byId("finish-payment").hidden = isPending;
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
  const text = "¡Cobro recibido: " + pesos + (pesos === 1 ? " peso" : " pesos") +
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
  if (!currentCharge || currentCharge.id !== updatedCharge.id) return;

  const finished = currentCharge.status === "PENDING" && updatedCharge.status !== "PENDING";
  if (currentCharge.status !== "PENDING" && updatedCharge.status === "PENDING") return;

  currentCharge = updatedCharge;
  renderPayment(updatedCharge);
  updateChargeButton();
  if (finished) {
    stopWatching();
    if (updatedCharge.status === "COMPLETED") announcePayment(updatedCharge);
    saveRecentCharge(updatedCharge);
    if (paymentDialog.open) paymentTitle.focus();
    refreshSales();
  }
}

async function pollCharge(activeWatcher) {
  if (watcher !== activeWatcher) return;

  try {
    const charge = await getJSON(chargePath(activeWatcher.id));
    if (watcher !== activeWatcher) return;
    updateCurrentCharge(charge);
    if (watcher === activeWatcher) {
      activeWatcher.timer = setTimeout(() => pollCharge(activeWatcher), 1400);
    }
  } catch {
    if (watcher !== activeWatcher) return;
    byId("waiting-label").textContent = "Reconectando…";
    activeWatcher.timer = setTimeout(() => pollCharge(activeWatcher), 2800);
  }
}

function watchCharge(id) {
  stopWatching();
  const activeWatcher = { id, source: null, timer: null };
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
  activeWatcher.timer = setTimeout(fallBackToPolling, 8000);

  source.addEventListener("charge", (event) => {
    if (watcher !== activeWatcher || !activeWatcher.source) return;
    clearTimeout(activeWatcher.timer);
    try {
      updateCurrentCharge(JSON.parse(event.data));
    } catch {
      fallBackToPolling();
    }
  });
  source.addEventListener("error", fallBackToPolling);
}

function renderTransactions(transactions) {
  const list = byId("transaction-list");
  const status = byId("history-status");
  const fragment = document.createDocumentFragment();

  for (const transaction of transactions) {
    const item = document.createElement("li");
    const summary = document.createElement("div");
    summary.className = "transaction-main";
    const name = document.createElement("span");
    name.className = "transaction-name";
    name.textContent = transaction.concept || "Cobro CoDi";
    const time = document.createElement("span");
    time.className = "transaction-time";
    const happenedAt = new Date(transaction.completed_at || transaction.created_at);
    time.textContent = Number.isNaN(happenedAt.getTime()) ? "" : timeFormat.format(happenedAt);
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
  list.hidden = transactions.length === 0;
  status.hidden = transactions.length > 0;
  status.textContent = "Aún no hay movimientos hoy.";
}

async function refreshSales() {
  const request = ++historyRequest;
  const refreshButton = byId("refresh-sales");
  refreshButton.disabled = true;
  try {
    const daily = await getJSON("/api/transactions");
    if (request !== historyRequest) return;
    byId("business-day").textContent = businessDateFormat.format(new Date());
    byId("total-sales").textContent = money.format(daily.total_ventas);
    byId("total-saved").textContent = money.format(daily.total_ahorrado_comisiones);
    byId("total-paid").textContent = wholeNumber.format(daily.transacciones_exitosas);
    renderTransactions(daily.transactions);
  } catch {
    if (request !== historyRequest) return;
    const status = byId("history-status");
    status.hidden = false;
    status.textContent = "No se pudo actualizar el corte. Puedes volver a intentarlo.";
  } finally {
    if (request === historyRequest) refreshButton.disabled = false;
  }
}

async function createCharge(event) {
  event.preventDefault();
  if (submitting || restoring) return;
  if (currentCharge) {
    openPayment();
    return;
  }

  const cents = centsFromInput(amountInput);
  if (cents < 100) return;
  submitting = true;
  showChargeError();
  updateChargeButton();

  const payload = { amount: cents / 100, concept: byId("concept").value.trim() };
  try {
    const charge = await getJSON("/api/charges", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    currentCharge = charge;
    currentChargeIsMock = mockPayment;
    saveRecentCharge(charge);
    openPayment();
    if (charge.status === "PENDING") watchCharge(charge.id);
    if (charge.status === "COMPLETED") {
      announcePayment(charge);
      saveRecentCharge(charge);
    }
    refreshSales();
  } catch (error) {
    let message = "No se pudo generar el QR. Revisa tu conexión e inténtalo de nuevo.";
    if (error.status === 422) {
      message = "Revisa que el monto sea de al menos $1.00 y el concepto tenga hasta 40 caracteres.";
    } else if (error.status === 401) {
      message = "Vuelve a abrir la terminal para ingresar la clave de acceso.";
    } else if (!error.status) {
      message = "Se perdió la conexión. Revisa Movimientos antes de volver a cobrar.";
    }
    showChargeError(message);
  } finally {
    submitting = false;
    updateChargeButton();
  }
}

async function restoreCharge() {
  const recent = readRecentCharge();
  if (!recent?.id) return;
  restoring = true;
  updateChargeButton();
  try {
    const charge = await getJSON(chargePath(recent.id));
    currentCharge = charge;
    currentChargeIsMock = recent.mock;
    if (recent.spoken) spokenChargeId = recent.id;
    renderPayment(charge);
    if (charge.status === "PENDING") watchCharge(charge.id);
  } catch (error) {
    if (error.status === 404) saveRecentCharge(null);
  } finally {
    restoring = false;
    updateChargeButton();
  }
}

function nextCharge() {
  stopWatching();
  saveRecentCharge(null);
  currentCharge = null;
  currentChargeIsMock = null;
  amountInput = "";
  form.reset();
  showChargeError();
  renderAmount();
  paymentDialog.close();
  form.querySelector(".keypad button").focus({ preventScroll: true });
}

for (const button of form.querySelectorAll("[data-key]")) {
  button.addEventListener("click", () => editAmount(button.dataset.key));
}
for (const button of form.querySelectorAll("[data-add]")) {
  button.addEventListener("click", () => addAmount(Number(button.dataset.add)));
}

document.addEventListener("keydown", (event) => {
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || paymentDialog.open) return;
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

form.addEventListener("submit", createCharge);
byId("close-payment").addEventListener("click", () => paymentDialog.close());
paymentDialog.addEventListener("close", () => {
  if (currentCharge) submitButton.focus({ preventScroll: true });
});
byId("finish-payment").addEventListener("click", nextCharge);
byId("refresh-sales").addEventListener("click", refreshSales);

window.addEventListener("online", () => {
  readMode();
  refreshSales();
  if (!currentCharge && !submitting && !restoring) restoreCharge();
});

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/service-worker.js").catch(() => {});
}
renderAmount();
readMode();
refreshSales();
restoreCharge();
