#!/usr/bin/env python3
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
p = subprocess.Popen([sys.executable, str(ROOT / "mcp" / "anlang_mcp.py")],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     text=True, cwd=str(ROOT))

def rpc(obj):
    p.stdin.write(json.dumps(obj) + "\n")
    p.stdin.flush()
    line = p.stdout.readline()
    if not line:
        raise RuntimeError("MCP server closed")
    return json.loads(line)

r = rpc({"jsonrpc":"2.0","id":1,"method":"initialize","params":{}})
assert r["result"]["serverInfo"]["name"] == "anlang-mcp"
r = rpc({"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}})
names = [t["name"] for t in r["result"]["tools"]]
assert "anlang_check" in names and "anlang_native_run" in names and "anlang_stdlib" in names and "anlang_anhi" in names
src = '(anl 1 (module mcp.test) (fn main (params) (ret u32) (effects) (return (const u32 7))))'
r = rpc({"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"anlang_check","arguments":{"source":src}}})
assert not r["result"]["isError"], r
r = rpc({"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"anlang_run","arguments":{"source":src}}})
assert not r["result"]["isError"] and "7" in r["result"]["content"][0]["text"], r
r = rpc({"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"anlang_stdlib","arguments":{}}})
assert not r["result"]["isError"] and "std.string" in r["result"]["content"][0]["text"], r
r = rpc({"jsonrpc":"2.0","id":6,"method":"resources/read","params":{"uri":"anlang://docs/stdlib"}})
assert r["result"]["contents"][0]["text"]
r = rpc({"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"anlang_anhi","arguments":{"source":src}}})
assert not r["result"]["isError"] and '"anhi":1' in r["result"]["content"][0]["text"], r
p.stdin.close(); p.wait(timeout=10)
print("mcp smoke ok")
