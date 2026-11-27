# -*- coding: utf-8 -*-
"""CoManage 入口：加载本地配置并打开主窗口。"""
from __future__ import annotations

import argparse
import sys

from comanage import config
from comanage.ui import App


def init_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="DDS1366 共存总线批量电表管理")
    parser.add_argument("--no-connect", action="store_true",
                        help="启动时不自动打开串口")
    args = parser.parse_args(argv)

    init_console()
    cfg = config.load_env()
    if not config.ENV_PATH.exists():
        try:
            config.save_env(cfg)
        except OSError:
            pass
    app = App(cfg, auto_connect=not args.no_connect)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
