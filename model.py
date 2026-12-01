from dataclasses import dataclass, field
from pathlib import Path
import re
import struct
import sys
import tempfile


if not getattr(sys, "frozen", False):
    source = Path(__file__).resolve().parent
    vendor = source / "vendor"
    local_deps = source.parent / "xiangqi-branches"
    if vendor.is_dir():
        sys.path.insert(0, str(vendor))
    elif local_deps.is_dir():
        sys.path[:0] = [str(local_deps / "upstream" / "src"), str(local_deps / "deps")]

from cchess import Book, ChessBoard, FULL_INIT_FEN
from cchess.io_xqf import XQFWriter


FULLWIDTH_NUMBERS = str.maketrans("123456789", "１２３４５６７８９")


def chinese_notation(text):
    return text.translate(FULLWIDTH_NUMBERS)


def chinese_variation(board, moves):
    trial = board.copy()
    titles = []
    for move in moves:
        try:
            start, end = squares(move)
        except ValueError:
            break
        if not trial.is_valid_move(start, end) or trial.leaves_king_in_check(start, end):
            break
        played = trial.move(start, end, check=False)
        titles.append(chinese_notation(played.to_text()))
    return " ".join(titles)


@dataclass(eq=False)
class Position:
    board: ChessBoard
    parent: "Position | None" = None
    move: str = ""
    title: str = ""
    note: str = ""
    children: list["Position"] = field(default_factory=list)
    evaluation: int | None = None
    elapsed_ms: int | None = None
    mate: int | None = None

    def line(self):
        route = []
        current = self
        while current.parent is not None:
            route.append(current.move)
            current = current.parent
        route.reverse()
        return route

    def is_main_line(self):
        current = self
        while current.parent is not None:
            parent = current.parent
            if parent.children[0] is not current:
                return False
            current = parent
        return True


