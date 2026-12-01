from dataclasses import fields
from pathlib import Path
import re
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter.font import nametofont

from board_view import PIECES, draw_board, square_at
from model import FULL_INIT_FEN, parse_position
from palette import INK, PAPER
from settings import DEFAULT_KEYS, PALETTES, SHORTCUT, TimePlan
from uci import Engine, REPETITION_RULES


def entry(master, row, label, value, width=20):
    ttk.Label(master, text=label).grid(row=row, column=0, sticky="w", padx=(3, 10), pady=3)
    var = tk.StringVar(value=value, master=master)
    ttk.Entry(master, textvariable=var, width=width).grid(row=row, column=1, sticky="ew", pady=3, padx=3)
    return var


class PreferencesDialog(simpledialog.Dialog):
    def __init__(self, parent, preferences, plan):
        self.preferences = preferences
        self.plan = plan
        super().__init__(parent, "弈谱设置")

    def body(self, master):
        master.columnconfigure(1, weight=1)
        ttk.Label(master, text="棋盘主题").grid(row=0, column=0, sticky="w")
        self.palette = tk.StringVar(value=self.preferences.get("theme", "竹木"), master=master)
        ttk.Combobox(master, state="readonly", textvariable=self.palette, values=tuple(PALETTES)).grid(
            row=0, column=1, sticky="ew")
        self.voice = tk.BooleanVar(value=self.preferences.get("voice", False), master=master)
        self.ponder = tk.BooleanVar(value=self.preferences.get("ponder", False), master=master)
        self.reset = tk.BooleanVar(value=False, master=master)
        for row, name, control in ((1,"朗读着法",self.voice),(2,"引擎后台思考",self.ponder),
                                    (3,"恢复默认窗口布局",self.reset)):
            ttk.Checkbutton(master, text=name, variable=control).grid(row=row,column=0,columnspan=2,sticky="w")
        labels = ("局时（秒，0 关闭）", "每步加时（秒）", "开局截止步数", "残局起始步数",
                  "开局单步秒数", "中局单步秒数", "残局单步秒数")
        self.time_vars = {}
        for row, (definition,label) in enumerate(zip(fields(TimePlan),labels), 4):
            self.time_vars[definition.name] = entry(master, row, label, getattr(self.plan, definition.name))
        self.keys = {}
        key_labels = ("开局", "上一步", "下一步", "末局", "打开棋谱", "保存棋谱")
        configured = self.preferences.get("keys", DEFAULT_KEYS)
        for row, (name, label) in enumerate(zip(DEFAULT_KEYS, key_labels), 11):
            self.keys[name] = entry(master, row, f"{label}快捷键", configured.get(name, DEFAULT_KEYS[name]))
        ttk.Label(master, text="皮卡鱼循环规则").grid(row=17, column=0, sticky="w", padx=3, pady=3)
        self.repetition_rule = tk.StringVar(value=self.preferences.get("repetition_rule", "AsianRule"), master=master)
        ttk.Combobox(master, state="readonly", textvariable=self.repetition_rule, values=REPETITION_RULES).grid(
            row=17, column=1, sticky="ew", padx=3, pady=3)
        return None

    def validate(self):
        try:
            timings = {name: int(field.get()) for name, field in self.time_vars.items()}
            if any(not 0 <= value <= 36000 for value in timings.values()):
                raise ValueError("计时参数需要是 0 至 36000 的整数")
            if timings["first_plies"] > timings["late_ply"]:
                raise ValueError("开局截止步数不能晚于残局起始步数")
            shortcuts = {name: value.get().strip() for name, value in self.keys.items()}
            active = [value for value in shortcuts.values() if value]
            if len(set(active)) != len(active):
                raise ValueError("快捷键不能重复绑定")
            for value in active:
                if not SHORTCUT.fullmatch(value):
                    raise ValueError(f"无法识别快捷键：{value}")
            self.result = ({"theme": self.palette.get(), "voice": self.voice.get(), "ponder": self.ponder.get(),
                            "repetition_rule": self.repetition_rule.get(), "timing": timings,
                            "keys": shortcuts}, self.reset.get())
            return True
        except ValueError as error:
            messagebox.showerror("设置无效", str(error), parent=self)
            return False


