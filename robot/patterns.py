"""
Chess Trainer robot, Stage 2: your personal patterns.

Reads the per-game analysis saved by analyze.py (no engine needed), tags every
mistake by tactic and CCT habit, notes the situation it happened in, and finds
where you go wrong more often than expected. Writes docs/patterns.json, which
docs/patterns.js shows on the dashboard.
"""
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import chess

ROOT = Path(__file__).resolve().parent.parent
GAMES_DIR = ROOT / "data" / "games"
OUT_FILE = ROOT / "docs" / "patterns.json"

MISTAKE = 10           # drop in win chance (percentage points) that counts as a mistake
MIN_GAMES = 30         # games of a type needed before patterns are shown
MIN_EXAMPLES = 8       # a move pattern needs at least this many of your mistakes
MIN_LABEL_GAMES = 15   # a game pattern needs at least this many games
MIN_Z = 2.0            # confidence needed to report anything (about 95%)
MIN_LIFT = 1.25        # and the gap must be at least 25%
SESSION_GAP = 45 * 60  # games ending within 45 minutes of each other = one sitting
WINDOW = 50            # games per trend window (last 50 vs the 50 before)
SHRINK = 50            # pseudo-moves that steady small opponent samples
CLASSES = ["rapid", "blitz", "bullet", "daily", "all"]
PAIR_KEYS = ["phase", "eval", "clock", "think", "prev", "reply", "material", "piece"]
VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5,
          chess.QUEEN: 9, chess.KING: 100}
SLIDERS = (chess.BISHOP, chess.ROOK, chess.QUEEN)

SITUATION = {
    "phase=o": "in the opening", "phase=m": "in the middlegame", "phase=e": "in the endgame",
    "eval=winning": "when you're clearly winning", "eval=better": "when you're a bit better",
    "eval=equal": "in balanced positions", "eval=worse": "when you're a bit worse",
    "eval=losing": "when you're clearly losing",
    "clock=plenty": "with over half your time left", "clock=half": "with 25-50% of your time left",
    "clock=low": "with 10-25% of your time left", "clock=critical": "with under 10% of your time left",
    "think=instant": "on moves played almost instantly", "think=normal": "on moves played at normal speed",
    "think=long": "on moves you think about for a long time",
    "prev=instant": "right after an instant move", "prev=normal": "right after a normal-speed move",
    "prev=long": "right after a long think",
    "reply=capture": "right after your opponent captures", "reply=check": "right after your opponent gives check",
    "reply=quiet": "after quiet opponent moves",
    "move=capture": "when capturing", "move=check": "when giving check", "move=quiet": "on quiet moves",
    "move=castle": "when castling", "move=promotion": "when promoting",
    "piece=P": "with pawn moves", "piece=N": "with knight moves", "piece=B": "with bishop moves",
    "piece=R": "with rook moves", "piece=Q": "with queen moves", "piece=K": "with king moves",
    "material=up": "when you're up material", "material=down": "when you're down material",
    "material=level": "with material level",
    "king=center": "while your king is still in the centre", "king=safe": "once your king has left the centre",
}

