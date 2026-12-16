"""Set the shared market password on the Web host and revoke existing sessions."""
from getpass import getpass
import sys

from backend.app.services.market_auth import set_password


def main():
    if not sys.stdin.isatty():
        raise SystemExit("请在交互式终端设置行情密码")
    password = getpass("请输入新的行情密码：")
    if not password or len(password) > 256:
        raise SystemExit("密码不能为空或超过 256 个字符")
    if password != getpass("请再次输入行情密码："):
        raise SystemExit("两次输入不一致，密码未修改")
    set_password(password)
    print("行情密码已更新。原有登录已失效。")


if __name__ == "__main__":
    main()
