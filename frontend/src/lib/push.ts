// Optional browser push support. FCM is only attempted when its public web
// config is present in the frontend environment; otherwise we say so plainly.
// The VAPID key and Firebase config are public identifiers - never the server
// FCM service account or the experiment token.

import { api } from "@/lib/api";

const firebaseConfig = {
  apiKey: import.meta.env.VITE_FIREBASE_API_KEY as string | undefined,
  authDomain: import.meta.env.VITE_FIREBASE_AUTH_DOMAIN as string | undefined,
  projectId: import.meta.env.VITE_FIREBASE_PROJECT_ID as string | undefined,
  messagingSenderId: import.meta.env.VITE_FIREBASE_MESSAGING_SENDER_ID as string | undefined,
  appId: import.meta.env.VITE_FIREBASE_APP_ID as string | undefined,
};

const vapidKey = import.meta.env.VITE_FIREBASE_VAPID_KEY as string | undefined;

export function pushSupported(): boolean {
  return typeof window !== "undefined" && "serviceWorker" in navigator && "Notification" in window;
}

export function fcmConfigured(): boolean {
  return Boolean(firebaseConfig.apiKey && firebaseConfig.projectId && firebaseConfig.messagingSenderId && firebaseConfig.appId && vapidKey);
}

export function notificationPermission(): NotificationPermission | "unsupported" {
  return pushSupported() ? Notification.permission : "unsupported";
}

export async function registerServiceWorker(): Promise<ServiceWorkerRegistration | null> {
  if (!("serviceWorker" in navigator)) return null;
  try {
    return await navigator.serviceWorker.register("/sw.js");
  } catch {
    return null;
  }
}

export interface PushRegistrationResult {
  ok: boolean;
  reason: string;
  token?: string;
}

export async function enablePushNotifications(pushServerEnabled: boolean): Promise<PushRegistrationResult> {
  if (!pushSupported()) return { ok: false, reason: "Browser does not support notifications or service workers." };
  if (!fcmConfigured() || !pushServerEnabled) {
    return { ok: false, reason: "PUSH_NOT_CONFIGURED: configure public Firebase web values, VAPID, and backend service-account credentials first. In-app notifications remain available." };
  }
  const permission = await Notification.requestPermission();
  if (permission !== "granted") {
    return { ok: false, reason: `Notification permission is ${permission}.` };
  }
  const registration = await registerServiceWorker();
  if (!registration) return { ok: false, reason: "Service worker registration failed." };

  try {
    const [{ initializeApp, getApps }, { getMessaging, getToken }] = await Promise.all([
      import("firebase/app"),
      import("firebase/messaging"),
    ]);
    const app = getApps()[0] ?? initializeApp(firebaseConfig);
    const messaging = getMessaging(app);
    const messagingWorkerUrl = new URL("/push/firebase-messaging-sw.js", window.location.origin);
    Object.entries(firebaseConfig).forEach(([key, value]) => {
      if (value) messagingWorkerUrl.searchParams.set(key, value);
    });
    const swRegistration = await navigator.serviceWorker.register(messagingWorkerUrl.toString(), { scope: "/push/" });
    const token = await getToken(messaging, { vapidKey, serviceWorkerRegistration: swRegistration });
    if (!token) return { ok: false, reason: "Firebase returned no registration token." };
    await api.post("/settings/push-tokens", { token, platform: "web", device_label: navigator.userAgent.slice(0, 100) });
    return { ok: true, reason: "Push token registered with the backend.", token };
  } catch (error) {
    return { ok: false, reason: `FCM registration failed: ${error instanceof Error ? error.message : String(error)}` };
  }
}

export async function revokePushDevice(deviceId: string): Promise<void> {
  if (fcmConfigured() && pushSupported() && Notification.permission === "granted") {
    try {
      const [{ getApps, initializeApp }, { deleteToken, getMessaging, getToken }] = await Promise.all([
        import("firebase/app"),
        import("firebase/messaging"),
      ]);
      const app = getApps()[0] ?? initializeApp(firebaseConfig);
      const messaging = getMessaging(app);
      const serviceWorkerRegistration = await navigator.serviceWorker.getRegistration("/push/");
      const currentToken = await getToken(messaging, { vapidKey, serviceWorkerRegistration });
      if (currentToken) {
        const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(currentToken));
        const tokenId = Array.from(new Uint8Array(digest)).map((byte) => byte.toString(16).padStart(2, "0")).join("").slice(0, 32);
        if (tokenId === deviceId) await deleteToken(messaging);
      }
    } catch {
      // Backend revocation still removes the server-side subscription.
    }
  }
  await api.delete(`/settings/push-devices/${encodeURIComponent(deviceId)}`);
}
