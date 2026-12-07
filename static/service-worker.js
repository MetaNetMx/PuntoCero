const CACHE_NAME = "puntocero-shell-v4";
// Con señal pero sin datos, fetch puede colgarse decenas de segundos: pasado este tiempo se usa la copia guardada.
const NETWORK_TIMEOUT = 4000;

function fetchWithTimeout(request) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), NETWORK_TIMEOUT);
  return fetch(request, { signal: controller.signal }).finally(() => clearTimeout(timer));
}
const OFFLINE_PAGE = "/static/offline.html";
const ASSETS = [
  OFFLINE_PAGE,
  "/static/styles.css",
  "/static/tailwind.css",
  "/static/app.js",
  "/static/manifest.webmanifest",
  "/static/icon-192.png",
  "/static/icon-512.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(ASSETS)));
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) {
      if (name.startsWith("puntocero-shell-") && name !== CACHE_NAME) {
        await caches.delete(name);
      }
    }
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin) return;

  if (request.mode === "navigate" && url.pathname === "/") {
    event.respondWith(fetchWithTimeout(request).catch(async () => {
      const cache = await caches.open(CACHE_NAME);
      return (await cache.match(OFFLINE_PAGE)) || Response.error();
    }));
    return;
  }

  if (ASSETS.includes(url.pathname)) {
    event.respondWith(fetchWithTimeout(request).catch(async () => {
      const cache = await caches.open(CACHE_NAME);
      return (await cache.match(url.pathname)) || Response.error();
    }));
  }
});
