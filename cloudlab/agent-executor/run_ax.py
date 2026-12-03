"""Orchestrate the AX agent co-location experiment from node0.

layout local : relay + both sandboxes on node1
layout split : relay + sandbox A on node1, sandbox B on node2
"""
import argparse
import base64
import json
import os
import subprocess
import time

from placement import check_layout, task_nodes

AX = "/var/lib/cloudlab-colocation/agent-executor/bin/ax"
KC = ["kubectl", "--kubeconfig=/etc/kubernetes/admin.conf"]
IMG = ("docker.io/library/python:3.12-slim@sha256:"
       "5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016")
RELAY = "http://relay.default.svc.cluster.local"
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["KUBECONFIG"] = "/etc/kubernetes/admin.conf"


def sh(cmd, timeout=600, check=True):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                       stdin=subprocess.DEVNULL)
    if check and p.returncode != 0:
        raise RuntimeError("%s -> %s" % (" ".join(cmd), (p.stderr or p.stdout)[-400:]))
    return (p.stdout or "") + (p.stderr or "")


def apply(obj_str):
    p = subprocess.run(KC + ["apply", "-f", "-"], input=obj_str,
                       capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError("apply failed: " + (p.stderr or p.stdout)[-400:])
    return p.stdout


def ax(*a, timeout=600, check=True):
    return sh([AX, *a], timeout=timeout, check=check)


def kc(*a, timeout=600, check=True):
    return sh(KC + list(a), timeout=timeout, check=check)


def ensure_forward():
    if "LISTEN" in sh(["ss", "-H", "-lnt", "sport = :8080"], check=False):
        return
    subprocess.Popen(KC + ["-n", "ax-system", "port-forward", "--address=127.0.0.1",
                           "svc/ax-server", "8080:8080"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     stdin=subprocess.DEVNULL)
    for _ in range(20):
        if "LISTEN" in sh(["ss", "-H", "-lnt", "sport = :8080"], check=False):
            return
        time.sleep(1)
    raise RuntimeError("ax-server port-forward did not come up")


def deploy_relay():
    src = open(os.path.join(HERE, "relay.py")).read()
    apply(json.dumps({"apiVersion": "v1", "kind": "ConfigMap",
                      "metadata": {"name": "relay-src", "namespace": "default"},
                      "data": {"relay.py": src}}))
    container = {"name": "relay", "image": IMG,
                 "command": ["python3", "/src/relay.py"],
                 "ports": [{"containerPort": 8080}],
                 "volumeMounts": [{"name": "src", "mountPath": "/src"}]}
    podspec = {"nodeSelector": {"cloudlab-node": "node1"},
               "containers": [container],
               "volumes": [{"name": "src", "configMap": {"name": "relay-src"}}]}
    dep = {"apiVersion": "apps/v1", "kind": "Deployment",
           "metadata": {"name": "relay", "namespace": "default"},
           "spec": {"replicas": 1,
                    "selector": {"matchLabels": {"app": "relay"}},
                    "template": {"metadata": {"labels": {"app": "relay"}},
                                 "spec": podspec}}}
    apply(json.dumps(dep))
    apply(json.dumps({"apiVersion": "v1", "kind": "Service",
                      "metadata": {"name": "relay", "namespace": "default"},
                      "spec": {"selector": {"app": "relay"},
                               "ports": [{"port": 80, "targetPort": 8080}]}}))
    kc("-n", "default", "rollout", "status", "deploy/relay", "--timeout=180s")

    ax("delete", "gateway", "relay-gw", check=False)
    gw = ("apiVersion: ax.io/v1alpha1\nkind: Gateway\nmetadata:\n  name: relay-gw\n"
          "  atespace: default\nspec:\n  egress:\n    - http:\n"
          '        hostnames: ["relay.default.svc.cluster.local"]\n')
    open("/tmp/relay-gw.yaml", "w").write(gw)
    ax("apply", "-f", "/tmp/relay-gw.yaml")
    print("[relay] deployed on node1")


def set_pools(local):
    kc("-n", "ate-workers", "patch", "workerpool", "ax-workers", "--type=merge",
       "-p", json.dumps({"spec": {"replicas": 2 if local else 1}}), check=False)
    kc("-n", "ate-workers", "patch", "workerpool", "cloudlab-node2", "--type=merge",
       "-p", json.dumps({"spec": {"replicas": 0 if local else 1}}), check=False)
    for _ in range(80):
        out = kc("-n", "ate-workers", "get", "pods", "--no-headers", check=False)
        rows = [l.split() for l in out.strip().splitlines() if "Running" in l]
        if len(rows) >= 2:
            return rows
        time.sleep(3)
    raise RuntimeError("workers did not converge")


def make_tasks():
    for t in ax("get", "tasks", check=False).splitlines()[1:]:
        ax("delete", "task", t.split()[0], check=False)
    names = []
    for n in ("coloc-a", "coloc-b"):
        y = ("apiVersion: ax.io/v1alpha1\nkind: Task\nmetadata:\n  name: %s\n"
             "  atespace: default\nspec:\n  profile:\n    image: %s\n"
             "  commands: ['sh', '-c', 'sleep 1800']\n  debug: true\n"
             "  gateway:\n    name: relay-gw\n") % (n, IMG)
        path = "/tmp/%s.yaml" % n
        open(path, "w").write(y)
        ax("apply", "-f", path, check=False)
        for _ in range(12):
            out = ax("resume", "task", n, check=False)
            if "no worker has room" in out:
                time.sleep(5)
                continue
            break
        names.append(n)
    time.sleep(6)
    return names


def push(script, task):
    b64 = base64.b64encode(open(os.path.join(HERE, script), "rb").read()).decode()
    ax("ssh", task, "--", "sh", "-c", "echo %s | base64 -d > /tmp/%s" % (b64, script),
       check=False)


def run_round(layout, rounds, outdir):
    ensure_forward()
    pods = set_pools(local=(layout == "local"))
    nodes = sorted(r[2] for r in pods if len(r) > 2)
    tasks = make_tasks()
    for t in tasks:
        push("agent_llm.py", t)
    for t in tasks:
        ax("ssh", t, "--", "sh", "-c",
           "curl -s -m 10 %s/reset > /dev/null; echo ok" % RELAY, check=False)

    placement = task_nodes(tasks)
    valid, reason = check_layout(placement, layout)
    print("[placement] %s valid=%s %s" % (layout, valid, reason))

    common = "--relay %s --rounds %d --latency-ms 25" % (RELAY, rounds)
    blog = "/tmp/B-%s-%d.out" % (layout, int(time.time()))
    bp = subprocess.Popen([AX, "ssh", "coloc-b", "--", "python3", "/tmp/agent_llm.py",
                           "--role", "report", "--name", "b", "--peer", "a", *common.split()],
                          stdout=open(blog, "w"), stderr=subprocess.STDOUT,
                          stdin=subprocess.DEVNULL)
    time.sleep(6)
    t0 = time.time()
    aout = ax("ssh", "coloc-a", "--", "python3", "/tmp/agent_llm.py", "--role", "analysis",
              "--name", "a", "--peer", "b", "--start", *common.split(), timeout=1200)
    wall = round((time.time() - t0) * 1000.0, 1)
    try:
        bp.wait(timeout=180)
    except subprocess.TimeoutExpired:
        bp.kill()
    rec = {"layout": layout, "rounds": rounds, "wall_ms": wall, "nodes": nodes,
           "valid": valid, "placement_reason": reason, "placement": placement,
           "a_out": [l for l in aout.splitlines() if "RESULT" in l][-1:],
           "b_out": open(blog).read().strip().splitlines()[-1:]}
    os.makedirs(outdir, exist_ok=True)
    path = os.path.join(outdir, "%s-%d.json" % (layout, int(time.time())))
    json.dump(rec, open(path, "w"), indent=2)
    print(json.dumps(rec))
    return rec


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--layout", required=True, choices=["local", "split"])
    ap.add_argument("--rounds", type=int, default=50)
    ap.add_argument("--outdir", default="/tmp/coloc")
    ap.add_argument("--skip-deploy", action="store_true")
    a = ap.parse_args()
    if not a.skip_deploy:
        deploy_relay()
    print(json.dumps(run_round(a.layout, a.rounds, a.outdir)))
