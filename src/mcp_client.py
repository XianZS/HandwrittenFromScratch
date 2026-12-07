"""
---
Agent里面有工具，但是不同Agent之间不能共用对方的工具，那么现在就需要采取一种措施，
把工具独立出来。
让每一个Agent都可以去调用它。
说人话就是把tool独立出来。
---
MCP 的消息格式是 JSON-RPC 2.0。
本地服务器最常用的传输方式是 stdio：客户端把服务器作为子进程启动，往它的标准输入写请求，从它的标准输出读响应，每条消息占一行。
服务器的日志只能写到标准错误，标准输出上只能出现协议消息。
---
"""

import json
import threading
import os
import subprocess
from mcp import MCPError

TIMEOUT = 3.0
PROTOCOL_VERSION = 2.0


class MCPServer:
    """
    一个mcp服务器进程，以及和它说话的方式。
    """

    def __init__(self, name, command, args=(), env=None):
        self.name = name
        self.proc = subprocess.Popen(
            [command, *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
            env={
                **os.environ,
                **(env or {}),
            },
        )
        self.next_id = 0
        self.lock = threading.Lock()

    def _send(self, msg):
        self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def request(self, method, params=None):
        with self.lock:
            self.next_id += 1
            rid = self.next_id
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "method": method,
                    "params": params or {},
                }
            )
            while True:
                line = self._readline()
                msg = json.loads(line)
                if msg.get("id") != rid:
                    continue
                if "error" in msg:
                    raise MCPError(
                        f"{msg['error'].get('code')}: {msg['error'].get('message')}"
                    )
                return msg["result"]

    def notify(self, method, parmas=None):
        with self.lock:
            self._send(
                {
                    "jsonrpc": "2.0",
                    "method": method,
                    "params": parmas or {},
                }
            )

    def _readline(self):
        result = []
        t = threading.Thread(target=lambda: result.append(self.proc.stdout.readline()))
        t.start()
        t.join(TIMEOUT)
        if not result or not result[0]:
            raise MCPError(f"MCP 服务器 {self.name} 没有响应或已退出")
        return result[0]

    def initialize(self):
        info = self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "nami-agent", "version": "0.8"},
            },
        )
        self.notify("notifications/initialized")
        return info

    def list_tools(self):
        tools, cursor = [], None
        while True:  # 工具多时会分页
            result = self.request("tools/list", {"cursor": cursor} if cursor else {})
            tools += result.get("tools", [])
            cursor = result.get("nextCursor")
            if not cursor:
                return tools

    def call_tool(self, tool, arguments):
        result = self.request("tools/call", {"name": tool, "arguments": arguments})
        parts = []
        for block in result.get("content", []):
            if block.get("type") == "text":
                parts.append(block["text"])
            else:  # 图片、音频等，这一版只告诉模型有这么个东西
                parts.append(f"[{block.get('type')} 内容，已省略]")
        text = "\n".join(parts) or "(空结果)"
        return f"Error: {text}" if result.get("isError") else text


def register_server(server, safe=()):
    """把一个服务器的全部工具注册成 mcp__服务器__工具。"""
    for t in server.list_tools():
        full = f"mcp__{server.name}__{t['name']}"
        desc = (t.get("description") or "")[:1000]  # 描述也是提示词，限个长度
        TOOLS[full] = {
            "schema": {
                "type": "function",
                "function": {
                    "name": full,
                    "description": f"[MCP:{server.name}] {desc}",
                    "parameters": t.get("inputSchema")
                    or {"type": "object", "properties": {}},
                },
            },
            "func": lambda _s=server, _t=t["name"], **args: _s.call_tool(_t, args),
        }
        # 默认不登记风险 = 按 CONFIRM 处理；只有配置里点名的工具才算只读
        if t["name"] in safe:
            TOOL_RISK[full] = Risk.SAFE
    SERVERS[server.name] = server


CONFIG_FILE = STATE_DIR / "mcp.json"


def load_servers(config_file=CONFIG_FILE, log=print):
    """读取 ~/.nami-agent/mcp.json，启动并注册里面的每个服务器。"""
    if not config_file.exists():
        return
    config = json.loads(config_file.read_text(encoding="utf-8"))
    for name, spec in config.get("servers", {}).items():
        try:
            s = MCPServer(name, spec["command"], spec.get("args", []), spec.get("env"))
            s.initialize()
            register_server(s, safe=set(spec.get("safe_tools", [])))
            log(
                f"[MCP] {name}：已接入 {sum(k.startswith(f'mcp__{name}__') for k in TOOLS)} 个工具"
            )
        except Exception as e:  # 一个服务器起不来，不影响其他的
            log(f"[MCP] {name} 启动失败：{e}")
