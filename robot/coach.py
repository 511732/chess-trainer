"""
Chess Trainer robot, Stage 3: your weekly training plan.

Turns the patterns from Stage 2 into training blocks. Each block has a lesson
to learn on chess.com, a drill, a habit to use in your games, and targets the
robot checks automatically from the games you play. The plan rolls over every
week. Writes data/coach.json (the plan's memory) and docs/coach.json (what the
dashboard shows).
"""
import json
import math
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from analyze import API, USER, get_json
from patterns import LABELS, SESSION_GAP, SITUATION, TAGS, load_games, scan

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("Asia/Kolkata")          # weeks run Monday to Sunday in your time zone
except Exception:
    TZ = timezone(timedelta(hours=5, minutes=30))

ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = ROOT / "data" / "coach.json"
OUT_FILE = ROOT / "docs" / "coach.json"
PATTERNS_FILE = ROOT / "docs" / "patterns.json"
SUMMARY_FILE = ROOT / "docs" / "summary.json"

MAX_BLOCKS = 3        # training blocks per week
MAX_WEEKS = 3         # weeks a block can continue before it's rotated out
COOLDOWN_DAYS = 14    # rest period before a finished or rotated pattern can return
RECENT = 20           # targets are measured on up to this many recent games
RESULT = {1: "win", 0.5: "draw", 0: "loss"}
TILT = {"rushed", "two_loss", "session_cap"}
DAILY = {"tag", "keys", "time_trouble", "king_center"} | TILT

# kind: (better, minimum sample, unit, rare = needs a longer history)
METRICS = {
    "tag": ("lower", 10, "per 10 games", False),
    "keys": ("lower", 10, "per 10 games", False),
    "mistakes": ("lower", 10, "per 10 games", False),
    "time_trouble": ("lower", 10, "%", False),
    "conversion": ("higher", 5, "%", True),
    "defence": ("higher", 5, "%", True),
    "opening": ("higher", 10, "%", False),
    "open_mid": ("higher", 4, "points", True),
    "endgame_acc": ("higher", 6, "%", False),
    "eg_type": ("higher", 4, "vs expected", True),
    "struct": ("higher", 5, "vs expected", True),
    "king_center": ("lower", 10, "%", False),
    "rated": ("higher", 5, "vs expected", True),
    "rushed": ("lower", 3, "%", True),
    "two_loss": ("lower", 8, "games", False),
    "session_cap": ("lower", 8, "games", False),
}

# Openings you might face, with one sensible system to suggest against each.
# (colour you play, keyword in the opening name, suggestion)
SYSTEMS = [
    ("w", "sicilian", "the Open Sicilian (2.Nf3 and 3.d4) or the Alapin (2.c3)"),
    ("w", "french", "the Advance Variation (3.e5) or the Exchange Variation (3.exd5)"),
    ("w", "caro kann", "the Advance Variation (3.e5)"),
    ("w", "scandinavian", "2.exd5 Qxd5 3.Nc3 with quick development"),
    ("w", "pirc", "the Austrian Attack (f4) or the 150 Attack (Be3, Qd2)"),
    ("w", "modern", "a classical setup with Nc3, Be3 and Qd2"),
    ("w", "alekhine", "the Modern Variation (4.Nf3)"),
    ("w", "dutch", "a simple setup with g3, Bg2 and an early Nc3"),
    ("b", "italian", "the Two Knights (3...Nf6) or the Giuoco Piano (3...Bc5)"),
    ("b", "ruy lopez", "the Morphy Defence (3...a6) or the Berlin (3...Nf6)"),
    ("b", "scotch", "4...Nf6 or 4...Bc5"),
    ("b", "vienna", "2...Nf6 with an early ...d5"),
    ("b", "kings gambit", "2...d5, or accepting with 2...exf4"),
    ("b", "london", "an early ...c5 with ...Qb6 ideas"),
    ("b", "queens gambit", "the Queen's Gambit Declined (2...e6) or the Slav (2...c6)"),
    ("b", "english", "a reversed Sicilian with 1...e5"),
    ("b", "queens pawn", "a solid ...d5, ...Nf6, ...e6 setup"),
]

# Typical middlegame plans, for openings where you leave the opening fine but lose ground later.
# (colour you play, keyword in the opening name, plans)
PLANS = [
    ("w", "sicilian", "Black's counterplay usually comes from the ...d5 break, a ...b5 queenside advance and "
                      "pressure on the half-open c-file. White's chances are a kingside attack (f4-f5 or g4) "
                      "and the d5 outpost."),
    ("b", "sicilian", "Your counterplay as Black is the half-open c-file, ...b5 and the ...d5 break. "
                      "Watch for White's kingside attack with f4-f5 or g4 and keep the d5 square covered."),
    ("w", "french", "Black attacks your centre with ...c5 and ...f6, and often has a bad light-squared bishop. "
                    "Keep the d4/e5 chain supported and play on the kingside."),
    ("b", "french", "Hit White's centre with ...c5 and ...f6, and find a good job for your light-squared bishop "
                    "(often via ...b6 and ...Ba6 or ...Bd7-e8-h5)."),
    ("w", "caro kann", "Black aims for a solid structure and the ...c5 or ...e5 breaks. Use your space and "
                       "start your attack before Black frees the position."),
    ("b", "caro kann", "Develop the light-squared bishop before ...e6, then free your position with ...c5 "
                       "or ...e5 at the right moment."),
    ("b", "italian", "White's plans are the d4 break and a slow kingside build-up (Nbd2-f1-g3). Your "
                     "counterplay is ...d5 at the right moment and queenside expansion."),
    ("w", "italian", "Prepare d4 with c3, build up slowly with Nbd2-f1-g3, and watch for Black's ...d5 break."),
    ("b", "ruy lopez", "White squeezes with c3 and d4 and a knight manoeuvre to g3. Your freeing ideas are "
                       "...d5, ...c5 and ...f5."),
    ("b", "london", "White builds a solid pyramid and attacks on the kingside (Ne5, h4 or Qf3). Your best "
                    "counterplay is ...c5 and pressure on b2 and d4."),
    ("b", "queens gambit", "The fight is over the c-file and White's minority attack (b4-b5) on your "
                           "queenside. Look for ...c5 or ...e5 to free your position."),
]


def C(area, title, learn, habit, themes=(), drill=None):
    return {"area": area, "title": title, "learn": learn, "habit": habit,
            "themes": list(themes), "drill": drill}


