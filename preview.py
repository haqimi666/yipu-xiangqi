from pathlib import Path
from queue import Empty
import argparse
import gc
from math import hypot
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from time import monotonic

import bookdb
import obk
from board_view import PIECES, draw_board, square_at
from dialogs import RecordTextDialog
from features import WorkbenchFeatures
from model import Study, chinese_notation, chinese_variation, coord, engine_fen, practice_study, squares, write_atomic
from palette import BG, PAPER, INK, MUTED, DARK, ACCENT, LINE, RED, FONT
from settings import SCORE_MODES, result_of, score_text, score_view, speak
from uci import Analysis, AnalysisGroup, Engine, MOVE


class Preview(WorkbenchFeatures):
    def __init__(self, root):
        self.root = root
        self.study, self.current = practice_study()
        self.filename = None
        self.dirty = False
        self.flipped = False
        self.selected = None
        self.job = None
        self.retiring_searches = []
        self.immediate_job = None
        self.lines = {}
        self.engine_scores = {}
        self.engine_score_bounds = {}
        self.active_candidates = None
        self.opening = None
        self.auto = None
        self.annotation_node = None
        self.closed = False
        self.nodes = {}
        self.squares_on_screen = {}
        self.status = tk.StringVar(value="开局示例 · 选择棋子或点击棋谱切换线路")
        self.engine_label = tk.StringVar(value="选择 UCI 引擎")
        self.book_label = tk.StringVar(value="支持 XQB、内含 XQB 的 ZIP、OBK 已知局面")
        self.depth = tk.StringVar(value="12")
        self.multi = tk.StringVar(value="3")
        self.engine_threads = tk.StringVar(value="2")
        self.engine_hash = tk.StringVar(value="128")
        self.computer = tk.StringVar(value="仅分析")
        self.engine_enabled = False
        self.engine_switch_label = tk.StringVar(value="开启引擎")
        self.live_score = tk.StringVar(value="评分 —")
        self.live_score_detail = tk.StringVar(value="引擎未开启")
        self.init_features()
        saved_score_mode = self.preferences.get("score_mode", SCORE_MODES[0])
        self.score_mode = tk.StringVar(value=saved_score_mode if saved_score_mode in SCORE_MODES else SCORE_MODES[0])
        self.engine = Path(self.engines[0].path) if self.engines else None
        self.refresh_analysis_engine_label()
        self.setup()
        self.show_position(self.current)
        self.rebuild_tree()
        self.tick()
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def setup(self):
        root = self.root
        root.title("弈谱 · 象棋工作台")
        try:
            root.geometry(self.preferences.get("geometry", "1260x808+72+26"))
        except tk.TclError:
            root.geometry("1260x808+72+26")
        root.minsize(1030, 680)
        root.configure(background=BG)
        root.option_add("*Font", (FONT, 10))
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Pane.TNotebook", background=PAPER, borderwidth=0, tabmargins=(0, 0, 0, 0))
        style.configure("Pane.TNotebook.Tab", padding=(10, 9), background="#e8eee8", foreground=MUTED,
                        borderwidth=0, font=(FONT, 10, "bold"))
        style.map("Pane.TNotebook.Tab", background=[("selected", PAPER)],
                  foreground=[("selected", ACCENT)])
        style.configure("Study.Treeview", background=PAPER, fieldbackground=PAPER, foreground=INK,
                        borderwidth=0, rowheight=28, font=(FONT, 10))
        style.configure("Study.Treeview.Heading", background="#e6ede5", foreground=MUTED,
                        relief="flat", padding=(5, 5), font=(FONT, 9, "bold"))
        style.map("Study.Treeview", background=[("selected", "#d4e9df")],
                  foreground=[("selected", "#123e34")])
        style.configure("Moves.Treeview", background="#fbfaf4", fieldbackground="#fbfaf4",
                        foreground=INK, borderwidth=0, rowheight=32, indent=17, font=(FONT, 10))
        style.configure("Moves.Treeview.Heading", background="#e6ede5", foreground="#455b53",
                        relief="flat", padding=(7, 7), font=(FONT, 9, "bold"))
        style.map("Moves.Treeview", background=[("selected", "#c9e4d7")],
                  foreground=[("selected", "#10392e")])

        top = tk.Frame(root, bg=DARK, height=74)
        top.pack(fill="x")
        top.pack_propagate(False)
        brand = tk.Frame(top, bg=DARK)
        brand.pack(side="left", padx=(27, 0), pady=12)
        tk.Label(brand, text="弈谱", font=(FONT, 23, "bold"), fg="#f1f5eb", bg=DARK).pack(side="left")
        tk.Label(brand, text="象棋工作台", font=(FONT, 10), fg="#aac4b9", bg=DARK).pack(side="left", padx=16)
        tools = tk.Frame(top, bg=DARK)
        tools.pack(side="right", padx=24, pady=18)
        for label, action in (("新棋局", self.new_game), ("打开棋谱", self.open_game), ("保存棋谱", self.save_game)):
            self.button(tools, label, action, dark=True).pack(side="left", padx=(7, 0))
        export = tk.Menubutton(tools, text="导出 ▾", indicatoron=False, relief="flat", borderwidth=0,
                               bg="#245044", fg="#f0f6ed", activebackground="#b9dfce", activeforeground=INK,
                               font=(FONT, 9, "bold"), padx=10, pady=7, cursor="hand2", takefocus=True)
        menu = tk.Menu(export, tearoff=False)
        menu.add_command(label="中文棋谱文本", command=self.export_text)
        menu.add_command(label="当前局面（.fen）", command=self.export_fen)
        export.configure(menu=menu)
        export.pack(side="left", padx=(7, 0))
        for label, action in (("编辑局面", self.edit_position), ("粘贴 FEN", self.open_fen),
                              ("设置", self.edit_preferences)):
            self.button(tools, label, action, dark=True).pack(side="left", padx=(7, 0))

        bottom = tk.Frame(root, bg="#dce8df", height=30)
        bottom.pack(side="bottom", fill="x")
        bottom.pack_propagate(False)
        tk.Label(bottom, textvariable=self.status, anchor="w", bg="#dce8df", fg=INK).pack(
            side="left", fill="both", expand=True, padx=23)
        tk.Label(bottom, textvariable=self.clock_text, fg=INK, bg="#dce8df").pack(side="right", padx=12)

        body = tk.Frame(root, bg=BG)
        body.pack(fill="both", expand=True, padx=22, pady=(18, 15))
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, minsize=405)
        body.rowconfigure(0, weight=1)
        left = tk.Frame(body, bg=PAPER, highlightbackground=LINE, highlightthickness=1)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 17))
        head = tk.Frame(left, bg=PAPER)
        head.pack(fill="x", padx=19, pady=(13, 7))
        self.title_label = tk.Label(head, text="当前局面", fg=INK, bg=PAPER, font=(FONT, 16, "bold"))
        self.title_label.pack(side="left")
        self.turn_label = tk.Label(head, fg="#f5faf4", bg=ACCENT, padx=10, pady=4, font=(FONT, 9, "bold"))
        self.turn_label.pack(side="left", padx=12)
        self.button(head, "翻转棋盘", self.flip).pack(side="right")
        self.button(head, "复制 FEN", self.copy_fen).pack(side="right", padx=6)
        engine_switch = self.button(head, "", self.toggle_engine, primary=True)
        engine_switch.configure(textvariable=self.engine_switch_label)
        engine_switch.pack(side="right")
        analysis_strip = tk.Frame(left, bg="#e9f0e9")
        analysis_strip.pack(fill="x", padx=19, pady=(0, 4))
        tk.Label(analysis_strip, textvariable=self.live_score, bg="#e9f0e9", fg=INK,
                 font=(FONT, 13, "bold"), anchor="w").pack(side="left", padx=(10, 10), pady=3)
        tk.Label(analysis_strip, textvariable=self.live_score_detail, bg="#e9f0e9", fg=MUTED,
                 font=(FONT, 9), anchor="w").pack(side="left", pady=3)
        tk.Checkbutton(analysis_strip, text="推荐箭头", variable=self.show_arrows,
                       command=self.draw_recommendations, bg="#e9f0e9", activebackground="#e9f0e9",
                       fg=INK, selectcolor="#f4f8f3", font=(FONT, 9)).pack(side="right", padx=8)
        foot = tk.Frame(left, bg=PAPER)
        foot.pack(side="bottom", fill="x", padx=18, pady=(3, 11))
        for label, command in (("开局", lambda: self.navigate("first")), ("上一步", lambda: self.navigate("prev")),
                               ("下一步", lambda: self.navigate("next")), ("末局", lambda: self.navigate("last")),
                               ("自动回放", self.toggle_auto), ("计时", self.toggle_clock)):
            self.button(foot, label, command).pack(side="left", padx=(0, 5))
        self.last_move_label = tk.Label(foot, bg=PAPER, fg=MUTED, font=(FONT, 9))
        self.last_move_label.pack(side="right")
        self.canvas = tk.Canvas(left, bg=PAPER, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, padx=12, pady=0)
        self.canvas.bind("<Configure>", self.draw)
        self.canvas.bind("<Button-1>", self.click_board)

        right = tk.Frame(body, bg=PAPER, width=410, highlightbackground=LINE, highlightthickness=1)
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_propagate(False)
        right.rowconfigure(0, weight=1)
        right.columnconfigure(0, weight=1)
        self.tabs = ttk.Notebook(right, style="Pane.TNotebook")
        self.tabs.grid(sticky="nsew", padx=12, pady=12)
        self.record_tab = tk.Frame(self.tabs, bg=PAPER)
        self.engine_tab = tk.Frame(self.tabs, bg=PAPER)
        self.book_tab = tk.Frame(self.tabs, bg=PAPER)
        self.cloud_tab = tk.Frame(self.tabs, bg=PAPER)
        self.league_tab = tk.Frame(self.tabs, bg=PAPER)
        for tab, name in ((self.record_tab, "棋谱分支"), (self.engine_tab, "引擎分析"), (self.book_tab, "开局库"),
                          (self.cloud_tab, "云库"), (self.league_tab, "联赛")):
            self.tabs.add(tab, text=name)
        self.setup_record()
        self.setup_engine()
        self.setup_book()
        self.setup_cloud()
        self.setup_league()
        self.keybindings()
        try:
            self.tabs.select(int(self.preferences.get("tab", 0)))
        except (ValueError, tk.TclError):
            pass

    @staticmethod
    def button(parent, text, command, *, dark=False, primary=False):
        background = "#245044" if dark else (ACCENT if primary else "#e8efe8")
        foreground = "#f0f6ed" if dark or primary else INK
        control = tk.Button(parent, text=text, command=command, relief="flat", borderwidth=0,
                            bg=background, fg=foreground, activebackground="#b9dfce", activeforeground=INK,
                            font=(FONT, 9, "bold"), padx=10, pady=7, highlightthickness=0, cursor="hand2")
        return control

    def setup_record(self):
        pane = self.record_tab
        header = tk.Frame(pane, bg=PAPER)
        header.pack(fill="x", pady=(17, 7))
        tk.Label(header, text="着法树", bg=PAPER, fg=INK, font=(FONT, 14, "bold")).pack(side="left")
        self.tree_count = tk.Label(header, bg=PAPER, fg=MUTED, font=(FONT, 9))
        self.tree_count.pack(side="right")
        tree_host = tk.Frame(pane, bg="#fbfaf4", highlightbackground=LINE, highlightthickness=1)
        tree_host.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(tree_host, columns=("route", "move", "elapsed"), show="tree headings",
                                 displaycolumns=("route", "move"), selectmode="browse", style="Moves.Treeview")
        self.tree.heading("#0", text="回合与着法", anchor="w")
        self.tree.column("#0", width=210, minwidth=145)
        for column, header_text, width in (("route", "线路", 57), ("move", "坐标", 74), ("elapsed", "用时", 60)):
            self.tree.heading(column, text=header_text, anchor="center")
            self.tree.column(column, width=width, minwidth=width, stretch=False, anchor="center")
        self.tree.tag_configure("start", background="#edf2ea", foreground="#4d6359", font=(FONT, 10, "bold"))
        self.tree.tag_configure("main_red", background="#fbfaf4", foreground="#852f2a")
        self.tree.tag_configure("main_black", background="#f3f4ed", foreground="#253c35")
        self.tree.tag_configure("variation_start", background="#e7eff5", foreground="#294c67", font=(FONT, 10, "bold"))
        self.tree.tag_configure("variation", background="#f0f5f8", foreground="#36566b")
        scroll = ttk.Scrollbar(tree_host, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.tree_select)
        buttons = tk.Frame(pane, bg=PAPER)
        buttons.pack(fill="x", pady=(11, 11))
        for name, cmd in (("新建变着", self.prepare_variation), ("切换变着", self.switch_branch), ("上移", lambda: self.reorder(-1)),
                          ("下移", lambda: self.reorder(1)), ("删除", self.delete_branch)):
            self.button(buttons, name, cmd).pack(side="left", padx=(0, 5))
        tk.Label(pane, text="着法注释", bg=PAPER, fg=INK, font=(FONT, 11, "bold")).pack(
            anchor="w", pady=(5, 5))
        self.button(pane, "朗读着法和注释", self.say_current).pack(anchor="w", pady=(0,5))
        self.note = tk.Text(pane, height=5, wrap="word", bg="#edf2ec", fg=INK,
                            relief="flat", borderwidth=0, padx=9, pady=7, undo=True)
        self.note.pack(fill="x", pady=(0, 8))

    def setup_engine(self):
        pane = self.engine_tab
        tk.Label(pane, text="当前局面分析", bg=PAPER, fg=INK, font=(FONT, 14, "bold")).pack(
            anchor="w", pady=(16, 8))
        row = tk.Frame(pane, bg=PAPER)
        row.pack(fill="x", pady=(0, 12))
        tk.Label(row, textvariable=self.engine_label, bg=PAPER, fg=MUTED, anchor="w").pack(
            side="left", fill="x", expand=True)
        self.button(row, "引擎管理", self.edit_engines).pack(side="right")
        settings = tk.Frame(pane, bg=PAPER)
        settings.pack(fill="x", pady=(0, 8))
        tk.Label(settings, text="定深", bg=PAPER, fg=MUTED).pack(side="left", padx=(0, 4))
        self.depth_input = ttk.Spinbox(settings, textvariable=self.depth, from_=1, to=30, width=3)
        self.depth_input.pack(side="left", padx=(0, 10))
        tk.Label(settings, text="候选", bg=PAPER, fg=MUTED).pack(side="left", padx=(0, 4))
        candidates = ttk.Spinbox(settings, textvariable=self.multi, from_=1, to=8, width=3,
                                 command=self.change_candidate_count)
        candidates.pack(side="left", padx=(0, 10))
        candidates.bind("<Return>", self.change_candidate_count)
        candidates.bind("<FocusOut>", self.change_candidate_count)
        mode = ttk.Combobox(settings, state="readonly", textvariable=self.computer, width=9,
                            values=("仅分析", "引擎执红", "引擎执黑"))
        mode.pack(side="left")
        mode.bind("<<ComboboxSelected>>", self.select_engine_mode)
        ttk.Checkbutton(settings, text="持续分析", variable=self.continuous_analysis,
                        command=self.change_analysis_limit).pack(side="left", padx=(8, 0))
        self.refresh_analysis_limit()
        resources = tk.Frame(pane, bg=PAPER)
        resources.pack(fill="x", pady=(0, 10))
        for label, value, minimum, maximum, width in (
            ("线程", self.engine_threads, 1, 16, 4), ("哈希 MB", self.engine_hash, 16, 2048, 6)
        ):
            tk.Label(resources, text=label, bg=PAPER, fg=MUTED).pack(side="left", padx=(0, 4))
            ttk.Spinbox(resources, textvariable=value, from_=minimum, to=maximum, width=width).pack(
                side="left", padx=(0, 10))
        tk.Label(resources, text="分数视角", bg=PAPER, fg=MUTED).pack(side="left", padx=(0, 4))
        scores = ttk.Combobox(resources, state="readonly", width=6, textvariable=self.score_mode, values=SCORE_MODES)
        scores.pack(side="left")
        scores.bind("<<ComboboxSelected>>", self.update_score_view)
        controls = tk.Frame(pane, bg=PAPER)
        controls.pack(fill="x", pady=(2, 12))
        engine_switch = self.button(controls, "", self.toggle_engine, primary=True)
        engine_switch.configure(textvariable=self.engine_switch_label)
        engine_switch.pack(side="left", padx=(0, 7))
        self.button(controls, "采用选中着法", self.use_engine_line).pack(side="left")
        self.button(controls, "强制变招", self.force_alternative).pack(side="left", padx=(6, 0))
        self.button(controls, "立即出招", self.move_immediately).pack(side="left", padx=(6, 0))
        plot = tk.Frame(pane, bg=PAPER)
        plot.pack(side="bottom", fill="x")
        self.chart_title = tk.Label(plot, bg=PAPER, fg=INK, font=(FONT, 10, "bold"))
        self.chart_title.pack(anchor="w", pady=(8, 4))
        self.chart = tk.Canvas(plot, bg="#edf2ec", highlightthickness=0, height=108)
        self.chart.pack(fill="x", pady=(0, 7))
        self.chart.bind("<Configure>", self.draw_chart)
        table_host = tk.Frame(pane, bg=PAPER)
        table_host.pack(fill="both", expand=True)
        self.engine_table = ttk.Treeview(table_host, columns=("source", "rank", "score", "depth", "pv"), show="headings",
                                         style="Study.Treeview", height=7)
        for key, label, width in (("source", "引擎", 37), ("rank", "序", 23), ("score", "评分", 45),
                                  ("depth", "深度", 36), ("pv", "候选路线", 224)):
            anchor = "w" if key == "pv" else "center"
            self.engine_table.heading(key, text=label, anchor=anchor)
            self.engine_table.column(key, width=width, minwidth=width if key != "pv" else 75,
                                     stretch=key == "pv", anchor=anchor)
        scroll = ttk.Scrollbar(table_host, orient="vertical", command=self.engine_table.yview)
        self.engine_table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.engine_table.pack(side="left", fill="both", expand=True)

    def setup_book(self):
        pane = self.book_tab
        tk.Label(pane, text="本地开局库", bg=PAPER, fg=INK, font=(FONT, 14, "bold")).pack(
            anchor="w", pady=(16, 8))
        row = tk.Frame(pane, bg=PAPER)
        row.pack(fill="x", pady=(0, 9))
        self.button(row, "打开开局库", self.open_book, primary=True).pack(side="left", padx=(0, 7))
        self.button(row, "走选中着法", self.use_book_line).pack(side="left")
        self.button(row, "新建 XQB", self.create_library).pack(side="left",padx=(7,0))
        management = tk.Frame(pane,bg=PAPER)
        management.pack(fill="x",pady=(0,7))
        for label, action in (("新增",lambda:self.edit_book(new=True)),("编辑",self.edit_book),("删除",self.delete_book),
                              ("合并",self.merge_book),("批量入库",self.add_games_to_book)):
            self.button(management,label,action).pack(side="left",padx=(0,5))
        compatibility = tk.Frame(pane,bg=PAPER)
        compatibility.pack(fill="x",pady=(0,7))
        self.button(compatibility,"OBK 互转已知局面",self.convert_book).pack(side="left")
        tk.Label(pane, textvariable=self.book_label, bg=PAPER, fg=MUTED).pack(anchor="w", pady=(0, 8))
        self.book_table = ttk.Treeview(pane, columns=("move", "score", "win", "draw", "loss"), show="headings",
                                       style="Study.Treeview")
        for key, label, width in (("move", "着法", 83), ("score", "评分", 52), ("win", "胜", 49),
                                  ("draw", "和", 49), ("loss", "负", 49)):
            self.book_table.heading(key, text=label)
            self.book_table.column(key, width=width, anchor="center")
        self.book_table.pack(fill="both", expand=True)

    def draw(self, event=None):
        last = squares(self.current.move) if self.current.move else ()
        self.squares_on_screen, self.radius = draw_board(
            self.canvas, self.current.board, self.board_palette(), flipped=self.flipped,
            selected=self.selected, last=last, targets=self.targets())
        self.draw_recommendations()

    def draw_recommendations(self):
        canvas = self.canvas
        canvas.delete("engine-arrow")
        if not (self.engine_enabled and self.show_arrows.get() and self.squares_on_screen):
            return
        route = self.lines.get("0-1")
        if not route or not MOVE.fullmatch(route[0]):
            return
        start, end = squares(route[0])
        if start == end:
            return
        radius = self.radius
        x, y = self.squares_on_screen[start]
        to_x, to_y = self.squares_on_screen[end]
        length = hypot(to_x - x, to_y - y)
        dx, dy = (to_x - x) / length, (to_y - y) / length
        head_gap = radius * (0.62 if self.current.board.get_fench(end) in PIECES else 0.16)
        tail = (x + dx * radius * 0.82, y + dy * radius * 0.82)
        tip = (to_x - dx * head_gap, to_y - dy * head_gap)
        width = max(2, round(radius * 0.33))
        shape = (radius * 0.70, radius * 0.91, radius * 0.39)
        for stroke, fill in ((width + 2, "#fff8e8"), (width, "#08786b")):
            canvas.create_line(*tail, *tip, width=stroke, fill=fill, arrow=tk.LAST,
                               arrowshape=shape, capstyle=tk.ROUND, tags=("engine-arrow",))

    def targets(self):
        if self.selected is None:
            return set()
        board = self.current.board
        return {end for start, end in board.create_piece_moves(self.selected)
                if not board.leaves_king_in_check(start, end)}

    def click_board(self, event):
        point = square_at(self.squares_on_screen, self.radius, event.x, event.y)
        if point is None:
            return
        if self.selected == point:
            self.selected = None
        elif self.selected is not None and point in self.targets():
            self.play(coord(self.selected) + coord(point))
            return
        else:
            piece = self.current.board.get_fench(point)
            is_red = self.current.board.to_fen().split()[1] != "b"
            self.selected = point if piece in PIECES and piece.isupper() == is_red else None
        self.draw()

    def flip(self):
        self.flipped = not self.flipped
        self.draw()
        self.update_score_view()

    def commit_note(self):
        if self.annotation_node is not None and self.annotation_node is self.current:
            text = self.note.get("1.0", "end-1c")
            if text != self.current.note:
                self.current.note = text
                self.dirty = True

    def show_position(self, node, *, resume=True):
        changed = node is not self.current
        if changed:
            self.commit_note()
            self.cancel_search(clear=True)
            self.reset_position_cloud()
        self.current = node
        self.selected = None
        attempt = node.board.to_fen().split()[1] != "b"
        self.turn_label.configure(text="红方行棋" if attempt else "黑方行棋", bg=RED if attempt else DARK)
        self.last_move_label.configure(text=chinese_notation(node.title) if node.move else "起始局面")
        self.annotation_node = node
        self.note.delete("1.0", "end")
        self.note.insert("1.0", node.note)
        key = str(id(node))
        if self.tree.exists(key) and self.tree.selection() != (key,):
            self.tree.selection_set(key)
            self.tree.see(key)
        self.draw()
        self.refresh_book()
        self.draw_chart()
        self.refresh_live_score()
        if changed and resume:
            self.resume_review_analysis()

    def rebuild_tree(self):
        tree = self.tree
        expanded = {key: tree.item(key, "open") for key in self.nodes if tree.exists(key)}
        tree.delete(*tree.get_children())
        start = self.study.root
        start_key = str(id(start))
        self.nodes = {start_key: start}
        tree.insert("", "end", iid=start_key, text="起始局面", tags=("start",))
        first_ply = int(start.board.to_fen().split()[1] == "b")
        pending = []
        if start.children:
            pending.append((start.children[0], "", first_ply, True, False, start.children[1:]))
        variation_count = 0
        show_elapsed = False
        while pending:
            node, parent, ply, main_line, variation_start, alternatives = pending.pop()
            key = str(id(node))
            self.nodes[key] = node
            red_turn = ply % 2 == 0
            number = f"{ply // 2 + 1}{'.' if red_turn else '…'}"
            route = "主线" if main_line else "变着" if variation_start else ""
            tag = "main_red" if red_turn else "main_black"
            if not main_line:
                tag = "variation_start" if variation_start else "variation"
            move = node.move.upper()
            coordinates = f"{move[:2]}–{move[2:]}"
            elapsed = ""
            if node.elapsed_ms is not None:
                elapsed = f"{node.elapsed_ms / 1000:.1f}s"
                show_elapsed = True
            tree.insert(parent, "end", iid=key, text=f"{number}　{node.title}", values=(route, coordinates, elapsed),
                        tags=(tag,), open=expanded.get(key, True))
            # Keep a line flat. Nest alternative replies below the move they replace.
            if node.children:
                pending.append((node.children[0], parent, ply + 1, main_line, False, node.children[1:]))
            for alternative in reversed(alternatives):
                pending.append((alternative, key, ply, False, True, ()))
            variation_count += len(alternatives)
        tree.configure(displaycolumns=("route", "move", "elapsed") if show_elapsed else ("route", "move"))
        count = f"{len(self.nodes) - 1} 着"
        if variation_count:
            count += f" · {variation_count} 条变着"
        self.tree_count.configure(text=count)
        key = str(id(self.current))
        if tree.exists(key):
            tree.selection_set(key)
            tree.focus(key)
            tree.see(key)

    def tree_select(self, _event):
        selection = self.tree.selection()
        node = self.nodes.get(selection[0]) if selection else None
        if node is not None and node is not self.current:
            self.review_position(node)

    def play(self, move, auto=True):
        if self.clock_expired is self.current:
            self.status.set("计时结束，行棋方超时")
            return
        if self.clock_on and self.current_remaining() == 0:
            self.refresh_clock()
            return
        before_node = self.current
        pending = self.pending_ponder
        hit = pending and pending[0] is before_node and pending[1] == move and auto
        try:
            before = len(self.current.children)
            node = self.study.play(self.current, move)
        except (ValueError, RuntimeError) as error:
            self.status.set(str(error))
            return
        if len(self.current.children) != before:
            self.dirty = True
        if self.clock_on:
            side = before_node.board.to_fen().split()[1]
            spent = round((monotonic() - self.clock_anchor)*1000)
            node.elapsed_ms = spent
            self.remaining[side] = max(0,self.remaining[side] - spent) + self.time_plan.increment * 1000
            self.clock_anchor = monotonic()
            self.dirty = True
        if hit:
            self.pending_ponder = None
        else:
            self.clear_ponder()
        self.show_position(node, resume=False)
        self.rebuild_tree()
        self.status.set("已选择 " + node.title)
        if self.preferences.get("voice"):
            speak(node.title)
        ending = result_of(node)
        if ending:
            outcome, reason = ending
            if node.is_main_line():
                self.study.info["result"] = outcome
                self.dirty = True
            self.clock_on = False
            self.status.set(outcome + " · " + reason)
            if hit:
                self.retire_search(pending[2])
            self.resume_review_analysis()
        elif hit:
            self.job = pending[2]
            self.job.hit.set()
            self.status.set("后台思考命中")
            self.poll(self.job,node,True)
        elif self.computer.get() == "仅分析":
            self.resume_review_analysis()
        elif auto:
            self.maybe_computer()

    def review_position(self, node):
        if self.clock_on:
            self.toggle_clock()
        self.clear_ponder()
        self.show_position(node)

    def shortcut(self, event, where):
        if not isinstance(event.widget, (tk.Text, tk.Entry, ttk.Entry, ttk.Spinbox)):
            self.navigate(where)

    def navigate(self, where):
        target = self.current
        if where == "first":
            target = self.study.root
        elif where == "prev" and target.parent is not None:
            target = target.parent
        elif where == "next" and target.children:
            target = target.children[0]
        elif where == "last":
            while target.children:
                target = target.children[0]
        if target is not self.current:
            self.review_position(target)

    def toggle_auto(self):
        if self.auto is not None:
            self.root.after_cancel(self.auto)
            self.auto = None
            self.status.set("回放暂停")
            return
        self.status.set("棋谱自动回放")
        self.advance_playback()

    def advance_playback(self):
        if self.current.children:
            self.navigate("next")
            self.auto = self.root.after(700, self.advance_playback)
        else:
            self.auto = None
            self.status.set("已到本线路末步")

    def switch_branch(self):
        parent = self.current.parent
        if parent is None or len(parent.children) < 2:
            self.status.set("当前着法没有同级变着")
            return
        n = parent.children.index(self.current)
        self.review_position(parent.children[(n + 1) % len(parent.children)])
        self.status.set("已切换变着")

    def prepare_variation(self):
        if self.current.parent is not None:
            self.review_position(self.current.parent)
        self.canvas.focus_set()
        self.status.set("从这个局面走另一招，可新建同级变着")

    def reorder(self, offset):
        parent = self.current.parent
        if parent is None:
            return
        index = parent.children.index(self.current)
        dest = index + offset
        if 0 <= dest < len(parent.children):
            if 0 in (index, dest) and parent.is_main_line():
                self.study.info.pop("result", None)
            parent.children[index], parent.children[dest] = parent.children[dest], parent.children[index]
            self.dirty = True
            self.rebuild_tree()
            self.status.set("已调整同级着法顺序")

    def delete_branch(self):
        parent = self.current.parent
        if parent and messagebox.askyesno("删除着法", "删除选中的着法和它的后续线路？", parent=self.root):
            if self.current.is_main_line():
                self.study.info.pop("result", None)
            parent.children.remove(self.current)
            self.show_position(parent)
            self.dirty = True
            self.rebuild_tree()

    def leave_study(self):
        self.commit_note()
        if not self.dirty:
            return True
        answer = messagebox.askyesnocancel("棋谱已有修改", "要先保存当前棋谱吗？", parent=self.root)
        return answer is False or (answer is True and self.save_game())

    def set_study(self, study, filename=None):
        self.cancel_search(clear=True)
        self.reset_position_cloud()
        self.study = study
        self.current = study.root
        self.annotation_node = None
        self.filename = filename
        self.dirty = False
        self.reset_clock()
        self.title_label.configure(text=filename.stem if filename else "当前局面")
        self.rebuild_tree()
        self.show_position(study.root)
        self.resume_review_analysis()

    def new_game(self):
        if self.leave_study():
            self.set_study(Study())
            self.status.set("已开始新棋局")
            self.maybe_computer()

    def open_fen(self):
        fen = simpledialog.askstring("载入局面", "输入象棋 FEN", parent=self.root)
        if not fen:
            return
        try:
            study = Study(fen)
        except ValueError as error:
            messagebox.showerror("无法载入局面", str(error), parent=self.root)
            return
        if self.leave_study():
            self.set_study(study)
            self.status.set("已载入 FEN 局面")

    def copy_fen(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(engine_fen(self.current.board))
        self.status.set("已复制当前局面的 FEN")

    def export_text(self):
        dialog = RecordTextDialog(self.root, self.study.text_record(self.current))
        if dialog.copied:
            self.status.set("已复制中文棋谱全文")

    def export_fen(self):
        content = (engine_fen(self.current.board) + "\n").encode("ascii")
        self.export_file("当前局面", ".fen", "弈谱局面", lambda path: write_atomic(path, content))

    def export_file(self, label, extension, default_name, write):
        stem = self.filename.stem if self.filename else default_name
        name = filedialog.asksaveasfilename(parent=self.root, title=f"导出{label}",
                                            defaultextension=extension, initialfile=stem + extension,
                                            filetypes=((label, "*" + extension),))
        if not name:
            return
        path = Path(name)
        try:
            write(path)
        except (OSError, ValueError) as error:
            messagebox.showerror("导出失败", str(error), parent=self.root)
            return
        self.status.set(f"已导出 {path.name}")

    def open_game(self):
        name = filedialog.askopenfilename(parent=self.root, title="打开棋谱",
                                          filetypes=(("象棋棋谱", "*.xqf *.pgn *.che *.mxq"), ("所有文件", "*.*")))
        if not name or not self.leave_study():
            return
        path = Path(name)
        try:
            study = Study.load(path)
        except Exception as error:
            messagebox.showerror("无法打开棋谱", str(error), parent=self.root)
            return
        self.set_study(study, path)
        self.status.set(f"已打开 {path.name}")

    def save_game(self):
        self.commit_note()
        initial = self.filename.stem if self.filename else "弈谱棋谱"
        name = filedialog.asksaveasfilename(parent=self.root, title="保存完整棋谱",
                                            defaultextension=".xqf", initialfile=f"{initial}.xqf",
                                            filetypes=(("XQF 象棋棋谱", "*.xqf"), ("PGN 文本棋谱", "*.pgn")))
        if not name:
            return False
        try:
            path = Path(name)
            if path.suffix.lower() == ".pgn":
                self.study.save_pgn(path)
            elif path.suffix.lower() == ".xqf":
                self.study.save_xqf(path)
            else:
                raise ValueError("请选择 .xqf 或 .pgn 文件")
        except (OSError, ValueError) as error:
            messagebox.showerror("保存失败", str(error), parent=self.root)
            return False
        self.filename = path
        self.title_label.configure(text=path.stem)
        self.status.set(f"已保存 {path.name}，包含变着和注释")
        self.dirty = False
        return True

    def choose_engine(self):
        name = filedialog.askopenfilename(parent=self.root, title="选择本地 UCI 引擎",
                                          filetypes=(("Windows 引擎", "*.exe"),))
        if name:
            self.cancel_search(clear=True)
            self.engine = Path(name)
            self.engines = [Engine(str(self.engine))]
            self.engine_label.set(self.engine.stem)
            self.status.set("已选择引擎")
            self.change_engine_mode()

    def toggle_engine(self):
        if self.engine_enabled:
            self.stop_analysis()
            return
        self.engine_enabled = True
        self.engine_switch_label.set("关闭引擎")
        self.change_engine_mode()

    def select_engine_mode(self, _event=None):
        if self.engine_enabled:
            self.change_engine_mode()
        else:
            self.toggle_engine()

    def change_engine_mode(self):
        self.refresh_analysis_limit()
        if not self.engine_enabled:
            return
        self.cancel_search(clear=True)
        if self.computer.get() == "仅分析":
            self.start_analysis()
        else:
            self.status.set("引擎已开启，等待执棋方行棋")
            self.maybe_computer()

    def resume_review_analysis(self):
        if self.engine_enabled and self.computer.get() == "仅分析":
            self.start_analysis()

    def refresh_analysis_limit(self):
        engines = self.engines
        infinite = self.continuous_analysis.get() and self.computer.get() == "仅分析"
        uses_fixed_depth = not engines or any(engine.protocol == "WinBoard" for engine in engines)
        self.depth_input.state(["disabled" if infinite and not uses_fixed_depth else "!disabled"])

    def change_analysis_limit(self):
        self.refresh_analysis_limit()
        self.resume_review_analysis()

    def change_candidate_count(self, _event=None):
        try:
            count = int(self.multi.get())
        except ValueError:
            return
        if 1 <= count <= 8 and count != self.active_candidates:
            self.resume_review_analysis()

    def start_analysis(self, auto=False, *, excluded=None, alternatives=()):
        if auto and not self.engine_enabled:
            return
        engines = self.engines
        if not engines or not Path(engines[0].path).is_file():
            self.status.set("请在引擎管理中选择可用的引擎")
            return
        self.cancel_search(clear=True)
        infinite = not auto and self.computer.get() == "仅分析" and self.continuous_analysis.get()
        try:
            needs_depth = not infinite or any(engine.protocol == "WinBoard" for engine in engines)
            depth = min(30, max(1, int(self.depth.get()))) if needs_depth else None
            lines = 1 if auto else min(8, max(1, int(self.multi.get())))
            threads = min(16, max(1, int(self.engine_threads.get())))
            hash_size = min(2048, max(16, int(self.engine_hash.get())))
        except ValueError:
            self.status.set("请输入有效的引擎参数")
            return
        self.engine_enabled = True
        self.engine_switch_label.set("关闭引擎")
        self.active_candidates = lines
        limit = self.time_plan.limit(len(self.current.line()),self.current_remaining()) if auto else None
        options = dict(threads=threads, hash_size=hash_size,
                       current_fen=engine_fen(self.current.board), move_ms=limit,
                       repetition_rule=self.preferences.get("repetition_rule"),
                       excluded=excluded, alternatives=alternatives, infinite=infinite)
        if auto or len(engines) == 1:
            self.job = Analysis(engines[0],engine_fen(self.study.root.board),self.current.line(),depth,lines,**options)
        else:
            self.job = AnalysisGroup(engines,engine_fen(self.study.root.board),self.current.line(),depth,lines,**options)
        self.status.set("正在持续分析当前局面" if self.job.infinite else "引擎正在分析当前局面")
        self.poll(self.job, self.current, auto)

    def stop_analysis(self):
        self.engine_enabled = False
        self.engine_switch_label.set("开启引擎")
        self.cancel_search()
        self.draw_recommendations()
        self.status.set("引擎已关闭")

    def cancel_search(self, clear=False):
        self.clear_ponder()
        self.immediate_job = None
        if self.job is not None:
            self.retire_search(self.job)
            self.job = None
        if clear:
            self.lines.clear()
            self.engine_scores.clear()
            self.engine_score_bounds.clear()
            self.engine_table.delete(*self.engine_table.get_children())
            self.draw_recommendations()

    def retire_search(self, job):
        job.cancel.set()
        self.retiring_searches = [search for search in self.retiring_searches if search.thread.is_alive()]
        if job.thread.is_alive():
            self.retiring_searches.append(job)

    def poll(self, job, position, auto):
        if self.closed or job is not self.job or position is not self.current:
            return
        done = False
        best = None
        predicted = None
        arrows_changed = False
        red_to_move = position.board.to_fen().split()[1] == "w"
        red_sign = 1 if red_to_move else -1
        perspective = score_view(self.score_mode.get(), red_to_move, self.flipped) * red_sign
        while True:
            try:
                name, value = job.events.get_nowait()
            except Empty:
                break
            if name in ("line","group_line"):
                source, rank, depth, unit, score, turns, bound = (0,*value) if name == "line" else value
                iid = f"{source}-{rank}"
                previous = self.lines.get(iid, [])
                existing_row = self.engine_table.exists(iid)
                if iid == "0-1" and turns[:1] != previous[:1]:
                    arrows_changed = True
                if existing_row and turns[:4] == previous[:4]:
                    route_text = self.engine_table.set(iid, "pv")
                else:
                    route_text = chinese_variation(position.board, turns[:4]) or "—"
                self.lines[iid] = turns
                self.engine_scores[iid] = unit, score
                self.engine_score_bounds[iid] = bound
                item = (source + 1, rank, score_text(unit, score, perspective, bound), depth, route_text)
                if existing_row:
                    self.engine_table.item(iid, values=item)
                else:
                    self.engine_table.insert("", "end", iid=iid, values=item)
                if rank == 1 and source == 0 and not bound:
                    value = red_sign * score
                    recorded = (None, value) if unit == "mate" else (value, None)
                    if recorded != (position.evaluation, position.mate):
                        position.evaluation, position.mate = recorded
                        self.dirty = True
                        self.draw_chart()
            elif name == "name":
                self.engine_label.set(value)
            elif name in ("best", "group_best"):
                source, move = (0, value) if name == "best" else value
                iid = f"{source}-1"
                if MOVE.fullmatch(move) and self.lines.get(iid, [])[:1] != [move]:
                    self.lines[iid] = [move]
                    item = (source + 1, 1, "", "", chinese_variation(position.board, (move,)) or "—")
                    if self.engine_table.exists(iid):
                        self.engine_table.item(iid, values=item)
                        self.engine_scores.pop(iid, None)
                        self.engine_score_bounds.pop(iid, None)
                    else:
                        self.engine_table.insert("", "end", iid=iid, values=item)
                    arrows_changed |= source == 0
                if source == 0:
                    best = move
            elif name == "ponder":
                predicted = value
            elif name == "error":
                self.status.set(value)
                job.failed = True
            elif name == "done":
                done = True
        if arrows_changed:
            self.draw_recommendations()
        immediate = self.immediate_job is job
        if (auto or immediate) and best and MOVE.fullmatch(best):
            self.job = None
            self.immediate_job = None
            if isinstance(job, AnalysisGroup):
                self.retire_search(job)
            self.play(best, auto=not auto)
            if auto and self.current is not position and predicted:
                self.begin_ponder(predicted)
            return
        if done:
            self.job = None
            self.immediate_job = None
            if not job.failed:
                self.status.set("当前局面分析完成，引擎已开启")
            self.refresh_live_score()
            return
        self.refresh_live_score()
        self.root.after(90, lambda: self.poll(job, position, auto))

    def use_engine_line(self):
        selected = self.engine_table.selection()
        if selected:
            route = self.lines.get(selected[0], [])
            if route:
                self.play(route[0])

    def force_alternative(self):
        best = self.lines.get("0-1")
        if not self.engine_enabled or not best:
            self.status.set("等待首选引擎给出候选后可以变招")
            return
        if not self.engines or self.engines[0].protocol == "WinBoard":
            self.status.set("强制变招支持 UCI 和 UCCI 引擎")
            return
        board = self.current.board
        alternatives = tuple(move for start, end in board.create_moves()
                             if (move := coord(start) + coord(end)) != best[0]
                             and not board.leaves_king_in_check(start, end))
        if not alternatives:
            self.status.set("当前只有一种合法着法")
            return
        self.start_analysis(auto=self.engine_to_move(), excluded=best[0], alternatives=alternatives)

    def move_immediately(self):
        if not self.engine_enabled:
            self.status.set("请先开启引擎")
        elif isinstance(self.job, AnalysisGroup) and self.job.primary_best and MOVE.fullmatch(self.job.primary_best):
            self.play(self.job.primary_best, auto=not self.engine_to_move())
        elif self.job is not None:
            self.immediate_job = self.job
            self.job.finish.set()
        elif best := self.lines.get("0-1"):
            self.play(best[0], auto=not self.engine_to_move())
        else:
            self.status.set("当前局面还没有引擎候选")

    def update_score_view(self, _event=None):
        red_to_move = self.current.board.to_fen().split()[1] == "w"
        perspective = score_view(self.score_mode.get(), red_to_move, self.flipped) * (1 if red_to_move else -1)
        for iid, (unit, value) in self.engine_scores.items():
            self.engine_table.set(iid, "score", score_text(unit, value, perspective, self.engine_score_bounds.get(iid)))
        self.draw_chart()
        self.refresh_live_score()

    def refresh_live_score(self):
        depth = ""
        if "0-1" in self.engine_scores:
            mode = self.score_mode.get()
            caption = "原始分" if mode == "原始分" else "黑分" if mode == "己分" and self.flipped else "红分"
            self.live_score.set(f"{caption} {self.engine_table.set('0-1', 'score')}")
            depth = self.engine_table.set("0-1", "depth")
        else:
            self.live_score.set("评分 —")
        if self.job is not None:
            seconds = int(monotonic() - self.job.started_at)
            detail = f"分析中 {seconds//60:02d}:{seconds%60:02d}"
        elif not self.engine_enabled:
            detail = "引擎已关闭"
        elif depth:
            detail = "本次分析完成"
        else:
            detail = "等待分析"
        self.live_score_detail.set(f"深度 {depth} · {detail}" if depth else detail)

    def draw_chart(self, _event=None):
        chart = self.chart
        mode = self.score_mode.get()
        heading = "黑方视角" if mode == "己分" and self.flipped else "红方视角"
        self.chart_title.configure(text="局势曲线 · " + ("原始分" if mode == "原始分" else heading))
        width, height = chart.winfo_width(), chart.winfo_height()
        chart.delete("all")
        if width < 60 or height < 40:
            return
        chart.create_line(38, height/2, width-14, height/2, fill="#b3c4b8", dash=(3, 3))
        for label, y in (("+1000", 13), ("0", height/2), ("−1000", height-12)):
            chart.create_text(30, y, text=label, anchor="e", fill=MUTED, font=(FONT, 7))
        route, point = [], self.current
        while point is not None:
            route.append(point)
            point = point.parent
        route.reverse()
        span = width - 54
        samples = []
        for i, node in enumerate(route):
            red_to_move = node.board.to_fen().split()[1] == "w"
            value = node.evaluation
            if node.mate is not None:
                red_wins = node.mate > 0 or (node.mate == 0 and not red_to_move)
                value = 1000 if red_wins else -1000
            if value is not None:
                value = max(-1000, min(1000, value * score_view(mode, red_to_move, self.flipped)))
                samples.append((39 + i * span / max(1, len(route) - 1), height/2 - value * (height-25) / 2000))
        if not samples:
            chart.create_text(width / 2 + 12, height / 2 - 13, text="分析局面后记录评分", fill=MUTED, font=(FONT, 9))
        if len(samples) > 1:
            chart.create_line(*[value for sample in samples for value in sample], fill=ACCENT, width=2)
        for x, y in samples:
            chart.create_oval(x-3, y-3, x+3, y+3, fill=ACCENT, outline="")

    def maybe_computer(self):
        if self.engine_to_move() and self.job is None:
            if self.cloud_mode.get() == "仅查询":
                self.start_analysis(auto=True)
            else:
                self.search_cloud(automatic=True)

    def engine_to_move(self):
        turn = self.current.board.to_fen().split()[1]
        return (self.engine_enabled and self.clock_expired is not self.current
                and self.computer.get() == ("引擎执黑" if turn == "b" else "引擎执红"))

    def clear_ponder(self):
        if self.pending_ponder is not None:
            self.retire_search(self.pending_ponder[2])
            self.pending_ponder = None

    def begin_ponder(self, move):
        engines = self.engines
        if not self.preferences.get("ponder") or not engines or engines[0].protocol == "WinBoard":
            return
        start,end = squares(move)
        board = self.current.board
        if not board.is_valid_move(start,end) or board.leaves_king_in_check(start,end):
            return
        limit = self.time_plan.limit(len(self.current.line())+1)
        try:
            job=Analysis(engines[0], engine_fen(self.study.root.board), self.current.line()+[move],
                         max(1,min(30,int(self.depth.get()))),1,threads=max(1,min(16,int(self.engine_threads.get()))),
                         hash_size=max(16,min(2048,int(self.engine_hash.get()))),move_ms=limit,ponder=True,
                         repetition_rule=self.preferences.get("repetition_rule"))
        except ValueError:
            return
        self.pending_ponder=(self.current,move,job)

    def open_book(self):
        name = filedialog.askopenfilename(parent=self.root, title="打开本地开局库",
                                          filetypes=(("开局库", "*.xqb *.zip *.obk"),))
        if name:
            self.opening = Path(name)
            self.refresh_book()

    def refresh_book(self):
        if not self.opening:
            return
        self.book_table.delete(*self.book_table.get_children())
        self.book_rows = []
        try:
            rows = (obk.query(self.opening, self.current.board) if self.opening.suffix.lower()==".obk"
                    else bookdb.query(self.opening, self.current.board))
        except Exception as error:
            self.book_label.set(str(error)[:45])
            self.status.set(str(error))
            return
        self.book_label.set(f"{self.opening.stem} · {len(rows)} 条候选")
        self.book_rows = rows
        for index,(move, score, win, draw, lost, valid, _memo) in enumerate(rows):
            self.book_table.insert("", "end", iid=str(index),values=(move.upper()+("" if valid else " ×"), score, win, draw, lost))

    def use_book_line(self):
        chosen = self.book_table.selection()
        if chosen and self.book_rows[int(chosen[0])][5]:
            self.play(self.book_rows[int(chosen[0])][0])

    def close(self):
        if self.leave_study():
            self.remember()
            self.closed = True
            league = self.league
            self.stop_analysis()
            self.stop_league()
            deadline = monotonic() + 3
            for active in self.retiring_searches + ([league] if league else []):
                active.thread.join(timeout=max(0, deadline - monotonic()))
            for pending in self.root.tk.splitlist(self.root.tk.call("after", "info")):
                self.root.after_cancel(pending)
            self.root.destroy()


def main():
    arguments = argparse.ArgumentParser()
    frozen = getattr(sys, "frozen", False)
    if not frozen:
        arguments.add_argument("--capture", type=Path)
    arguments.add_argument("--analyze", action="store_true")
    settings = arguments.parse_args()
    if frozen and sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    root = tk.Tk()
    app = Preview(root)
    if settings.analyze:
        app.continuous_analysis.set(True)
        app.refresh_analysis_limit()
        app.tabs.select(app.engine_tab)
        root.after_idle(app.toggle_engine)
    if not frozen and settings.capture:
        from PIL import ImageGrab
        def capture():
            root.update_idletasks()
            ImageGrab.grab(window=root.winfo_id()).save(settings.capture)
            job = app.job
            app.stop_analysis()
            if job:
                job.thread.join(timeout=3)
            root.destroy()
        root.after(800, capture)
    root.mainloop()
    del app, root
    # Finalize Tk objects on their owner thread while worker threads wind down.
    gc.collect()


if __name__ == "__main__":
    main()

