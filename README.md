# PIXEL TANKS 🎮

A multiplayer tank battle that runs entirely in the terminal. One person hosts,
friends on the same Wi-Fi/LAN join with the host's IP. No dependencies —
just Python 3 (preinstalled on macOS/Linux).

```
################################################################
#  ▶                                                           #
#   ##            ####                  ####            ##     #
#            ##       ####          ####       ##              #
#      ####              #  •       #              ####        #
#                                                   ◀          #
################################################################
 you ♥♥♥ 2   friend ♥♥· 1
```

## Host a game (you)

```
python3 tanks.py host --name YourName
```

It prints the exact command your friends need, e.g.
`python3 tanks.py join 192.168.1.23` — it's also shown in the top bar while
you play.

## Join a game (friends — no file needed!)

Friends don't need `tanks.py` or anything installed. The host prints a
one-line command like this — just send it to them in chat and they paste it
in their terminal:

```
python3 -c "$(curl -s http://192.168.1.23:35556)"
```

It downloads the game straight from your machine, asks for their tank name,
and drops them into your arena automatically.

If a friend does have the file, the classic way also works:

```
python3 tanks.py join HOST_IP --name FriendName
```

## Controls

| Key | Action |
|---|---|
| Arrow keys | turn & move — **hold to drive** (arrows don't trigger the macOS accent popup) |
| W A S D | same, but tap repeatedly (holding letters opens the macOS accent popup) |
| SPACE | fire |
| Q | quit |

## Rules

- Every tank has **3 HP** (the hearts in the bottom bar).
- Each kill = **+1 score**. Destroyed tanks respawn after 3 seconds.
- Up to 6 players.

## Spells ✨

Spells appear at random spots every few seconds (up to 4 on the map).
Drive over one to grab it:

| Glyph | Spell | Effect |
|---|---|---|
| ↯ | Speed | drive 2× faster for 8s |
| ✚ | Heal | +1 heart |
| ◈ | Shield | immune to bullets for 8s (your tank glows) |
| ✹ | Rapid fire | shoot 3× faster for 8s |
| Ξ | Triple shot | SPACE fires 3 bullets side by side for 8s |

Active spells show as icons next to your hearts in the bottom bar.

## Notes

- Terminal window must be at least **66 x 21** characters.
- Ports **35555** (game) and **35556** (join-command download) must be
  reachable — macOS may ask "allow incoming connections?" the first time you
  host; click Allow.
- Windows friends need `pip install windows-curses` first.
- Dedicated server with no UI: `python3 tanks.py serve`
