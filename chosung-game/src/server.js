// HTTP + Socket.IO 서버. 게임 규칙은 game.js, 여기서는 연결·타이머·브로드캐스트만 한다.
const fs = require('fs');
const os = require('os');
const path = require('path');
const http = require('http');
const express = require('express');
const QRCode = require('qrcode');
const { Server } = require('socket.io');
const { Room, GRACE_MS } = require('./game');
const dictionary = require('./dictionary');

function lanUrls(port) {
  const out = [];
  for (const list of Object.values(os.networkInterfaces())) {
    for (const a of list || []) if (a.family === 'IPv4' && !a.internal) out.push(`http://${a.address}:${port}`);
  }
  return out;
}

function createServer({ port = 0, dict = dictionary.load(), logDir = path.join(__dirname, '..', 'logs'), publicUrl = process.env.PUBLIC_URL, quiet = false } = {}) {
  const app = express();
  const server = http.createServer(app);
  const io = new Server(server, {
    // 회사 프록시가 웹소켓을 막아도 롱폴링으로 자동 전환된다
    pingInterval: 10000,
    pingTimeout: 20000,
  });
  const rooms = new Map();
  const timers = new Map();
  let actualPort = port;

  const baseUrl = () => publicUrl || lanUrls(actualPort)[0] || `http://localhost:${actualPort}`;

  app.use(express.static(path.join(__dirname, '..', 'public')));
  app.get('/join/:code', (req, res) => res.sendFile(path.join(__dirname, '..', 'public', 'play.html')));
  app.get('/host', (req, res) => res.sendFile(path.join(__dirname, '..', 'public', 'host.html')));
  app.get('/api/info', (req, res) => res.json({ baseUrl: baseUrl(), lanUrls: lanUrls(actualPort), dictSize: dict.size }));
  app.get('/api/qr/:code', async (req, res) => {
    const url = `${baseUrl()}/join/${encodeURIComponent(req.params.code)}`;
    res.type('svg').send(await QRCode.toString(url, { type: 'svg', margin: 1 }));
  });

  const newCode = () => {
    const A = 'ABCDEFGHJKLMNPQRSTUVWXYZ'; // I, O 제외
    let c;
    do c = Array.from({ length: 4 }, () => A[Math.floor(Math.random() * A.length)]).join('');
    while (rooms.has(c));
    return c;
  };

  function broadcast(room) {
    const now = Date.now();
    for (const s of io.sockets.adapter.rooms.get(room.code) || []) {
      const sock = io.sockets.sockets.get(s);
      if (!sock) continue;
      const viewer = sock.data.role === 'host' ? 'host' : sock.data.pid;
      sock.emit('state', room.publicState(now, viewer));
    }
    room.touched = now;
  }

  // 라운드 안의 시점마다 상태를 다시 보낸다:
  //   startsAt (초성 공개·쓰기 시작) → endsAt+유예 (마감). 일시정지 중에는 멈춘다.
  function schedule(room) {
    clearTimeout(timers.get(room.code));
    if (room.phase !== 'round' || room.round.pausedAt != null) return;
    const r = room.round;
    const now = Date.now();
    const next = [r.startsAt, r.endsAt + GRACE_MS].find((t) => t > now) ?? now;
    timers.set(
      room.code,
      setTimeout(() => {
        room.close(Date.now());
        broadcast(room);
        schedule(room);
      }, Math.max(0, next - now) + 20),
    );
  }

  function writeLog(room) {
    const rec = room.logRecord();
    if (!rec) return;
    try {
      fs.mkdirSync(logDir, { recursive: true });
      const day = new Date().toISOString().slice(0, 10);
      fs.appendFileSync(path.join(logDir, `${day}.jsonl`), JSON.stringify({ at: new Date().toISOString(), ...rec }) + '\n');
    } catch (e) {
      if (!quiet) console.error('log write failed', e.message);
    }
  }

  io.on('connection', (socket) => {
    const reply = (ack, v) => typeof ack === 'function' && ack(v);
    // 모든 이벤트 공통: 인자가 객체가 아니면(null·문자열 등) 빈 객체로, 처리 중 예외는 그 요청만 실패시킨다.
    // 잘못된 메시지 하나로 서버 전체가 죽지 않게 한다.
    const on = (ev, fn) =>
      socket.on(ev, (arg, ack) => {
        if (typeof arg === 'function') [arg, ack] = [undefined, arg];
        if (process.env.DEBUG_ARGS && (arg === null || typeof arg !== 'object')) console.error('ARG', ev, JSON.stringify(arg));
        try {
          fn(arg && typeof arg === 'object' ? arg : {}, ack);
        } catch (e) {
          if (!quiet) console.error(`[${ev}]`, e);
          reply(ack, { error: '서버에서 처리하지 못했습니다. 다시 시도해 주세요.' });
        }
      });
    const hostRoom = () => (socket.data.role === 'host' ? rooms.get(socket.data.code) : null);
    const playerRoom = () => (socket.data.role === 'player' ? rooms.get(socket.data.code) : null);

    on('time', (_, ack) => reply(ack, Date.now()));

    on('host:create', (settings, ack) => {
      const room = new Room({ code: newCode(), dict, settings: {} });
      if (settings) room.updateSettings(settings);
      rooms.set(room.code, room);
      socket.data = { role: 'host', code: room.code };
      socket.join(room.code);
      reply(ack, { code: room.code, hostToken: room.hostToken });
      broadcast(room);
    });

    on('host:resume', ({ code, hostToken } = {}, ack) => {
      const room = rooms.get(String(code || '').toUpperCase());
      if (!room || room.hostToken !== hostToken) return reply(ack, { error: '방을 찾을 수 없습니다.' });
      socket.data = { role: 'host', code: room.code };
      socket.join(room.code);
      reply(ack, { code: room.code });
      broadcast(room);
    });

    // 사회자 명령: 결과를 그대로 돌려주고 바뀐 상태를 모두에게 보낸다
    const hostCmd = (event, fn) =>
      on(event, (arg, ack) => {
        const room = hostRoom();
        if (!room) return reply(ack, { error: '사회자 권한이 없습니다.' });
        const r = fn(room, arg || {}) || { ok: true };
        reply(ack, r);
        if (!r.error) {
          schedule(room);
          broadcast(room);
        }
      });
    hostCmd('host:settings', (room, s) => room.updateSettings(s));
    hostCmd('host:start', (room, { pattern }) => room.start(Date.now(), pattern ? String(pattern).normalize('NFC') : undefined));
    hostCmd('host:close', (room) => (room.forceClose(Date.now()) ? { ok: true } : { error: '진행 중인 라운드가 없습니다.' }));
    hostCmd('host:decide', (room, { word, value }) => room.decide(String(word), value));
    hostCmd('host:merge', (room, { alias, canonical }) => room.merge(String(alias), String(canonical)));
    hostCmd('host:unmerge', (room, { alias }) => room.unmerge(String(alias)));
    hostCmd('host:reveal', (room) => {
      const r = room.reveal();
      if (!r.error) writeLog(room);
      return r;
    });
    hostCmd('host:reopen', (room) => room.reopen());
    hostCmd('host:finish', (room) => room.finish());
    hostCmd('host:pause', (room) => room.pause(Date.now()));
    hostCmd('host:unpause', (room) => room.resume(Date.now()));
    hostCmd('host:cancel', (room) => room.cancelRound());
    hostCmd('host:reset', (room) => room.resetGame());
    hostCmd('host:kick', (room, { id }) => {
      room.kick(id);
      for (const s of io.sockets.adapter.rooms.get(room.code) || []) {
        const sock = io.sockets.sockets.get(s);
        if (sock && sock.data.pid === id) {
          sock.emit('kicked');
          sock.leave(room.code);
          sock.data = {};
        }
      }
    });

    on('player:join', ({ code, name, token } = {}, ack) => {
      const room = rooms.get(String(code || '').trim().toUpperCase());
      if (!room) return reply(ack, { error: '없는 방 코드입니다.' });
      const r = room.join({ name, playerToken: token });
      if (r.error) return reply(ack, r);
      r.player.connected = true;
      socket.data = { role: 'player', code: room.code, pid: r.player.id };
      socket.join(room.code);
      reply(ack, { id: r.player.id, token: r.player.token, name: r.player.name, code: room.code, rejoined: r.rejoined });
      broadcast(room);
    });

    on('player:submit', ({ text } = {}, ack) => {
      const room = playerRoom();
      if (!room) return reply(ack, { error: '방에 들어와 있지 않습니다.' });
      const r = room.submit(socket.data.pid, text, Date.now());
      reply(ack, r);
      if (!r.error) broadcast(room);
    });

    on('player:remove', ({ word } = {}, ack) => {
      const room = playerRoom();
      if (!room) return reply(ack, { error: '방에 들어와 있지 않습니다.' });
      const r = room.removeWord(socket.data.pid, String(word), Date.now());
      reply(ack, r);
      if (!r.error) broadcast(room);
    });

    on('player:challenge', ({ word } = {}, ack) => {
      const room = playerRoom();
      if (!room) return reply(ack, { error: '방에 들어와 있지 않습니다.' });
      const r = room.challenge(socket.data.pid, String(word));
      reply(ack, r);
      if (!r.error) broadcast(room);
    });

    socket.on('disconnect', () => {
      const room = rooms.get(socket.data.code);
      if (!room || socket.data.role !== 'player') return;
      const p = room.players.get(socket.data.pid);
      // 같은 사람이 다른 탭/재접속으로 이미 붙어 있으면 연결 끊김으로 표시하지 않는다
      const still = [...(io.sockets.adapter.rooms.get(room.code) || [])].some((s) => io.sockets.sockets.get(s)?.data.pid === socket.data.pid);
      if (p && !still) {
        p.connected = false;
        broadcast(room);
      }
    });
  });

  // 오래 쓰지 않은 방 정리 (6시간)
  const gc = setInterval(() => {
    const cutoff = Date.now() - 6 * 3600 * 1000;
    for (const [code, room] of rooms) if ((room.touched || 0) < cutoff) rooms.delete(code);
  }, 600000);
  gc.unref();

  return {
    app,
    io,
    rooms,
    listen: () =>
      new Promise((resolve) =>
        server.listen(port, '0.0.0.0', () => {
          actualPort = server.address().port;
          resolve(actualPort);
        }),
      ),
    close: () =>
      new Promise((resolve) => {
        for (const t of timers.values()) clearTimeout(t);
        clearInterval(gc);
        io.close();
        server.close(() => resolve());
      }),
  };
}

module.exports = { createServer };

if (require.main === module) {
  const port = Number(process.env.PORT) || 3000;
  const dict = dictionary.load();
  const s = createServer({ port, dict });
  s.listen().then((p) => {
    console.log(`\n초성 게임 서버 실행 중 (사전 ${dict.size.toLocaleString()}단어)`);
    console.log(`  사회자 화면:   http://localhost:${p}/host`);
    for (const u of lanUrls(p)) console.log(`  참가 주소:     ${u}`);
    if (process.env.PUBLIC_URL) console.log(`  공개 주소:     ${process.env.PUBLIC_URL}`);
    console.log('');
  });
}
