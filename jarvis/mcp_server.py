"""A minimal MCP server over stdio that forwards every call to the running Jarvis.

Claude Code starts this file as its own process, so it uses the standard library only.
"""

import json
import os
import socket
import sys


def ask(message):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.connect(os.environ["JARVIS_SOCKET"])
        with connection.makefile("rw", encoding="utf-8") as stream:
            stream.write(json.dumps({**message, "token": os.environ["JARVIS_TOKEN"]}) + "\n")
            stream.flush()
            return json.loads(stream.readline())


def respond(method, params):
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {}}, "serverInfo": {"name": "jarvis", "version": "0.1.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return ask({"method": "list"})
    if method == "tools/call":
        try:
            return ask({"method": "call", "name": params.get("name"), "arguments": params.get("arguments") or {}})
        except (OSError, ValueError, KeyError) as error:
            return {"content": [{"type": "text", "text": f"Jarvis is not reachable: {error}"}], "isError": True}
    return None


def main():
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict) or "id" not in message or "method" not in message:
            continue  # Notifications need no reply.
        try:
            result = respond(message["method"], message.get("params") or {})
            reply = ({"result": result} if result is not None
                     else {"error": {"code": -32601, "message": "Method not found"}})
        except (OSError, ValueError, KeyError) as error:
            reply = {"error": {"code": -32603, "message": str(error)}}
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": message["id"], **reply}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
