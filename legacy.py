from pathlib import Path
import re

from model import Study, coord


def apply_moves(study, moves):
    node = study.root
    for index, move in enumerate(moves, 1):
        try:
            node = Study.play(node, move)
        except ValueError as exc:
            raise ValueError(f"第 {index} 步无法回放：{move}") from exc
    return node


def read_che(data):
    # QQ .che stores 2 header integers followed by ten integers per move.
    fields = [int(n) for n in re.findall(rb"\d+", data)]
    if len(fields) < 2 or not 0 < fields[1] <= 10000 or len(fields) < 2 + 10 * fields[1]:
        raise ValueError("CHE 文件的棋步数或数据长度不正确")
    moves = []
    for at in range(2, 2 + 10 * fields[1], 10):
        y, x, target_y, target_x = fields[at + 3:at + 7]
        moves.append(coord((x, y)) + coord((target_x, target_y)))
    study = Study()
    apply_moves(study, moves)
    return study


def read_mxq(data):
    # Each MXQ field is prefixed by an unsigned byte length.
    records = []
    offset = 0
    while offset < len(data):
        length = data[offset]
        offset += 1
        if offset + length > len(data):
            raise ValueError("MXQ 条目意外结束")
        records.append(data[offset:offset + length])
        offset += length
    if len(records) < 13:
        raise ValueError("MXQ 文件缺少棋谱记录")
    study = Study()
    for label, record in zip(("site", "date", "event", "redelo", "blackelo"), records):
        study.info[label] = record.decode("gb18030", errors="replace")
    event = study.info["event"]
    outcome = re.fullmatch(r"(.*)-([胜勝和负負敗败])-(.*)", event)
    if outcome:
        red, result, black = outcome.groups()
        study.info.update(red=red, black=black, result="1/2-1/2" if result == "和" else
                          ("1-0" if result in "胜勝" else "0-1"))
    moves = []
    ended = False
    for row in records[12:]:
        if row == b"Ends":
            ended = True
            break
        matched = re.fullmatch(rb"([0-8])([A-J]).([0-8])([A-J]).*", row)
        if not matched:
            raise ValueError("MXQ 中有无法识别的坐标")
        col, rank, dst_col, dst_rank = matched.groups()
        moves.append(coord((int(col), rank[0]-65)) + coord((int(dst_col), dst_rank[0]-65)))
    if not ended:
        raise ValueError("MXQ 文件缺少结束标记")
    last = apply_moves(study, moves)
    last.note = records[10].decode("gb18030", errors="replace")
    return study


def load_record(path):
    path = Path(path)
    binary = path.read_bytes()
    return read_che(binary) if path.suffix.lower() == ".che" else read_mxq(binary)

