"""Prompt-driven agent loop that runs inside an AX sandbox.

With DEEPSEEK_API_KEY in the environment the agent really calls the model and
acts on what it says; without it the model is a fixed-latency stand-in so that
co-location can be measured with the model delay held constant.
"""
import argparse
import json
import os
import socket
import time
import urllib.parse
import urllib.request

API = "https://api.deepseek.com/chat/completions"
MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")

SYSTEM_PROMPTS = {
    "analysis": (
        "You are the analysis agent of a data-analytics pipeline. The driver "
        "sends you raw sales rows. Compute the total revenue, then hand ONE short "
        "message with the number to the report agent by calling send_message. "
        "After that reply to the driver with 'done'. Reply with JSON only: "
        '{"tool": "send_message", "msg": "..."} or {"tool": "finish", "msg": "..."}'
    ),
    "report": (
        "You are the report agent. You receive a revenue number from the analysis "
        "agent. Render a one-line markdown summary and send it back with "
        'send_message. Reply with JSON only: {"tool": "send_message", "msg": "..."}'
    ),
}


def _load_key():
    key = os.environ.get("DEEPSEEK_API_KEY", "")
    if not key and os.path.exists("/tmp/dk"):
        key = open("/tmp/dk").read().strip()
    return key


KEY = _load_key()


def http_get(url, timeout):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read().decode()


def send(base, to, msg):
    return http_get(base + "/send?" + urllib.parse.urlencode({"to": to, "msg": msg}), 20)


def poll(base, name, wait):
    return http_get(base + "/poll?" + urllib.parse.urlencode({"name": name, "wait": wait}),
                    wait + 40)


def mock_step(role, prompt, latency_ms):
    time.sleep(latency_ms / 1000.0)
    if role == "analysis":
        total = sum(int(x) for x in prompt.split() if x.isdigit() and len(x) < 6)
        return {"tool": "send_message", "msg": "analysis total=%d" % total}
    return {"tool": "send_message", "msg": "report ok at %d" % int(time.time())}


def model_step(role, prompt):
    body = json.dumps({
        "model": MODEL,
        "messages": [{"role": "system", "content": SYSTEM_PROMPTS[role]},
                     {"role": "user", "content": prompt}],
        "max_tokens": 160,
        "temperature": 0,
    }).encode()
    req = urllib.request.Request(API, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + KEY,
    })
    with urllib.request.urlopen(req, timeout=90) as r:
        payload = json.load(r)
    text = payload["choices"][0]["message"]["content"]
    usage = payload.get("usage", {})
    try:
        step = json.loads(text[text.index("{"):text.rindex("}") + 1])
    except Exception:
        step = {"tool": "finish", "msg": text[:200]}
    step["_usage"] = usage
    step["_model_text"] = text[:400]
    return step


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--peer", default="")
    ap.add_argument("--relay", required=True)
    ap.add_argument("--rounds", type=int, default=50)
    ap.add_argument("--latency-ms", type=float, default=25.0)
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--start", action="store_true")
    ap.add_argument("--out", default="/tmp/result.json")
    a = ap.parse_args()

    use_model = bool(a.real and KEY)
    step_fn = (lambda p: model_step(a.role, p)) if use_model else \
              (lambda p: mock_step(a.role, p, a.latency_ms))
    result = {"role": a.role, "name": a.name, "node": socket.gethostname(),
              "mode": "llm" if use_model else "mock", "rounds": 0, "turns": [],
              "usage": {"prompt_tokens": 0, "completion_tokens": 0}}

    if a.start:
        t0 = time.time()
        for i in range(a.rounds):
            prompt = "request %d\n" % i + "widget 100 gizmo 40 gadget 20\n"
            step = step_fn(prompt)
            if "_usage" in step:
                result["usage"]["prompt_tokens"] += step["_usage"].get("prompt_tokens", 0)
                result["usage"]["completion_tokens"] += step["_usage"].get("completion_tokens", 0)
            send(a.relay, a.peer, step.get("msg", ""))
            reply = poll(a.relay, a.name, 60)
            if reply == "TIMEOUT":
                result["error"] = "timeout at round %d" % i
                break
            result["turns"].append({"round": i, "sent": step.get("msg", ""), "got": reply,
                                     "prompt": prompt[:160],
                                     "model_text": step.get("_model_text", "")[:400]})
            result["rounds"] = i + 1
            json.dump(result, open(a.out, "w"))
        result["elapsed_ms"] = round((time.time() - t0) * 1000.0, 1)
    else:
        seen = 0
        deadline = time.time() + 1200
        while time.time() < deadline:
            msg = poll(a.relay, a.name, 60)
            if msg == "TIMEOUT":
                break
            step = step_fn(SYSTEM_PROMPTS[a.role] + "\n" + msg)
            if "_usage" in step:
                result["usage"]["prompt_tokens"] += step["_usage"].get("prompt_tokens", 0)
                result["usage"]["completion_tokens"] += step["_usage"].get("completion_tokens", 0)
            out = step.get("msg", "")
            send(a.relay, a.peer, out)
            result["turns"].append({"got": msg, "sent": out,
                                     "prompt": (SYSTEM_PROMPTS[a.role] + "\n" + msg)[:160],
                                     "model_text": step.get("_model_text", "")[:400]})
            json.dump(result, open(a.out, "w"))
            seen += 1
            if seen >= a.rounds * 2:
                break
        result["rounds"] = seen

    with open(a.out, "w") as f:
        json.dump(result, f)
    print("RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
