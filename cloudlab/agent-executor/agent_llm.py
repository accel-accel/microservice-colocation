"""Prompt-driven agent loop that runs inside an AX sandbox.

Two roles exchange messages through the in-cluster relay.  The "model" is a
deterministic stand-in with a fixed thinking latency, so that the only variable
across layouts is the network path between the two sandboxes.
"""
import argparse
import json
import os
import socket
import time
import urllib.parse
import urllib.request

TOOLS = [
    {"name": "send_message", "description": "send a message to the peer agent",
     "parameters": {"to": "peer name", "msg": "message body"}},
    {"name": "finish", "description": "stop the loop and return the result",
     "parameters": {"answer": "final answer"}},
]

SYSTEM_PROMPTS = {
    "analysis": (
        "You are the analysis agent of a data-analytics pipeline. "
        "You receive a request from the driver, analyse the sales data and hand "
        "the numbers to the report agent with send_message, then wait for its ack. "
        "Keep every message short."
    ),
    "report": (
        "You are the report agent. You receive numbers from the analysis agent, "
        "render a one-line markdown summary and send it back with send_message."
    ),
}


def http_get(url, timeout):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read().decode()


def send(base, to, msg):
    q = urllib.parse.urlencode({"to": to, "msg": msg})
    return http_get(base + "/send?" + q, 20)


def poll(base, name, wait):
    q = urllib.parse.urlencode({"name": name, "wait": wait})
    return http_get(base + "/poll?" + q, wait + 40)


def mock_model(role, prompt, latency_ms):
    """Deterministic prompt-sensitive stand-in for an LLM call."""
    time.sleep(latency_ms / 1000.0)
    if role == "analysis":
        rows = prompt.count("row")
        return {"tool": "send_message",
                "args": {"msg": "analysis rows=%d revenue=3437.5" % rows}}
    return {"tool": "send_message", "args": {"msg": "report ok at %d" % int(time.time())}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--peer", default="")
    ap.add_argument("--relay", required=True)
    ap.add_argument("--rounds", type=int, default=50)
    ap.add_argument("--latency-ms", type=float, default=25.0)
    ap.add_argument("--start", action="store_true")
    ap.add_argument("--out", default="/tmp/result.json")
    a = ap.parse_args()

    system = SYSTEM_PROMPTS[a.role]
    result = {"role": a.role, "name": a.name, "node": socket.gethostname(), "rounds": 0}

    if a.start:
        t0 = time.time()
        for i in range(a.rounds):
            prompt = "request %d\n" % i + "row\n" * 5
            step = mock_model(a.role, prompt, a.latency_ms)
            send(a.relay, a.peer, step["args"]["msg"] + " #%d" % i)
            reply = poll(a.relay, a.name, 60)
            if reply == "TIMEOUT":
                result["error"] = "timeout at round %d" % i
                break
            result["rounds"] = i + 1
        result["elapsed_ms"] = round((time.time() - t0) * 1000.0, 1)
    else:
        seen = 0
        deadline = time.time() + 900
        while time.time() < deadline:
            msg = poll(a.relay, a.name, 30)
            if msg == "TIMEOUT":
                break
            prompt = system + "\n" + msg
            step = mock_model(a.role, prompt, a.latency_ms)
            send(a.relay, a.peer, step["args"]["msg"])
            seen += 1
            if seen >= a.rounds * 2:
                break
        result["rounds"] = seen

    with open(a.out, "w") as f:
        json.dump(result, f)
    print("RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