# tag: (title as a weakness, title as a strength, explanation)
TAGS = {
    "a_hanging": ("Leaving pieces en prise", "Rarely leaving pieces en prise",
                  "Your move let the opponent win material with a simple capture."),
    "a_fork": ("Allowing forks", "Rarely allowing forks", "Your opponent's best reply was a fork."),
    "a_pin": ("Allowing pins", "Rarely allowing pins",
              "Your opponent's best reply pinned one of your pieces to your king."),
    "a_skewer": ("Allowing skewers", "Rarely allowing skewers",
                 "Your opponent's best reply was a check that skewered a piece behind your king."),
    "a_discovered": ("Allowing discovered attacks", "Rarely allowing discovered attacks",
                     "Your opponent's best reply uncovered an attack from a piece behind it."),
    "a_promotion": ("Allowing pawn promotions", "Rarely allowing promotions",
                    "Your opponent's best reply promoted a pawn."),
    "a_check": ("Allowing strong checks", "Rarely allowing strong checks",
                "Your opponent's best reply was a check."),
    "m_hanging": ("Missing free material", "Spotting free material",
                  "You could have won material with a capture."),
    "m_fork": ("Missing forks", "Spotting forks", "You had a fork available."),
    "m_pin": ("Missing pins", "Spotting pins", "You could have pinned a piece to the king."),
    "m_skewer": ("Missing skewers", "Spotting skewers", "You had a skewering check."),
    "m_discovered": ("Missing discovered attacks", "Spotting discovered attacks",
                     "You could have uncovered an attack."),
    "m_promotion": ("Missing promotions", "Spotting promotions", "You could have promoted a pawn."),
    "m_check": ("Missing strong checks", "Spotting strong checks", "Your best move was a check."),
    "c_forcing": ("CCT: skipping forcing moves", "CCT: finding forcing moves",
                  "A check or capture was best, and you played a quiet move."),
    "c_ignored": ("CCT: ignoring the opponent's threat", "CCT: answering threats",
                  "One of your pieces was already under attack, and your move didn't deal with it."),
    "c_walked": ("CCT: moving into a capture", "CCT: safe piece moves",
                 "The piece you just moved could be taken with profit."),
    "c_defender": ("CCT: moving away a defender", "CCT: keeping defenders in place",
                   "Your move took away the guard of a piece your opponent then won."),
    "q_quiet": ("Quiet (positional) mistakes", "Few quiet (positional) mistakes",
                "No simple tactic was involved; the move just worsened your position."),
}

LABELS = {
    "s:iqp": "Isolated d-pawn positions", "s:isolated": "Two or more isolated pawns",
    "s:doubled": "Doubled pawns", "s:king_center": "King still uncastled at move 15",
    "s:opposite_castling": "Opposite-side castling", "s:queens_off": "Queens traded by move 15",
    "eg:pawn": "Pawn endgames", "eg:rook": "Rook endgames", "eg:minor": "Bishop and knight endgames",
    "eg:queen": "Queen endgames", "eg:rook_minor": "Rook and minor-piece endgames",
    "eg:mixed": "Other endgames",
    "sess:1": "First game of a sitting", "sess:2": "Second game of a sitting",
    "sess:3": "Third game of a sitting", "sess:4+": "Fourth game of a sitting or later",
    "after:win": "Games right after a win", "after:loss": "Games right after a loss",
    "after:draw": "Games right after a draw",
}


# ---- Small helpers ----------------------------------------------------------
def value(piece):
    return VALUES[piece.piece_type] if piece else 0


def sign(x):
    return (x > 0) - (x < 0)


def material(board, color):
    return sum(chess.popcount(board.pieces_mask(pt, color)) * VALUES[pt]
               for pt in (chess.PAWN, chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN))


def parse_tc(tcs):
    if not tcs or "/" in tcs:
        return None, 0.0
    parts = tcs.split("+")
    try:
        return float(parts[0]), (float(parts[1]) if len(parts) > 1 else 0.0)
    except ValueError:
        return None, 0.0


def eval_bucket(p):
    if p >= 80:
        return "winning"
    if p >= 60:
        return "better"
    if p > 40:
        return "equal"
    if p > 20:
        return "worse"
    return "losing"


def to_move(uci, board):
    if not uci or uci == "-":
        return None
    try:
        move = chess.Move.from_uci(uci)
    except ValueError:
        return None
    return move if board.is_legal(move) else None


def san(board, move):
    try:
        return board.san(move)
    except Exception:
        return move.uci()


def move_label(ply):
    return f"{ply // 2 + 1}{'.' if ply % 2 == 0 else '...'}"


def z_two(m1, n1, m2, n2):
    if not n1 or not n2:
        return 0.0
    p = (m1 + m2) / (n1 + n2)
    if p <= 0 or p >= 1:
        return 0.0
    return (m1 / n1 - m2 / n2) / math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))


