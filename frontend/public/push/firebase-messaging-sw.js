/* Separate FCM worker scope so it cannot replace the app-shell service worker. */
const configParams = new URL(self.location.href).searchParams;
const firebaseConfig = {
  apiKey: configParams.get("apiKey") || "",
  authDomain: configParams.get("authDomain") || "",
  projectId: configParams.get("projectId") || "",
  messagingSenderId: configParams.get("messagingSenderId") || "",
  appId: configParams.get("appId") || "",
};

const configured = Boolean(firebaseConfig.apiKey && firebaseConfig.projectId && firebaseConfig.appId && firebaseConfig.messagingSenderId);
if (configured) {
  importScripts("https://www.gstatic.com/firebasejs/11.0.0/firebase-app-compat.js");
  importScripts("https://www.gstatic.com/firebasejs/11.0.0/firebase-messaging-compat.js");
  firebase.initializeApp(firebaseConfig);
  const messaging = firebase.messaging();
  messaging.onBackgroundMessage((payload) => {
    const notification = payload.notification || {};
    const data = payload.data || {};
    self.registration.showNotification(notification.title || "MarketPulse AI", {
      body: notification.body || "New market intelligence available.",
      icon: "/icons/icon-192.png",
      badge: "/icons/icon-192.png",
      tag: data.notification_id || data.event_id || "marketpulse",
      data: { url: data.event_id ? `/events/${data.event_id}` : "/notifications" },
    });
  });
}

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = event.notification.data?.url || "/notifications";
  event.waitUntil(self.clients.openWindow ? self.clients.openWindow(target) : undefined);
});
