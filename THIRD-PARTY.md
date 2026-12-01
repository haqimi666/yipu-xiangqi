# 第三方组件

- cchess 2.26.1，Walker Lee 与贡献者。内置源码位于 `vendor/cchess`，对应 [上游提交 de864834](https://github.com/walker8088/cchess/tree/de8648346227e7dbf8bd4ea5a17db88bb937af57)。许可见 `licenses/cchess.txt`。
- pyffish 0.0.91，Fairy-Stockfish 与贡献者。Windows x64 使用该版本的 CPython 3.12 官方 wheel。对应 [上游源码包](https://pypi.org/project/pyffish/0.0.91/#files) 随附于 `vendor-sources`，许可和作者见 `licenses/pyffish.txt` 与 `licenses/pyffish-authors.txt`。
- chardet 5.2.0，由 cchess 使用。对应 [上游源码包](https://pypi.org/project/chardet/5.2.0/#files) 随附于 `vendor-sources`，许可见 `licenses/chardet.txt`。
- Windows 运行时来自 [CPython 3.12.10](https://www.python.org/downloads/release/python-31210/)，包含 [Tcl/Tk 8.6.15](https://www.tcl.tk/software/tcltk/download.html) 和 [OpenSSL 3.0.16](https://github.com/openssl/openssl/tree/openssl-3.0.16)。许可载于 `licenses`。
- 使用 [PyInstaller 6.22.3](https://www.pyinstaller.org/en/stable/license.html) 的标准引导程序打包。构建依赖的版本见 `requirements-build.txt`。
