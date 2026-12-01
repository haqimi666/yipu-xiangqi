from palette import ACCENT, FONT


PIECES = dict(zip("RNBAKCP", "俥傌相仕帥炮兵")) | dict(zip("rnbakcp", "車馬象士將砲卒"))


def draw_board(canvas, board, palette, *, flipped=False, selected=None, last=(), targets=()):
    width, height = canvas.winfo_width(), canvas.winfo_height()
    step = min((width - 86) / 8, (height - 78) / 9, 66)
    if step < 10:
        return {}, 0
    x0, y0 = (width - 8 * step) / 2, (height - 9 * step) / 2 - 4
    board_bg, line, disk, red_piece, black_piece = palette
    canvas.delete("all")
    canvas.create_rectangle(x0 - 16, y0 - 15, x0 + 8*step + 21, y0 + 9*step + 22,
                            fill="#e0e6d9", outline="")
    canvas.create_rectangle(x0 - 20, y0 - 18, x0 + 8*step + 20, y0 + 9*step + 18,
                            fill=board_bg, outline="#a98754")
    canvas.create_rectangle(x0 - 12, y0 - 11, x0 + 8*step + 12, y0 + 9*step + 11, outline="#aa8554")

    def point(column, row):
        return (x0 + column*step, y0 + row*step)

    for row in range(10):
        canvas.create_line(*point(0, row), *point(8, row), fill=line)
    for column in range(9):
        if column in (0, 8):
            canvas.create_line(*point(column, 0), *point(column, 9), fill=line)
        else:
            canvas.create_line(*point(column, 0), *point(column, 4), fill=line)
            canvas.create_line(*point(column, 5), *point(column, 9), fill=line)
    for row in (0, 7):
        canvas.create_line(*point(3, row), *point(5, row+2), fill=line)
        canvas.create_line(*point(5, row), *point(3, row+2), fill=line)
    river_font = (FONT, max(12, round(step * 0.29)), "bold")
    canvas.create_text(*point(2.3, 4.5), text="楚 河", font=river_font, fill="#785c39")
    canvas.create_text(*point(5.7, 4.5), text="漢 界", font=river_font, fill="#785c39")

    radius = step * 0.345
    centers = {(x, y): point(8-x, y) if flipped else point(x, 9-y) for y in range(10) for x in range(9)}
    piece_font = (FONT, max(13, round(step*0.37)), "bold")
    for square, (x, y) in centers.items():
        if square == selected or square in last:
            outer = radius + 4
            canvas.create_oval(x-outer, y-outer, x+outer, y+outer,
                               outline=ACCENT if square == selected else "#9c753f", width=3 if square == selected else 2)
        code = board.get_fench(square)
        if code in PIECES:
            r = radius
            canvas.create_oval(x-r+2, y-r+3, x+r+2, y+r+3, fill="#9e845d", outline="")
            canvas.create_oval(x-r, y-r, x+r, y+r, fill=disk, outline="#7b7157")
            canvas.create_oval(x-r+3, y-r+3, x+r-3, y+r-3, outline="#c3a478")
            canvas.create_text(x, y-0.5, text=PIECES[code], fill=red_piece if code.isupper() else black_piece,
                               font=piece_font)
        if square in targets:
            empty = code not in PIECES
            marker = 4 if empty else radius + 2
            canvas.create_oval(x-marker, y-marker, x+marker, y+marker,
                               fill=ACCENT if empty else "", outline=ACCENT, width=2)
    return centers, radius


def square_at(centers, radius, x, y):
    if not centers:
        return None
    distance, square = min(((x-cx)**2 + (y-cy)**2, square) for square, (cx, cy) in centers.items())
    return square if distance <= (radius * 1.35)**2 else None