class Study:
    def __init__(self, fen=FULL_INIT_FEN):
        self.root = Position(parse_position(fen))
        self.info = {}

    @staticmethod
    def play(position, move):
        existing = next((node for node in position.children if node.move == move), None)
        if existing is not None:
            return existing
        start, end = squares(move)
        original = position.board
        if not original.is_valid_move(start, end) or original.leaves_king_in_check(start, end):
            raise ValueError("这一步不符合象棋走法")
        board = original.copy()
        made = board.move(start, end, check=False)
        node = Position(board, position, move, made.to_text())
        position.children.append(node)
        return node

    @classmethod
    def load(cls, path):
        path = Path(path)
        if path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("单局棋谱文件不能超过 8 MB")
        if path.suffix.lower() == ".pgn":
            return cls.load_pgn(path)
        if path.suffix.lower() in (".che", ".mxq"):
            from legacy import load_record
            return load_record(path)
        book = Book.read_from(path)
        if book is None:
            raise ValueError("无法读取棋谱")
        result = cls(book.init_board.to_fen())
        result.info = dict(book.info)
        read_annotation(result.root, book.annote or "")
        pending = [(result.root, book.get_children())]
        while pending:
            parent, options = pending.pop()
            for move in options:
                node = cls.play(parent, move.to_iccs())
                read_annotation(node, move.annote or "")
                next_move = move.next_move
                if next_move is not None:
                    pending.append((node, next_move.get_variations(include_me=True)))
        return result

    @classmethod
    def load_pgn(cls, path):
        binary = path.read_bytes()
        try:
            text = binary.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = binary.decode("gb18030")
        tags = re.compile(r'^\s*\[(\w+)\s+"((?:\\.|[^"\\\r\n])*)"\]\s*$', re.MULTILINE)
        metadata = {name.lower(): re.sub(r'\\([\\"])', r'\1', value) for name, value in tags.findall(text)}
        result = cls(metadata.get("fen", FULL_INIT_FEN))
        result.info = metadata
        current, stack = result.root, []
        tokens = re.compile(r"\{[^}]*\}|;[^\r\n]*|[()]|\$\d+|\d+\.(?:\.\.)?|[^\s{}();]+")
        for token in tokens.findall(tags.sub("", text)):
            if token in ("1-0", "0-1", "1/2-1/2", "*"):
                if not stack:
                    result.info.setdefault("result", token)
                    break
                continue
            if token.startswith(("{", ";")):
                note = token[1:-1] if token[0] == "{" else token[1:]
                read_annotation(current, note.strip())
            elif token == "(":
                if current.parent is None:
                    raise ValueError("棋谱变着缺少分叉前的走法")
                stack.append(current)
                current = current.parent
            elif token == ")":
                if not stack:
                    raise ValueError("棋谱的变着括号不匹配")
                current = stack.pop()
            elif not token.startswith("$") and not re.fullmatch(r"\d+\.+|[!?]+", token):
                move = token.rstrip("+#?!").lower().replace("-", "").replace("x", "")
                if not re.fullmatch(r"[a-i]\d[a-i]\d", move):
                    translated = current.board.copy().move_text(token.rstrip("+#?!"))
                    if translated is None:
                        raise ValueError(f"无法识别棋谱着法 {token}")
                    move = translated.to_iccs()
                current = cls.play(current, move)
        if stack:
            raise ValueError("棋谱的变着括号没有闭合")
        return result

    def save_xqf(self, path):
        book = Book(self.root.board)
        book.info.update(self.info)
        payload = bytearray(XQFWriter(book).header)

        def encode(start, end, has_next, has_variation, comment, reserved=0):
            raw = comment.encode("gbk")
            flags = (0xF0 if has_next else 0) | (0x0F if has_variation else 0)
            payload.extend(struct.pack("<BBBBI", 24 + start, 32 + end, flags, reserved, len(raw)))
            payload.extend(raw)

        encode(0, 0, bool(self.root.children), False, annotation(self.root), 255)
        pending = [(node, i + 1 < len(self.root.children))
                   for i, node in reversed(list(enumerate(self.root.children)))]
        while pending:
            node, has_variation = pending.pop()
            (x, y), (a, b) = squares(node.move)
            encode(x * 10 + y, a * 10 + b, bool(node.children), has_variation, annotation(node))
            pending.extend((child, i + 1 < len(node.children))
                           for i, child in reversed(list(enumerate(node.children))))
        write_atomic(path, payload)

    def save_pgn(self, path):
        def escape(value):
            return str(value).replace('\\', '\\\\').replace('"', '\\"').replace('\r', ' ').replace('\n', ' ')

        outcome = self.info.get("result", "*")
        if outcome not in ("1-0", "0-1", "1/2-1/2"):
            outcome = "*"
        tags = {"Game": "Chinese Chess", "Format": "ICCS", "Result": outcome, "FEN": engine_fen(self.root.board)}
        for label in ("Event", "Site", "Date", "Red", "Black", "Round"):
            content = self.info.get(label.lower())
            if content:
                tags[label] = content
        headers = "\n".join(f'[{label} "{escape(value)}"]' for label, value in tags.items())
        root_note = annotation(self.root)
        text = ["{" + root_note.replace("{", "(").replace("}", ")") + "}"] if root_note else []
        to_move = int(self.root.board.to_fen().split()[1] == "b")
        pending = [(self.root, 0, to_move, True)]
        while pending:
            item = pending.pop()
            if isinstance(item, str):
                text.append(item)
                continue
            parent, index, ply, alternatives = item
            if not parent.children:
                continue
            node = parent.children[index]
            notation = node.move[:2].upper() + "-" + node.move[2:].upper()
            text.extend((f"{1 + ply//2}{'...' if ply % 2 else '.'}", notation))
            note = annotation(node)
            if note:
                text.append("{" + note.replace("{", "(").replace("}", ")") + "}")
            pending.append((node, 0, ply + 1, True))
            if alternatives:
                for sibling in range(len(parent.children) - 1, 0, -1):
                    pending.extend((")", (parent, sibling, ply, False), "("))
        text.append(outcome)
        write_atomic(path, (headers + "\n\n" + " ".join(text) + "\n").encode("utf-8-sig"))

    def text_record(self, position):
        line = []
        node = position
        while node.parent is not None:
            line.append(node)
            node = node.parent
        line.reverse()
        node = position
        while node.children:
            node = node.children[0]
            line.append(node)

        fen = engine_fen(self.root.board)
        text = [f'[FEN "{fen}"]']
        first_ply = int(fen.split()[1] == "b")
        for ply, move in enumerate(line, first_ply):
            notation = chinese_notation(move.title)
            if ply % 2 == 0:
                text.append(f"{1 + ply//2:2d}. {notation}")
            elif ply == first_ply:
                text.append(f"{1 + ply//2:2d}... {notation}")
            else:
                text.append(f"    {notation}")
        result = self.info.get("result", "*")
        if result not in ("1-0", "0-1", "1/2-1/2") or not position.is_main_line():
            result = "*"
        text.append(" " + result)
        return "\n".join(text) + "\n"


