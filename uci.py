from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
from threading import Event, Thread
from time import monotonic, sleep


MOVE = re.compile(r"[a-i][0-9][a-i][0-9]")
REPETITION_RULES = ("AsianRule", "ChineseRule", "SkyRule", "ComputerRule", "YitianRule", "AllowChase", "NoJudgement")


@dataclass(frozen=True)
class Engine:
    path: str
    protocol: str = "UCI"
    name: str = ""

    @property
    def label(self):
        return self.name or Path(self.path).stem


class Analysis:
    def __init__(self, engine, fen, moves, depth, lines, threads=1, hash_size=128, *,
                 current_fen=None, move_ms=None, ponder=False, repetition_rule=None,
                 excluded=None, alternatives=(), infinite=False):
        self.events = Queue()
        self.cancel = Event()
        self.hit = Event()
        self.finish = Event()
        self.failed = False
        self.started_at = monotonic()
        self.engine = engine if isinstance(engine, Engine) else Engine(str(engine))
        self.infinite = infinite and self.engine.protocol in ("UCI", "UCCI")
        self.thread = Thread(target=self._run, daemon=True, args=(
            fen, moves, depth, lines, threads, hash_size, current_fen, move_ms, ponder,
            repetition_rule, excluded, alternatives))
        self.thread.start()

    def _run(self, fen, moves, depth, lines, threads, hash_size, current_fen, move_ms, ponder,
             repetition_rule, excluded, alternatives):
        process = None
        incoming = Queue()
        protocol = self.engine.protocol
        try:
            path = Path(self.engine.path).resolve()
            process = subprocess.Popen([str(path)], cwd=path.parent, stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       text=True, encoding="utf-8", errors="replace",
                                       creationflags=subprocess.CREATE_NO_WINDOW)

            def pump():
                try:
                    for line in process.stdout:
                        incoming.put(line.strip())
                finally:
                    incoming.put(None)

            Thread(target=pump, daemon=True).start()

            def send(command):
                process.stdin.write(command + "\n")
                process.stdin.flush()

            def receive(seconds, awaiting_hit=False, searching=False):
                deadline = None if seconds is None else monotonic() + seconds
                stop_sent = False
                while not self.cancel.is_set() and (deadline is None or monotonic() < deadline):
                    if awaiting_hit and self.hit.is_set():
                        send("ponderhit")
                        awaiting_hit = False
                        deadline = monotonic() + max(75, (move_ms or 0)/1000 + 10)
                    if searching and self.finish.is_set() and not stop_sent:
                        send("?" if protocol == "WinBoard" else "stop")
                        stop_sent = True
                        deadline = monotonic() + 5
                    try:
                        line = incoming.get(timeout=0.10)
                    except Empty:
                        continue
                    if line is None:
                        raise RuntimeError("引擎提前退出，请检查协议、运行环境和权重")
                    yield line
                if not self.cancel.is_set():
                    raise TimeoutError("引擎响应超时")

            if protocol == "WinBoard":
                send("xboard")
                send("protover 2")
                for line in receive(10):
                    if line.startswith("feature "):
                        name = re.search(r'myname="([^"]+)"', line)
                        if name:
                            self.events.put(("name", name[1]))
                        if "done=1" in line:
                            break
                if self.cancel.is_set():
                    return
                send("force")
                send("variant xiangqi")
                layout, *fields = (current_fen or fen).split()
                layout = layout.translate(str.maketrans("NBnb", "HEhe"))
                send("setboard " + " ".join((layout, *fields)))
                send(f"sd {depth}")
                if move_ms is not None:
                    send(f"st {max(0.05, move_ms/1000):.3f}")
                send("post")
                send("go")
            else:
                handshake = "ucci" if protocol == "UCCI" else "uci"
                send(handshake)
                supported = set()
                for line in receive(10):
                    if line.startswith("id name "):
                        self.events.put(("name", line[8:]))
                    option = re.match(r"option (?:name )?(.+?) type ", line, re.I)
                    if option:
                        supported.add(option[1].lower())
                    if line == handshake + "ok":
                        break
                if self.cancel.is_set():
                    return
                if protocol == "UCCI":
                    options = {"hashsize": hash_size, "threads": threads, "multipv": lines,
                               "ponder": "true", "usemillisec": "true"}
                    for key, value in options.items():
                        if key in supported and (key != "ponder" or ponder):
                            send(f"setoption {key} {value}")
                    if (self.infinite or excluded) and supported.intersection(("usebook", "bookfiles")):
                        # Some older engines advertise bookfiles but still accept usebook.
                        send("setoption usebook false")
                else:
                    for key, value in (("MultiPV", lines), ("Threads", threads), ("Hash", hash_size),
                                       ("Ponder", "true" if ponder else "false")):
                        if key.lower() in supported:
                            send(f"setoption name {key} value {value}")
                    if "repetition rule" in supported and repetition_rule in REPETITION_RULES:
                        send(f"setoption name Repetition Rule value {repetition_rule}")
                    if excluded and "ownbook" in supported:
                        send("setoption name OwnBook value false")
                send("isready")
                for line in receive(12):
                    if line == "readyok":
                        break
                if self.cancel.is_set():
                    return
                send("position fen " + fen + (" moves " + " ".join(moves) if moves else ""))
                if excluded and protocol == "UCCI":
                    send(f"banmoves {excluded}")
                constraints = "infinite" if self.infinite else f"depth {depth}"
                go = "go" + (" ponder" if ponder else "") + " " + constraints
                if move_ms is not None:
                    if protocol == "UCI":
                        go += f" movetime {move_ms}"
                    else:
                        value = move_ms if "usemillisec" in supported else max(1, round(move_ms/1000))
                        go += f" time {value} movestogo 1"
                if alternatives and protocol == "UCI":
                    go += " searchmoves " + " ".join(alternatives)
                send(go)

            search_timeout = None if self.infinite else 600 if ponder else max(75, (move_ms or 0)/1000 + 10)
            for line in receive(search_timeout, awaiting_hit=ponder, searching=True):
                if line == "nobestmove":
                    break
                if line.startswith(("bestmove ", "move ")):
                    parts = line.split()
                    if excluded and protocol != "WinBoard" and parts[1] == excluded:
                        raise ValueError("引擎未执行变招限制")
                    if len(parts) > 3 and parts[2] == "ponder" and MOVE.fullmatch(parts[3]):
                        self.events.put(("ponder", parts[3]))
                    self.events.put(("best", parts[1]))
                    break
                if protocol == "WinBoard":
                    thinking = re.match(r"(\d+)\s+(-?\d+)\s+\d+\s+\d+\s+(.+)", line)
                    if thinking:
                        route = [move for move in thinking[3].split() if MOVE.fullmatch(move)]
                        if route:
                            self.events.put(("line", (1, int(thinking[1]), "cp", int(thinking[2]), route, None)))
                    continue
                if line.startswith("info ") and " pv " in line:
                    depth_value = re.search(r"\bdepth (\d+)", line)
                    score = re.search(r"\bscore (?:(cp|mate) )?([+-]?\d+)(?: (lowerbound|upperbound))?(?=\s|$)", line)
                    rank = re.search(r"\bmultipv (\d+)", line)
                    route = line.split(" pv ", 1)[1].split()
                    if excluded and route[:1] == [excluded]:
                        continue
                    if depth_value and score and (not score[3] or self.infinite):
                        self.events.put(("line", (int(rank[1]) if rank else 1, int(depth_value[1]),
                                                  score[1] or "cp", int(score[2]), route, score[3])))
        except (OSError, RuntimeError, ValueError) as error:
            if not self.cancel.is_set():
                self.events.put(("error", str(error)))
        finally:
            if process is not None:
                if process.poll() is None:
                    try:
                        prefix = "?" if protocol == "WinBoard" else "stop"
                        process.stdin.write(prefix + "\nquit\n")
                        process.stdin.flush()
                        process.wait(timeout=2)
                    except (OSError, subprocess.TimeoutExpired):
                        process.kill()
                        process.wait()
                process.stdin.close()
                process.stdout.close()
            self.events.put(("done", None))