def status(z):
    return "better" if z <= -1.5 else "worse" if z >= 1.5 else "same"


# ---- Tactics ------------------------------------------------------------------
def wins_material(board, move):
    """A capture that takes a more valuable piece, or an undefended one."""
    if not board.is_capture(move):
        return False
    victim = board.piece_at(move.to_square)
    attacker = board.piece_at(move.from_square)
    if victim is None or attacker is None:
        return False
    return value(victim) > value(attacker) or not board.attackers(victim.color, move.to_square)


def motifs(board, move):
    """Tactical ideas a move contains, seen from the side that plays it."""
    found = []
    if wins_material(board, move):
        found.append("hanging")
    after = board.copy(stack=False)
    after.push(move)
    piece = after.piece_at(move.to_square)
    if piece is None:
        return found
    me, them = piece.color, not piece.color

    targets = 0
    for sq in after.attacks(move.to_square):
        t = after.piece_at(sq)
        if t is None or t.color == me:
            continue
        if t.piece_type == chess.KING or (
                value(t) >= 3 and (value(t) > value(piece) or not after.attackers(them, sq))):
            targets += 1
    if targets >= 2:
        found.append("fork")

    king = after.king(them)
    if king is not None and piece.piece_type in SLIDERS:
        for sq in chess.SquareSet(after.occupied_co[them] & ~after.pawns & ~after.kings):
            if after.is_pinned(them, sq) and move.to_square in after.pin(them, sq):
                found.append("pin")
                break
        if move.to_square in after.checkers():
            df = sign(chess.square_file(king) - chess.square_file(move.to_square))
            dr = sign(chess.square_rank(king) - chess.square_rank(move.to_square))
            f, r = chess.square_file(king) + df, chess.square_rank(king) + dr
            while 0 <= f < 8 and 0 <= r < 8:
                sq = chess.square(f, r)
                t = after.piece_at(sq)
                if t is not None:
                    if t.color == them and value(t) >= 3 and (
                            value(t) >= value(piece) or not after.attackers(them, sq)):
                        found.append("skewer")
                    break
                f, r = f + df, r + dr

    if not board.is_castling(move):
        sliders = after.occupied_co[me] & (after.bishops | after.rooks | after.queens)
        for sq in chess.SquareSet(sliders):
            if sq == move.to_square:
                continue
            slider = after.piece_at(sq)
            for tsq in chess.SquareSet(after.attacks_mask(sq) & ~board.attacks_mask(sq)):
                t = after.piece_at(tsq)
                if t is None or t.color == me:
                    continue
                if t.piece_type == chess.KING or (
                        value(t) >= 3 and (value(t) > value(slider) or not after.attackers(them, tsq))):
                    found.append("discovered")
                    break
            if "discovered" in found:
                break

    if move.promotion:
        found.append("promotion")
    if after.is_check():
        found.append("check")
    return found


def tag_mistake(board, played, best_uci, reply_uci):
    """Describe why a move was a mistake: what was missed and what was allowed."""
    tags = []
    best = to_move(best_uci, board)
    if best is not None and best != played:
        found = motifs(board, best)
        main = [f for f in found if f != "check"]
        if main:
            tags += ["m_" + f for f in main]
        elif "check" in found:
            tags.append("m_check")
        best_forcing = board.is_capture(best) or board.gives_check(best)
        played_forcing = board.is_capture(played) or board.gives_check(played)
        if best_forcing and not played_forcing:
            tags.append("c_forcing")
    after = board.copy(stack=False)
    after.push(played)
    reply = to_move(reply_uci, after)
    if reply is not None:
        found = motifs(after, reply)
        main = [f for f in found if f != "check"]
        if main:
            tags += ["a_" + f for f in main]
        elif "check" in found:
            tags.append("a_check")
        if "hanging" in found:
            sq = reply.to_square
            if played.to_square == sq:
                tags.append("c_walked")
            elif played.from_square in board.attackers(board.turn, sq):
                tags.append("c_defender")
            elif reply.from_square in board.attackers(not board.turn, sq):
                tags.append("c_ignored")
    return tags or ["q_quiet"]


