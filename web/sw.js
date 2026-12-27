// Keeps a copy of the page itself, so that with the Mac out of reach it opens and says so instead of failing.
// The Mac is always asked first. Nothing about your agents passes through here: that is all on the socket.
"use strict";

const CACHE = "jarvis-page-1";
const FILES = ["/", "/app.js", "/orb.js", "/style.css", "/manifest.webmanifest", "/icon.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(FILES)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys()
    .then((names) => Promise.all(names.filter((name) => name !== CACHE).map((name) => caches.delete(name))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== location.origin || !FILES.includes(url.pathname)) return;
  event.respondWith(fetch(event.request).then((response) => {
    if (!response.ok) return caches.match(url.pathname).then((kept) => kept || response);
    const copy = response.clone();
    event.waitUntil(caches.open(CACHE).then((cache) => cache.put(url.pathname, copy)));
    return response;
  }).catch(() => caches.match(url.pathname)));
});