class AnalysisGroup:
    def __init__(self, engines, *args, **kwargs):
        self.started_at = monotonic()
        self.jobs = [Analysis(engine, *args, **kwargs) for engine in engines]
        self.infinite = any(job.infinite for job in self.jobs)
        self.finish = self.jobs[0].finish
        self.events = Queue()
        self.cancel = Event()
        self.failed = False
        self.primary_best = None
        self.thread = Thread(target=self._forward, daemon=True)
        self.thread.start()

    def _forward(self):
        pending = {index: job for index, job in enumerate(self.jobs)}
        while pending and not self.cancel.is_set():
            for index, job in tuple(pending.items()):
                while True:
                    try:
                        name, value = job.events.get_nowait()
                    except Empty:
                        break
                    if name == "done":
                        pending.pop(index, None)
                        break
                    if name == "line":
                        self.events.put(("group_line", (index, *value)))
                    elif name == "best":
                        if index == 0:
                            self.primary_best = value
                        self.events.put(("group_best", (index, value)))
                    elif index == 0 or name == "error":
                        self.events.put((name, value))
            if pending:
                sleep(0.04)
        if self.cancel.is_set():
            for job in self.jobs:
                job.cancel.set()
        for job in self.jobs:
            job.thread.join(timeout=3)
        self.events.put(("done", None))

