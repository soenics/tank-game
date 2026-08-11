#!/usr/bin/env python3
"""
PIXEL TANKS — LAN multiplayer terminal tank battle.

  Host a game (server + you play):   python3 tanks.py host --name You
  Friend joins from LAN (no file needed — the host shows this command):
      python3 -c "$(curl -s http://<HOST_IP>:35556)"
  Or with the file:                  python3 tanks.py join <HOST_IP> --name Friend
  Dedicated server only (no UI):     python3 tanks.py serve

Controls: arrow keys / WASD to turn & move (hold an ARROW key to drive —
arrows don't trigger the macOS accent popup), SPACE to fire, Q to quit.
3 HP per tank, +1 score per kill, respawn after 3 seconds.
"""

import argparse
import json
import locale
import random
import socket
import sys
import threading
import time

PORT = 35555
AUTO_JOIN = None  # rewritten automatically when this file is downloaded from a host
TICK = 1.0 / 30          # server ticks per second
MOVE_CD = 0.16           # seconds between tank steps (caps hold-key speed)
FIRE_CD = 0.45           # seconds between shots
RESPAWN = 3.0            # seconds until respawn
MAX_HP = 3
SPELL_DUR = 8.0          # seconds a timed spell lasts
SPELL_EVERY = 6.0        # seconds between spell spawns
MAX_SPELLS = 4           # max spells on the map at once
SPELL_KINDS = "SHPRT"    # Speed, Heal, Protect(shield), Rapid fire, Triple shot

RAW_MAP = [
    "################################################################",
    "#                                                              #",
    "#   ##            ####                  ####            ##     #",
    "#   ##                                                  ##     #",
    "#            ##                                ##              #",
    "#            ##       ####          ####       ##              #",
    "#                        #          #                          #",
    "#      ####              #          #              ####        #",
    "#                                                              #",
    "#                                                              #",
    "#      ####              #          #              ####        #",
    "#                        #          #                          #",
    "#            ##       ####          ####       ##              #",
    "#            ##                                ##              #",
    "#   ##                                                  ##     #",
    "#   ##            ####                  ####            ##     #",
    "#                                                              #",
    "################################################################",
]
W = max(len(r) for r in RAW_MAP)
H = len(RAW_MAP)
MAP = [row.ljust(W) for row in RAW_MAP]

