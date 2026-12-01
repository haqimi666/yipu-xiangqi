# 弈谱 · 象棋工作台

弈谱是一款 Windows 中国象棋桌面工具，用来打谱、复盘和拆棋。

**免费使用分支（变着）打谱。** 弈谱提供鲨鱼象棋免费版 1.8.2 未包含的分支打谱功能。同一局面可以保留多条走法，在着法树里切换、调整顺序、删除变着并逐着添加注释。主线和变着可以一起保存为 XQF 或 PGN。 [鲨鱼象棋版本说明](https://www.sharkchess.com/download) · [鲨鱼象棋 VIP 功能表](https://www.sharkchess.com/buy)

![弈谱着法树中的主线和变着](docs/board-variations.png)

## 主要功能

- **棋谱与局面**　编辑棋盘和先行方，导入或导出 FEN，一键复制中文棋谱文本。
- **实时引擎分析**　连接自己的皮卡鱼等本地引擎。走棋或切换局面后继续分析，实时显示分数和最优着法箭头。「强制变招」可排除当前首选并重新搜索。
- **开局库与云库**　打开本机 XQB 开局库或含 XQB 的 ZIP。在线 ChessDB 查询会发送当前局面的 FEN，返回的候选着法以中象记谱显示。
- **引擎联赛**　让本地引擎互换红黑对弈，保存对局 PGN 和积分 CSV。

## 快速上手

1. 从 [Releases](../../releases) 下载 `Yipu-Windows-x64.exe`，双击运行。
2. 在「引擎分析 → 引擎管理」里添加本机引擎。皮卡鱼选择 UCI。在「开局库 → 打开开局库」里选择自己的库。
3. 选中棋谱中的一步，点「新建变着」，再在棋盘上走出另一招。之后可以在着法树中切换路线。

## 从源码构建

在装有 CPython 3.12 x64 和 Tcl/Tk 的 Windows 上，从仓库根目录运行。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm Yipu.spec
```

成品位于 `dist\Yipu.exe`。弈谱自有代码按 GPL-3.0-or-later 授权，详见 [LICENSE](LICENSE)。第三方组件及各自许可见 [THIRD-PARTY.md](THIRD-PARTY.md)。
