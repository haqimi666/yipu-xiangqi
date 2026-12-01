from contextlib import closing
from pathlib import Path
import sqlite3
import zipfile

from model import coord, squares, xqb_orientation


SCHEMA = """
CREATE TABLE IF NOT EXISTS book (
    id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
    key BLOB, move INTEGER, score INTEGER, win INTEGER, draw INTEGER,
    lost INTEGER, valid INTEGER, memo TEXT
);
CREATE INDEX IF NOT EXISTS idxkey ON book(key);
CREATE TABLE IF NOT EXISTS information (name TEXT, value TEXT);
INSERT INTO information SELECT 'version', '1'
    WHERE NOT EXISTS (SELECT 1 FROM information WHERE name='version');
INSERT INTO information SELECT 'type', 'xiangqi'
    WHERE NOT EXISTS (SELECT 1 FROM information WHERE name='type');
"""
SELECT_FIELDS = '"key",move,score,win,draw,lost,valid,memo'


def open_read(path):
    path = Path(path).resolve()
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as package:
            books = [member for member in package.infolist() if member.filename.lower().endswith(".xqb")]
            if len(books) != 1 or books[0].file_size > 128 * 1024 * 1024:
                raise ValueError("ZIP 中需要有一个 128 MB 以内的 XQB 开局库")
            data = package.read(books[0])
        connection = sqlite3.connect(":memory:")
        try:
            connection.deserialize(data)
        except Exception:
            connection.close()
            raise
    else:
        connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    connection.execute("pragma trusted_schema=off")
    connection.execute("pragma query_only=on")
    return connection


def transform(point, rotate, mirror):
    x, y = point
    if rotate:
        x, y = 8-x, 9-y
    return (8-x if mirror else x), y


def pack_move(move, rotate, mirror):
    (a, b), (x, y) = (transform(point, rotate, mirror) for point in squares(move))
    return (9-b) << 12 | a << 8 | (9-y) << 4 | x


def unpack_move(code, rotate, mirror):
    def square(r, c):
        if r > 9 or c > 8:
            raise ValueError("开局库中有超出棋盘的坐标")
        return coord(transform((c,9-r), rotate, mirror))
    return square(code >> 12, (code >> 8) & 15) + square((code >> 4) & 15, code & 15)


def query(path, board):
    key, rotate, mirror = xqb_orientation(board)
    with closing(open_read(path)) as db:
        rows = db.execute(f"SELECT {SELECT_FIELDS} FROM book WHERE key=? ORDER BY valid DESC, score DESC, id",
                          (key,)).fetchall()
    return [(unpack_move(move, rotate, mirror), score, win, draw, lost, valid, memo)
            for _key, move, score, win, draw, lost, valid, memo in rows]


def create(path):
    path = Path(path)
    # Exclusive create prevents an existing library from being replaced.
    with path.open("xb"):
        pass
    with closing(sqlite3.connect(path)) as db:
        db.executescript(SCHEMA)


def open_write(path):
    path = Path(path).resolve()
    if path.suffix.lower() != ".xqb":
        raise ValueError("请选择可编辑的 XQB 文件")
    db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=5)
    db.execute("pragma trusted_schema=off")
    return db


def update(path, board, move, score, win, draw, lost, valid, note):
    key, rotate, mirror = xqb_orientation(board)
    code = pack_move(move, rotate, mirror)
    with closing(open_write(path)) as db, db:
        cursor = db.execute("UPDATE book SET score=?,win=?,draw=?,lost=?,valid=?,memo=? WHERE key=? AND move=?",
                            (score, win, draw, lost, int(valid), note, key, code))
        if cursor.rowcount == 0:
            db.execute(f"INSERT INTO book({SELECT_FIELDS}) VALUES(?,?,?,?,?,?,?,?)",
                       (key, code, score, win, draw, lost, int(valid), note))


def delete(path, board, move):
    key, rotate, mirror = xqb_orientation(board)
    with closing(open_write(path)) as db, db:
        db.execute("DELETE FROM book WHERE key=? AND move=?", (key, pack_move(move, rotate, mirror)))


def merge(destination, source):
    if Path(destination).resolve() == Path(source).resolve():
        raise ValueError("合并源和目标是同一个文件")
    count = 0
    with closing(open_read(source)) as other, closing(open_write(destination)) as db, db:
        for row in other.execute(f"SELECT {SELECT_FIELDS} FROM book"):
            if db.execute("SELECT 1 FROM book WHERE key=? AND move=? LIMIT 1", row[:2]).fetchone():
                continue
            db.execute(f"INSERT INTO book({SELECT_FIELDS}) VALUES(?,?,?,?,?,?,?,?)", row)
            count += 1
    return count


def record_studies(path, studies):
    stored = 0
    with closing(open_write(path)) as db, db:
        for study in studies:
            result = study.info.get("result")
            stack = [study.root]
            visited = set()
            while stack:
                parent = stack.pop()
                key, rotate, mirror = xqb_orientation(parent.board)
                for child in parent.children:
                    stack.append(child)
                    code = pack_move(child.move, rotate, mirror)
                    if (key, code) in visited:
                        continue
                    visited.add((key, code))
                    if result == "1/2-1/2":
                        wins, draws, losses = 0, 1, 0
                    elif result in ("1-0", "0-1"):
                        won = (result == "1-0") != rotate
                        wins, draws, losses = int(won), 0, int(not won)
                    else:
                        wins = draws = losses = 0
                    exists = db.execute("SELECT id FROM book WHERE key=? AND move=? ORDER BY id LIMIT 1",
                                        (key, code)).fetchone()
                    if exists:
                        db.execute("UPDATE book SET win=coalesce(win,0)+?,draw=coalesce(draw,0)+?,"
                                   "lost=coalesce(lost,0)+? WHERE id=?", (wins, draws, losses, exists[0]))
                    else:
                        db.execute(f"INSERT INTO book({SELECT_FIELDS}) VALUES(?,?,?,?,?,?,?,?)",
                                   (key, code, 0, wins, draws, losses, 1, child.note))
                    stored += 1
    return stored

