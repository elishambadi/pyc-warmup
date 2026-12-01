var staticCacheName = 'djangopwa-v4';
var dynamicCacheName = 'djangopwa-dynamic-v4';
var filesToCache = [
    '/',
    '/songs/',
    '/offline/',
    '/static/images/icons/pyc-logo.jpg',
];

// Install event: Cache core files
self.addEventListener('install', function(event) {
    console.log('[ServiceWorker] Installing...');
    event.waitUntil(
        caches.open(staticCacheName).then(function(cache) {
            console.log('[ServiceWorker] Caching app shell');
            return cache.addAll(filesToCache);
        })
    );
    self.skipWaiting();
});

// Activate event: Clean up old caches
self.addEventListener('activate', function(event) {
    console.log('[ServiceWorker] Activating...');
    event.waitUntil(
        caches.keys().then(function(cacheNames) {
            return Promise.all(
                cacheNames.filter(function(cache) {
                    return cache !== staticCacheName && cache !== dynamicCacheName;
                }).map(function(cache) {
                    console.log('[ServiceWorker] Removing old cache:', cache);
                    return caches.delete(cache);
                })
            );
        }).then(function() {
            return self.clients.claim();
        })
    );
});

// Network first, fall back to the cache, then to an optional offline page.
// Pages must be network-first so a player/markup fix reaches users who
// already have the old HTML cached.
function networkFirst(event, fallbackUrl) {
    return fetch(event.request).then(function(response) {
        if (response && response.status === 200 && response.type === 'basic') {
            var copy = response.clone();
            event.waitUntil(
                caches.open(dynamicCacheName).then(function(cache) {
                    return cache.put(event.request, copy);
                })
            );
        }
        return response;
    }).catch(function() {
        return caches.match(event.request).then(function(cached) {
            if (cached) return cached;
            if (fallbackUrl) {
                return caches.match(fallbackUrl).then(function(offline) {
                    return offline || Response.error();
                });
            }
            return Response.error();
        });
    });
}

self.addEventListener('fetch', function(event) {
    var requestUrl = new URL(event.request.url);

    // Skip non-GET requests
    if (event.request.method !== 'GET') {
        return;
    }

    // Let the browser handle cross-origin requests (e.g. CDN ESM imports)
    if (requestUrl.origin !== location.origin) {
        return;
    }

    // Media: never intercept. Audio/video seeking depends on the server
    // receiving Range requests untouched; a cached 200 response here would
    // make mobile browsers unable to seek (playback jumps back to 0:00).
    if (requestUrl.pathname.startsWith('/media/')) {
        return;
    }

    // Song pages - network first so player fixes are picked up immediately,
    // cached copy only when offline.
    if (requestUrl.pathname.startsWith('/songs/') && !requestUrl.pathname.includes('/add')) {
        event.respondWith(networkFirst(event, '/offline/'));
        return;
    }

    // Default: network first, fallback to cache
    event.respondWith(networkFirst(event, '/offline/'));
});