# ---- Structure ----------------------------------------------------------------
def structure_labels(board, color):
    labels = []
    files = [chess.square_file(sq) for sq in board.pieces(chess.PAWN, color)]
    fileset = set(files)
    isolated = [f for f in fileset if f - 1 not in fileset and f + 1 not in fileset]
    if 3 in isolated:
        labels.append("iqp")
    if len(isolated) >= 2:
        labels.append("isolated")
    if len(files) > len(fileset):
        labels.append("doubled")
    mine, theirs = board.king(color), board.king(not color)
    home = chess.E1 if color == chess.WHITE else chess.E8
    if mine == home and board.pieces_mask(chess.QUEEN, not color):
        labels.append("king_center")
    if mine is not None and theirs is not None:
        a, b = chess.square_file(mine), chess.square_file(theirs)
        if (a <= 2 and b >= 6) or (a >= 6 and b <= 2):
            labels.append("opposite_castling")
    if not board.queens:
        labels.append("queens_off")
    return labels


def endgame_kind(board):
    kinds = {pt for pt in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN)
             if board.pieces_mask(pt, chess.WHITE) | board.pieces_mask(pt, chess.BLACK)}
    if not kinds:
        return "pawn"
    if kinds == {chess.ROOK}:
        return "rook"
    if kinds <= {chess.KNIGHT, chess.BISHOP}:
        return "minor"
    if kinds == {chess.QUEEN}:
        return "queen"
    if chess.ROOK in kinds and chess.QUEEN not in kinds:
        return "rook_minor"
    return "mixed"


# ---- Replay one game ------------------------------------------------------------
def scan(g):
    """Features for every move, tags for every mistake, structure for the game."""
    try:
        moves, best, wins, phases = g["mv"].split(), g["bm"].split(), g["w"], g["phs"]
        mine = 0 if g["color"] == "w" else 1
    except (KeyError, AttributeError, TypeError):
        return None
    n = len(moves)
    if not n or len(wins) != n + 1 or len(best) != n + 1 or len(phases) != n:
        return None
    clocks = g.get("c") or []
    base, inc = parse_tc(g.get("tcs"))
    board = chess.Board()
    prev_clock = [base, base]
    last_think = [None, None]
    last_type = None
    rows, mistakes = [], []
    struct = endgame = None

    for i, uci in enumerate(moves):
        side = i % 2
        color = side == 0
        try:
            move = chess.Move.from_uci(uci)
        except ValueError:
            return None
        piece = board.piece_at(move.from_square)
        if piece is None:
            return None
        before = wins[i] if color else 100 - wins[i]
        after = wins[i + 1] if color else 100 - wins[i + 1]
        drop = before - after
        my_win = wins[i] if mine == 0 else 100 - wins[i]
        is_cap, is_chk = board.is_capture(move), board.gives_check(move)

        f = {"phase": phases[i], "eval": eval_bucket(before), "piece": piece.symbol().upper()}
        if board.is_castling(move):
            f["move"] = "castle"
        elif move.promotion:
            f["move"] = "promotion"
        elif is_cap:
            f["move"] = "capture"
        elif is_chk:
            f["move"] = "check"
        else:
            f["move"] = "quiet"
        diff = material(board, color) - material(board, not color)
        f["material"] = "up" if diff >= 2 else "down" if diff <= -2 else "level"
        if last_type:
            f["reply"] = last_type
        if i >= 20 and phases[i] != "e":
            home = chess.E1 if color else chess.E8
            f["king"] = "center" if board.king(color) == home else "safe"

        clk = clocks[i] if i < len(clocks) else None
        if base and clk is not None and prev_clock[side] is not None:
            left = prev_clock[side]
            spent = max(0.0, left - clk + inc)
            frac = left / base
            f["clock"] = ("plenty" if frac > 0.5 else "half" if frac > 0.25
                          else "low" if frac > 0.1 else "critical")
            think = ("instant" if spent < max(2.0, 0.005 * base)
                     else "long" if spent > max(20.0, 0.08 * base) else "normal")
            f["think"] = think
            if last_think[side]:
                f["prev"] = last_think[side]
            last_think[side] = think
        prev_clock[side] = clk if base else None

        keys = ["*"] + [f"{k}={v}" for k, v in f.items()]
        singles = set(keys[1:])
        pk = [f"{k}={f[k]}" for k in PAIR_KEYS if k in f]
        for a in range(len(pk)):
            for b in range(a + 1, len(pk)):
                keys.append(pk[a] + "&" + pk[b])
        is_me = side == mine
        err = drop >= MISTAKE
        rows.append((is_me, keys, err, drop))

        if err:
            entry = {"me": is_me, "drop": drop,
                     "tags": tag_mistake(board, move, best[i], best[i + 1])}
            if is_me:
                best_move = to_move(best[i], board)
                entry.update(url=g.get("url"), end=g.get("end", 0), ply=i, feats=singles,
                             played=san(board, move),
                             best=san(board, best_move) if best_move and best_move != move else None)
            mistakes.append(entry)

        if phases[i] == "e" and endgame is None:
            endgame = (endgame_kind(board), my_win)
        board.push(move)
        last_type = "capture" if is_cap else "check" if is_chk else "quiet"
        if i + 1 == 30:
            w30 = wins[30] if mine == 0 else 100 - wins[30]
            struct = (structure_labels(board, mine == 0), w30)

    return {"rows": rows, "mistakes": mistakes, "struct": struct, "endgame": endgame}


