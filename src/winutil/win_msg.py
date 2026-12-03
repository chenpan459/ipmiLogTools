"""Chinese messages for the Windows build scripts. The .bat files stay ASCII."""

import sys

MESSAGES = {
    "old-python": "需要 Python 3.10 或更新版本。",
    "no-tk": "当前 Python 没有 tkinter，窗口程序无法打包。\n请重新安装 Python，并勾选 tcl/tk and IDLE。",
    "pip-fail": "PyInstaller 安装失败。",
    "packaging": "正在打包，请稍候。",
    "package-fail": "打包失败。",
    "exe-busy": (
        "CHMC日志分析.exe 正在运行，无法覆盖。\n"
        "请先关闭这个程序，再重新双击 build_windows.bat。"
    ),
    "no-exe": "打包结束，但没有找到 exe。",
    "no-dll": "输出目录里没有 Python 运行库 python3*.dll，程序无法启动。",
    "build-stub": (
        "src\\build 里的程序是打包中间文件，没有带上 Python 运行库。\n"
        "直接运行它会提示找不到 python313.dll。\n"
        "请重新双击 build_windows.bat，然后运行：\n"
        "release\\CHMC日志分析.exe"
    ),
    "no-runtime": "没有找到 Python，也没有已打包的程序。\n请双击 build_windows.bat 生成 exe，然后再双击本文件。",
}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "ok":
        exe = sys.argv[2] if len(sys.argv) > 2 else ""
        print("已生成，请运行这个文件：")
        print(exe)
        print()
        print("运行库已经打进这一个 exe，拷贝这个文件即可。")
        print("也可以双击 CHMC日志分析.bat。")
        return
    text = MESSAGES.get(mode)
    if text:
        print(text)


if __name__ == "__main__":
    main()