CONTENT = {
    # ---- Tactics you allowed
    "a_hanging": C("Tactics", "Stop leaving pieces en prise",
                   "Lessons: search 'Hanging pieces' or 'Blunder check'. Focus on the quick safety scan strong players run before every move.",
                   "Before every move, check two things: the square you're moving to, and each piece you leave behind. Is anything now attacked more times than it's defended?",
                   ["Hanging piece"]),
    "a_fork": C("Tactics", "See forks coming",
                "Lessons: search 'Forks', especially knight forks. Learn the warning sign: two of your valuable pieces (or king and a piece) a knight's jump from the same square.",
                "After your opponent's move, look for squares where their knight, pawn or queen could attack two of your pieces at once. Fix it first: move a piece, guard the square or trade the attacker.",
                ["Fork"]),
    "a_pin": C("Tactics", "Get out of pins before they hurt",
               "Lessons: search 'Pins'. Learn absolute vs relative pins and the three ways out: step the king or queen off the line, block with tempo, or attack the pinning piece.",
               "Whenever your king or queen shares a line with one of your pieces, check whether an enemy bishop, rook or queen can reach that line next move. Step off it early.",
               ["Pin"]),
    "a_skewer": C("Tactics", "Don't line up your big pieces",
                  "Lessons: search 'Skewers'. Notice how a king or queen standing in front of a loose piece on an open line gets punished.",
                  "Avoid putting your king or queen in front of another piece on an open file, rank or diagonal that enemy rooks, bishops or the queen can reach.",
                  ["Skewer"]),
    "a_discovered": C("Tactics", "Watch the piece behind the piece",
                      "Lessons: search 'Discovered attacks'. Practise spotting the long-range piece hiding behind an enemy piece.",
                      "When an enemy piece stands between their bishop, rook or queen and your king or a valuable piece, ask: what happens if that front piece moves with a check or capture?",
                      ["Discovered attack"]),
    "a_promotion": C("Tactics", "Stop passed pawns in time",
                     "Lessons: search 'Passed pawns' and 'Rule of the square'. Learn to blockade: a knight right in front of the pawn is ideal.",
                     "Count how many moves each enemy passed pawn needs to promote and how many you need to stop it, before you spend moves elsewhere.",
                     ["Promotion", "Advanced pawn"]),
    "a_check": C("King safety", "Respect your opponent's checks",
                 "Lessons: search 'King safety'. Learn the common checking patterns against an exposed king and why an escape square (luft) matters.",
                 "Before every move, list every check your opponent would have after it. If one of them wins material or traps your king, change your move.",
                 ["Mate in 2"]),
    # ---- Tactics you missed
    "m_hanging": C("Tactics", "Take free material",
                   "Lessons: search 'Counting attackers and defenders'.",
                   "Every move, scan for enemy pieces that are undefended or attacked more times than defended, then check whether taking is safe.",
                   ["Hanging piece"]),
    "m_fork": C("Tactics", "Find your forks",
                "Lessons: search 'Forks'. Learn to spot forkable pairs: king and queen, or two loose pieces, on squares one piece could hit together.",
                "Look for one square where your knight, pawn or queen would attack two targets at once. The king plus a loose piece is the jackpot.",
                ["Fork"]),
    "m_pin": C("Tactics", "Use pins",
               "Lessons: search 'Pins'. Practise attacking a pinned piece again, with a pawn if possible, to win it.",
               "Look for enemy pieces lined up with their king or queen. A bishop or rook on that line pins them; then pile up on the pinned piece.",
               ["Pin"]),
    "m_skewer": C("Tactics", "Use skewers",
                  "Lessons: search 'Skewers'.",
                  "When the enemy king or queen stands on an open line with a piece behind it, check whether a check or attack along that line wins the piece behind.",
                  ["Skewer"]),
    "m_discovered": C("Tactics", "Unleash discovered attacks",
                      "Lessons: search 'Discovered attacks' and 'Discovered check'.",
                      "Look for your own pieces standing in front of your bishop, rook or queen. Moving them with a threat of their own creates two attacks at once.",
                      ["Discovered attack"]),
    "m_promotion": C("Tactics", "Push passed pawns home",
                     "Lessons: search 'Passed pawns' and 'Breakthrough'.",
                     "When you have a passed pawn, check every move whether pushing it (even as a sacrifice) gets it through or drags a defender away.",
                     ["Promotion", "Advanced pawn"]),
    "m_check": C("Tactics", "Look at every check first",
                 "Lessons: search 'Checkmate patterns' (back rank, smothered mate, two-rook mates).",
                 "Start every move by looking at all your checks, even ones that seem silly. Strong checks are often the start of the win.",
                 ["Mate in 2"]),
    # ---- CCT habits
    "c_forcing": C("CCT", "CCT: checks, captures, threats - every move",
                   "Lessons: search 'Calculation' or 'Forcing moves'. The CCT method: list checks, then captures, then threats, for both sides.",
                   "Before playing a quiet move, list all your checks and captures, then your opponent's. Play the quiet move only once none of them works.",
                   drill="Rated puzzles (no theme, so nothing gives the idea away): before touching a piece, say every check and capture in the position. Do 15."),
    "c_ignored": C("CCT", "CCT: answer the threat first",
                   "Lessons: search 'Threats' or 'Prophylaxis'. The key question is: what does my opponent want to do next?",
                   "After every opponent move, ask: what does this move attack, and what does it threaten next? Deal with that before following your own plan.",
                   drill="Rated puzzles: before solving each one, say out loud what your opponent is threatening. Do 15."),
    "c_walked": C("CCT", "CCT: blunder-check the landing square",
                  "Lessons: search 'Blunder check' or 'Safe squares'. Practise counting attackers and defenders on the square you're moving to.",
                  "Before letting go of a piece, look at its new square: which enemy pieces can capture there, including pawns and long-range pieces? Count your defenders. If it's attacked more than defended, choose another move.",
                  ["Hanging piece"]),
    "c_defender": C("CCT", "CCT: check what your piece is guarding",
                    "Lessons: search 'Removing the defender' or 'Overloaded pieces'.",
                    "Before moving a piece, ask what it currently protects. If it's the only guard of something, that job leaves with it.",
                    ["Deflection"]),
    "q_quiet": C("Positional play", "Improve your worst piece",
                 "Lessons: search 'Piece activity' or 'Planning'. Learn to find your worst-placed piece and improve it, and when to make pawn breaks.",
                 "In calm positions, ask which of your pieces does the least, and improve it, instead of making a random pawn move.",
                 drill="Lessons: finish one strategy lesson ('Outposts', 'Good and bad bishops' or 'Open files'). 20 minutes."),
    # ---- Situations
    "time": C("Time", "Manage your clock",
              "Lessons: search 'Time management'. Learn to budget time: quick in the opening, slow at critical moments, simple when short.",
              "Budget your clock: keep about 60% at move 15 and 35% at move 30. When you're winning and low on time, simplify: trade pieces and play safe moves instead of hunting for the best one.",
              drill="One 5-minute Puzzle Rush: fast, safe decisions under clock pressure."),
    "instant": C("Time", "Slow down on 'obvious' moves",
                 "Lessons: search 'Blunder check'.",
                 "Before any move you're about to play instantly, take 3 seconds: what did the opponent's last move change? Recaptures and 'obvious' replies are where quick blunders hide.",
                 drill="Rated puzzles, untimed: wait 10 seconds before your first move in every puzzle, even when it looks obvious. Do 15."),
    "overthink": C("Time", "Think long only when it matters",
                   "Lessons: search 'Calculation' or 'Candidate moves'. Pick 2-3 candidates, compare them, decide.",
                   "After a minute on one move, play the best candidate you've found. The move right after a long think is a danger zone, so blunder-check it carefully.",
                   drill="One 5-minute Puzzle Rush: practise trusting your first good idea."),
    "convert": C("Converting", "Convert winning positions",
                 "Lessons: search 'Converting an advantage' or 'Winning won positions'. Trade pieces (not pawns), stop counterplay, don't rush.",
                 "When you're clearly winning, first ask: what is my opponent's only counterplay? Stop it, trade pieces, and take no unnecessary risks.",
                 ["Endgame"]),
    "defend": C("Defence", "Make lost positions hard to win",
                "Lessons: search 'Defensive techniques' or 'Swindles': perpetual check, fortresses, active counterplay.",
                "When worse, don't give material away quietly. Look for checks, perpetual check and active counterplay, and make your opponent find difficult moves, especially when they're short of time.",
                ["Defensive move"]),
    "after_capture": C("Tactics", "Don't recapture on autopilot",
                       "Lessons: search 'Exchanges' and 'Zwischenzug' (in-between moves).",
                       "When your opponent captures, don't recapture automatically. First check for a stronger in-between move (a check or bigger threat), and which recapture keeps your position healthier.",
                       ["Zwischenzug"]),
    "after_check": C("King safety", "Pick the best answer to checks",
                     "Lessons: search 'King safety'.",
                     "When in check, list all three answers (move the king, block, capture the checker) and pick the one that leaves no follow-up tactic.",
                     ["Defensive move"]),
    "king_center": C("King safety", "Castle early, open the centre later",
                     "Lessons: search 'Castling' or 'King in the centre'. See how kings left in the middle get punished once files open.",
                     "Aim to castle by move 10. Don't open the centre (pawn breaks or trades on the d- and e-files) while your own king is still there.",
                     drill="Lessons: finish one lesson on attacking the uncastled king, to see it from the other side. 20 minutes."),
    "opening_phase": C("Openings", "Stronger first 12 moves",
                       "Lessons: search 'Opening principles'. Then check the openings tables on this dashboard for the line that scores worst.",
                       "Develop knights and bishops before moving the same piece twice, castle early, and don't grab pawns with your queen in the first 10 moves unless you've checked the replies.",
                       drill="Opening Explorer: play through your two most-played openings to move 12, as White and as Black, three times each."),
    "endgame_phase": C("Endgames", "Endgame technique",
                       "Lessons: search 'Endgame fundamentals': king activity, opposition, rooks behind passed pawns.",
                       "When the queens come off, bring your king to the centre at once, and count pawn races precisely before committing.",
                       ["Endgame"]),
    "queen": C("Tactics", "Careful queen moves",
               "Lessons: search 'Queen trap' or 'Early queen moves'.",
               "Before a queen move, check whether it can be attacked with tempo or trapped, and what it stops guarding.",
               ["Trapped piece"]),
    "king_moves": C("King safety", "Safe king moves",
                    "Lessons: search 'King safety'.",
                    "Before moving your king, check for checks, forks and pins on its new square.",
                    ["Fork"]),
    "captures": C("Tactics", "Count before you capture",
                  "Lessons: search 'Counting exchanges' or 'Poisoned pawn'.",
                  "Before capturing, count the whole exchange sequence and check what the recapture opens up for your opponent.",
                  ["Hanging piece"]),
    "checks": C("Tactics", "Checks with a purpose",
                "Lessons: search 'Checks'.",
                "A check that wins nothing often just drives the king to a better square. Give check only if you can say what it achieves.",
                ["Mate in 2"]),
    "piece_care": C("Tactics", "Blunder-check every piece move",
                    "Lessons: search 'Blunder check'.",
                    "Before each move, check the piece's new square and what it stops protecting.",
                    ["Hanging piece"]),
    "situation": C("Accuracy", "Extra care in your danger zone",
                   "Lessons: search 'Blunder check'.",
                   "In this kind of position, slow down for one extra safety check before every move.",
                   ["Hanging piece"]),
    # ---- Whole-game patterns
    "opening_line": C("Openings", "Repair your {fam} as {side}",
                      "Lessons: search '{fam}'. Learn the typical plans and pawn breaks, not just the moves.",
                      "In the {fam}, follow the plan you studied for the first 10 moves. If your opponent leaves theory, fall back on development, centre and castling.",
                      drill="Opening Explorer: play through the main {fam} lines to move 12 as {side}, three times. Then play two games against the computer starting from it."),
    "struct_iqp": C("Pawn structure", "Isolated d-pawn positions",
                    "Lessons: search 'Isolated queen pawn'. With the isolani: keep pieces, play actively, prepare the d-pawn push. Against it: trade pieces and blockade the square in front.",
                    "With an isolated d-pawn, keep pieces on and play for activity. Against one, trade pieces and put a piece (ideally a knight) in front of it.",
                    drill="Lessons: finish one lesson on isolated-pawn middlegames. 20 minutes."),
    "struct_isolated": C("Pawn structure", "Fewer pawn weaknesses",
                         "Lessons: search 'Pawn islands' or 'Pawn structure'.",
                         "Before a capture that leaves you an isolated pawn, check what you get in return: an open file or active pieces. If nothing, recapture differently.",
                         drill="Lessons: finish one pawn-structure lesson. 20 minutes."),
    "struct_doubled": C("Pawn structure", "Doubled pawns: worth it?",
                        "Lessons: search 'Doubled pawns'.",
                        "Accept doubled pawns only for something concrete: an open file, the bishop pair or faster development.",
                        drill="Lessons: finish one pawn-structure lesson. 20 minutes."),
    "struct_opposite_castling": C("King safety", "Win the pawn-storm race",
                                  "Lessons: search 'Opposite side castling' or 'Pawn storm'.",
                                  "With kings on opposite wings, speed matters most: push the pawns toward the enemy king and avoid slow defensive moves.",
                                  drill="Lessons: finish one lesson on pawn storms. 20 minutes."),
    "struct_queens_off": C("Endgames", "Queenless middlegames",
                           "Lessons: search 'Queenless middlegame' or 'Endgame principles'.",
                           "When queens come off early, centralise your king and plan around the pawn structure instead of hunting for attacks.",
                           ["Endgame"]),
    "eg_pawn": C("Endgames", "Pawn endgames",
                 "Lessons: search 'Pawn endgames': opposition, key squares, rule of the square.",
                 "In pawn endgames, count every race move by move; when in doubt, take the opposition.",
                 ["Pawn endgame"]),
    "eg_rook": C("Endgames", "Rook endgames",
                 "Lessons: search 'Rook endgames': Lucena, Philidor, rook behind passed pawns.",
                 "Keep your rook active: behind passed pawns and cutting off the enemy king. A passive rook loses rook endgames.",
                 ["Rook endgame"]),
    "eg_minor": C("Endgames", "Bishop and knight endgames",
                  "Lessons: search 'Minor piece endgames': good vs bad bishop, knight vs bishop.",
                  "Put your pawns on the opposite colour to your bishop. Knights love blocked positions; bishops love open ones with pawns on both wings.",
                  ["Bishop endgame", "Knight endgame"]),
    "eg_queen": C("Endgames", "Queen endgames",
                  "Lessons: search 'Queen endgames'.",
                  "Shelter your king from perpetual checks, centralise your queen, and push your passed pawn with the queen supporting it.",
                  ["Queen endgame"]),
    "eg_rook_minor": C("Endgames", "Rook and minor-piece endgames",
                       "Lessons: search 'Endgame fundamentals'.",
                       "Activate your king early, and when you're ahead, trade into a simpler endgame you know.",
                       ["Endgame"]),
    "tilt": C("Tilt & stamina", "Break the losing streak",
              "Read: search chess.com articles on 'tilt' (playing on emotion after losses). 10 minutes.",
              "After a loss, take a 10-minute break before the next game. After two losses in a row, stop for that sitting and do puzzles instead."),
    "stamina": C("Tilt & stamina", "Shorter, sharper sittings",
                 "Your results drop later in a sitting. Decide your game limit before you start.",
                 "Stop after {cap} games in a sitting. If you want more chess, switch to puzzles or lessons."),
    "warmup": C("Tilt & stamina", "Warm up before your first game",
                "Your first game of a sitting scores below your rating. A short warm-up fixes cold starts.",
                "Never start a sitting cold: puzzles first, then play.",
                drill="Before the first game of each sitting: 5 easy rated puzzles."),
    "game_generic": C("Accuracy", "Steadier play in {label}",
                      "Lessons: search 'Blunder check'.",
                      "In these games, run your safety check before every move, like in any other game.",
                      ["Hanging piece"]),
}
CONTENT["eg_mixed"] = CONTENT["endgame_phase"]

