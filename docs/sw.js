/* Only for notifications: lets the page show a phone notification when a watched stock moves fast or
   live news arrives, and shows the scanner's alerts pushed to the phone while the site is closed.
   Nothing is cached. */
self.addEventListener("install", function () { self.skipWaiting(); });
self.addEventListener("activate", function (e) { e.waitUntil(self.clients.claim()); });
self.addEventListener("notificationclick", function (e) {
  e.notification.close();
  var url = (e.notification.data && e.notification.data.url) || "./";
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(function (list) {
    for (var i = 0; i < list.length; i++) { if ("focus" in list[i]) { list[i].navigate(url); return list[i].focus(); } }
    return self.clients.openWindow(url);
  }));
});
self.addEventListener("push", function (e) {
  var m = {};
  try { m = e.data ? e.data.json() : {}; } catch (x) { m = { body: e.data ? e.data.text() : "" }; }
  e.waitUntil(self.registration.showNotification(m.title || "מעקב מניות", {
    body: m.body || "", icon: "icon-192.png", badge: "icon-192.png", lang: "he", dir: "rtl",
    tag: "push-" + Date.now(), data: { url: m.url || "./" }
  }));
});
