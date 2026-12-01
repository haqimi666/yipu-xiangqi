from dataclasses import dataclass
import json
import random
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ENDPOINT = "https://www.chessdb.cn/chessdb.php"


@dataclass(frozen=True)
class Candidate:
    move: str
    score: int | None
    rank: int
    note: str


def candidates(board, *, timeout=8):
    fen = " ".join(board.to_fen().split()[:2])
    url = ENDPOINT + "?" + urlencode({"action": "queryall", "board": fen, "json": 1})
    request = Request(url, headers={"User-Agent": "Yipu-Xiangqi/0.2"})
    with urlopen(request, timeout=timeout) as response:
        body = response.read(512 * 1024 + 1)
    if len(body) > 512 * 1024:
        raise ValueError("云库回复超出预期大小")
    result = json.loads(body)
    status = result.get("status")
    if status in ("unknown", "checkmate", "stalemate", "nobestmove"):
        return []
    if status != "ok":
        raise ValueError(f"云库返回状态 {status or '未知'}")
    output = []
    seen = set()
    for row in result.get("moves", []):
        move = row.get("uci")
        if not isinstance(move, str) or re.fullmatch(r"[a-i][0-9][a-i][0-9]", move) is None or move in seen:
            continue
        seen.add(move)
        score = row.get("score")
        rank = row.get("rank")
        output.append(Candidate(move, score if isinstance(score, int) else None,
                                rank if isinstance(rank, int) else -1, str(row.get("note", ""))[:80]))
    return output


def choose(rows, mode):
    known = [row for row in rows if row.score is not None and row.rank >= 1]
    if not known:
        return None
    if mode == "合理着法":
        return random.choice(known)
    if mode == "最佳着法":
        return max(known, key=lambda row: (row.rank, row.score))
    return None