DIRS = {"u": (0, -1), "d": (0, 1), "l": (-1, 0), "r": (1, 0)}
SPAWNS = [(2, 1), (W - 3, 1), (2, H - 2), (W - 3, H - 2), (W // 2, 1), (W // 2, H - 2)]


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def join_hint(ip, game_port):
    return f'python3 -c "$(curl -s http://{ip}:{game_port + 1})"'


def serve_script(game_port):
    """Serve this very file over HTTP so friends can join with one command,
    with AUTO_JOIN pointing back at this host."""
    import http.server

    try:
        with open(__file__, encoding="utf-8") as fh:
            src = fh.read()
    except (OSError, NameError):
        return

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            ip = self.connection.getsockname()[0]
            body = src.replace(
                "AUTO_JOIN = None",
                f'AUTO_JOIN = ("{ip}", {game_port})', 1).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/x-python; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    try:
        httpd = http.server.ThreadingHTTPServer(("0.0.0.0", game_port + 1), Handler)
    except OSError:
        return
    threading.Thread(target=httpd.serve_forever, daemon=True).start()


# ----------------------------------------------------------------- server ---

class Game:
    def __init__(self):
        self.lock = threading.Lock()
        self.tanks = {}      # pid -> tank dict
        self.bullets = []    # {"x","y","dx","dy","o"}
        self.spells = []     # {"x","y","k"}
        self.next_spell = 0.0
        self.cmds = []       # (pid, key)
        self.next_id = 1

    def wall(self, x, y):
        return x < 0 or y < 0 or x >= W or y >= H or MAP[y][x] == "#"

    def tank_at(self, x, y, skip=None):
        for t in self.tanks.values():
            if t["a"] and t["id"] != skip and t["x"] == x and t["y"] == y:
                return t
        return None

    def free_spawn(self):
        options = [p for p in SPAWNS if not self.tank_at(*p)]
        return random.choice(options or SPAWNS)

    def add_tank(self, name):
        with self.lock:
            pid = self.next_id
            self.next_id += 1
            x, y = self.free_spawn()
            self.tanks[pid] = {
                "id": pid, "n": name[:10], "x": x, "y": y, "d": "r",
                "hp": MAX_HP, "s": 0, "a": True, "mv": 0.0, "ft": 0.0,
                "du": 0.0, "spd": 0.0, "shd": 0.0, "rpd": 0.0, "tri": 0.0,
            }
            return pid

    def remove_tank(self, pid):
        with self.lock:
            self.tanks.pop(pid, None)
            self.bullets = [b for b in self.bullets if b["o"] != pid]

    def enqueue(self, pid, key):
        with self.lock:
            self.cmds.append((pid, key))

    def apply_spell(self, tank, kind, now):
        if kind == "H":
            tank["hp"] = min(MAX_HP, tank["hp"] + 1)
        elif kind == "S":
            tank["spd"] = now + SPELL_DUR
        elif kind == "P":
            tank["shd"] = now + SPELL_DUR
        elif kind == "R":
            tank["rpd"] = now + SPELL_DUR
        elif kind == "T":
            tank["tri"] = now + SPELL_DUR

    def pickup(self, tank, now):
        for sp in self.spells:
            if sp["x"] == tank["x"] and sp["y"] == tank["y"]:
                self.apply_spell(tank, sp["k"], now)
                self.spells.remove(sp)
                return

    def damage(self, tank, owner, now):
        if now < tank["shd"]:
            return                    # shielded — no damage
        tank["hp"] -= 1
        if tank["hp"] <= 0:
            tank["a"] = False
            tank["du"] = now + RESPAWN
            shooter = self.tanks.get(owner)
            if shooter and owner != tank["id"]:
                shooter["s"] += 1

    def handle_cmd(self, pid, key, now):
        t = self.tanks.get(pid)
        if not t or not t["a"]:
            return
        if key in DIRS:
            move_cd = MOVE_CD / 2 if now < t["spd"] else MOVE_CD
            if now - t["mv"] < move_cd:
                return
            if t["d"] != key:
                t["d"] = key          # first press turns, next presses move
                t["mv"] = now
                return
            dx, dy = DIRS[key]
            nx, ny = t["x"] + dx, t["y"] + dy
            if not self.wall(nx, ny) and not self.tank_at(nx, ny, skip=pid):
                t["mv"] = now
                t["x"], t["y"] = nx, ny
                self.pickup(t, now)
        elif key == "f":
            fire_cd = FIRE_CD / 3 if now < t["rpd"] else FIRE_CD
            if now - t["ft"] < fire_cd:
                return
            t["ft"] = now
            dx, dy = DIRS[t["d"]]
            offsets = [(0, 0)]
            if now < t["tri"]:                  # triple shot: 3-wide volley
                offsets += [(dy, dx), (-dy, -dx)]
            for ox, oy in offsets:
                bx, by = t["x"] + dx + ox, t["y"] + dy + oy
                if self.wall(bx, by):
                    continue
                victim = self.tank_at(bx, by, skip=pid)
                if victim:
                    self.damage(victim, pid, now)
                    continue
                self.bullets.append(
                    {"x": bx, "y": by, "dx": dx, "dy": dy, "o": pid})

    def tick(self, now):
        with self.lock:
            cmds, self.cmds = self.cmds, []
            for pid, key in cmds:
                self.handle_cmd(pid, key, now)

            if now >= self.next_spell and len(self.spells) < MAX_SPELLS:
                self.next_spell = now + SPELL_EVERY
                for _ in range(50):
                    x = random.randrange(1, W - 1)
                    y = random.randrange(1, H - 1)
                    if (not self.wall(x, y) and not self.tank_at(x, y)
                            and not any(s["x"] == x and s["y"] == y
                                        for s in self.spells)):
                        self.spells.append(
                            {"x": x, "y": y, "k": random.choice(SPELL_KINDS)})
                        break

            alive = []
            for b in self.bullets:
                b["x"] += b["dx"]
                b["y"] += b["dy"]
                if self.wall(b["x"], b["y"]):
                    continue
                victim = self.tank_at(b["x"], b["y"], skip=b["o"])
                if victim:
                    self.damage(victim, b["o"], now)
                    continue
                alive.append(b)
            self.bullets = alive

            for t in self.tanks.values():
                if not t["a"] and now >= t["du"]:
                    t["x"], t["y"] = self.free_spawn()
                    t["hp"] = MAX_HP
                    t["a"] = True

            def fx(t):
                return ("S" if now < t["spd"] else "") + \
                       ("P" if now < t["shd"] else "") + \
                       ("R" if now < t["rpd"] else "") + \
                       ("T" if now < t["tri"] else "")

            return json.dumps({
                "t": "state",
                "tanks": [dict({k: t[k] for k in
                                ("id", "n", "x", "y", "d", "hp", "s", "a")},
                               fx=fx(t))
                          for t in self.tanks.values()],
                "bullets": [[b["x"], b["y"]] for b in self.bullets],
                "spells": [[s["x"], s["y"], s["k"]] for s in self.spells],
            })


def serve(port, ready=None, quiet=False):
    game = Game()
    clients = {}             # pid -> socket
    clients_lock = threading.Lock()

    def client_thread(conn, addr):
        pid = None
        try:
            conn.settimeout(30)
            f = conn.makefile("r", encoding="utf-8")
            hello = json.loads(f.readline())
            name = str(hello.get("name", "tank"))
            pid = game.add_tank(name)
            conn.sendall((json.dumps(
                {"t": "welcome", "id": pid, "map": MAP}) + "\n").encode())
            with clients_lock:
                clients[pid] = conn
            if not quiet:
                print(f"[+] {name} joined from {addr[0]} (player {pid})")
            conn.settimeout(None)
            for line in f:
                line = line.strip()
                if not line:
                    continue
                msg = json.loads(line)
                if msg.get("t") == "in":
                    game.enqueue(pid, msg.get("k"))
        except (OSError, ValueError):
            pass
        finally:
            if pid is not None:
                with clients_lock:
                    clients.pop(pid, None)
                game.remove_tank(pid)
                if not quiet:
                    print(f"[-] player {pid} left")
            try:
                conn.close()
            except OSError:
                pass

    def accept_loop(srv):
        while True:
            try:
                conn, addr = srv.accept()
            except OSError:
                return
            threading.Thread(target=client_thread, args=(conn, addr),
                             daemon=True).start()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", port))
    srv.listen(8)
    threading.Thread(target=accept_loop, args=(srv,), daemon=True).start()
    serve_script(port)
    if not quiet:
        print(f"PIXEL TANKS server on port {port}")
        print(f"Friends on your network join with (nothing to install/copy):\n"
              f"    {join_hint(lan_ip(), port)}")
    if ready:
        ready.set()

    while True:
        start = time.time()
        payload = (game.tick(start) + "\n").encode()
        with clients_lock:
            dead = []
            for pid, conn in clients.items():
                try:
                    conn.sendall(payload)
                except OSError:
                    dead.append(pid)
            for pid in dead:
                conn = clients.pop(pid, None)
                if conn:
                    try:
                        conn.close()
                    except OSError:
                        pass
        time.sleep(max(0.0, TICK - (time.time() - start)))


# ----------------------------------------------------------------- client ---

GLYPH = {"u": "▲", "d": "▼", "l": "◀", "r": "▶"}
SPELL_GLYPH = {"S": "↯", "H": "✚", "P": "◈", "R": "✹", "T": "Ξ"}


def run_client(host, port, name, hud_note=""):
    import curses

    sock = socket.create_connection((host, port), timeout=5)
    sock.sendall((json.dumps({"t": "join", "name": name}) + "\n").encode())
    f = sock.makefile("r", encoding="utf-8")
    welcome = json.loads(f.readline())
    my_id = welcome["id"]
    arena = welcome["map"]
    sock.settimeout(None)

    latest = {"state": {"tanks": [], "bullets": []}, "gone": False}
    lock = threading.Lock()

    def reader():
        try:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                msg = json.loads(line)
                if msg.get("t") == "state":
                    with lock:
                        latest["state"] = msg
        except (OSError, ValueError):
            pass
        latest["gone"] = True

    threading.Thread(target=reader, daemon=True).start()

    KEYMAP = {
        curses.KEY_UP: "u", ord("w"): "u", ord("W"): "u",
        curses.KEY_DOWN: "d", ord("s"): "d", ord("S"): "d",
        curses.KEY_LEFT: "l", ord("a"): "l", ord("A"): "l",
        curses.KEY_RIGHT: "r", ord("d"): "r", ord("D"): "r",
        ord(" "): "f",
    }

    def send(key):
        try:
            sock.sendall((json.dumps({"t": "in", "k": key}) + "\n").encode())
        except OSError:
            latest["gone"] = True

    def ui(scr):
        curses.curs_set(0)
        scr.nodelay(True)
        has_color = curses.has_colors()
        if has_color:
            curses.start_color()
            curses.use_default_colors()
            for i, c in enumerate([curses.COLOR_YELLOW, curses.COLOR_CYAN,
                                   curses.COLOR_GREEN, curses.COLOR_MAGENTA,
                                   curses.COLOR_RED, curses.COLOR_BLUE], 1):
                curses.init_pair(i, c, -1)

        def color(pid, bold=False):
            attr = curses.color_pair((pid - 1) % 6 + 1) if has_color else 0
            return attr | (curses.A_BOLD if bold else 0)

        def put(y, x, s, attr=0):
            try:
                scr.addstr(y, x, s, attr)
            except curses.error:
                pass

        while True:
            ch = scr.getch()
            while ch != -1:
                if ch in (ord("q"), ord("Q")):
                    return
                key = KEYMAP.get(ch)
                if key:
                    send(key)
                ch = scr.getch()

            with lock:
                state = latest["state"]
            gone = latest["gone"]

            scr.erase()
            maxy, maxx = scr.getmaxyx()
            if maxy < H + 3 or maxx < W + 2:
                put(0, 0, f"Terminal too small — need at least {W + 2}x{H + 3}.")
                put(1, 0, "Enlarge the window. Q quits.")
                scr.refresh()
                time.sleep(0.05)
                continue

            title = " PIXEL TANKS "
            put(0, 0, title, curses.A_BOLD | curses.A_REVERSE)
            put(0, len(title) + 1, hud_note, curses.A_DIM)

            top = 1
            for y, row in enumerate(arena):
                put(top + y, 0, row, curses.A_DIM)

            for sx, sy, sk in state.get("spells", []):
                put(top + sy, sx, SPELL_GLYPH.get(sk, "?"),
                    curses.A_BOLD | curses.A_BLINK)

            for bx, by in state.get("bullets", []):
                put(top + by, bx, "•", curses.A_BOLD)

            me = None
            for t in state.get("tanks", []):
                if t["id"] == my_id:
                    me = t
                if t["a"]:
                    attr = color(t["id"], bold=True)
                    if "P" in t.get("fx", ""):
                        attr |= curses.A_REVERSE   # shielded tanks glow
                    put(top + t["y"], t["x"], GLYPH[t["d"]], attr)

            hud_y = top + H
            ranked = sorted(state.get("tanks", []),
                            key=lambda t: -t["s"])
            x = 0
            for t in ranked:
                tag = "you" if t["id"] == my_id else t["n"]
                hearts = "♥" * t["hp"] + "·" * (MAX_HP - t["hp"])
                icons = "".join(SPELL_GLYPH[c] for c in t.get("fx", ""))
                text = f" {tag} {hearts}{icons} {t['s']} "
                put(hud_y, x, text, color(t["id"], bold=(t["id"] == my_id)))
                x += len(text) + 1
            put(hud_y + 1, 0,
                "arrows/WASD move·SPC fire·Q quit  ↯spd ✚hp ◈shld ✹fast Ξ3shot",
                curses.A_DIM)

            if me and not me["a"]:
                msg = "  DESTROYED — respawning...  "
                put(top + H // 2, (W - len(msg)) // 2, msg,
                    curses.A_BOLD | curses.A_REVERSE)
            if gone:
                msg = "  Lost connection to host. Q to quit.  "
                put(top + H // 2, (W - len(msg)) // 2, msg,
                    curses.A_BOLD | curses.A_REVERSE)

            scr.refresh()
            time.sleep(1 / 30)

    try:
        curses.wrapper(ui)
    finally:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass


# ------------------------------------------------------------------- main ---

def main():
    locale.setlocale(locale.LC_ALL, "")
    ap = argparse.ArgumentParser(description="PIXEL TANKS — LAN terminal tank battle")
    sub = ap.add_subparsers(dest="mode")

    p_host = sub.add_parser("host", help="start server and play")
    p_host.add_argument("--port", type=int, default=PORT)
    p_host.add_argument("--name", default="host")

    p_join = sub.add_parser("join", help="join a game on your network")
    p_join.add_argument("host_ip")
    p_join.add_argument("--port", type=int, default=PORT)
    p_join.add_argument("--name", default="tank")

    p_srv = sub.add_parser("serve", help="dedicated server, no UI")
    p_srv.add_argument("--port", type=int, default=PORT)

    args = ap.parse_args()

    if args.mode is None:
        if AUTO_JOIN:
            host_ip, port = AUTO_JOIN
            name = ""
            while not name.strip():
                name = input("Your tank name: ")
            try:
                run_client(host_ip, port, name.strip())
            except (ConnectionRefusedError, socket.timeout, OSError):
                sys.exit(f"could not reach {host_ip}:{port} — is the host "
                         "still running and on the same network?")
            return
        ap.print_help()
        return

    if args.mode == "serve":
        try:
            serve(args.port)
        except KeyboardInterrupt:
            print("\nserver stopped")
    elif args.mode == "host":
        ready = threading.Event()
        threading.Thread(target=serve, args=(args.port, ready, True),
                         daemon=True).start()
        if not ready.wait(5):
            sys.exit("could not start server (port in use?)")
        note = f"friends join: {join_hint(lan_ip(), args.port)}"
        print(note)
        time.sleep(0.3)
        run_client("127.0.0.1", args.port, args.name, hud_note=note)
        print(f"Game over. {note}")
    elif args.mode == "join":
        try:
            run_client(args.host_ip, args.port, args.name)
        except (ConnectionRefusedError, socket.timeout):
            sys.exit(f"could not reach {args.host_ip}:{args.port} — "
                     "is the host running, same network, firewall open?")


if __name__ == "__main__":
    main()
