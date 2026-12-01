from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import subprocess
from threading import Thread

from model import engine_fen, squares, write_atomic

try:
    import pyffish
except ImportError:
    pyffish = None


PALETTES = {
    "竹木": ("#f2e1bb", "#6c624b", "#fff7e0", "#973328", "#172f2b"),
    "素纸": ("#ebe8dc", "#786e59", "#fffdf7", "#a33232", "#263033"),
    "松绿": ("#c2d8bc", "#50694d", "#edf2d8", "#982f26", "#214230"),
}
DEFAULT_KEYS = {"first": "Home", "prev": "Left", "next": "Right", "last": "End", "open": "Control-o", "save": "Control-s"}
SHORTCUT = re.compile(r"(?:Control-)?(?:[a-z0-9]|F(?:[1-9]|1[0-2])|Home|End|Left|Right|Up|Down)")
SCORE_MODES = ("原始分", "己分", "红分")


def score_view(mode, red_to_move, flipped):
    if mode == "原始分":
        return 1 if red_to_move else -1
    return -1 if mode == "己分" and flipped else 1


def score_text(unit, score, perspective, bound=None):
    prefix = ""
    if bound:
        prefix = "≥" if (bound == "lowerbound") == (perspective > 0) else "≤"
    if unit == "mate":
        wins = (score > 0) == (perspective > 0)
        return f"{prefix}{'+' if wins else '−'}杀{abs(score)}"
    score *= perspective
    return prefix + (f"{score:+d}" if score else "0")


@dataclass(frozen=True)
class TimePlan:
    main_seconds: int = 0
    increment: int = 0
    first_plies: int = 20
    late_ply: int = 70
    first_seconds: int = 0
    middle_seconds: int = 0
    late_seconds: int = 0

    def limit(self, ply, remaining_ms=None):
        seconds = (self.first_seconds if ply < self.first_plies else
                   self.late_seconds if ply >= self.late_ply else self.middle_seconds)
        cap = seconds * 1000 if seconds else None
        if remaining_ms is None:
            return cap
        allocation = max(100, min(remaining_ms - 40, remaining_ms // 18 + self.increment * 750))
        return allocation if cap is None else min(cap, allocation)


def load_preferences(path):
    try:
        prefs = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    if not isinstance(prefs, dict):
        return {}

    for name in ("continuous_analysis", "show_arrows", "voice", "ponder"):
        if type(prefs.get(name)) is not bool:
            prefs.pop(name, None)
    for name in ("geometry", "theme", "cloud_mode", "league_rule"):
        if not isinstance(prefs.get(name), str):
            prefs.pop(name, None)
    if not isinstance(prefs.get("tab"), (int, str)):
        prefs.pop("tab", None)
    if not isinstance(prefs.get("engines"), list):
        prefs.pop("engines", None)
    else:
        prefs["engines"] = [
            entry for entry in prefs["engines"] if isinstance(entry, dict)
            and isinstance(entry.get("path"), str)
            and isinstance(entry.get("name", ""), str)
        ]

    shortcuts = prefs.get("keys")
    if isinstance(shortcuts, dict):
        keys = dict(DEFAULT_KEYS)
        for name in keys:
            shortcut = shortcuts.get(name)
            if isinstance(shortcut, str) and (not shortcut or SHORTCUT.fullmatch(shortcut)):
                keys[name] = shortcut
        prefs["keys"] = keys
    else:
        prefs.pop("keys", None)

    timing = prefs.get("timing")
    if isinstance(timing, dict):
        defaults = asdict(TimePlan())
        clean = {name: timing[name] for name in defaults
                 if type(timing.get(name)) is int and 0 <= timing[name] <= 36000}
        if clean.get("first_plies", defaults["first_plies"]) > clean.get("late_ply", defaults["late_ply"]):
            clean.pop("first_plies", None)
            clean.pop("late_ply", None)
        prefs["timing"] = clean
    else:
        prefs.pop("timing", None)
    return prefs


def save_preferences(path, prefs):
    write_atomic(path, json.dumps(prefs, ensure_ascii=False, indent=2).encode("utf-8"))


def result_of(position, *, cycles=True):
    board = position.board
    turn = board.to_fen().split()[1]
    if not board.get_fench_positions("k"):
        return "1-0", "黑将被吃"
    if not board.get_fench_positions("K"):
        return "0-1", "红帅被吃"
    if board.has_no_legal_moves():
        return ("1-0" if turn == "b" else "0-1"), "无合法着法"
    if not cycles:
        return None
    current = position
    same = []
    no_capture = 0
    empty_run = True
    position_key = board.to_fen()
    history = []
    while current is not None:
        if current.board.to_fen() == position_key:
            same.append(len(history))
        if current.parent is not None and empty_run:
            _, target = squares(current.move)
            if current.parent.board.get_fench(target) != ".":
                empty_run = False
            else:
                no_capture += 1
        history.append(current)
        current = current.parent
    if len(same) >= 3:
        if pyffish is not None:
            origin = engine_fen(history[-1].board)
            if pyffish.validate_fen(origin, "xiangqi") == pyffish.FEN_OK:
                moves = [f"{node.move[0]}{int(node.move[1])+1}{node.move[2]}{int(node.move[3])+1}"
                         for node in reversed(history[:-1])]
                try:
                    ended, value = pyffish.is_optional_game_end("xiangqi", origin, moves)
                except (ValueError, pyffish.error):
                    ended = False
                if ended:
                    if value == pyffish.VALUE_DRAW:
                        return "1/2-1/2", "亚规循环判和"
                    red_wins = (value > 0) == (turn == "w")
                    return ("1-0" if red_wins else "0-1"), "亚规长打判负"
        checking = {"w": [], "b": []}
        for node in history[:same[2]]:
            old = node.parent.board
            color = old.to_fen().split()[1]
            checking[color].append(old.gives_check(*squares(node.move)))
        red_checks = bool(checking["w"]) and all(checking["w"])
        black_checks = bool(checking["b"]) and all(checking["b"])
        if red_checks != black_checks:
            return ("0-1" if red_checks else "1-0"), "连续长将"
        return "1/2-1/2", "三次重复（简化判定）"
    if no_capture >= 120:
        return "1/2-1/2", "连续 60 回合未吃子（简化判定）"
    return None


def speak(text):
    if not text:
        return

    def read():
        command = (
            '[Console]::InputEncoding = [Text.UTF8Encoding]::new(); '
            'Add-Type -AssemblyName System.Speech; '
            '$voice = [System.Speech.Synthesis.SpeechSynthesizer]::new(); '
            '$zh = $voice.GetInstalledVoices() | Where-Object '
            '{ $_.Enabled -and $_.VoiceInfo.Culture.TwoLetterISOLanguageName -eq "zh" } | Select-Object -First 1; '
            'if ($zh) { $voice.SelectVoice($zh.VoiceInfo.Name) }; $voice.Speak([Console]::In.ReadToEnd()); $voice.Dispose()'
        )
        try:
            subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                           input=text[:500], text=True, encoding="utf-8", timeout=25,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            pass

    Thread(target=read, daemon=True).start()

