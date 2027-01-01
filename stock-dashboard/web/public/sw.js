// 알림만 맡는다. 화면이나 자료를 저장하지 않는다(fetch를 다루지 않음) → 잔고가 휴대폰에 남지 않고, 새로 빌드한 화면이 바로 보인다. docs/14
self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()))
self.addEventListener('push', e => {
  let d = {}
  try { d = e.data.json() } catch { /* 아래의 기본 문구 */ }
  e.waitUntil(self.registration.showNotification(d.title || '내 주식', { body: d.body || '대시보드 확인', tag: d.tag || 'stockdash', renotify: true, icon: '/icon-192.png', lang: 'ko', data: d.to }))
})
self.addEventListener('notificationclick', e => {
  e.notification.close()
  const to = `/${/^#\/[a-z/-]*$/.test(e.notification.data) ? e.notification.data : ''}`
  e.waitUntil(self.clients.matchAll({ type: 'window' }).then(async open => {
    const tab = open[0]
    if (!tab) return self.clients.openWindow(to)
    await tab.focus()
    return tab.navigate(to).catch(() => self.clients.openWindow(to))
  }))
})