CATEGORY = {
    "opening": ("opening_phase", None, [("opening", None)]),
    "endgame": ("endgame_phase", None, [("endgame_acc", None)]),
    "conversion": ("convert", None, [("conversion", None)]),
    "resourcefulness": ("defend", None, [("defence", None)]),
    "time": ("time", None, [("time_trouble", None)]),
    "tactics": ("c_forcing", None, [("mistakes", None)]),
}
CAT_BETTER = {"opening": "high", "tactics": "low", "endgame": "high",
              "conversion": "high", "resourcefulness": "high", "time": "low"}
CAT_NAMES = {"opening": "opening accuracy", "tactics": "mistakes per game", "endgame": "endgame accuracy",
             "conversion": "conversion of winning positions", "resourcefulness": "saves from lost positions",
             "time": "time-trouble rate"}


# ---- Small helpers --------------------------------------------------------------
def read_json(path, default):
    try:
        return json.loads(path.read_text()) if path.exists() else default
    except (OSError, ValueError):
        return default


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, separators=(",", ":")))


def pct(hits, total):
    return round(100 * hits / total, 1) if total else None


def avg(vals):
    return round(sum(vals) / len(vals), 1) if vals else None


def fmt(v, unit):
    if v is None:
        return "-"
    if unit == "%":
        return f"{v:.0f}%"
    if unit == "per 10 games":
        return f"{v:.1f} per 10 games"
    if unit == "vs expected":
        return f"{v:+.0f}% vs expected"
    if unit == "points":
        return f"{v:+.0f} points"
    n = int(round(v))
    return f"{n} game{'' if n == 1 else 's'}"


