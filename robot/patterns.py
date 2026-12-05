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
        if "hanging" in
