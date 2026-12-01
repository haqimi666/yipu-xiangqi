from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
import struct
import tempfile

import bookdb
from model import FULL_INIT_FEN, coord, parse_position, squares, xqb_orientation


INITIAL_KEY = 7101337512282506414
SCHEMA = """
CREATE TABLE bhobk (
    id INTEGER PRIMARY KEY AUTOINCREMENT, vkey INTEGER, vmove INTEGER,
    vscore INTEGER, vwin INTEGER, vdraw INTEGER, vlost INTEGER,
    vvalid INTEGER, vmemo BLOB, vindex INTEGER
);
CREATE INDEX idxkey ON bhobk(vkey);
"""
FIELDS = "vkey,vmove,vscore,vwin,vdraw,vlost,vvalid,vmemo,vindex"


def position_id(board):
    return " ".join(board.to_fen().split()[:2])


def mapping(path=None):
    output = {position_id(parse_position(FULL_INIT_FEN)): INITIAL_KEY}
    if path is None:
        return output
    document = Path(path)
    if document.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("OBK 映射文件过大")
    rows = json.loads(document.read_text(encoding="utf-8-sig"))
    for fen, token in rows.items():
        key = int(token, 0) if isinstance(token, str) else int(token)
        if not 0 <= key < 2**64:
            raise ValueError("OBK 哈希需要是 64 位无符号整数")
        point = position_id(parse_position(fen))
        if point in output and output[point] != key:
            raise ValueError("映射与已验证的 OBK 开局键冲突")
        output[point] = key
    return output


def database_key(value):
    if value < 2**63:
        return value
    result = struct.unpack(">d", value.to_bytes(8,"big"))[0]
    if not math.isfinite(result):
        raise ValueError("该 OBK 哈希在标准 SQLite 中无法作为实数查询")
    return result


def obk_move(move):
    (x,y),(a,b) = squares(move)
    before = (12-y) * 16 + x + 3
    after = (12-b) * 16 + a + 3
    return before << 8 | after


def parsed_move(code):
    def point(value):
        x,y = (value & 15)-3,12-(value >> 4)
        if not 0<=x<=8 or not 0<=y<=9:
            raise ValueError("OBK 着法坐标超出棋盘")
        return coord((x,y))
    return point(code >> 8) + point(code & 255)


def obk_rows(connection, board, key):
    query = f"SELECT {FIELDS} FROM bhobk WHERE vkey=? ORDER BY vvalid DESC,vscore DESC,id"
    rows = connection.execute(query,(database_key(key),)).fetchall()
    output=[]
    for _key,encoded,score,win,draw,lost,valid,memo,_index in rows:
        if not isinstance(encoded,int):
            continue
        try:
            move=parsed_move(encoded)
            start,end=squares(move)
        except ValueError:
            continue
        if not board.is_valid_move(start,end) or board.leaves_king_in_check(start,end):
            continue
        if isinstance(memo,bytes):
            memo=memo.rstrip(bytes((0,))).decode("gb18030",errors="replace")
        output.append((move,score or 0,win or 0,draw or 0,lost or 0,valid or 0,memo or ""))
    return output


def query(path, board):
    key = mapping().get(position_id(board))
    if key is None:
        raise ValueError("当前局面缺少已验证的 OBK 索引，标准开局可查询")
    with closing(bookdb.open_read(path)) as db:
        return obk_rows(db,board,key)


def convert(source, destination, positions):
    source,destination=Path(source),Path(destination)
    importing=source.suffix.lower()==".obk"
    if destination.exists() or source.resolve()==destination.resolve():
        raise ValueError("请指定新文件名，已有开局库不会被覆盖")
    handle=tempfile.NamedTemporaryFile(dir=destination.parent,suffix=".tmp",delete=False)
    temporary=Path(handle.name)
    handle.close()
    count=0
    try:
        with closing(bookdb.open_read(source)) as old, closing(sqlite3.connect(temporary)) as new:
            new.executescript(bookdb.SCHEMA if importing else SCHEMA)
            seen=set()
            for fen,index in positions.items():
                board=parse_position(fen)
                key,rotate,mirror=xqb_orientation(board)
                if importing:
                    for move,*data in obk_rows(old,board,index):
                        code=bookdb.pack_move(move,rotate,mirror)
                        if (key,code) in seen:
                            continue
                        seen.add((key,code))
                        new.execute(f"INSERT INTO book({bookdb.SELECT_FIELDS}) VALUES (?,?,?,?,?,?,?,?)",
                                    (key,code,*data))
                        count+=1
                else:
                    for _,value,score,win,draw,lost,valid,note in old.execute(
                        f"SELECT {bookdb.SELECT_FIELDS} FROM book WHERE key=? ORDER BY id",(key,)):
                        move=bookdb.unpack_move(value,rotate,mirror)
                        code=obk_move(move)
                        if (index,code) in seen:
                            continue
                        seen.add((index,code))
                        memo=(note or "").encode("gb18030")
                        new.execute(f"INSERT INTO bhobk({FIELDS}) VALUES (?,?,?,?,?,?,?,?,?)",
                                    (database_key(index),code,score,win,draw,lost,valid,memo,None))
                        count+=1
            total=old.execute("SELECT count(*) FROM "+("bhobk" if importing else "book")).fetchone()[0]
            new.commit()
        if not count:
            raise ValueError("源开局库没有与已知局面相匹配的着法")
        temporary.rename(destination)
        return count,total
    finally:
        temporary.unlink(missing_ok=True)