def join_list(items):
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def expected(g):
    me, opp = g.get("me"), g.get("opp")
    if not me or not opp:
        return None
    return 1 / (1 + 10 ** ((opp - me) / 400))


def label_match(g, label):
    if label.startswith("sess:"):
        want, sess = label[5:], g.get("_sess", 1)
        return sess >= 4 if want == "4+" else str(sess) == want
    if label.startswith("after:"):
        return g.get("_after") == label[6:]
    return False


def duration(g):
    tcs, clocks = g.get("tcs") or "", g.get("c") or []
    if not tcs or "/" in tcs or len(clocks) < 2 or clocks[-1] is None or clocks[-2] is None:
        return None
    try:
        parts = tcs.split("+")
        base, inc = float(parts[0]), (float(parts[1]) if len(parts) > 1 else 0.0)
    except ValueError:
        return None
    return max(0.0, 2 * base + inc * len(clocks) - clocks[-1] - clocks[-2])


def enrich(games):
    """Add sitting information to every game: number in the sitting, result before, break taken."""
    prev = None
    for g in games:
        end = g.get("end", 0)
        if prev is not None and end - prev.get("end", 0) <= SESSION_GAP:
            dur = duration(g)
            g["_sess"] = prev["_sess"] + 1
            g["_after"] = RESULT.get(prev.get("res"))
            g["_losses_before"] = prev["_losses_before"] + 1 if prev.get("res") == 0 else 0
            g["_break"] = max(0.0, (end - dur - prev.get("end", 0)) / 60) if dur is not None else None
        else:
            g["_sess"], g["_after"], g["_losses_before"], g["_break"] = 1, None, 0, None
        prev = g
    return games


def local_date(ts):
    return datetime.fromtimestamp(ts, TZ).date()


def day_label(d):
    return f"{d:%a} {d.day} {d:%b}"


def week_window(now):
    local = datetime.fromtimestamp(now, TZ)
    days = 6 - local.weekday()
    if local.weekday() >= 4:          # starting on Friday or later: run through next week too
        days += 7
    end_date = local.date() + timedelta(days=days)
    end = datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59, tzinfo=TZ)
    return local.date(), end


def is_rare(kind, p):
    return METRICS[kind][3] or (kind == "opening" and bool(p))


# ---- Measuring ---------------------------------------------------------------------
def measure(kind, p, games, ctx):
    """Return (value, sample size) for one target over a list of games."""
    if kind in ("tag", "keys", "mistakes"):
        n = count = 0
        for g in games:
            s = ctx.sc(g)
            if s is None:
                continue
            n += 1
            for m in s["mistakes"]:
                if not m["me"]:
                    continue
                if kind == "mistakes" or (kind == "tag" and p in m["tags"]) or (
                        kind == "keys" and all(k in m["feats"] for k in p)):
                    count += 1
        return (round(10 * count / n, 1) if n else None), n
    if kind == "time_trouble":
        flags = [bool(g["tt"][0]) for g in games if g.get("tt")]
        return pct(sum(flags), len(flags)), len(flags)
    if kind == "conversion":
        sub = [g for g in games if (g.get("wt") or [0])[0] >= 2]
        return pct(sum(g.get("res") == 1 for g in sub), len(sub)), len(sub)
    if kind == "defence":
        sub = [g for g in games if (g.get("lt") or [0])[0] >= 2]
        return pct(sum(g.get("res", 0) >= 0.5 for g in sub), len(sub)), len(sub)
    if kind == "opening":
        vals = [g["oe"] for g in games if g.get("oe") is not None
                and (not p or (g.get("color") == p[0] and g.get("fam") == p[1]))]
        return avg(vals), len(vals)
    if kind == "open_mid":
        vals = []
        for g in games:
            w = g.get("w") or []
            if g.get("color") != p[0] or g.get("fam") != p[1] or len(w) <= 24:
                continue
            start, later = w[24], w[min(50, len(w) - 1)]
            vals.append((later - start) if p[0] == "w" else (start - later))
        return avg(vals), len(vals)
    if kind == "endgame_acc":
        vals = [g["ph"]["e"][0] for g in games
                if g.get("ph") and g["ph"].get("e") and g["ph"]["e"][0] is not None]
        return avg(vals), len(vals)
    if kind in ("eg_type", "struct", "king_center"):
        vals, flags = [], []
        for g in games:
            s = ctx.sc(g)
            if s is None:
                continue
            if kind == "eg_type" and s["endgame"] and s["endgame"][0] == p:
                vals.append(100 * (g.get("res", 0) - s["endgame"][1] / 100))
            elif kind == "struct" and s["struct"] and p in s["struct"][0]:
                vals.append(100 * (g.get("res", 0) - s["struct"][1] / 100))
            elif kind == "king_center" and s["struct"]:
                flags.append("king_center" in s["struct"][0])
        if kind == "king_center":
            return pct(sum(flags), len(flags)), len(flags)
        return avg(vals), len(vals)
    if kind == "rated":
        vals = [100 * (g.get("res", 0) - expected(g)) for g in games
                if expected(g) is not None and label_match(g, p)]
        return avg(vals), len(vals)
    if kind == "rushed":
        sub = [g for g in games if g.get("_after") == "loss" and g.get("_break") is not None]
        return pct(sum(g["_break"] < 10 for g in sub), len(sub)), len(sub)
    if kind == "two_loss":
        return sum(g.get("_losses_before", 0) >= 2 for g in games), len(games)
    if kind == "session_cap":
        return sum(g.get("_sess", 1) > p for g in games), len(games)
    return None, 0