# ---- Counting -------------------------------------------------------------------
class Stats:
    def __init__(self):
        self.games = 0
        self.moves, self.errs, self.errdrop = Counter(), Counter(), Counter()
        self.omoves, self.oerrs = Counter(), Counter()
        self.wgames = Counter()
        self.wmoves = {"r": Counter(), "p": Counter()}
        self.werrs = {"r": Counter(), "p": Counter()}
        self.wtags = {"r": Counter(), "p": Counter()}
        self.my_tags, self.opp_tags, self.tagdrop = Counter(), Counter(), Counter()
        self.my_total = self.opp_total = 0
        self.examples = []
        self.rated, self.structs, self.endgames = [], [], []
        self.by_color = {"w": [], "b": []}

    def add(self, g, s, win):
        self.games += 1
        if win:
            self.wgames[win] += 1
        for is_me, keys, err, drop in s["rows"]:
            if not is_me:
                self.omoves.update(keys)
                if err:
                    self.oerrs.update(keys)
                continue
            self.moves.update(keys)
            if win:
                self.wmoves[win].update(keys)
            if err:
                self.errs.update(keys)
                if win:
                    self.werrs[win].update(keys)
                for k in keys:
                    self.errdrop[k] += drop
        for m in s["mistakes"]:
            if m["me"]:
                self.my_total += 1
                self.my_tags.update(m["tags"])
                for t in m["tags"]:
                    self.tagdrop[t] += m["drop"]
                if win:
                    self.wtags[win].update(m["tags"])
                self.examples.append(m)
            else:
                self.opp_total += 1
                self.opp_tags.update(m["tags"])

        res = g.get("res", 0)
        if g.get("me") and g.get("opp"):
            expected = 1 / (1 + 10 ** ((g["opp"] - g["me"]) / 400))
            labels = ["sess:" + ("4+" if g["_sess"] >= 4 else str(g["_sess"]))]
            if g["_after"]:
                labels.append(f"after:{g['_after']}")
            self.rated.append((labels, res - expected, g))
            fam = g.get("fam")
            opening = [f"open:{g['color']}|{fam}"] if fam and fam != "Unknown" else []
            if g.get("color") in self.by_color:
                self.by_color[g["color"]].append((opening, res - expected, g))
        if s["struct"]:
            labels, w = s["struct"]
            self.structs.append((["s:" + l for l in labels], res - w / 100, g))
        if s["endgame"]:
            kind, w = s["endgame"]
            self.endgames.append((["eg:" + kind], res - w / 100, g))


