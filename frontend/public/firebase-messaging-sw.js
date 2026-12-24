/* Optional Firebase Cloud Messaging background handler.
 * This remains inactive while the public Firebase web config is blank.
 * Never place a service-account key or server credential in this file.
 */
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
    self.registration.showNotification(notification.title || "MarketPulse AI", {
      body: notification.body || "New market intelligence available.",
      icon: "/icons/icon-192.png",
      data: { url: (payload.data && payload.data.event_id) ? `/events/${payload.data.event_id}` : "/notifications" },
    });
  });
}