def make_target(kind, base):
    if kind in ("tag", "keys", "mistakes"):
        return round(base * 0.6, 1)
    if kind == "time_trouble":
        return round(max(5.0, base * 0.6))
    if kind == "king_center":
        return round(max(5.0, base * 0.5))
    if kind == "conversion":
        return round(min(95.0, base + (100 - base) * 0.35))
    if kind == "defence":
        return round(min(90.0, base + max(5.0, (100 - base) * 0.15)))
    if kind == "opening":
        return round(base + (5 if base < 55 else 3))
    if kind == "endgame_acc":
        return round(base + 4)
    if kind in ("eg_type", "struct", "rated", "open_mid"):
        return round(max(base + 5, base / 2))
    if kind == "rushed":
        return round(min(20.0, base * 0.5))
    return 0


def metric_name(m):
    k, p = m["kind"], m.get("param")
    if k == "tag":
        return TAGS[p][0] if p in TAGS else str(p)
    if k == "keys":
        return "Mistakes " + " and ".join(SITUATION.get(x, x) for x in p)
    if k == "mistakes":
        return "All your mistakes"
    if k == "time_trouble":
        return "Games where your clock dropped under 10%"
    if k == "conversion":
        return "Clearly winning games you went on to win"
    if k == "defence":
        return "Clearly lost games you saved (draw or win)"
    if k == "opening":
        if p:
            return f"Your win chance at move 12 in the {p[1]} as {'White' if p[0] == 'w' else 'Black'}"
        return "Your average win chance at move 12"
    if k == "open_mid":
        return (f"Win chance gained or lost between move 12 and move 25 in the {p[1]} "
                f"as {'White' if p[0] == 'w' else 'Black'}")
    if k == "endgame_acc":
        return "Your move accuracy in endgames"
    if k == "eg_type":
        return f"Your score in {LABELS.get('eg:' + p, p).lower()}, compared with what the position promised"
    if k == "struct":
        return f"Your score with {LABELS.get('s:' + p, p).lower()}, compared with what the position promised"
    if k == "king_center":
        return "Games with your king still uncastled at move 15"
    if k == "rated":
        return f"Your score in {LABELS.get(p, p).lower()}, compared with your rating expectation"
    if k == "rushed":
        return "Games started within 10 minutes of a loss"
    if k == "two_loss":
        return "Games played after two losses in a row in one sitting"
    if k == "session_cap":
        return f"Games played beyond game {p} of a sitting"
    return k


def sample_noun(kind, p):
    nouns = {"conversion": "clearly winning games", "defence": "clearly lost games",
             "endgame_acc": "games reaching an endgame", "eg_type": "endgames of this type",
             "struct": "games with this structure", "rushed": "games right after a loss",
             "rated": "matching games", "open_mid": "games in this opening"}
    if kind == "opening" and p:
        return "games in this opening"
    return nouns.get(kind, "games")


def progress(m, value, state):
    if state == "met":
        return 100
    if value is None:
        return 0
    base, target = m["baseline"], m["target"]
    lower = m["better"] == "lower"
    span = (base - target) if lower else (target - base)
    gained = (base - value) if lower else (value - base)
    if span <= 0:
        return 0
    return round(max(0, min(100, 100 * gained / span)))


# ---- What to train -------------------------------------------------------------------
def situation_content(keys):
    has = set(keys)
    order = [
        ({"clock=critical", "clock=low"}, "time"),
        ({"think=instant"}, "instant"),
        ({"think=long", "prev=long"}, "overthink"),
        ({"eval=winning", "material=up"}, "convert"),
        ({"eval=losing", "eval=worse", "material=down"}, "defend"),
        ({"reply=capture"}, "after_capture"),
        ({"reply=check"}, "after_check"),
        ({"king=center"}, "king_center"),
        ({"phase=o"}, "opening_phase"),
        ({"phase=e"}, "endgame_phase"),
        ({"piece=Q"}, "queen"),
        ({"piece=K"}, "king_moves"),
        ({"move=capture"}, "captures"),
        ({"move=check"}, "checks"),
        ({"piece=P", "piece=N", "piece=B", "piece=R"}, "piece_care"),
    ]
    for want, key in order:
        if has & want:
            return key
    return "situation"


def spec_for(fid):
    """Map a pattern id to (content key, content parameter, list of (target kind, parameter))."""
    kind, _, rest = fid.partition(":")
    if kind == "m":
        return (rest if rest in CONTENT else "situation"), None, [("tag", rest)]
    if kind == "s":
        keys = rest.split("&")
        wanted = [("keys", keys)]
        if any(k in keys for k in ("clock=critical", "clock=low", "think=long", "prev=long")):
            wanted.append(("time_trouble", None))
        if "eval=winning" in keys or "material=up" in keys:
            wanted.append(("conversion", None))
        if any(k in keys for k in ("eval=losing", "eval=worse", "material=down")):
            wanted.append(("defence", None))
        if "phase=o" in keys:
            wanted.append(("opening", None))
        if "phase=e" in keys:
            wanted.append(("endgame_acc", None))
        if "king=center" in keys:
            wanted.append(("king_center", None))
        return situation_content(keys), None, wanted
    if kind == "g":
        if rest.startswith("open:"):
            color, fam = rest[5:].split("|", 1)
            return "opening_line", [color, fam], [("opening", [color, fam])]   # refined by opening_plan()
        if rest == "s:king_center":
            return "king_center", None, [("king_center", None)]
        if rest.startswith("s:"):
            return "struct_" + rest[2:], None, [("struct", rest[2:])]
        if rest.startswith("eg:"):
            return "eg_" + rest[3:], None, [("eg_type", rest[3:])]
        if rest == "after:loss":
            return "tilt", None, [("rushed", None), ("two_loss", None)]
        if rest in ("sess:3", "sess:4+"):
            cap = 2 if rest == "sess:3" else 3
            return "stamina", cap, [("session_cap", cap), ("rated", rest)]
        if rest == "sess:1":
            return "warmup", None, [("rated", rest)]
        return "game_generic", rest, [("rated", rest)]
    if kind == "c":
        return CATEGORY.get(rest)
    return None