# ---- Finding patterns -------------------------------------------------------------
def situational(st):
    N, M, ON, OM = st.moves["*"], st.errs["*"], st.omoves["*"], st.oerrs["*"]
    if min(M, OM) < 20:
        return []
    r0, o0 = M / N, OM / ON
    avg_drop = st.errdrop["*"] / M
    out = []
    for key, n1 in st.moves.items():
        if key == "*":
            continue
        m1 = st.errs[key]
        n2, m2 = st.omoves[key], st.oerrs[key]
        if n2 >= 30:
            s2 = (m2 + SHRINK * o0) / (n2 + SHRINK)
            e = r0 * s2 / o0
            var = n1 * e * (1 - e) + (n1 * r0 / o0) ** 2 * s2 * (1 - s2) / (n2 + SHRINK)
            ref = "opp"
        else:
            nr, mr = N - n1, M - m1
            if nr < 100:
                continue
            e = mr / nr
            var = n1 * e * (1 - e) * (1 + n1 / nr)
            ref = "self"
        if not 0 < e < 1 or var <= 0:
            continue
        z = (m1 - n1 * e) / math.sqrt(var)
        r1 = m1 / n1
        parts = key.split("&")
        if z >= MIN_Z and m1 >= MIN_EXAMPLES and r1 >= MIN_LIFT * e:
            if len(parts) == 2 and r1 < 1.2 * max(st.errs[p] / st.moves[p] for p in parts):
                continue
            impact = (m1 - n1 * e) * (st.errdrop[key] / m1) / 100 / st.games * 10
            weak = True
        elif z <= -MIN_Z and len(parts) == 1 and n1 * e >= MIN_EXAMPLES and r1 * MIN_LIFT <= e:
            impact = (m1 - n1 * e) * avg_drop / 100 / st.games * 10
            weak = False
        else:
            continue
        where = " and ".join(SITUATION.get(p, p) for p in parts)
        basis = ("judging by how often your opponents slip in the same spot" if ref == "opp"
                 else "judging by your play in other positions")
        out.append({
            "id": "s:" + key, "kind": "situation",
            "title": ("More mistakes " if weak else "Fewer mistakes ") + where,
            "text": (f"{100 * r1:.1f} mistakes per 100 moves here, where about {100 * e:.1f} "
                     f"would be normal for you, {basis} ({m1} mistakes in {n1} moves)."),
            "impact": impact, "_keys": parts,
        })
    return out


def motif_findings(st):
    A, B = st.my_total, st.opp_total
    if min(A, B) < 20:
        return []
    out = []
    for tag, (weak_title, strong_title, desc) in TAGS.items():
        a, b = st.my_tags[tag], st.opp_tags[tag]
        p = (b + 0.5) / (B + 1)
        e = A * p
        var = A * p * (1 - p) + A * A * p * (1 - p) / (B + 1)
        z = (a - e) / math.sqrt(var)
        if z >= MIN_Z and a >= MIN_EXAMPLES and a >= MIN_LIFT * e:
            weak = True
        elif z <= -MIN_Z and e >= MIN_EXAMPLES and a * MIN_LIFT <= e:
            weak = False
        else:
            continue
        cost = st.tagdrop[tag] / a if a else st.errdrop["*"] / max(st.errs["*"], 1)
        out.append({
            "id": "m:" + tag, "kind": "motif",
            "title": weak_title if weak else strong_title,
            "text": (f"{desc} This was behind {100 * a / A:.0f}% of your mistakes, against "
                     f"{100 * b / B:.0f}% of your opponents' ({a} times in {st.games} games)."),
            "impact": (a - e) * cost / 100 / st.games * 10, "_tag": tag,
        })
    return out


