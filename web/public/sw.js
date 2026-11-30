// The app shell offline: the page and its assets come from the cache when
// there's no network. The API is never cached here: the page keeps its own
// last copy of the tasks and says it's offline.
const CACHE = "reminders-v3";

self.addEventListener("install", () => self.skipWaiting());

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== location.origin || url.pathname.includes("/api/")) return;

  if (url.pathname.includes("/assets/")) {
    // Named by content: a cached copy is always right.
    event.respondWith(
      caches.match(request).then((hit) => hit || fetch(request).then((response) => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(CACHE).then((cache) => cache.put(request, copy));
        }
        return response;
      })),
    );
    return;
  }

  // The page, manifest, icons: fresh from the network, the cache when offline.
  event.respondWith(
    fetch(request)
      .then((response) => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(CACHE).then((cache) => cache.put(request, copy));
        }
        return response;
      })
      .catch(() => caches.match(request).then((hit) => hit || caches.match("./"))),
  );
});

// --- reminders as notifications ------------------------------------------

self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = { title: "⏰ Напоминание" };
  }
  event.waitUntil(
    self.registration.showNotification(data.title || "⏰ Напоминание", {
      body: data.body || "",
      tag: data.tag, // a repeat replaces the previous notification of the task
      renotify: true,
      requireInteraction: true,
      icon: "./icon-192.png",
      badge: "./icon-192.png",
      data: { taskId: data.task_id },
      // Buttons where the system has them (Android, desktop Chrome); iOS shows none.
      actions: data.task_id
        ? [
            { action: "done", title: "✅ Готово" },
            { action: "snooze", title: "+15 мин" },
          ]
        : [],
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  const notification = event.notification;
  const taskId = notification.data && notification.data.taskId;
  notification.close();
  const post = (path, body) =>
    fetch(new URL(`api/tasks/${taskId}/${path}`, self.registration.scope), {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });

  // A button that didn't work (no network, logged out) mustn't just do nothing.
  const orSayFailed = (request) =>
    request
      .then((response) => {
        if (!response.ok) throw new Error(String(response.status));
      })
      .catch(() =>
        self.registration.showNotification("Не получилось", {
          body: "Открой приложение и отметь задачу там.",
          icon: "./icon-192.png",
          tag: `failed-${taskId}`,
        }),
      );

  if (taskId && event.action === "done") {
    event.waitUntil(orSayFailed(post("done", {})));
    return;
  }
  if (taskId && event.action === "snooze") {
    event.waitUntil(orSayFailed(post("snooze", { minutes: 15 })));
    return;
  }
  // A tap on the notification itself: the app, in an open window if there is one.
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((windows) => {
      const open = windows.find((w) => w.url.startsWith(self.registration.scope));
      return open ? open.focus() : self.clients.openWindow(self.registration.scope);
    }),
  );
});