def opening_role(color, fam):
    """'own' if you chose this opening, 'facing' if your opponent did, 'neutral' if unclear."""
    low = fam.lower()
    for c, key, _ in SYSTEMS:
        if key in low:
            return "facing" if c == color else "own"
    is_defence = "defense" in low or "defence" in low
    is_white_name = any(w in low for w in ("opening", "attack", "system", " game"))
    if color == "w":
        return "facing" if is_defence else ("own" if is_white_name else "neutral")
    return "own" if is_defence else ("facing" if is_white_name else "neutral")


def opening_plan(color, fam, ctx, cls, t):
    """Decide whether an opening problem is in the opening itself or in the middlegame after it."""
    p = [color, fam]
    oe, n = measure("opening", p, ctx.before("opening", p, t, cls), ctx)
    if oe is not None and n >= 4 and oe >= 50:
        note = (f" You leave the opening fine ({oe:.0f}% win chance at move 12 on average), "
                "so the points slip away later, in the middlegame.")
        return [color, fam, "middle"], [("open_mid", p)], note
    note = f" You come out of the opening worse ({oe:.0f}% win chance at move 12 on average)." if oe is not None else ""
    return [color, fam, "prep"], [("opening", p)], note


def opening_content(cp):
    color, fam = cp[0], cp[1]
    mode = cp[2] if len(cp) > 2 else "prep"
    side = "White" if color == "w" else "Black"
    if mode == "middle":
        plan = next((t for c, k, t in PLANS if c == color and k in fam.lower()), None)
        return {"title": f"{fam} as {side}: after the opening", "area": "Openings",
                "learn": (f"Lessons: search '{fam} middlegame' or '{fam} plans'. "
                          + (plan or "Learn the typical pawn breaks and which side of the board each player attacks.")),
                "drill": (f"Opening Explorer: go to your usual {fam} line at move 12 and play through two master "
                          "games from there to move 25, guessing each move before you see it."),
                "habit": (f"In the {fam}, around move 12 ask: what is my opponent's usual counterplay here? "
                          "Spend a move stopping it before pushing your own plan.")}
    role = opening_role(color, fam)
    if role == "facing":
        system = next((s for c, k, s in SYSTEMS if c == color and k in fam.lower()), None)
        pick = f", such as {system}," if system else ""
        return {"title": f"Handle the {fam} as {side}", "area": "Openings",
                "learn": (f"Lessons: search '{fam}'. Pick one system to use against it as {side}{pick} "
                          "and learn its first 8-10 moves and main plans, instead of trying to know every line."),
                "drill": (f"Opening Explorer: play through your chosen system against the {fam} to move 12, "
                          "three times. Then play two games against the computer starting from it."),
                "habit": (f"Against the {fam}, play your chosen system every time this week so the plans stick. "
                          "If your opponent leaves the main line, fall back on development, centre control and castling.")}
    c = CONTENT["opening_line"]
    title = c["title"] if role == "own" else "Your {fam} games as {side}"
    return {"title": title.format(fam=fam, side=side), "area": "Openings",
            "learn": c["learn"].format(fam=fam, side=side), "drill": c["drill"].format(fam=fam, side=side),
            "habit": c["habit"].format(fam=fam, side=side)}


def content_for(b):
    key, cp = b["content"], b.get("cparam")
    if key == "opening_line" and cp:
        return opening_content(cp)
    c = CONTENT.get(key) or CONTENT["situation"]
    values = {"fam": "", "side": "", "cap": 3, "label": "these games"}
    if key == "stamina" and cp:
        values["cap"] = cp
    elif key == "game_generic" and cp:
        values["label"] = LABELS.get(cp, cp).lower()

    def fill(text):
        return text.format(**values) if text else text

    drill = c["drill"]
    if not drill and c["themes"]:
        rng = b.get("range")
        r = f", rating {rng[0]}-{rng[1]}" if rng else ""
        drill = (f"Custom Puzzles, theme: {' + '.join(c['themes'])}{r}. Do 15 and aim to solve about 8 in 10; "
                 "if that feels easy, raise the range by 100.")
    return {"title": fill(c["title"]), "area": c["area"], "learn": fill(c["learn"]),
            "drill": fill(drill), "habit": fill(c["habit"])}


def puzzle_rating():
    try:
        stats = get_json(f"{API}/player/{USER}/stats") or {}
    except Exception:
        return None
    return ((stats.get("tactics") or {}).get("highest") or {}).get("rating")


def drill_range(rating, weeks):
    if not rating:
        return None
    lo = int(round((rating - 400 + 100 * (weeks - 1)) / 50) * 50)
    lo = max(400, lo)
    return [lo, lo + 250]


# ---- Games and history --------------------------------------------------------------------
class Ctx:
    def __init__(self, games):
        self.all = games
        self.groups = {}
        self.cache = {}

    def sc(self, g):
        key = g.get("url")
        if key not in self.cache:
            try:
                self.cache[key] = scan(g)
            except Exception:
                self.cache[key] = None
        return self.cache[key]

    def pool(self, kind, cls):
        if kind in TILT or cls == "all":
            return self.all
        if cls not in self.groups:
            self.groups[cls] = [g for g in self.all if g.get("tc") == cls]
        return self.groups[cls]

    def since(self, kind, p, start, cls):
        games = [g for g in self.pool(kind, cls) if g.get("end", 0) >= start]
        return games if is_rare(kind, p) else games[-RECENT:]

    def before(self, kind, p, t, cls):
        games = [g for g in self.pool(kind, cls) if g.get("end", 0) < t]
        if kind in TILT:
            return games[-100:]
        return games[-300:] if is_rare(kind, p) else games[-50:]


def primary_class(games, patterns, now):
    recent = Counter(g.get("tc") for g in games if g.get("end", 0) >= now - 60 * 86400)
    for cls, _ in recent.most_common():
        if (patterns.get(cls) or {}).get("ready"):
            return cls
    for cls in ("rapid", "blitz", "bullet", "daily"):
        if (patterns.get(cls) or {}).get("ready"):
            return cls
    return "all"


def category_findings(summary, cls):
    cats = ((((summary.get("classes") or {}).get(cls) or {}).get("cats") or {}).get("recent")) or {}
    out = []
    for k, better in CAT_BETTER.items():
        c = cats.get(k)
        if not c or c.get("me") is None or c.get("opp") is None:
            continue
        gap = (c["opp"] - c["me"]) if better == "high" else (c["me"] - c["opp"])
        rel = gap / max(abs(c["opp"]), 1)
        out.append((rel, {"id": "c:" + k, "impact": 0,
                          "text": f"In your last 50 {cls} games your {CAT_NAMES[k]} is {c['me']}, "
                                  f"against your opponents' {c['opp']}."}))
    out.sort(key=lambda x: -x[0])
    return [f for _, f in out]


