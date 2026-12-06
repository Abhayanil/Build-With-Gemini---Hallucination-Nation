// Service worker: keeps the page's own files so it still opens without a connection
// (to write a fault draft, or to show the offline demo).
//
// Network first: when the server answers, its copy is used and the stored copy is
// refreshed, so an edit to the client is never hidden by the cache. The stored copy is
// used only when the network fails. Nothing under /api or /ws is ever stored or answered
// from here: answers, tickets and faults always come from the server or not at all.

const CACHE = "bolo-shell-v1";
const SHELL = [
  "./",
  "index.html",
  "styles.css",
  "app.js",
  "i18n.js",
  "i18n-regional.js",
  "audio-capture.js",
  "audio-player.js",
  "pcm-capture-worklet.js",
  "demo.js",
  "fault-draft.js",
  "audit.js",
  "fonts/anek-latin.woff2",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      // One missing file must not stop the rest from being kept.
      .then((cache) => Promise.all(SHELL.map((url) => cache.add(url).catch(() => {}))))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((names) => Promise.all(names.filter((name) => name !== CACHE).map((name) => caches.delete(name))))
      .then(() => self.clients.claim()),
  );
});

function isShellRequest(request) {
  if (request.method !== "GET") return false;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return false;
  // The Knowledge page (/intake/) needs the server for everything it does: never stored.
  return !["/api/", "/ws/", "/intake"].some((prefix) => url.pathname.startsWith(prefix));
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (!isShellRequest(request)) return; // the browser handles it as if there were no worker
  event.respondWith(
    fetch(request)
      .then((response) => {
        if (response.ok && response.type === "basic") {
          const copy = response.clone();
          caches.open(CACHE).then((cache) => cache.put(request, copy)).catch(() => {});
        }
        return response;
      })
      .catch(async () => {
        const cached = await caches.match(request, { ignoreSearch: true });
        if (cached) return cached;
        // A page address the cache does not know (a query string, say): serve the page.
        if (request.mode === "navigate") {
          const page = await caches.match("index.html");
          if (page) return page;
        }
        return Response.error();
      }),
  );
});
