#!/usr/bin/env python3
"""Drive the mock-LLM agent co-location experiment from node0 (root).

Creates three AX tasks, measures where each lands, starts the agents inside
the sandboxes and times N rounds of a->b->c message passing.
"""
import argparse
import base64
import json
import os
import subprocess
import time

KC = ["kubectl", "--kubeconfig=/etc/kubernetes/admin.conf"]
AX = "/var/lib/cloudlab-colocation/agent-executor/bin/ax"
IMG = ("docker.io/library/python:3.12-slim@sha256:"
       "5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016")
PORTS = {"a": 9200, "b": 9201, "c": 9202}
NAMES = {"a": "coloc-a", "b": "coloc-b", "c": "coloc-c"}


def run(cmd, timeout=120, check=False):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise SystemExit("FAILED: %s\n%s\n%s" % (" ".join(cmd), p.stdout, p.stderr))
    return p.stdout.strip(), p.stderr.strip(), p.returncode


def ensure_forward():
    if subprocess.run(["bash", "-c", "ss -H -lnt 'sport = :8080' | grep -q ."]).returncode == 0:
        return
    subprocess.Popen(KC + ["-n", "ax-system", "port-forward", "--address=127.0.0.1",
                           "svc/ax-server", "8080:8080"],
                     stdout=open("/tmp/pf.log", "w"), stderr=subprocess.STDOUT,
                     start_new_session=True)
    for _ in range(25):
        if subprocess.run(["bash", "-c", "ss -H -lnt 'sport = :8080' | grep -q ."]).returncode == 0:
            return
        time.sleep(1)


def set_pools(spec):
    for item in spec.split(","):
        name, _, n = item.partition("=")
        run(KC + ["-n", "ate-workers", "patch", "workerpool", name.strip(),
                  "--type=merge", "-p", json.dumps({"spec": {"replicas": int(n)}})])
    for _ in range(40):
        out, _, _ = run(KC + ["-n", "ate-workers", "get", "pods", "-o", "json"], timeout=60)
        try:
            items = json.loads(out)["items"]
        except Exception:
            items = []
        ready = [p for p in items if any(c.get("type") == "Ready" and c.get("status") == "True"
                                         for c in p.get("status", {}).get("conditions", []))]
        want = sum(int(x.partition("=")[2]) for x in spec.split(","))
        if len(ready) >= want:
            return
        time.sleep(3)
    raise SystemExit("worker pools did not reach %s" % spec)


def reset_workers():
    run(KC + ["-n", "ate-workers", "delete", "pods", "--all",
              "--force", "--grace-period=0"], timeout=120)
    for _ in range(24):
        out, _, _ = run(KC + ["-n", "ate-workers", "get", "pods", "-o", "json"], timeout=60)
        try:
            items = json.loads(out)["items"]
        except Exception:
            items = []
        ready = [p for p in items if any(c.get("type") == "Ready" and c.get("status") == "True"
                                         for c in p.get("status", {}).get("conditions", []))]
        if len(items) >= 2 and len(ready) == len(items):
            return
        time.sleep(3)


def manifest(role):
    return ("apiVersion: ax.io/v1alpha1\n"
            "kind: Task\n"
            "metadata:\n"
            "  name: %s\n"
            "  atespace: default\n"
            "spec:\n"
            "  profile:\n"
            "    image: %s\n"
            "  commands: ['sh', '-c', 'sleep 1800']\n"
            "  debug: true\n" % (NAMES[role], IMG))


def create(role):
    path = "/tmp/%s.yaml" % NAMES[role]
    with open(path, "w") as f:
        f.write(manifest(role))
    run([AX, "apply", "-f", path], timeout=90)
    for _ in range(12):
        out, err, _ = run([AX, "resume", "task", NAMES[role]], timeout=90)
        if "no worker has room" in (out + err):
            time.sleep(5)
            continue
        return
    raise SystemExit("cannot resume %s: %s %s" % (NAMES[role], out, err))


def exec_in(role, cmd, timeout=180):
    out, err, rc = run([AX, "ssh", NAMES[role], "--", "sh", "-c", cmd], timeout=timeout)
    return out, err, rc


