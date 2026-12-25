/* MarketPulse AI app-shell worker. Authenticated API responses are never cached. */
const CACHE = "marketpulse-shell-v3";
const SHELL = ["/", "/index.html", "/manifest.webmanifest", "/icons/icon.svg"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE)
      .then((cache) => cache.addAll(SHELL))
      .then(() => self.skipWaiting())
      .catch(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((key) => key.startsWith("marketpulse-shell-") && key !== CACHE).map((key) => caches.delete(key))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  // Never cache private or changing application data, even when the API is
  // reverse-proxied onto the frontend origin.
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/auth/") || url.pathname.includes("firebase-messaging-sw.js")) return;

  if (request.mode === "navigate") {
    // SPA fallback: if the static host answers a navigation (reload / direct
    // entry / native form post) with 404 instead of index.html, serve the
    // cached shell so client routing takes over.
    event.respondWith(
      fetch(request)
        .then((response) => (response.ok ? response : caches.match("/index.html").then((hit) => hit ?? response)))
        .catch(() => caches.match("/index.html")),
    );
    return;
  }
  const staticAsset = url.pathname.startsWith("/assets/") || url.pathname.startsWith("/icons/") ||
    url.pathname === "/manifest.webmanifest" || url.pathname === "/index.html";
  if (!staticAsset) return;
  event.respondWith(
    fetch(request).then((response) => {
      if (response.ok && response.type === "basic" && !/private|no-store/i.test(response.headers.get("cache-control") ?? "")) {
        const copy = response.clone();
        caches.open(CACHE).then((cache) => cache.put(request, copy)).catch(() => {});
      }
      return response;
    }).catch(() => caches.match(request).then((hit) => hit || caches.match("/index.html"))),
  );
});

self.addEventListener("push", (event) => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch {
    payload = { title: "MarketPulse AI", body: event.data ? event.data.text() : "" };
  }
  const notification = payload.notification || payload;
  const data = payload.data || {};
  event.waitUntil(
    self.registration.showNotification(notification.title || "MarketPulse AI", {
      body: notification.body || "New market intelligence available.",
      icon: "/icons/icon-192.png",
      badge: "/icons/icon-192.png",
      tag: data.notification_id || data.event_id || "marketpulse",
      data: { url: data.event_id ? `/events/${data.event_id}` : "/notifications" },
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = (event.notification.data && event.notification.data.url) || "/notifications";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clientList) => {
      for (const client of clientList) {
        if ("focus" in client && "navigate" in client) {
          client.navigate(target);
          return client.focus();
        }
      }
      return self.clients.openWindow ? self.clients.openWindow(target) : undefined;
    }),
  );
});
