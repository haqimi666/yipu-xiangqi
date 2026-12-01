from dataclasses import asdict
from datetime import datetime
import os
from pathlib import Path
from queue import Empty, Queue
import sys
from threading import Thread
from time import monotonic
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import bookdb
import cloud
import obk
from dialogs import EnginesDialog, EntryDialog, PositionDialog, PreferencesDialog
from league import League
from model import Study, chinese_notation, squares
from palette import PAPER, INK, MUTED, FONT
from settings import DEFAULT_KEYS, PALETTES, TimePlan, load_preferences, save_preferences, speak
from uci import Engine


if getattr(sys, "frozen", False):
    local_data = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    PREF_PATH = local_data / "Yipu" / "preferences.json"
else:
    PREF_PATH = Path(__file__).resolve().with_name("preferences.json")


class WorkbenchFeatures:
    def init_features(self):
        self.preferences = load_preferences(PREF_PATH)
        self.continuous_analysis = tk.BooleanVar(value=self.preferences.get("continuous_analysis", True))
        self.show_arrows = tk.BooleanVar(value=self.preferences.get("show_arrows", True))
        controls = {"depth": self.depth, "multi": self.multi, "threads": self.engine_threads, "hash": self.engine_hash}
        old_preset = self.preferences.pop("shark_scoring", None)
        custom = self.preferences.pop("custom_analysis", None)
        self.preferences.pop("score_type", None)
        if old_preset and isinstance(custom, dict):
            self.preferences.update({key: custom[key] for key in controls if key in custom})
        if old_preset is not None:
            self.preferences["score_mode"] = "原始分"
        self.time_plan = TimePlan(**self.preferences.get("timing", {}))
        for setting, var in controls.items():
            if setting in self.preferences:
                var.set(str(self.preferences[setting]))
        self.engines = []
        for value in self.preferences.get("engines", []):
            try:
                engine = Engine(**value)
                if Path(engine.path).is_file() and engine.protocol in ("UCI", "UCCI", "WinBoard"):
                    self.engines.append(engine)
            except (TypeError, OSError):
                continue
        self.shortcuts = {}
        self.cloud_mode = tk.StringVar(value=self.preferences.get("cloud_mode", "仅查询"))
        self.cloud_status = tk.StringVar(value="点击查询只提交当前局面的 FEN")
        self.cloud_rows = []
        self.cloud_request = 0
        self.cloud_pending = None
        self.book_rows = []
        self.league = None
        self.league_fens = ()
        self.clock_on = False
        self.clock_expired = None
        self.clock_anchor = monotonic()
        self.clock_text = tk.StringVar(value="计时未启用")
        self.remaining = {"w": self.time_plan.main_seconds * 1000, "b": self.time_plan.main_seconds * 1000}
        self.pending_ponder = None

    def remember(self):
        self.preferences.update(
            geometry=self.root.geometry(), tab=self.tabs.index("current"),
            engines=[asdict(profile) for profile in self.engines],
            cloud_mode=self.cloud_mode.get(),
            score_mode=self.score_mode.get(),
            continuous_analysis=self.continuous_analysis.get(),
            show_arrows=self.show_arrows.get(),
            league_rule=self.league_rule.get(),
            depth=self.depth.get(), multi=self.multi.get(), threads=self.engine_threads.get(),
            hash=self.engine_hash.get(), timing=asdict(self.time_plan),
        )
        try:
            PREF_PATH.parent.mkdir(parents=True, exist_ok=True)
            save_preferences(PREF_PATH, self.preferences)
        except OSError as error:
            self.status.set(f"设置写入失败：{error}")

    def keybindings(self):
        for event_id in self.shortcuts:
            self.root.unbind(event_id)
        self.shortcuts.clear()
        for name, shortcut in self.preferences.get("keys", DEFAULT_KEYS).items():
            if not shortcut:
                continue
            definition = "<" + shortcut + ">"
            if name in ("open", "save"):
                action = self.open_game if name == "open" else self.save_game
                self.root.bind(definition, lambda _event, cmd=action: cmd())
            else:
                self.root.bind(definition, lambda event, where=name: self.shortcut(event, where))
            self.shortcuts[definition] = True

    def edit_preferences(self):
        result = PreferencesDialog(self.root, self.preferences, self.time_plan).result
        if result is None:
            return
        options, reset = result
        self.preferences.update(options)
        self.time_plan = TimePlan(**options["timing"])
        self.reset_clock()
        if reset:
            self.root.geometry("1260x808+72+26")
            self.tabs.select(self.record_tab)
        self.keybindings()
        self.draw()
        self.resume_review_analysis()
        self.remember()

    def edit_engines(self):
        result = EnginesDialog(self.root, self.engines).result
        if result is not None:
            self.engines = result
            self.engine = Path(result[0].path) if result else None
            self.refresh_analysis_engine_label()
            self.change_engine_mode()
            self.remember()

    def refresh_analysis_engine_label(self):
        self.engine_label.set(self.engines[0].label if self.engines else "选择本地引擎")

    def edit_position(self):
        result = PositionDialog(self.root, self.current.board, self.board_palette(), flipped=self.flipped).result
        if result and self.leave_study():
            self.set_study(Study(result))
            self.status.set("已载入编辑后的局面")

    def say_current(self):
        speak("。".join(text for text in (self.current.title, self.note.get("1.0", "end-1c").strip()) if text))

    def reset_clock(self):
        self.clock_on = False
        self.clock_expired = None
        self.clock_anchor = monotonic()
        self.remaining = {"w": self.time_plan.main_seconds * 1000, "b": self.time_plan.main_seconds * 1000}
        self.refresh_clock()

    def toggle_clock(self):
        if not self.time_plan.main_seconds:
            self.status.set("先在设置里填写局时")
            self.edit_preferences()
            return
        if self.clock_on:
            left = self.current_remaining()
            if left == 0:
                self.refresh_clock()
                return
            turn = self.current.board.to_fen().split()[1]
            self.remaining[turn] = left
            self.clock_on = False
        else:
            if self.clock_expired is self.current:
                self.status.set("计时结束，行棋方超时")
                return
            if self.clock_expired is not None:
                self.reset_clock()
            self.clock_anchor = monotonic()
            self.clock_on = True
            self.maybe_computer()
        self.refresh_clock()

    def current_remaining(self):
        side = self.current.board.to_fen().split()[1]
        if not self.clock_on:
            return None
        return max(0, self.remaining[side] - round((monotonic() - self.clock_anchor)*1000))

    def refresh_clock(self):
        def display(milliseconds):
            seconds = (max(0, milliseconds) + 999) // 1000
            return f"{seconds//60:02d}:{seconds%60:02d}"
        if self.time_plan.main_seconds:
            side = self.current.board.to_fen().split()[1]
            left = self.current_remaining()
            values = {**self.remaining}
            if left is not None:
                values[side] = left
            self.clock_text.set(f"红 {display(values['w'])}   黑 {display(values['b'])}")
            if left == 0:
                self.remaining[side] = 0
                self.clock_expired = self.current
                self.clock_on = False
                self.cancel_search()
                if self.cloud_pending:
                    self.cloud_pending = False
                if self.current.is_main_line():
                    self.study.info["result"] = "0-1" if side == "w" else "1-0"
                    self.dirty = True
                self.status.set("计时结束，行棋方超时")
        else:
            self.clock_text.set("计时未启用")

    def tick(self):
        if not self.closed:
            self.refresh_clock()
            self.refresh_live_score()
            self.root.after(300, self.tick)

    def background(self, task, done, failure):
        channel = Queue()
        def work():
            try:
                channel.put((True, task()))
            except Exception as error:
                channel.put((False, error))
        Thread(target=work, daemon=True).start()
        self.root.after(70, self.poll_background, channel, done, failure)

    def poll_background(self, channel, done, failure):
        if self.closed:
            return
        try:
            ok, result = channel.get_nowait()
        except Empty:
            self.root.after(70, self.poll_background, channel, done, failure)
            return
        (done if ok else failure)(result)

    def setup_cloud(self):
        pane = self.cloud_tab
        tk.Label(pane, text="中国象棋云库", bg=PAPER, fg=INK, font=(FONT,14,"bold")).pack(anchor="w",pady=(15,8))
        tool = tk.Frame(pane,bg=PAPER)
        tool.pack(fill="x",pady=(0,7))
        self.button(tool,"查询当前局面",self.search_cloud,primary=True).pack(side="left",padx=(0,5))
        self.button(tool,"走选中着法",self.use_cloud_line).pack(side="left")
        modes = tk.Frame(pane,bg=PAPER)
        modes.pack(fill="x",pady=(0,6))
        tk.Label(modes,text="人机自动走法",fg=MUTED,bg=PAPER).pack(side="left",padx=(0,6))
        ttk.Combobox(modes,state="readonly",width=12,textvariable=self.cloud_mode,
                     values=("仅查询","最佳着法","合理着法")).pack(side="left")
        tk.Label(pane,textvariable=self.cloud_status,bg=PAPER,fg=MUTED,wraplength=340,justify="left").pack(anchor="w")
        self.cloud_table = ttk.Treeview(pane,columns=("move","score","rank","note"),show="headings",style="Study.Treeview")
        for key,label,width in (("move","着法",86),("score","评分",50),("rank","排序",46),("note","备注",116)):
            self.cloud_table.heading(key,text=label)
            self.cloud_table.column(key,width=width,stretch=key=="note",anchor="center")
        self.cloud_table.pack(fill="both",expand=True,pady=(7,0))

    def reset_position_cloud(self):
        self.cloud_request += 1
        self.cloud_pending = None
        self.cloud_rows = []
        self.cloud_table.delete(*self.cloud_table.get_children())
        self.cloud_status.set("当前局面已变化，可重新查询")

    def search_cloud(self, automatic=False):
        if self.cloud_pending is not None:
            self.cloud_pending = self.cloud_pending or automatic
            return
        target = self.current
        self.cloud_request += 1
        token = self.cloud_request
        self.cloud_pending = automatic
        self.cloud_status.set("正在查询……")
        def success(rows):
            if token != self.cloud_request or target is not self.current:
                return
            play_automatically = self.cloud_pending
            self.cloud_pending = None
            legal = []
            for row in rows:
                start,end = squares(row.move)
                if target.board.is_valid_move(start,end) and not target.board.leaves_king_in_check(start,end):
                    move = target.board.copy().move(start, end, check=False)
                    legal.append((row, chinese_notation(move.to_text())))
            self.cloud_rows = [row for row, _ in legal]
            self.cloud_table.delete(*self.cloud_table.get_children())
            for index, (row, title) in enumerate(legal):
                self.cloud_table.insert("", "end", iid=str(index),
                    values=(title, row.score if row.score is not None else "—", row.rank, row.note))
            self.cloud_status.set(f"当前局面有 {len(legal)} 条候选")
            if play_automatically and self.engine_to_move():
                pick = cloud.choose(self.cloud_rows,self.cloud_mode.get())
                if pick:
                    self.play(pick.move, auto=False)
                else:
                    self.start_analysis(auto=True)
        def failed(error):
            if token == self.cloud_request and target is self.current:
                play_automatically = self.cloud_pending
                self.cloud_pending = None
                self.cloud_status.set("云库查询失败: " + str(error)[:65])
                if play_automatically and self.engine_to_move():
                    self.start_analysis(auto=True)
        self.background(lambda: cloud.candidates(target.board), success, failed)

    def use_cloud_line(self):
        selected = self.cloud_table.selection()
        if selected:
            self.play(self.cloud_rows[int(selected[0])].move)

    def create_library(self):
        filename = filedialog.asksaveasfilename(parent=self.root, title="新建 XQB",defaultextension=".xqb",
                                               filetypes=(("XQB","*.xqb"),))
        if not filename:
            return
        try:
            bookdb.create(filename)
        except Exception as error:
            messagebox.showerror("新建开局库失败",str(error),parent=self.root)
            return
        self.opening=Path(filename)
        self.refresh_book()

    def selected_book_record(self):
        selection = self.book_table.selection()
        return self.book_rows[int(selection[0])] if selection else None

    def editable(self):
        if self.opening and self.opening.suffix.lower()==".xqb":
            return True
        self.status.set("请选择本地 .xqb 文件进行编辑")
        return False

    def edit_book(self, new=False):
        if not self.editable():
            return
        old = None if new else self.selected_book_record()
        if not new and old is None:
            self.status.set("先选中一条开局库着法")
            return
        result = EntryDialog(self.root,old).result
        if result:
            start,end = squares(result[0])
            board = self.current.board
            if not board.is_valid_move(start,end) or board.leaves_king_in_check(start,end):
                self.status.set("不是当前局面的合法着法")
                return
            try:
                if old and old[0] != result[0]:
                    raise ValueError("请用新增操作改变着法坐标")
                bookdb.update(self.opening,board,*result)
                self.refresh_book()
            except Exception as error:
                self.status.set(str(error))

    def delete_book(self):
        selected = self.selected_book_record()
        if self.editable() and selected and messagebox.askyesno("删除开局库着法", f"删除 {selected[0]}？",parent=self.root):
            try:
                bookdb.delete(self.opening,self.current.board,selected[0])
                self.refresh_book()
            except Exception as error:
                self.status.set(str(error))

    def merge_book(self):
        if not self.editable():
            return
        source = filedialog.askopenfilename(parent=self.root, title="选择合并来源",filetypes=(("开局库","*.xqb *.zip"),))
        if source:
            target = self.opening
            self.status.set("正在合并开局库")
            def completed(count):
                self.status.set(f"合并完成，新增 {count} 条")
                self.refresh_book()
            self.background(lambda:bookdb.merge(target,source),completed,lambda error:self.status.set(str(error)))

    def convert_book(self):
        direction = messagebox.askyesnocancel("互转已知局面",
            "是：OBK → XQB\n否：XQB → OBK\n\n默认验证过标准开局。也可以加载其他已核对的 FEN 到 OBK 键映射。",parent=self.root)
        if direction is None:
            return
        source_ext, destination_ext = ("obk","xqb") if direction else ("xqb","obk")
        source = filedialog.askopenfilename(parent=self.root,title="选择来源开局库",filetypes=((source_ext.upper(),"*."+source_ext),))
        if not source:
            return
        map_file = None
        if messagebox.askyesno("OBK 局面映射","加载额外的 FEN → OBK 键 JSON 映射？",parent=self.root):
            map_file = filedialog.askopenfilename(parent=self.root,title="选择已验证索引映射",filetypes=(("JSON","*.json"),))
            if not map_file:
                return
        target = filedialog.asksaveasfilename(parent=self.root,title="输出已知局面",defaultextension="."+destination_ext,
                                            filetypes=((destination_ext.upper(),"*."+destination_ext),))
        if not target:
            return
        self.status.set("正在转换已知局面")
        def done(result):
            count,total=result
            self.status.set(f"已转换 {count} 条着法，源库共 {total} 条")
            messagebox.showinfo("互转结果",f"输出 {count} 条，源文件 {total} 条。\n其余记录需要对应局面索引或为重复记录。",parent=self.root)
        self.background(lambda:obk.convert(source,target,obk.mapping(map_file)),done,lambda error:self.status.set(str(error)))

    def add_games_to_book(self):
        if not self.editable():
            return
        files = filedialog.askopenfilenames(parent=self.root, title="选择要批量入库的棋谱",
                                           filetypes=(("棋谱","*.xqf *.pgn *.che *.mxq"),))
        if not files:
            return
        target = self.opening
        self.status.set("正在读取棋谱并入库")
        def perform():
            studies, errors = [], []
            for path in files:
                try:
                    studies.append(Study.load(path))
                except Exception:
                    errors.append(Path(path).name)
            return bookdb.record_studies(target,studies),len(studies),errors
        def complete(result):
            count, games, errors = result
            self.status.set(f"已入库 {games} 盘，共 {count} 条，失败 {len(errors)} 盘")
            if errors:
                messagebox.showinfo("部分棋谱无法读取","\n".join(errors[:10]),parent=self.root)
            self.refresh_book()
        self.background(perform,complete,lambda error:self.status.set(str(error)))

    def setup_league(self):
        pane = self.league_tab
        tk.Label(pane,text="引擎联赛",bg=PAPER,fg=INK,font=(FONT,14,"bold")).pack(anchor="w",pady=(16,8))
        row=tk.Frame(pane,bg=PAPER)
        row.pack(fill="x",pady=(0,7))
        self.league_values=[tk.StringVar(value=str(v)) for v in (1,8,120)]
        for label,value,width in zip(("轮次","深度","最多半回合"),self.league_values,(4,4,5)):
            tk.Label(row,text=label,bg=PAPER,fg=MUTED).pack(side="left")
            ttk.Entry(row,textvariable=value,width=width).pack(side="left",padx=(4,8))
        actions=tk.Frame(pane,bg=PAPER)
        actions.pack(fill="x",pady=(0,8))
        for name,fn in (("选局面文件",self.choose_league_fens),("开始",self.start_league),("停止",self.stop_league)):
            self.button(actions,name,fn).pack(side="left",padx=(0,6))
        tk.Label(actions,text="棋规",bg=PAPER,fg=MUTED).pack(side="left",padx=(4,4))
        self.league_rule = tk.StringVar(value=self.preferences.get("league_rule", "亚规"))
        ttk.Combobox(actions, state="readonly", width=6, textvariable=self.league_rule,
                     values=("亚规", "无")).pack(side="left")
        self.league_status=tk.StringVar(value="使用引擎管理中的参赛者，结果保存为 PGN 和 CSV")
        tk.Label(pane,textvariable=self.league_status,bg=PAPER,fg=MUTED,justify="left",wraplength=350).pack(anchor="w")
        self.league_table=ttk.Treeview(pane,columns=("name","win","draw","lost","points"),show="headings",style="Study.Treeview")
        for key,label,width in (("name","引擎",131),("win","胜",36),("draw","和",36),("lost","负",36),("points","积分",48)):
            self.league_table.heading(key,text=label)
            self.league_table.column(key,width=width,stretch=key=="name",anchor="center")
        self.league_table.pack(fill="both",expand=True,pady=(8,0))

    def choose_league_fens(self):
        path=filedialog.askopenfilename(parent=self.root,title="选择起始 FEN 文件",filetypes=(("文本","*.txt *.fen"),))
        if not path:
            return
        try:
            import model
            lines=[line.strip() for line in Path(path).read_text(encoding="utf-8-sig").splitlines() if line.strip()]
            if len(lines)>5000 or not lines:
                raise ValueError("局面文件需要 1 至 5000 行")
            for line in lines:
                model.parse_position(line)
            self.league_fens=tuple(lines)
            self.league_status.set(f"已载入 {len(lines)} 个起始局面")
        except (OSError,ValueError) as error:
            self.league_status.set(str(error))

    def start_league(self):
        if self.league:
            return
        if len(self.engines) < 2:
            self.league_status.set("请在引擎管理添加至少两个引擎")
            return
        try:
            rounds,depth,plies=(int(value.get()) for value in self.league_values)
            if not (1<=rounds<=40 and 1<=depth<=30 and 2<=plies<=600):
                raise ValueError()
        except ValueError:
            self.league_status.set("轮次 1–40、深度 1–30、半回合 2–600")
            return
        folder=filedialog.askdirectory(parent=self.root,title="选择联赛输出目录")
        if not folder:
            return
        directory=Path(folder)/datetime.now().strftime("弈谱联赛-%Y%m%d-%H%M%S-%f")
        self.league=League(self.engines,rounds,depth,plies,directory,self.time_plan,self.league_fens,
                           repetition_rule=self.preferences.get("repetition_rule"), cycles=self.league_rule.get() != "无")
        self.league_table.delete(*self.league_table.get_children())
        self.watch_league(self.league)

    def stop_league(self):
        if self.league:
            self.league.stop.set()

    def watch_league(self, league):
        if self.closed or league is not self.league:
            return
        while True:
            try:
                event,data=league.events.get_nowait()
            except Empty:
                break
            if event=="status":
                self.league_status.set(data)
            elif event=="game":
                number,red,black,result,reason,rows=data
                self.league_table.delete(*self.league_table.get_children())
                for row in rows:
                    self.league_table.insert("","end",values=row)
                self.league_status.set(f"第 {number} 局 {red} {result} {black} · {reason}")
            elif event=="error":
                self.league_status.set(str(data))
            elif event=="done":
                if league.stop.is_set():
                    self.league_status.set("联赛已停止")
                self.league=None
                return
        self.root.after(150,lambda:self.watch_league(league))

    def board_palette(self):
        return PALETTES.get(self.preferences.get("theme"),PALETTES["竹木"])

