from collections import defaultdict
import csv
from dataclasses import replace
import io
from itertools import combinations
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from time import monotonic

from model import Study, engine_fen, write_atomic
from settings import result_of
from uci import Analysis, MOVE


class League:
    def __init__(self, competitors, rounds, depth, ply_limit, directory, time_plan, opening_fens=(), *,
                 repetition_rule=None, cycles=True):
        if len({engine.label for engine in competitors}) != len(competitors):
            competitors = [replace(engine, name=f"{engine.label}（{index}）")
                           for index, engine in enumerate(competitors, 1)]
        self.events = Queue()
        self.stop = Event()
        self.active = None
        self.repetition_rule = repetition_rule
        self.cycles = cycles
        self.thread = Thread(target=self.run, daemon=True,
                             args=(competitors, rounds, depth, ply_limit, Path(directory), time_plan, opening_fens))
        self.thread.start()

    def find_move(self, engine, study, node, depth, move_ms):
        search = Analysis(engine, engine_fen(study.root.board), node.line(), depth, 1,
                          current_fen=engine_fen(node.board), move_ms=move_ms, repetition_rule=self.repetition_rule)
        self.active = search
        best = None
        error = None
        try:
            while not self.stop.is_set():
                try:
                    name, value = search.events.get(timeout=0.1)
                except Empty:
                    continue
                if name == "best":
                    best = value
                elif name == "error":
                    error = value
                elif name == "done":
                    break
        finally:
            if self.stop.is_set():
                search.cancel.set()
            search.thread.join(timeout=3)
            self.active = None
        return best, error

    def run(self, competitors, rounds, depth, ply_limit, directory, time_plan, opening_fens):
        try:
            directory.mkdir(parents=True, exist_ok=False)
            table = defaultdict(lambda: [0, 0, 0])
            for engine in competitors:
                table[engine.label]
            pairs = tuple(combinations(competitors, 2))
            total, number = 2 * rounds * len(pairs), 0
            for cycle in range(rounds):
                for first, second in pairs:
                    for red, black in ((first, second), (second, first)):
                        if self.stop.is_set():
                            return
                        number += 1
                        fen = opening_fens[((number-1)//2) % len(opening_fens)] if opening_fens else None
                        study = Study(fen) if fen else Study()
                        node = study.root
                        study.info.update(event="弈谱引擎联赛", red=red.label, black=black.label, round=str(number))
                        remaining = {"w": time_plan.main_seconds * 1000, "b": time_plan.main_seconds * 1000}
                        outcome, reason = "1/2-1/2", "达到最大步数"
                        self.events.put(("status", f"第 {number}/{total} 局，{red.label} 对 {black.label}"))
                        for ply in range(ply_limit):
                            if self.stop.is_set():
                                return
                            terminal = result_of(node, cycles=self.cycles)
                            if terminal:
                                outcome, reason = terminal
                                break
                            turn = node.board.to_fen().split()[1]
                            engine = black if turn == "b" else red
                            limit = time_plan.limit(ply, remaining[turn] if time_plan.main_seconds else None)
                            started = monotonic()
                            move, issue = self.find_move(engine, study, node, depth, limit)
                            elapsed = round((monotonic() - started) * 1000)
                            if self.stop.is_set():
                                return
                            if time_plan.main_seconds and elapsed > remaining[turn]:
                                outcome, reason = ("0-1" if turn == "w" else "1-0"), "超时"
                                break
                            if issue or move is None or MOVE.fullmatch(move) is None:
                                outcome, reason = ("0-1" if turn == "w" else "1-0"), issue or "引擎没有给出着法"
                                break
                            try:
                                node = Study.play(node, move)
                            except ValueError:
                                outcome, reason = ("0-1" if turn == "w" else "1-0"), "引擎给出不合法着法"
                                break
                            node.elapsed_ms = elapsed
                            remaining[turn] += time_plan.increment * 1000 - elapsed
                        if reason == "达到最大步数" and (terminal := result_of(node, cycles=self.cycles)):
                            outcome, reason = terminal
                        study.info["result"] = outcome
                        node.note = reason
                        study.save_pgn(directory / f"{number:04d}.pgn")
                        if outcome == "1-0":
                            table[red.label][0] += 1
                            table[black.label][2] += 1
                        elif outcome == "0-1":
                            table[black.label][0] += 1
                            table[red.label][2] += 1
                        else:
                            table[red.label][1] += 1
                            table[black.label][1] += 1
                        rows = sorted(((name, *t, t[0] + t[1] / 2) for name, t in table.items()),
                                      key=lambda row: (-row[-1], row[0]))
                        report = io.StringIO(newline="")
                        writer = csv.writer(report)
                        writer.writerow(("引擎", "胜", "和", "负", "积分"))
                        writer.writerows(rows)
                        write_atomic(directory / "standings.csv", report.getvalue().encode("utf-8-sig"))
                        self.events.put(("game", (number, red.label, black.label, outcome, reason, rows)))
        except (OSError, ValueError, RuntimeError) as failure:
            self.events.put(("error", str(failure)))
        finally:
            self.events.put(("done", None))

