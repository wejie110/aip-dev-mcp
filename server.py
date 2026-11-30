#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
===============================================================================
 AIP Dev MCP Server — AI 助手开发环境集成服务（MCP 2.0 版）
==============================================================================

 为 AI Agent（Hermes / OpenClaw / Cursor）提供开发环境工具：
   1. gateway_call           — 调用 AIP Gateway 接口（内置 MD5 签名）
   2. starbucks_gateway_call — 调用星巴克(NGBE) Gateway 接口（同一签名算法）
   3. db_schema              — 查询 MySQL 数据库（表结构、配置、业务数据）
   4. oracle_query           — 查询 Oracle 数据库（cmp6 等，只读 SELECT）
   5. nacos_config           — 查询 Nacos 配置中心（只读）
   6. redis_query            — 查询 Redis 缓存（只读）

 目录结构：
   server.py             ← 本文件：MCP 入口，配置加载，工具注册（MCP 2.0）
   config.yaml           ← 配置文件
   clients/              ← 底层客户端（MySQL / Redis / Nacos）
   handlers/             ← 工具处理函数（gateway / db / nacos / redis）

 SDK 说明：
   - 适配 MCP SDK 2.x（mcp>=2.0.0），使用新高层 API mcp.server.MCPServer
     （@server.tool() 注册 + server.run() 启动），不再使用 1.x 的
     @server.list_tools()/@server.call_tool() 低层装饰器。
   - handlers/ 与 clients/ 业务层零改动：handler 仍返回
     TextContent.model_dump() dict，由本文件 _wrap_text() 适配为
     mcp.types.CallToolResult。
   - 2026-09-02 由 mcp 1.29.1 迁移至 mcp 2.x。

 运行环境（Windows）：必须用本仓库自带的 venv（内含 mcp 2.x），不要用其它解释器
   C:/Users/wejie/Documents/aip-dev-mcp/venv/Scripts/python.exe -X utf8 server.py

   -X utf8 必须保留：config.yaml 为 UTF-8，Windows 中文系统默认 GBK，
     不加会直接 UnicodeDecodeError 退出（2026-09-29 已复现）。
   - 依赖版本以 venv 内实际安装为准：pip install -r requirements.txt

 MCP 客户端配置（Hermes ~/.hermes/config.yaml，Windows 路径此处用正斜杠书写，
 写进 config.yaml 时用反斜杠同样有效）：
   aip_dev:
     command: /mnt/c/Windows/System32/cmd.exe
     args:
     - /c
     - C:/Users/wejie/Documents/aip-dev-mcp/venv/Scripts/python.exe -X utf8
       C:/Users/wejie/Documents/aip-dev-mcp/server.py

 作者：红豆（Hermes） + 迁移 2026-09-02 / 路径校正 2026-09-29
