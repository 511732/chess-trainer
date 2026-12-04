"""
Chess Trainer robot, Stage 1.
Fetches every chess.com game for one player, analyzes each move with Stockfish,
and writes a summary that the dashboard (docs/index.html) displays.
"""
import io
import json
import math
import os
import re
import shutil
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

import chess
import chess.engine
import chess.pgn
import requests

# ---- Settings ---------------------------------------------------------------
USERNAME = "Vijayadhanushu"
CONTACT = "github.com/511732/chess-trainer"
DEPTH = 14                                  # Stockfish search depth per position
INACCURACY, MISTAKE, BLUNDER = 5, 10, 20    # drop in win chance, in percentage points
WINNING, LOSING = 80, 20                    # win chance that counts as clearly winning / losing
MAX_MINUTES = float(os.environ.get("MAX_MINUTES") or 150)

API = "https://api.chess.com/pub"
ROOT = Path(__file__).resolve().parent.parent
GAMES_DIR = ROOT / "data" / "games"
STATE_FILE = ROOT / "data" / "state.json"
SUMMARY_FILE = ROOT / "docs" / "summary.json"
USER = USERNAME.lower()
HEADERS = {"User-Agent": f"personal-chess-trainer/1.0 (username: {USERNAME}; contact: {CONTACT})"}
DRAWS = {"agreed", "repetition", "stalemate", "insufficient", "50move", "timevsinsufficient"}
PIECE_VALUES = {chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9}


# ---- Small helpers ----------------------------------------------------------
def get_json(url):
    for attempt in range(5):
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
        except requests.RequestException:
            time.sleep(5 * (attempt + 1))
            continue
        if r.status_code == 200:
            return r.json()
        if r.status_code == 404:
            return None
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"chess.com did not respond for {url}")


def read_json(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, separators=(",", ":")))


def mean(values, digits=1):
    vals = [v for v in values if v is not None]
    return round(sum(vals) / len(vals), digits) if vals else None


def rate(hits, total):
    return round(100 * hits / total, 1) if total else None


# ---- Chess math -------------------------------------------------------------
def win_chance(cp):
    """Lichess formula: engine centipawns -> win chance (0-100) for White."""
    cp = max(-1000, min(1000, cp))
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


def move_accuracy(drop):
    """Lichess formula: drop in win chance -> accuracy of that move (0-100)."""
    if drop <= 0:
        return 100.0
    raw = 103.1668100711649 * math.exp(-0.04354415386753951 * drop) - 3.166924740191411
    return max(0.0, min(100.0, raw + 1))


def phase_of(board, ply):
    material, pieces = 0, [0, 0]
    for piece_type, value in PIECE_VALUES.items():
        for idx, color in enumerate((chess.WHITE, chess.BLACK)):
            count = len(board.pieces(piece_type, color))
            material += count * value
            pieces[idx] += count
    queens = len(board.pieces(chess.QUEEN, chess.WHITE)) + len(board.pieces(chess.QUEEN, chess.BLACK))
    if material <= 13 or (queens == 0 and max(pieces) <= 2):
        return "e"
    return "o" if ply < 24 else "m"