def label_name(label):
    if label.startswith("open:"):
        color, fam = label[5:].split("|", 1)
        return f"As {'White' if color == 'w' else 'Black'}: {fam}"
    return LABELS.get(label, label)


def label_findings(rows, games, basis, others="your other games"):
    N = len(rows)
    if N < 2 * MIN_LABEL_GAMES:
        return []
    total = sum(r for _, r, _ in rows)
    total_sq = sum(r * r for _, r, _ in rows)
    groups = defaultdict(list)
    for labels, r, _ in rows:
        for label in labels:
            groups[label].append(r)
    out = []
    for label, vals in groups.items():
        n, rest = len(vals), N - len(vals)
        if n < MIN_LABEL_GAMES or rest < MIN_LABEL_GAMES:
            continue
        s, sq = sum(vals), sum(v * v for v in vals)
        mean_l, mean_r = s / n, (total - s) / rest
        var_l = max(sq / n - mean_l ** 2, 1e-6)
        var_r = max((total_sq - sq) / rest - mean_r ** 2, 1e-6)
        t = (mean_l - mean_r) / math.sqrt(var_l / n + var_r / rest)
        gap = mean_r - mean_l
        if not ((t <= -MIN_Z and gap >= 0.05) or (t >= MIN_Z and gap <= -0.05)):
            continue

        def side(v):
            return f"{abs(100 * v):.0f}% {'below' if v < 0 else 'above'}"

        out.append({
            "id": "g:" + label, "kind": "game", "title": label_name(label),
            "text": (f"In these {n} games you scored {side(mean_l)} {basis}; "
                     f"in {others}, {side(mean_r)}."),
            "impact": gap * n / games * 10, "_label": label, "_rows": rows,
        })
    return out


def rate_trend(st, key):
    nr, np_ = st.wmoves["r"][key], st.wmoves["p"][key]
    if nr < 30 or np_ < 30:
        return None
    mr, mp = st.werrs["r"][key], st.werrs["p"][key]
    return {"recent": round(100 * mr / nr, 1), "before": round(100 * mp / np_, 1),
            "unit": "mistakes per 100 moves", "games": st.wgames["r"],
            "status": status(z_two(mr, nr, mp, np_))}


def count_trend(st, tag):
    gr, gp = st.wgames["r"], st.wgames["p"]
    if gr < 20 or gp < 20:
        return None
    ar, ap = st.wtags["r"][tag], st.wtags["p"][tag]
    if ar + ap == 0:
        return None
    z = (ar / gr - ap / gp) / math.sqrt(ar / gr ** 2 + ap / gp ** 2)
    return {"recent": round(10 * ar / gr, 1), "before": round(10 * ap / gp, 1),
            "unit": "per 10 games", "games": gr, "status": status(z)}


def pick_moves(st, wanted):
    out = []
    for m in st.examples:
        if wanted(m):
            out.append({"url": m["url"], "end": m["end"], "move": move_label(m["ply"]),
                        "played": m["played"], "best": m["best"], "loss": round(m["drop"])})
            if len(out) == 3:
                break
    return out


def pick_games(rows, label):
    out = []
    for labels, _, g in reversed(rows):
        if label in labels and g.get("res", 1) < 1:
            out.append({"url": g.get("url"), "end": g.get("end", 0),
                        "text": f"{'Lost' if g['res'] == 0 else 'Drew'} vs "
                                f"{g.get('oppName', '?')} ({g.get('opp', '?')})"})
            if len(out) == 3:
                break
    return out


def attach(f, st, weak):
    if "_keys" in f:
        keys = f.pop("_keys")
        f["trend"] = rate_trend(st, "&".join(keys))
        if weak:
            f["examples"] = pick_moves(st, lambda m: all(k in m["feats"] for k in keys))
    elif "_tag" in f:
        tag = f.pop("_tag")
        f["trend"] = count_trend(st, tag)
        if weak:
            f["examples"] = pick_moves(st, lambda m: tag in m["tags"])
    else:
        label, rows = f.pop("_label"), f.pop("_rows")
        if weak:
            f["examples"] = pick_games(rows, label)
    f["impact"] = round(abs(f["impact"]), 2)