def write_atomic(path, contents):
    path = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(contents)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


METADATA_TAG = re.compile(r"\[%(emt_ms|eval_cp|eval_mate) (-?\d+)\]")


def annotation(node):
    fields = [node.note] if node.note else []
    if node.elapsed_ms is not None:
        fields.append(f"[%emt_ms {node.elapsed_ms}]")
    if node.mate is not None:
        fields.append(f"[%eval_mate {node.mate}]")
    elif node.evaluation is not None:
        fields.append(f"[%eval_cp {node.evaluation}]")
    return "\n".join(fields)


def read_annotation(node, text):
    for field, value in METADATA_TAG.findall(text):
        if field == "emt_ms":
            node.elapsed_ms = max(0, int(value))
        elif field == "eval_cp":
            node.evaluation = int(value)
            node.mate = None
        else:
            node.mate = int(value)
            node.evaluation = None
    clean = METADATA_TAG.sub("", text).strip()
    node.note = "\n".join(filter(None, (node.note, clean)))


def parse_position(fen):
    tokens = fen.split()
    if len(tokens) < 2 or tokens[1] not in ("w", "b", "r"):
        raise ValueError("FEN 需要棋盘和行棋方，红方 w，黑方 b")
    rows = tokens[0].split("/")
    if len(rows) != 10 or any(
        not re.fullmatch(r"[rnbakcpRNBAKCP1-9]+", row)
        or sum(int(c) if c.isdigit() else 1 for c in row) != 9 for row in rows
    ):
        raise ValueError("FEN 棋盘需要 10 行，每行 9 格")
    return ChessBoard(f"{tokens[0]} {'w' if tokens[1] == 'r' else tokens[1]} - - 0 1")


def squares(move):
    if not re.fullmatch(r"[a-i][0-9][a-i][0-9]", move):
        raise ValueError("无效的 ICCS 坐标")
    return (ord(move[0]) - 97, int(move[1])), (ord(move[2]) - 97, int(move[3]))


def coord(point):
    return f"{chr(97 + point[0])}{point[1]}"


def engine_fen(board):
    return " ".join(board.to_fen().split()[:2]) + " - - 0 1"


def practice_study():
    study = Study()
    cannon = study.play(study.root, "h2e2")
    main = study.play(cannon, "h9g7")
    knight = study.play(main, "h0g2")
    study.play(knight, "i9i8")
    study.play(main, "b0c2")
    reply = study.play(cannon, "h7e7")
    study.play(reply, "h0g2")
    study.play(study.root, "c3c4")
    return study, main


PIECE_CODES = {**dict(zip("RNBAKCP", range(1, 8))), **dict(zip("rnbakcp", range(9, 16)))}


def xqb_orientation(board):
    layout, turn, *_ = board.to_fen().split()
    rotate = turn == "b"
    if rotate:
        layout = layout.swapcase()
    cells = tuple(code for char in layout for code in
                  ([-1] * int(char) if char.isdigit() else [PIECE_CODES[char]] if char != "/" else []))
    if rotate:
        cells = cells[::-1]
    reflected = tuple(value for at in range(0, 90, 9) for value in reversed(cells[at:at+9]))
    mirror = reflected > cells
    bits = "".join("0" if c == -1 else "1" + f"{c:04b}" for c in max(cells, reflected))
    size = (len(bits) + 7) // 8
    key = int(bits.ljust(size * 8, "0"), 2).to_bytes(size, "big")
    return key, rotate, mirror


def book_lookup(path, board):
    from bookdb import query
    return [(move, score, win, draw, lost, memo)
            for move, score, win, draw, lost, valid, memo in query(path, board) if valid]