# ---- Building and grading the plan -------------------------------------------------------------
def build_metrics(wanted, ctx, cls, t):
    metrics = []
    for kind, p in wanted:
        better, minimum, unit, _ = METRICS[kind]
        if kind == "opening" and p:
            minimum = 4
        base, n = measure(kind, p, ctx.before(kind, p, t, cls), ctx)
        if base is None or n < minimum:
            continue
        target = make_target(kind, base)
        if (better == "lower" and target >= base) or (better == "higher" and target <= base):
            continue
        metrics.append({"kind": kind, "param": p, "better": better, "min": minimum,
                        "unit": unit, "baseline": base, "target": target})
    if len(metrics) > 1:
        metrics = [m for m in metrics if not (m["kind"] == "keys" and m["baseline"] < 1.0)] or metrics
    return metrics


def new_block(finding, ctx, cls, now):
    spec = spec_for(finding["id"])
    if not spec:
        return None
    key, cparam, wanted = spec
    why = finding.get("text", "")
    if key == "opening_line":
        cparam, wanted, extra = opening_plan(cparam[0], cparam[1], ctx, cls, now)
        why += extra
    metrics = build_metrics(wanted, ctx, cls, now)
    if not metrics:
        return None
    block = {"id": f"{finding['id']}@{int(now)}", "fid": finding["id"], "content": key, "cparam": cparam,
             "why": why, "cls": cls, "start": now, "weeks": 1, "status": "active", "metrics": metrics}
    c = content_for(block)
    block["title"], block["area"] = c["title"], c["area"]
    return block


def migrate_opening(b, ctx):
    """Upgrade opening blocks made by the earlier version to check where the points are really lost."""
    cp = b.get("cparam") or []
    if b["content"] != "opening_line" or len(cp) != 2:
        return
    cparam, wanted, extra = opening_plan(cp[0], cp[1], ctx, b["cls"], b["start"])
    metrics = build_metrics(wanted, ctx, b["cls"], b["start"])
    if metrics:
        b["cparam"], b["metrics"], b["why"] = cparam, metrics, b["why"] + extra


def choose(cands, existing, cooldown, ctx, cls, now, limit):
    chosen = list(existing)
    fids = {b["fid"] for b in chosen}
    contents = {b["content"] for b in chosen}
    for strict in (True, False):
        for f in cands:
            if len(chosen) >= limit:
                return chosen
            if f["id"] in fids or cooldown.get(f["id"], 0) > now:
                continue
            spec = spec_for(f["id"])
            if not spec:
                continue
            area = (CONTENT.get(spec[0]) or CONTENT["situation"])["area"]
            if spec[0] in contents or (strict and area in {b["area"] for b in chosen}):
                continue
            block = new_block(f, ctx, cls, now)
            fids.add(f["id"])
            if block:
                chosen.append(block)
                contents.add(block["content"])
    return chosen


def evaluate(b, ctx):
    out = []
    for m in b["metrics"]:
        p = m.get("param")
        value, n = measure(m["kind"], p, ctx.since(m["kind"], p, b["start"], b["cls"]), ctx)
        if value is None or n < m["min"]:
            state = "collecting"
        elif (value <= m["target"]) if m["better"] == "lower" else (value >= m["target"]):
            state = "met"
        else:
            state = "behind"
        base = fmt(m["baseline"], m["unit"])
        if m["kind"] in ("two_loss", "session_cap"):
            base += " in your previous 100 games"
        out.append({"name": metric_name(m), "state": state, "progress": progress(m, value, state),
                    "valueText": fmt(value, m["unit"]) if value is not None else "no games yet",
                    "targetText": ("at most " if m["better"] == "lower" else "at least ") + fmt(m["target"], m["unit"]),
                    "baseText": base,
                    "sampleText": f"{n} of {m['min']} {sample_noun(m['kind'], p)} so far"})
    return out


def update(week, ctx, now):
    for b in week["blocks"]:
        migrate_opening(b, ctx)
        c = content_for(b)
        b["title"], b["area"] = c["title"], c["area"]      # picks up wording improvements
        b["_results"] = evaluate(b, ctx)
        if b["status"] == "active" and b["_results"] and all(r["state"] == "met" for r in b["_results"]):
            b["status"], b["passedAt"] = "passed", now


def finalize(state, week, current_ids, now):
    items, carried = [], []
    for b in week["blocks"]:
        if b["status"] == "passed":
            if b["fid"] not in current_ids:
                result = "fixed"
                state["fixed"].append({"fid": b["fid"], "title": b["title"], "date": day_label(local_date(now))})
                state["cooldown"][b["fid"]] = now + 30 * 86400
            else:
                result = "passed"
                state["cooldown"][b["fid"]] = now + COOLDOWN_DAYS * 86400
        elif b["weeks"] < MAX_WEEKS:
            result = "carried"
            b["weeks"] += 1
            carried.append(b)
        else:
            result = "paused"
            state["cooldown"][b["fid"]] = now + COOLDOWN_DAYS * 86400
        items.append({"title": b["title"], "result": result})
    state["history"] = state["history"][-11:] + [{"label": week["label"], "items": items}]
    return carried


