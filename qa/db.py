"""数据库连接：优先环境变量，其次复用 aip-dev-mcp 的 config.yaml（避免在这里再存一份密码）。"""
import os

DEFAULT_MCP_CONFIG = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.yaml")


def _resolve():
    if os.getenv("QA_DB_HOST"):
        return dict(
            host=os.environ["QA_DB_HOST"],
            port=int(os.getenv("QA_DB_PORT", "3306")),
            user=os.getenv("QA_DB_USER", "aip"),
            password=os.environ["QA_DB_PASSWORD"],
            database=os.getenv("QA_DB_NAME", "aip_qa"),
        )
    cfg_path = os.getenv("AIP_MCP_CONFIG", DEFAULT_MCP_CONFIG)
    if not os.path.exists(cfg_path):
        raise SystemExit(
            f"找不到数据库连接配置：{cfg_path}\n"
            f"请设置环境变量 QA_DB_HOST/QA_DB_USER/QA_DB_PASSWORD，"
            f"或用 AIP_MCP_CONFIG 指向 aip-dev-mcp 的 config.yaml"
        )
    import yaml
    conn = yaml.safe_load(open(cfg_path, encoding="utf-8"))["connections"]["starbucks-db"]
    return dict(
        host=conn["host"], port=conn["port"],
        user=conn["user"], password=conn["password"],
        database=os.getenv("QA_DB_NAME", "aip_qa"),
    )


def win_to_wsl(p):
    """Windows 盘符路径在 WSL 下转成 /mnt/x/...。
    配置文件里写的是 D:\\...，在 WSL 里直接当路径用会建出字面量目录或找不到文件。"""
    import os as _os
    import re as _re
    if not p or _os.name == "nt":
        return p
    m = _re.match(r"^([A-Za-z]):[\\/](.*)$", p)
    if m:
        return "/mnt/" + m.group(1).lower() + "/" + m.group(2).replace("\\", "/")
    return p


def connect(autocommit=False):
    import pymysql
    cfg = _resolve()
    cfg.update(charset="utf8mb4", autocommit=autocommit, cursorclass=pymysql.cursors.DictCursor)
    return pymysql.connect(**cfg)


def describe():
    """给回执用：显示连的是哪台哪库（不含密码）。"""
    cfg = _resolve()
    return f"{cfg['user']}@{cfg['host']}:{cfg['port']}/{cfg['database']}"
