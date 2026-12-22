#!/usr/bin/env python3
"""Relay server for "Крестики-нолики v2.0" — internet play without port forwarding.

Uses only the Python standard library. Works on any host that runs an HTTP service
(Render free web service, VPS, home computer with a tunnel, etc.).

API (all bodies are UTF-8 JSON, all responses have HTTP 200):
  GET  /health
  POST /api/create   {"nick": "..."}                      -> {"ok": true, "code": 48213, "token": "..."}
  POST /api/join     {"code": 48213, "nick": "..."}       -> {"ok": true, "token": "...", "hostNick": "..."}
  POST /api/auto     {"nick": "...", "elo": 1000}         -> {"ok": true, "matched": true, "code": ..., "token": "...", "host": false, "peerNick": "..."}
                                                             or {"ok": true, "matched": false} after ~20 s wait
  POST /api/send     {"code": 48213, "token": "...", "msg": "MOVE 3"} -> {"ok": true}
  GET  /api/poll?code=48213&token=...&wait=20             -> {"ok": true, "messages": [...], "closed": false}
  POST /api/leave    {"code": 48213, "token": "..."}      -> {"ok": true}

Messages delivered by /api/poll:
  {"type": "peer", "nick": "..."}   guest joined (host only)
  {"type": "msg", "msg": "..."}     game line from the opponent
  {"type": "closed"}                opponent left
"""

import json
import os
import random
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "8080"))
POLL_MAX_WAIT = 20.0
AUTO_MAX_WAIT = 20.0
ROOM_TTL = 15 * 60.0
TICKET_TTL = 120.0

LOCK = threading.RLock()
ROOMS = {}           # code -> Room
AUTO_TICKETS = []    # waiting auto-match tickets


class Member:
    def __init__(self, role, nick, elo=0):
        self.role = role
        self.nick = nick
        self.elo = elo
        self.token = secrets.token_hex(16)
        self.inbox = []
        self.closed = False
        self.cond = threading.Condition(LOCK)


class Room:
    def __init__(self, code, host_nick, auto=False):
        self.code = code
        self.auto = auto
        self.host = Member("host", host_nick)
        self.guest = None
        self.last_activity = time.time()

    def member(self, token):
        if token and token == self.host.token:
            return self.host
        if self.guest is not None and token and token == self.guest.token:
            return self.guest
        return None

    def other(self, member):
        return self.guest if member is self.host else self.host


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def new_code():
    for _ in range(300):
        code = random.randint(10000, 65535)
        if code not in ROOMS:
            return code
    return None


def safe_nick(value):
    text = "" if value is None else str(value)
    text = " ".join(text.split())
    if len(text) > 24:
        text = text[:24]
    return text if text else "Игрок"


def notify(member, message):
    member.inbox.append(message)
    member.cond.notify_all()


def api_create(body):
    nick = safe_nick(body.get("nick"))
    with LOCK:
        code = new_code()
        if code is None:
            return {"ok": False, "error": "Сервер переполнен, попробуйте позже"}
        room = Room(code, nick)
        ROOMS[code] = room
        return {"ok": True, "code": code, "token": room.host.token}


def api_join(body):
    nick = safe_nick(body.get("nick"))
    try:
        code = int(body.get("code"))
    except (TypeError, ValueError):
        return {"ok": False, "error": "Неверный код игры"}
    with LOCK:
        room = ROOMS.get(code)
        if room is None or room.host.closed:
            return {"ok": False, "error": "Игра с таким кодом не найдена"}
        if room.guest is not None:
            return {"ok": False, "error": "Игра уже заполнена"}
        room.guest = Member("guest", nick)
        room.last_activity = time.time()
        notify(room.host, {"type": "peer", "nick": nick})
        return {"ok": True, "token": room.guest.token, "hostNick": room.host.nick}


def api_auto(body):
    nick = safe_nick(body.get("nick"))
    try:
        elo = int(body.get("elo", 1000))
    except (TypeError, ValueError):
        elo = 1000

    with LOCK:
        best = None
        for t in AUTO_TICKETS:
            if t["done"]:
                continue
            if best is None or abs(t["elo"] - elo) < abs(best["elo"] - elo):
                best = t
        if best is not None:
            best["done"] = True
            try:
                AUTO_TICKETS.remove(best)
            except ValueError:
                pass
            code = new_code()
            if code is None:
                return {"ok": False, "error": "Сервер переполнен, попробуйте позже"}
            room = Room(code, best["nick"], auto=True)
            room.host.elo = best["elo"]
            room.guest = Member("guest", nick, elo)
            ROOMS[code] = room
            best["result"] = {
                "ok": True, "matched": True, "code": code,
                "token": room.host.token, "host": True, "peerNick": nick,
            }
            best["event"].set()
            return {
                "ok": True, "matched": True, "code": code,
                "token": room.guest.token, "host": False, "peerNick": best["nick"],
            }
        ticket = {
            "nick": nick, "elo": elo, "event": threading.Event(),
            "result": None, "done": False, "created": time.time(),
        }
        AUTO_TICKETS.append(ticket)

    # Wait for an opponent outside the lock (long poll).
    ticket["event"].wait(AUTO_MAX_WAIT)
    with LOCK:
        if ticket["result"] is not None:
            return ticket["result"]
        ticket["done"] = True
        try:
            AUTO_TICKETS.remove(ticket)
        except ValueError:
            pass
        return {"ok": True, "matched": False}


