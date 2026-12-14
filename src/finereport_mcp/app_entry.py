"""FineReport MCP 统一入口：兼容单文件 EXE（GUI / --serve / --doctor / --cli）与源码调用。"""
from __future__ import annotations

import sys


def _hide_own_console_if_double_clicked() -> None:
    """在 Windows 下从资源管理器双击启动控制台版 EXE 时，隐藏自动弹出的黑框。

    通过 GetConsoleProcessList 检查当前控制台附加进程数：
    - 若进程数 <= 2（通常仅 EXE 自身与加载器），说明是双击新建的独占控制台，可安全隐藏；
    - 若 > 2（从 cmd / PowerShell 启动），说明用户已在终端里操作，保持控制台可见。
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return
        buf = (ctypes.c_uint * 4)()
        count = kernel32.GetConsoleProcessList(buf, 4)
        if 0 < count <= 2:
            user32.ShowWindow(hwnd, 0)
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)

    # 1) STDIO MCP Server 模式：严格保持 stdin/stdout 纯净，不导入 tkinter
    if "--serve" in args:
        from finereport_mcp.server import main as server_main

        server_main()
        return 0

    # 2) CLI 体检或命令行向导模式
    if "--doctor" in args or "--cli" in args:
        from finereport_mcp.setup_cli import main as cli_main

        cli_args = [a for a in args if a != "--cli"]
        return cli_main(cli_args)

    # 3) 默认：打开桌面图形配置界面
    if getattr(sys, "frozen", False):
        _hide_own_console_if_double_clicked()

    from finereport_mcp.setup_gui import main as gui_main

    return gui_main(args)


if __name__ == "__main__":
    sys.exit(main())