def sandbox_ip(role):
    out, err, _ = exec_in(role, "python3 -c \"import socket;print(socket.gethostbyname("
                                "socket.gethostname()))\"")
    for tok in out.split():
        if tok.startswith("10.244."):
            return tok
    out, err, _ = exec_in(role, "cat /proc/net/fib_trie")
    cands = [t.strip("|+_ ") for t in out.split() if t.strip("|+_ ").startswith("10.244.")]
    return cands[0] if cands else "unknown"


def start_agent(role, ip_ip, nxt, args):
    src = base64.b64encode(open(args.agent_src, "rb").read()).decode()
    port = PORTS[role]
    cmd = ("echo %s | base64 -d > /tmp/agent.py; nohup python3 /tmp/agent.py "
           "--role %s --port %d --next '%s' --llm-ms %d --rounds %d --payload-kb %d "
           ">/tmp/agent.log 2>&1 < /dev/null & sleep 2; "
           "python3 -c \"import socket;s=socket.create_connection(('127.0.0.1',%d),5);print('up')\""
           % (src, role, port, nxt, args.llm_ms, args.rounds, args.payload_kb, port))
    out, err, rc = exec_in(role, cmd)
    return "up" in out, out, err


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--layout", choices=["same", "split"], required=True)
    ap.add_argument("--rounds", type=int, default=60)
    ap.add_argument("--llm-ms", type=int, default=25)
    ap.add_argument("--payload-kb", type=int, default=32)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--agent-src", default="/tmp/agent.py")
    ap.add_argument("--pools", default="ax-workers=3,cloudlab-node2=0")
    ap.add_argument("--out", default="/tmp/exp-result.json")
    args = ap.parse_args()

    ensure_forward()
    results = []
    for rep in range(args.reps):
        for attempt in range(6):
            set_pools(args.pools)
            reset_workers()
            for role in ("a", "b", "c"):
                run([AX, "delete", "task", NAMES[role]], timeout=60)
            time.sleep(3)
            for role in ("a", "b", "c"):
                create(role)
            time.sleep(5)
            ips = {r: sandbox_ip(r) for r in ("a", "b", "c")}
            nets = {r: ".".join(ips[r].split(".")[:3]) for r in ips}
            same = len(set(nets.values())) == 1
            print("attempt %d rep %d ips=%s same=%s" % (attempt, rep, ips, same), flush=True)
            if (args.layout == "same" and same) or (args.layout == "split" and not same):
                break
        else:
            raise SystemExit("could not obtain layout %s" % args.layout)

        nxt = {"a": "http://%s:9201" % ips["b"], "b": "http://%s:9202" % ips["c"], "c": ""}
        for role in ("c", "b", "a"):
            ok, out, err = start_agent(role, ips[role], nxt[role], args)
            print("start %s ok=%s %s %s" % (role, ok, out.strip()[:80], err.strip()[:80]), flush=True)
            if not ok:
                raise SystemExit("agent %s failed to start" % role)

        probe, perr, _ = exec_in("b", "python3 -c \"import socket;s=socket.create_connection"
                                      "((\x27%s\x27,9200),5);print(\x27reachable\x27)\"" % ips["a"])
        print("probe b->a:", probe.strip() or perr.strip()[:120], flush=True)

        out, err, rc = exec_in("a", "python3 -c \"import json,urllib.request;d=json.dumps("
                                    "{'rounds':%d,'payload_kb':%d}).encode();r=urllib.request."
                                    "Request('http://127.0.0.1:9200/start',data=d,headers="
                                    "{'Content-Type':'application/json'});print(urllib.request."
                                    "urlopen(r,timeout=600).read().decode())\""
                               % (args.rounds, args.payload_kb), timeout=700)
        line = [l for l in out.splitlines() if l.strip().startswith("{")]
        rec = {"rep": rep, "layout": args.layout, "ips": ips, "same_node": same,
               "raw": line[-1] if line else (err or out)[:300]}
        if line:
            rec.update(json.loads(line[-1]))
        results.append(rec)
        print("RESULT", json.dumps(rec), flush=True)
        for role in ("a", "b", "c"):
            run([AX, "delete", "task", NAMES[role]], timeout=60)

    with open(args.out, "w") as f:
        json.dump(results, f, indent=2)
    print("WROTE", args.out)


if __name__ == "__main__":
    main()