class EnginesDialog(simpledialog.Dialog):
    def __init__(self, parent, engines):
        self.engines = list(engines)
        super().__init__(parent, "引擎管理")

    def body(self, master):
        self.box = tk.Listbox(master, width=57, height=7, exportselection=False)
        self.box.pack(fill="both", expand=True, pady=(1, 8))
        self.engine_protocol = tk.StringVar(value="UCI", master=master)
        row = ttk.Frame(master)
        row.pack(fill="x")
        ttk.Combobox(row, state="readonly", width=10, textvariable=self.engine_protocol,
                     values=("UCI", "UCCI", "WinBoard")).pack(side="left", padx=(0,4))
        ttk.Button(row, text="添加引擎", command=self.add).pack(side="left")
        ttk.Button(row, text="设为首选", command=self.first).pack(side="left")
        ttk.Button(row, text="移除", command=self.remove).pack(side="left")
        self.refresh()
        return self.box

    def refresh(self, selected=0):
        self.box.delete(0, "end")
        for index, engine in enumerate(self.engines):
            self.box.insert("end", f"{'首选' if index == 0 else '副引擎'} · {engine.protocol} · {engine.label}")
        if self.engines:
            self.box.selection_set(selected)

    def add(self):
        path = filedialog.askopenfilename(parent=self, title="选择引擎程序", filetypes=(("引擎 EXE","*.exe"),))
        if not path:
            return
        if len(self.engines) >= 5:
            messagebox.showinfo("引擎管理", "最多可同时分析 5 个引擎。", parent=self)
            return
        engine = Engine(path, self.engine_protocol.get())
        if engine not in self.engines:
            self.engines.append(engine)
        self.refresh(self.engines.index(engine))

    def first(self):
        chosen = self.box.curselection()
        if chosen:
            self.engines.insert(0, self.engines.pop(chosen[0]))
            self.refresh()

    def remove(self):
        chosen = self.box.curselection()
        if chosen:
            self.engines.pop(chosen[0])
            self.refresh()

    def apply(self):
        self.result = list(self.engines)


class PositionDialog(simpledialog.Dialog):
    def __init__(self, parent, board, palette, *, flipped=False):
        self.board = board.copy()
        self.palette = palette
        self.flipped = flipped
        self.selected = None
        self.centers = {}
        self.radius = 0
        super().__init__(parent, "编辑局面")

    def body(self, master):
        self.turn = tk.StringVar(value="黑方" if self.board.to_fen().split()[1] == "b" else "红方", master=master)
        self.piece = tk.StringVar(value="move", master=master)
        left = ttk.Frame(master)
        left.pack(side="left")
        self.canvas = tk.Canvas(left, width=522, height=566, bg=PAPER, highlightthickness=0)
        self.canvas.pack()
        self.canvas.bind("<Configure>", self.draw)
        self.canvas.bind("<Button-1>", self.place)
        self.canvas.bind("<Button-3>", lambda event: self.place(event, "."))
        right = ttk.Frame(master, padding=(14, 16, 12, 0))
        right.pack(side="left", fill="y", anchor="n")
        ttk.Label(right, text="点棋子，再点目标可移动。\n从右侧选棋子可摆放。\n右键移除棋子。", justify="left").pack(
            anchor="w", pady=(0, 10))
        ttk.Radiobutton(right, text="移动棋子", value="move", variable=self.piece,
                        command=self.change_tool).pack(anchor="w", pady=(0, 10))
        palette = ttk.Frame(right)
        palette.pack(fill="x")
        for column, side in enumerate(("红方", "黑方")):
            ttk.Label(palette, text=side).grid(row=0, column=column, sticky="w", padx=(4, 14), pady=(0, 3))
        for index, (value,label) in enumerate(PIECES.items()):
            ttk.Radiobutton(palette, value=value, text=label, variable=self.piece, command=self.change_tool).grid(
                row=1+index%7, column=index//7, sticky="w", padx=(4, 14))
        ttk.Radiobutton(right, text="擦除", value=".", variable=self.piece,
                        command=self.change_tool).pack(anchor="w", pady=8)
        ttk.Label(right, text="先行一方").pack(anchor="w", pady=(8, 3))
        ttk.Combobox(right,textvariable=self.turn,state="readonly",values=("红方","黑方"),width=8).pack(anchor="w")
        ttk.Button(right,text="清空棋盘",command=self.clear).pack(anchor="w",pady=(12,6))
        ttk.Button(right,text="标准开局",command=self.starting).pack(anchor="w")
        return self.canvas

    def buttonbox(self):
        buttons = ttk.Frame(self, padding=(0, 3, 0, 9))
        ttk.Button(buttons, text="应用局面", width=10, command=self.ok).pack(side="left", padx=5)
        ttk.Button(buttons, text="取消", width=8, command=self.cancel).pack(side="left", padx=5)
        buttons.pack()
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)

    def draw(self, _event=None):
        self.centers, self.radius = draw_board(self.canvas, self.board, self.palette,
                                               flipped=self.flipped, selected=self.selected)

    def change_tool(self):
        self.selected = None
        self.draw()

    def place(self, event, value=None):
        square = square_at(self.centers, self.radius, event.x, event.y)
        if square is None:
            return
        tool = self.piece.get() if value is None else value
        if tool != "move":
            self.board.put_fench(tool, square)
            self.selected = None
        elif self.selected is not None:
            if square != self.selected:
                piece = self.board.get_fench(self.selected)
                self.board.put_fench(".", self.selected)
                self.board.put_fench(piece, square)
            self.selected = None
        elif self.board.get_fench(square) in PIECES:
            self.selected = square
        self.draw()

    def clear(self):
        self.board = self.board.copy().clear()
        self.change_tool()

    def starting(self):
        self.board = parse_position(FULL_INIT_FEN)
        self.turn.set("红方")
        self.change_tool()

    def validate(self):
        layout = self.board.to_fen().split()[0]
        if layout.count("k") != 1 or layout.count("K") != 1:
            messagebox.showerror("无效局面", "请分别放置一个红帅和黑将。", parent=self)
            return False
        self.result = layout + (" b" if self.turn.get()=="黑方" else " w")
        return True