def pick(findings, limit, per_kind):
    chosen, kinds = [], Counter()
    for f in findings:
        if kinds[f["kind"]] < per_kind and abs(f["impact"]) >= 0.05:
            chosen.append(f)
            kinds[f["kind"]] += 1
            if len(chosen) == limit:
                break
    return chosen


def class_report(st):
    if st.games < MIN_GAMES:
        return {"ready": False, "games": st.games, "need": MIN_GAMES - st.games}
    st.examples.sort(key=lambda m: (m["end"], m["ply"]), reverse=True)
    found = situational(st) + motif_findings(st)
    found += label_findings(st.rated, st.games, "what your ratings predicted")
    for color, name in (("w", "White"), ("b", "Black")):
        found += label_findings(st.by_color[color], st.games, "what your ratings predicted",
                                f"your other games as {name}")
    found += label_findings(st.structs, st.games, "what the position at move 15 promised")
    found += label_findings(st.endgames, st.games, "what the position promised as the endgame began")
    weak = pick(sorted((f for f in found if f["impact"] > 0), key=lambda f: -f["impact"]), 8, 4)
    strong = pick(sorted((f for f in found if f["impact"] < 0), key=lambda f: f["impact"]), 4, 2)
    for f in weak:
        attach(f, st, True)
    for f in strong:
        attach(f, st, False)
    profile = []
    for tag, (title, _, _) in TAGS.items():
        a, b = st.my_tags[tag], st.opp_tags[tag]
        if a + b >= 5:
            profile.append({"name": title, "me": round(10 * a / st.games, 2),
                            "opp": round(10 * b / st.games, 2),
                            "cost": round(st.tagdrop[tag] / a) if a else None})
    profile.sort(key=lambda p: -p["me"])
    return {"ready": True, "games": st.games,
            "mpg": [round(st.my_total / st.games, 1), round(st.opp_total / st.games, 1)],
            "findings": weak, "strengths": strong, "profile": profile}


# ---- Main ---------------------------------------------------------------------------
def load_games():
    games = []
    for path in sorted(GAMES_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        games.extend(r for r in data.values() if isinstance(r, dict) and r.get("mv"))
    games.sort(key=lambda r: r.get("end", 0))
    return games


def main():
    games = load_games()
    previous = None
    for g in games:
        if previous and g.get("end", 0) - previous.get("end", 0) <= SESSION_GAP:
            g["_sess"] = previous["_sess"] + 1
            g["_after"] = {1: "win", 0.5: "draw", 0: "loss"}.get(previous.get("res"))
        else:
            g["_sess"], g["_after"] = 1, None
        previous = g

    by_class = defaultdict(list)
    for g in games:
        by_class[g.get("tc", "")].append(g)
        by_class["all"].append(g)
    stats = {c: Stats() for c in CLASSES if by_class.get(c)}
    window = {}
    for c in stats:
        for idx, g in enumerate(reversed(by_class[c])):
            if idx >= 2 * WINDOW:
                break
            window[(c, g.get("url"))] = "r" if idx < WINDOW else "p"

    skipped = 0
    for g in games:
        s = scan(g)
        if s is None:
            skipped += 1
            continue
        for c in (g.get("tc"), "all"):
            if c in stats:
                stats[c].add(g, s, window.get((c, g.get("url"))))

    report = {"updated": datetime.now(timezone.utc).isoformat(timespec="minutes"),
              "classes": {c: class_report(st) for c, st in stats.items()}}
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(report, separators=(",", ":")))
    for c, rep in report["classes"].items():
        print(f"{c}: {rep['games']} games, {len(rep.get('findings') or [])} patterns")
    print(f"Skipped {skipped} games without usable analysis.")


if __name__ == "__main__":
    main()