def build_schedule(blocks, start, end):
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    sessions = [{"block": b["id"], "type": "learn"} for b in blocks]
    drills = [b for b in blocks if content_for(b)["drill"]]
    for _ in range(2):
        sessions += [{"block": b["id"], "type": "drill"} for b in drills]
    study = days[:-1] if len(days) > 1 else days
    per_day = max(1, math.ceil(len(sessions) / len(study)))
    plan = {d.isoformat(): [] for d in days}
    for i, s in enumerate(sessions):
        plan[study[min(i // per_day, len(study) - 1)].isoformat()].append(s)
    return [{"date": d, "sessions": plan[d]} for d in sorted(plan)]


def choose_rule(blocks):
    for want_tilt in (True, False):
        for b in blocks:
            for m in b["metrics"]:
                if m["kind"] in DAILY and (m["kind"] in TILT) == want_tilt:
                    return {"kind": m["kind"], "param": m["param"], "cls": b["cls"]}
    return {"kind": "time_trouble", "param": None, "cls": blocks[0]["cls"]}


def rule_text(r):
    k, p = r["kind"], r["param"]
    if k == "tag":
        name = TAGS[p][0].replace("CCT: ", "").lower() if p in TAGS else str(p)
        return f"Play all of today's games without a single '{name}' mistake."
    if k == "keys":
        return "Play all of today's games without a mistake " + " and ".join(SITUATION.get(x, x) for x in p) + "."
    if k == "time_trouble":
        return "Finish every game today without dropping under 10% of your clock."
    if k == "king_center":
        return "Get your king castled (or safe) by move 15 in every game today."
    if k == "two_loss":
        return "Stop playing for the sitting after two losses in a row."
    if k == "rushed":
        return "After a loss, wait at least 10 minutes before starting the next game."
    if k == "session_cap":
        return f"Play at most {p} games in one sitting."
    return "Play carefully today."


def day_state(rule, games, ctx):
    if not games:
        return "none"
    k, p = rule["kind"], rule["param"]
    bad = 0
    for g in games:
        if k in ("tag", "keys", "king_center"):
            s = ctx.sc(g)
            if s is None:
                continue
            if k == "king_center":
                bad += bool(s["struct"] and "king_center" in s["struct"][0])
            else:
                for m in s["mistakes"]:
                    if m["me"] and ((k == "tag" and p in m["tags"]) or
                                    (k == "keys" and all(x in m["feats"] for x in p))):
                        bad += 1
        elif k == "time_trouble":
            bad += bool(g.get("tt") and g["tt"][0])
        elif k == "two_loss":
            bad += g.get("_losses_before", 0) >= 2
        elif k == "rushed":
            bad += bool(g.get("_after") == "loss" and g.get("_break") is not None and g["_break"] < 10)
        elif k == "session_cap":
            bad += g.get("_sess", 1) > p
    return "fail" if bad else "pass"


# ---- Coach's note (built from your own numbers, refreshed every run) ---------------------------
def coach_note(state, week):
    blocks = week["blocks"]
    if not blocks:
        return "Not enough analyzed games to build a plan yet."
    parts = []
    last = state["history"][-1] if state["history"] else None
    if last:
        done = [i["title"] for i in last["items"] if i["result"] in ("passed", "fixed")]
        going = [i["title"] for i in last["items"] if i["result"] == "carried"]
        resting = [i["title"] for i in last["items"] if i["result"] == "paused"]
        if done:
            parts.append(f"Last week you reached your targets in {join_list(done)}. Well done.")
        if going:
            verb = "continues" if len(going) == 1 else "continue"
            parts.append(f"{join_list(going)} {verb} this week with harder drills.")
        if resting:
            parts.append(f"{join_list(resting)} takes a two-week break after three weeks without "
                         "reaching the target; it can come back later.")
    else:
        parts.append("This is your first training week.")
    focus = []
    for i, b in enumerate(blocks, 1):
        m = b["metrics"][0]
        focus.append(f"({i}) {b['title']}, aiming to move \"{metric_name(m)}\" from "
                     f"{fmt(m['baseline'], m['unit'])} to {fmt(m['target'], m['unit'])}")
    parts.append("This week: " + "; ".join(focus) + ".")
    results = [r for b in blocks for r in (b.get("_results") or [])]
    met = sum(r["state"] == "met" for r in results)
    if results and met:
        parts.append(f"So far {met} of {len(results)} targets met.")
    elif results and all(r["state"] == "collecting" for r in results):
        parts.append("Your targets fill in as you play; each needs a few games first.")
    elif results:
        parts.append("No target met yet. Keep going: the numbers update after every game.")
    parts.append("Tip for every game: " + content_for(blocks[0])["habit"])
    return " ".join(parts)


def create_week(state, carried, findings, summary, cls, ctx, now):
    start, end = week_window(now)
    cooldown = state["cooldown"]
    blocks = choose(findings, carried[:MAX_BLOCKS], cooldown, ctx, cls, now, MAX_BLOCKS)
    if len(blocks) < 2:
        blocks = choose(category_findings(summary, cls), blocks, cooldown, ctx, cls, now, 2)
    rating = puzzle_rating()
    for b in blocks:
        b["range"] = drill_range(rating, b["weeks"])
    week = {"start": now, "end": end.timestamp(), "label": f"{day_label(start)} - {day_label(end.date())}",
            "blocks": blocks}
    week["rule"] = choose_rule(blocks) if blocks else None
    week["schedule"] = build_schedule(blocks, start, end.date()) if blocks else []
    return week


# ---- Dashboard output ------------------------------------------------------------------------------
def build_display(state, week, ctx, now, cls):
    today = local_date(now)
    by_id = {b["id"]: b for b in week["blocks"]}
    blocks = []
    for b in week["blocks"]:
        c = content_for(b)
        blocks.append({"title": b["title"], "area": b["area"], "why": b["why"], "weeks": b["weeks"],
                       "status": b["status"], "learn": c["learn"], "drill": c["drill"], "habit": c["habit"],
                       "targets": b.get("_results") or []})
    schedule, today_items = [], []
    for day in week.get("schedule", []):
        d = date.fromisoformat(day["date"])
        items = []
        for s in day["sessions"]:
            b = by_id.get(s["block"])
            if not b:
                continue
            c = content_for(b)
            if s["type"] == "learn" and b["weeks"] > 1:
                kind, minutes, text = ("Refresh", 20, "Go back over last week's lesson, then do one drill set "
                                                      "100 points harder than last week.")
            elif s["type"] == "learn":
                kind, minutes, text = "Learn", 30, c["learn"]
            else:
                kind, minutes, text = "Drill", 20, c["drill"]
            items.append({"kind": kind, "minutes": minutes, "block": b["title"], "text": text})
        schedule.append({"label": day_label(d), "today": d == today, "past": d < today, "items": items})
        if d == today:
            today_items = items
    rule, rule_out = week.get("rule"), None
    if rule and week.get("schedule"):
        pool = [g for g in ctx.pool(rule["kind"], rule["cls"]) if g.get("end", 0) >= week["start"] - 86400]
        days = []
        for day in week["schedule"]:
            d = date.fromisoformat(day["date"])
            st = "future" if d > today else day_state(
                rule, [g for g in pool if local_date(g.get("end", 0)) == d], ctx)
            days.append({"label": f"{d:%a} {d.day}", "state": st, "today": d == today})
        rule_out = {"text": rule_text(rule), "days": days}
    return {"updated": datetime.now(timezone.utc).isoformat(timespec="minutes"), "cls": cls,
            "week": {"label": week["label"]}, "note": coach_note(state, week),
            "blocks": blocks, "today": {"label": day_label(today), "sessions": today_items, "rule": rule_out},
            "schedule": schedule, "history": state["history"], "fixed": state["fixed"]}


def main():
    now = time.time()
    games = enrich(load_games())
    if not games:
        print("No analyzed games yet.")
        return
    ctx = Ctx(games)
    patterns = read_json(PATTERNS_FILE, {}).get("classes") or {}
    summary = read_json(SUMMARY_FILE, {})
    state = read_json(STATE_FILE, {})
    for key, default in (("history", []), ("cooldown", {}), ("fixed", [])):
        state.setdefault(key, default)
    cls = primary_class(games, patterns, now)
    findings = (patterns.get(cls) or {}).get("findings") or []

    week, carried = state.get("current"), []
    if week:
        update(week, ctx, now)
        if now > week["end"]:
            carried = finalize(state, week, {f["id"] for f in findings}, now)
            week = None
    if week is None:
        week = create_week(state, carried, findings, summary, cls, ctx, now)
        state["current"] = week
        update(week, ctx, now)
    week.pop("note", None)          # notes from older versions are no longer stored
    week.pop("noteBy", None)

    display = build_display(state, week, ctx, now, cls)
    for b in week["blocks"]:
        b.pop("_results", None)
    write_json(STATE_FILE, state)
    write_json(OUT_FILE, display)
    print(f"Week {week['label']} ({cls}): " + "; ".join(b["title"] for b in week["blocks"]))


if __name__ == "__main__":
    main()