def api_send(body):
    token = body.get("token")
    msg = body.get("msg")
    if not isinstance(msg, str):
        return {"ok": False, "error": "Пустое сообщение"}
    msg = msg[:200]
    try:
        code = int(body.get("code"))
    except (TypeError, ValueError):
        return {"ok": False, "error": "Неверный код игры"}
    with LOCK:
        room = ROOMS.get(code)
        if room is None:
            return {"ok": False, "error": "Сессия не найдена"}
        member = room.member(token)
        if member is None:
            return {"ok": False, "error": "Сессия не найдена"}
        other = room.other(member)
        if other is None or other.closed:
            return {"ok": False, "error": "Соперник не подключён"}
        room.last_activity = time.time()
        notify(other, {"type": "msg", "msg": msg})
        return {"ok": True}


def api_poll(params):
    token = params.get("token")
    try:
        code = int(params.get("code"))
    except (TypeError, ValueError):
        return {"ok": False, "error": "Неверный код игры"}
    try:
        wait = float(params.get("wait", "20"))
    except (TypeError, ValueError):
        wait = 20.0
    if wait < 0:
        wait = 0.0
    if wait > POLL_MAX_WAIT:
        wait = POLL_MAX_WAIT

    with LOCK:
        deadline = time.time() + wait
        while True:
            room = ROOMS.get(code)
            if room is None:
                return {"ok": False, "error": "Сессия завершена"}
            member = room.member(token)
            if member is None:
                return {"ok": False, "error": "Сессия не найдена"}
            if member.inbox:
                messages = member.inbox[:]
                del member.inbox[:]
                room.last_activity = time.time()
                return {"ok": True, "messages": messages, "closed": bool(member.closed)}
            if member.closed:
                return {"ok": True, "messages": [], "closed": True}
            remaining = deadline - time.time()
            if remaining <= 0:
                room.last_activity = time.time()
                return {"ok": True, "messages": [], "closed": False}
            member.cond.wait(min(remaining, 1.0))


def api_leave(body):
    token = body.get("token")
    try:
        code = int(body.get("code"))
    except (TypeError, ValueError):
        return {"ok": True}
    with LOCK:
        room = ROOMS.get(code)
        if room is None:
            return {"ok": True}
        member = room.member(token)
        if member is None:
            return {"ok": True}
        member.closed = True
        member.cond.notify_all()
        other = room.other(member)
        if other is not None:
            notify(other, {"type": "closed"})
        if room.host.closed and (room.guest is None or room.guest.closed):
            ROOMS.pop(code, None)
        return {"ok": True}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "KrestikiRelay/1.0"

    def log_message(self, fmt, *args):
        pass

    def send_json(self, obj, code=200):
        data = dump(obj)
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def read_body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > 65536:
            length = 65536
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        try:
            path = self.path
            params = {}
            if "?" in path:
                path, query = path.split("?", 1)
                for pair in query.split("&"):
                    if "=" in pair:
                        k, v = pair.split("=", 1)
                        params[k] = v
            if path == "/" or path == "/health":
                with LOCK:
                    rooms = len(ROOMS)
                self.send_json({"ok": True, "service": "krestiki-relay", "rooms": rooms})
                return
            if path == "/api/poll":
                self.send_json(api_poll(params))
                return
            self.send_json({"ok": False, "error": "Неизвестный запрос"}, 404)
        except Exception as exc:  # keep the server alive on any bug
            try:
                self.send_json({"ok": False, "error": "Ошибка сервера: " + str(exc)})
            except Exception:
                pass

    def do_POST(self):
        try:
            path = self.path.split("?", 1)[0]
            body = self.read_body()
            if path == "/api/create":
                self.send_json(api_create(body))
            elif path == "/api/join":
                self.send_json(api_join(body))
            elif path == "/api/auto":
                self.send_json(api_auto(body))
            elif path == "/api/send":
                self.send_json(api_send(body))
            elif path == "/api/leave":
                self.send_json(api_leave(body))
            else:
                self.send_json({"ok": False, "error": "Неизвестный запрос"}, 404)
        except Exception as exc:
            try:
                self.send_json({"ok": False, "error": "Ошибка сервера: " + str(exc)})
            except Exception:
                pass


def cleanup_loop():
    while True:
        time.sleep(30)
        now = time.time()
        with LOCK:
            stale = [c for c, r in ROOMS.items() if now - r.last_activity > ROOM_TTL]
            for c in stale:
                ROOMS.pop(c, None)
            for t in list(AUTO_TICKETS):
                if not t["done"] and now - t["created"] > TICKET_TTL:
                    t["done"] = True
                    try:
                        AUTO_TICKETS.remove(t)
                    except ValueError:
                        pass


def main():
    threading.Thread(target=cleanup_loop, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    print("Krestiki relay listening on port %d" % PORT, flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