def game_accuracy(wins, side):
    """Lichess-style game accuracy: volatility-weighted mean plus harmonic mean."""
    n = len(wins) - 1
    if n < side + 1:
        return None
    size = max(2, min(8, n // 10))
    weights = []
    for i in range(n):
        lo = max(0, min(i - size // 2, len(wins) - size))
        weights.append(max(0.5, min(12.0, statistics.pstdev(wins[lo:lo + size]))))
    accs, ws = [], []
    for i in range(side, n, 2):
        before = wins[i] if side == 0 else 100 - wins[i]
        after = wins[i + 1] if side == 0 else 100 - wins[i + 1]
        accs.append(move_accuracy(before - after))
        ws.append(weights[i])
    weighted = sum(a * w for a, w in zip(accs, ws)) / sum(ws)
    harmonic = len(accs) / sum(1 / max(a, 1.0) for a in accs)
    return round((weighted + harmonic) / 2, 1)


def opening_names(g):
    url = g.get("eco") or ""
    seg = url.rstrip("/").split("/")[-1] if "/openings/" in url else ""
    name = re.split(r"-\d", seg)[0].replace("-", " ").strip() if seg else ""
    if not name:
        return "Unknown", "Unknown"
    m = re.match(r"^(.*?\b(?:Defense|Opening|Game|Gambit|Attack|System))\b", name)
    return (m.group(1) if m else " ".join(name.split()[:3])), name


# ---- Engine analysis --------------------------------------------------------
def evaluate(engine, board):
    if board.is_checkmate():
        return (0.0 if board.turn == chess.WHITE else 100.0), None
    if board.is_stalemate() or board.is_insufficient_material():
        return 50.0, None
    info = engine.analyse(board, chess.engine.Limit(depth=DEPTH, time=1.0))
    cp = info["score"].white().score(mate_score=100000)
    pv = info.get("pv") or []
    return win_chance(cp), (pv[0].uci() if pv else None)


def analyze_game(engine, g):
    game = chess.pgn.read_game(io.StringIO(g.get("pgn", "")))
    if game is None:
        return None
    board = game.board()
    if board.fen() != chess.STARTING_FEN:
        return None
    nodes = list(game.mainline())
    if not nodes:
        return None
    wins, best, clocks, moves, phases = [], [], [], [], []
    w, b = evaluate(engine, board)
    wins.append(w)
    best.append(b)
    for ply, node in enumerate(nodes):
        phases.append(phase_of(board, ply))
        moves.append(node.move.uci())
        board.push(node.move)
        clk = node.clock()
        clocks.append(None if clk is None else round(clk, 1))
        w, b = evaluate(engine, board)
        wins.append(w)
        best.append(b)
    return wins, best, clocks, moves, phases


def build_record(g, me, wins, best, clocks, moves, phases):
    n = len(moves)
    mine = 0 if me == "white" else 1
    theirs = 1 - mine
    opp = "black" if me == "white" else "white"

    def pov(w, side):
        return w if side == 0 else 100 - w

    move_acc = []
    cls = [[0, 0, 0], [0, 0, 0]]
    phase_moves = {"o": ([], []), "m": ([], []), "e": ([], [])}
    win_turns, lose_turns = [0, 0], [0, 0]
    for i in range(n):
        side = i % 2
        before, after = pov(wins[i], side), pov(wins[i + 1], side)
        drop = before - after
        acc = move_accuracy(drop)
        move_acc.append(acc)
        if drop >= BLUNDER:
            cls[side][2] += 1
        elif drop >= MISTAKE:
            cls[side][1] += 1
        elif drop >= INACCURACY:
            cls[side][0] += 1
        phase_moves[phases[i]][side].append(acc)
        if before >= WINNING:
            win_turns[side] += 1
        if before <= LOSING:
            lose_turns[side] += 1

    tc = g.get("time_control", "")
    tt, tt_acc = None, None
    if tc and "/" not in tc:
        base = float(tc.split("+")[0])
        limit = max(0.1 * base, 5)
        flags, pressured = [False, False], []
        for i, clk in enumerate(clocks):
            if clk is not None and clk < limit:
                flags[i % 2] = True
                if i % 2 == mine:
                    pressured.append(move_acc[i])
        tt = [flags[mine], flags[theirs]]
        tt_acc = mean(pressured)

    my_code = g[me].get("result", "")
    if my_code == "win":
        res, how = 1, g[opp].get("result", "")
    elif my_code in DRAWS:
        res, how = 0.5, my_code
    else:
        res, how = 0, my_code

    family, name = opening_names(g)
    return {
        "url": g.get("url"), "end": g.get("end_time", 0), "tc": g.get("time_class", ""),
        "tcs": tc, "color": "w" if me == "white" else "b", "res": res, "how": how,
        "me": g[me].get("rating"), "opp": g[opp].get("rating"), "oppName": g[opp].get("username", ""),
        "fam": family, "open": name,
        "acc": [game_accuracy(wins, mine), game_accuracy(wins, theirs)],
        "ph": {k: [mean(v[mine]), mean(v[theirs])] for k, v in phase_moves.items()},
        "cls": [cls[mine], cls[theirs]],
        "wt": [win_turns[mine], win_turns[theirs]],
        "lt": [lose_turns[mine], lose_turns[theirs]],
        "tt": tt, "ttAcc": tt_acc,
        "oe": round(pov(wins[min(24, n)], mine), 1),
        "cc": g.get("accuracies"),
        "n": n,
        "w": [round(x, 1) for x in wins],
        "c": clocks,
        "mv": " ".join(moves),
        "bm": " ".join(b or "-" for b in best),
        "phs": "".join(phases),
    }


def process(engine, g):
    white = g.get("white", {}).get("username", "").lower()
    black = g.get("black", {}).get("username", "").lower()
    me = "white" if white == USER else "black" if black == USER else None
    if me is None:
        return None
    analysis = analyze_game(engine, g)
    return build_record(g, me, *analysis) if analysis else None


# ---- Summary for the dashboard ----------------------------------------------
def load_games():
    games = []
    for path in sorted(GAMES_DIR.glob("*.json")):
        games.extend(r for r in read_json(path, {}).values() if not r.get("skip"))
    games.sort(key=lambda r: r["end"])
    return games


def categories(gs):
    if not gs:
        return None
    n = len(gs)
    o = [g for g in gs if g["ph"]["o"][0] is not None]
    e = [g for g in gs if g["ph"]["e"][0] is not None]
    wm = [g for g in gs if g["wt"][0] >= 2]
    wo = [g for g in gs if g["wt"][1] >= 2]
    lm = [g for g in gs if g["lt"][0] >= 2]
    lo = [g for g in gs if g["lt"][1] >= 2]
    t = [g for g in gs if g["tt"]]
    return {
        "accuracy": {"me": mean(g["acc"][0] for g in gs), "opp": mean(g["acc"][1] for g in gs), "n": n},
        "opening": {"me": mean(g["ph"]["o"][0] for g in o), "opp": mean(g["ph"]["o"][1] for g in o), "n": len(o)},
        "tactics": {"me": round(sum(g["cls"][0][1] + g["cls"][0][2] for g in gs) / n, 2),
                    "opp": round(sum(g["cls"][1][1] + g["cls"][1][2] for g in gs) / n, 2), "n": n},
        "endgame": {"me": mean(g["ph"]["e"][0] for g in e), "opp": mean(g["ph"]["e"][1] for g in e), "n": len(e)},
        "conversion": {"me": rate(sum(g["res"] == 1 for g in wm), len(wm)),
                       "opp": rate(sum(g["res"] == 0 for g in wo), len(wo)), "n": len(wm)},
        "resourcefulness": {"me": rate(sum(g["res"] >= 0.5 for g in lm), len(lm)),
                            "opp": rate(sum(g["res"] <= 0.5 for g in lo), len(lo)), "n": len(lm)},
        "time": {"me": rate(sum(g["tt"][0] for g in t), len(t)),
                 "opp": rate(sum(g["tt"][1] for g in t), len(t)), "n": len(t)},
    }


def monthly(gs):
    months = {}
    for g in gs:
        key = datetime.fromtimestamp(g["end"], timezone.utc).strftime("%Y-%m")
        months.setdefault(key, []).append(g)
    return [{"m": k, "n": len(l), "score": rate(sum(g["res"] for g in l), len(l)),
             "acc": mean(g["acc"][0] for g in l), "oacc": mean(g["acc"][1] for g in l)}
            for k, l in sorted(months.items())]


def openings(gs):
    groups = {}
    for g in gs:
        groups.setdefault((g["color"], g["fam"]), []).append(g)
    rows = [{"color": color, "name": fam, "n": len(lst),
             "score": rate(sum(g["res"] for g in lst), len(lst)),
             "after": mean(g["oe"] for g in lst)}
            for (color, fam), lst in groups.items() if len(lst) >= 3]
    rows.sort(key=lambda r: -r["n"])
    out = []
    for color in ("w", "b"):
        out += [r for r in rows if r["color"] == color][:8]
    return out


def class_summary(gs, tc):
    recent, previous = gs[-50:], gs[-100:-50]
    pts = [[g["end"], g["me"]] for g in gs if g["me"]]
    step = max(1, len(pts) // 300)
    rating = [] if tc == "all" or not pts else pts[::step] + [pts[-1]]
    return {
        "n": len(gs),
        "wdl": [sum(g["res"] == 1 for g in gs), sum(g["res"] == 0.5 for g in gs), sum(g["res"] == 0 for g in gs)],
        "rating": rating,
        "cats": {"recent": categories(recent),
                 "previous": categories(previous) if len(previous) >= 20 else None,
                 "all": categories(gs)},
        "months": monthly(gs),
        "openings": openings(gs),
        "games": [{"url": g["url"], "end": g["end"], "res": g["res"], "how": g["how"], "color": g["color"],
                   "oppName": g["oppName"], "opp": g["opp"], "acc": g["acc"], "open": g["open"]}
                  for g in reversed(gs[-15:])],
    }


def build_summary(state):
    games = load_games()
    classes = {}
    for tc in ["rapid", "blitz", "bullet", "daily", "all"]:
        subset = games if tc == "all" else [g for g in games if g["tc"] == tc]
        if subset:
            classes[tc] = class_summary(subset, tc)
    write_json(SUMMARY_FILE, {
        "updated": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "username": USERNAME,
        "analyzed": len(games),
        "monthsDone": len(state["complete"]),
        "monthsTotal": state.get("monthsTotal", 0),
        "classes": classes,
    })


# ---- Main run ---------------------------------------------------------------
def main():
    deadline = time.time() + MAX_MINUTES * 60
    state = read_json(STATE_FILE, {"complete": []})
    listing = get_json(f"{API}/player/{USER}/games/archives") or {}
    archives = sorted(((u, "-".join(u.rstrip("/").split("/")[-2:])) for u in listing.get("archives", [])),
                      key=lambda a: a[1], reverse=True)
    this_month = datetime.now(timezone.utc).strftime("%Y-%m")
    state["monthsTotal"] = sum(1 for _, k in archives if k < this_month)

    engine = chess.engine.SimpleEngine.popen_uci(shutil.which("stockfish") or "/usr/games/stockfish")
    engine.configure({"Threads": os.cpu_count() or 2, "Hash": 256})
    done_now = 0
    try:
        for url, key in archives:
            if key in state["complete"]:
                continue
            if time.time() > deadline:
                break
            month = (get_json(url) or {}).get("games", [])
            time.sleep(0.5)
            path = GAMES_DIR / f"{key}.json"
            store = read_json(path, {})
            finished = True
            for g in sorted(month, key=lambda x: x.get("end_time", 0), reverse=True):
                gid = g.get("url") or g.get("uuid")
                if not gid or gid in store:
                    continue
                if g.get("rules") != "chess":
                    store[gid] = {"skip": True}
                    continue
                if time.time() > deadline:
                    finished = False
                    break
                store[gid] = process(engine, g) or {"skip": True}
                done_now += 1
                if done_now % 10 == 0:
                    write_json(path, store)
            write_json(path, store)
            if finished and key < this_month:
                state["complete"].append(key)
            if not finished:
                break
    finally:
        engine.quit()

    state["lastRun"] = datetime.now(timezone.utc).isoformat(timespec="minutes")
    write_json(STATE_FILE, state)
    build_summary(state)
    print(f"Analyzed {done_now} new games this run.")


if __name__ == "__main__":
    main()