class RecordTextDialog(simpledialog.Dialog):
    def __init__(self, parent, record):
        self.record = record
        self.copied = False
        super().__init__(parent, "中文棋谱文本")

    def body(self, master):
        self.text = tk.Text(master, width=72, height=24, wrap="word", padx=10, pady=8, exportselection=False,
                            font=nametofont("TkFixedFont", root=self), background=PAPER, foreground=INK)
        scrollbar = ttk.Scrollbar(master, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        self.text.insert("1.0", self.record)
        self.text.configure(state="disabled")
        self.text.bind("<Control-a>", self.select_all)
        return self.text

    def buttonbox(self):
        buttons = ttk.Frame(self, padding=(8, 2, 8, 9))
        buttons.pack(fill="x")
        self.feedback = tk.StringVar(master=self)
        ttk.Label(buttons, textvariable=self.feedback).pack(side="left", padx=4)
        ttk.Button(buttons, text="关闭", command=self.cancel).pack(side="right", padx=(6, 0))
        ttk.Button(buttons, text="复制全文", command=self.copy_all).pack(side="right")
        self.bind("<Escape>", self.cancel)

    def select_all(self, _event=None):
        self.text.tag_add(tk.SEL, "1.0", "end-1c")
        return "break"

    def copy_all(self):
        self.clipboard_clear()
        self.clipboard_append(self.record)
        self.copied = True
        self.feedback.set("已复制全文")


class EntryDialog(simpledialog.Dialog):
    def __init__(self, parent, record):
        self.record = record
        super().__init__(parent, "开局库着法")

    def body(self, master):
        defaults = self.record or ("",0,0,0,0,1,"")
        self.inputs = [entry(master,index,label,value if value is not None else "")
                       for index,(label,value) in enumerate(zip(("ICCS 着法", "评分", "胜", "和", "负", "启用 1/0", "备注"),defaults))]
        return None

    def validate(self):
        fields = [item.get().strip() for item in self.inputs]
        try:
            numbers = list(map(int, fields[1:6]))
            if not re.fullmatch(r"[a-i][0-9][a-i][0-9]", fields[0].lower()):
                raise ValueError("请输入 ICCS 着法，例如 h2e2")
            if min(numbers[1:4]) < 0 or numbers[4] not in (0,1):
                raise ValueError("胜、和、负需要非负，启用为 1 或 0")
            self.result = fields[0].lower(), *numbers, fields[6]
            return True
        except ValueError as error:
            messagebox.showerror("无效着法",str(error),parent=self)
            return False