===============================================================================
"""
import json
import yaml
import os
import sys

# ── Oracle Instant Client 依赖 libaio.so.1 ───────────────────────────────────
# ld.so 在进程启动时缓存库搜索路径，进程内改 LD_LIBRARY_PATH 不生效，
# 因此这里做一次 re-exec，让 MCP 进程从启动起就带上 Instant Client 目录。
_ORACLE_IC_DIR = os.environ.get(
    "ORACLE_CLIENT_LIB_DIR", "/home/wejie/.hermes-tools-store/instantclient_19_28")
if (sys.platform.startswith("linux")          # Windows 不需要（走 PATH），且 Windows 没有 LD_LIBRARY_PATH
        and os.path.isdir(_ORACLE_IC_DIR)
        and _ORACLE_IC_DIR not in os.environ.get("LD_LIBRARY_PATH", "").split(":")
        and not os.environ.get("_AIP_MCP_IC_REEXEC")):
    _env = dict(os.environ)
    _env["LD_LIBRARY_PATH"] = _ORACLE_IC_DIR + (
        ":" + _env["LD_LIBRARY_PATH"] if _env.get("LD_LIBRARY_PATH") else "")
    _env["_AIP_MCP_IC_REEXEC"] = "1"
    os.execve(sys.executable, [sys.executable] + sys.argv, _env)

# ── 配置加载 ──────────────────────────────────────────────────────────────────

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.yaml")
with open(CONFIG_PATH) as f:
    config = yaml.safe_load(f)

GATEWAY           = config["gateway"]
STARBUCKS_GATEWAY = config.get("starbucks_gateway", {})
CONNS   = config.get("connections", {})
DBS     = config.get("databases", {})
ORACLE_DBS = config.get("oracle_databases", {})
NACOS   = config.get("nacos", {})
REDIS   = config.get("redis", {})

# ── 导入 handler 函数（业务层，与 1.x 版完全一致） ─────────────────────────────

from handlers.gateway_call import handle_gateway_call
from handlers.db_schema    import handle_db_schema
from handlers.oracle_query import handle_oracle_query
from handlers.nacos_config  import handle_nacos_config
from handlers.redis_query   import handle_redis_query


# ── MCP 2.0 Server ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    from typing import Annotated, Literal, Union
    from pydantic import Field
    from mcp.server import MCPServer
    from mcp.types import CallToolResult, TextContent

    def _wrap_text(result: dict) -> CallToolResult:
        """
        handlers 返回 TextContent.model_dump() dict（{"type":"text","text":...}），
        适配为 MCP 2.0 的 CallToolResult。
        """
        if isinstance(result, dict) and result.get("type") == "text":
            return CallToolResult(content=[TextContent(type="text", text=result.get("text", ""))])
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(
            result, indent=2, ensure_ascii=False, default=str))])

    # 可选逻辑库名，从 config 动态取 —— 对方 agent 看不到 config.yaml，
    # 不把这些值写进 schema 它只能瞎猜，第一次调用必然失败。
    _db_names  = "、".join(DBS.keys())
    _ora_names = "、".join(ORACLE_DBS.keys())

    server = MCPServer(
        "aip-dev-mcp",
        version="2.0.0",
        instructions=(
            "AIP 开发环境只读探测服务，6 个工具：\n"
            f"· db_schema(db, query) —— MySQL 只读 SELECT。db 只能取：{_db_names}\n"
            f"· oracle_query(db, query) —— Oracle 只读 SELECT/WITH。db 只能取：{_ora_names}（schema HICMPYZNEW）\n"
            "· redis_query(command) —— 只读命令 GET/HGET/HGETALL/HLEN/KEYS/SCAN；"
            "先用 HLEN 或 KEYS 看规模，再取具体值\n"
            "· nacos_config(action, ...) —— action=config 查单个配置(需 dataId)；"
            "search 搜配置(需 keyword)；service 查服务实例(需 serviceName)\n"
            "· gateway_call(method, biz_content) —— AIP Gateway，自动签名\n"
            "· starbucks_gateway_call(method, biz_content) —— 星巴克 NGBE Gateway，签名算法同 AIP\n"
            "规则：\n"
            "1. 除两个 gateway_call 外全部只读；SQL 必须以 SELECT 或 WITH 开头，写操作会被服务端拒绝。\n"
            "2. db 写错会返回「未知数据库 + 已配置列表」，照返回的列表改即可。\n"
            "3. 查表结构用 SHOW COLUMNS FROM 表名，或查 information_schema；不要猜列名。\n"
            "4. gateway_call 会真实调用业务链路、可能落数据；方法名不确定时先问人，不要试错。\n"
            "5. 结果集：Oracle 超 500 行会截断并标 truncated；MySQL 不截断，大表查询自己加 LIMIT。"
        ),
    )

    @server.tool(
        name="gateway_call",
        description="调用 AIP Gateway 接口，自动签名。传入方法名和业务参数，返回 JSON 响应。",
    )
    def gateway_call(
        method: Annotated[str, Field(
            description="接口方法名。示例：nsos.getCg、rpt.shopSettleQuery")],
        biz_content: Annotated[dict, Field(
            description="业务参数 JSON 对象。示例：{\"orgCode\":\"10201\",\"billNo\":\"JHDD20260624000016\"}")],
    ) -> CallToolResult:
        return _wrap_text(handle_gateway_call(
            {"method": method, "biz_content": biz_content}, GATEWAY))

    @server.tool(
        name="starbucks_gateway_call",
        description="调用星巴克(NGBE) Gateway 接口，自动签名。传入方法名和业务参数，返回 JSON 响应。签名算法与 AIP 一致，仅 IP/端口不同（10.18.8.157:9889）。",
    )
    def starbucks_gateway_call(
        method: Annotated[str, Field(
            description="接口方法名。示例：sale.posConfig、nsos.getCg")],
        biz_content: Annotated[Union[dict, list], Field(
            description="业务参数 JSON 对象或数组。对象示例：{\"orgCode\":\"10201\"}；数组示例：[{\"msgId\":\"xxx\",\"shopCode\":\"C00001\"}]")],
    ) -> CallToolResult:
        return _wrap_text(handle_gateway_call(
            {"method": method, "biz_content": biz_content}, STARBUCKS_GATEWAY))

    @server.tool(
        name="db_schema",
        description="查询 MySQL 数据库（仅 SELECT）。用于查表结构、配置项、业务数据。",
    )
    def db_schema(
        db: Annotated[str, Field(
            description=f"逻辑数据库名，只能取：{_db_names}")],
        query: Annotated[str, Field(
            description="SQL SELECT 语句。示例：SELECT * FROM information_schema.COLUMNS WHERE TABLE_NAME='cnt'")],
    ) -> CallToolResult:
        return _wrap_text(handle_db_schema({"db": db, "query": query}, CONNS, DBS))

    @server.tool(
        name="oracle_query",
        description="查询 Oracle 数据库（cmp6 等，仅 SELECT/WITH，只读）。用于查 cmp6 业务表、核对落库结果。",
    )
    def oracle_query(
        db: Annotated[str, Field(
            description=f"逻辑库名，只能取：{_ora_names}（cmp6 的默认 schema 是 HICMPYZNEW）")],
        query: Annotated[str, Field(
            description="SQL SELECT 语句。示例：SELECT * FROM TPURSTKMAXMIN WHERE OPRORGCODE='9190R713'")],
    ) -> CallToolResult:
        return _wrap_text(handle_oracle_query({"db": db, "query": query}, CONNS, ORACLE_DBS))

    @server.tool(
        name="nacos_config",
        description="查询 Nacos 配置中心（只读，禁止增删改）。支持查单个配置、搜索配置、查服务实例。",
    )
    def nacos_config(
        action: Annotated[Literal["config", "search", "service"], Field(
            description="操作类型：config 查单个配置（需 dataId）/ search 搜配置（需 keyword）/ service 查服务实例（需 serviceName）")],
        dataId: Annotated[str | None, Field(
            description="配置 ID，如 aip-nsos.yml。action=config 时必填")] = None,
        group: Annotated[str, Field(
            description="配置分组，默认 DEFAULT_GROUP")] = "DEFAULT_GROUP",
        keyword: Annotated[str | None, Field(
            description="搜索关键字。action=search 时必填")] = None,
        serviceName: Annotated[str | None, Field(
            description="服务名，如 aip-nsos。action=service 时必填")] = None,
    ) -> CallToolResult:
        return _wrap_text(handle_nacos_config(
            {"action": action, "dataId": dataId, "group": group,
             "keyword": keyword, "serviceName": serviceName}, NACOS))

    @server.tool(
        name="redis_query",
        description="查询 Redis 缓存（只读，禁止写入）。支持 GET/HGET/HGETALL/HLEN/KEYS/SCAN 等只读命令。",
    )
    def redis_query(
        command: Annotated[str, Field(
            description="Redis 只读命令。示例：HGET aip4:intf-define shopSettleQuery")],
    ) -> CallToolResult:
        return _wrap_text(handle_redis_query({"command": command}, REDIS))

    # 传输方式：
    #   默认 stdio —— Hermes 当子进程拉起，只服务本机（原行为，不变）
    #   --transport streamable-http --port 8901 —— 对外提供 HTTP，其他机器上的客户端也能连
    import argparse
    _ap = argparse.ArgumentParser(description="aip-dev-mcp")
    _ap.add_argument("--transport", default="stdio",
                     choices=["stdio", "sse", "streamable-http"])
    _ap.add_argument("--host", default="0.0.0.0")
    _ap.add_argument("--port", type=int, default=8901)
    _args = _ap.parse_args()
    if _args.transport == "stdio":
        server.run()
    else:
        print(f"MCP 已启动： http://{_args.host}:{_args.port}/mcp")
        server.run(transport=_args.transport, host=_args.host, port=_args.port)
