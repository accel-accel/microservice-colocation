"""Run the prompt-driven pipeline with a real LLM inside AX sandboxes."""
import base64
import json
import os
import subprocess
import sys
import time

AX = "/var/lib/cloudlab-colocation/agent-executor/bin/ax"
KC = ["kubectl", "--kubeconfig=/etc/kubernetes/admin.conf"]
IMG = ("docker.io/library/python:3.12-slim@sha256:"
       "5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016")
RELAY = "http://relay.default.svc.cluster.local"
HERE = "/tmp/agentx"
os.environ["KUBECONFIG"] = "/etc/kubernetes/admin.conf"
KEY = (os.environ.get("DEEPSEEK_API_KEY") or open("/tmp/dk-host").read().strip())
GW = "relay-gw"


def sh(cmd, timeout=600, check=True):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                       stdin=subprocess.DEVNULL)
    if check and p.returncode != 0:
        raise RuntimeError("%s -> %s" % (" ".join(cmd), (p.stderr or p.stdout)[-400:]))
    return (p.stdout or "") + (p.stderr or "")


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


def set_pools(split):
    kc("-n", "ate-workers", "patch", "workerpool", "ax-workers", "--type=merge",
       "-p", json.dumps({"spec": {"replicas": 1 if split else 2}}), check=False)
    kc("-n", "ate-workers", "patch", "workerpool", "cloudlab-node2", "--type=merge",
       "-p", json.dumps({"spec": {"replicas": 1 if split else 0}}), check=False)
    for _ in range(80):
        out = kc("-n", "ate-workers", "get", "pods", "--no-headers", check=False)
        if len([l for l in out.splitlines() if "Running" in l]) >= 2:
            return
        time.sleep(3)
    raise RuntimeError("workers did not converge")


def deploy_gateway():
    y = ("apiVersion: ax.io/v1alpha1\nkind: Gateway\nmetadata:\n  name: %s\n"
         "  atespace: default\nspec:\n  egress:\n    - http:\n"
         '        hostnames: ["relay.default.svc.cluster.local"]\n'
         "    - https:\n"
         '        hostnames: ["api.deepseek.com"]\n') % GW
    open("/tmp/gw.yaml", "w").write(y)
    ax("delete", "gateway", GW, check=False)
    print("[gw]", ax("apply", "-f", "/tmp/gw.yaml", check=False).strip()[:200])


def make_tasks():
    for t in ax("get", "tasks", check=False).splitlines()[1:]:
        ax("delete", "task", t.split()[0], check=False)
    for n in ("coloc-a", "coloc-b"):
        y = ("apiVersion: ax.io/v1alpha1\nkind: Task\nmetadata:\n  name: %s\n"
             "  atespace: default\nspec:\n  profile:\n    image: %s\n"
             "  commands: ['sh', '-c', 'sleep 1800']\n  debug: true\n"
             "  gateway:\n    name: %s\n") % (n, IMG, GW)
        open("/tmp/%s.yaml" % n, "w").write(y)
        print("[task]", n, ax("apply", "-f", "/tmp/%s.yaml" % n, check=False).strip()[:160])
        for _ in range(12):
            out = ax("resume", "task", n, check=False)
            if "no worker has room" in out:
                time.sleep(5)
                continue
            break
    time.sleep(8)


def push_key(task, script):
    src = open(os.path.join(HERE, script)).read()
    src = src.replace('KEY = _load_key()', 'KEY = "%s"' % KEY)
    b64 = base64.b64encode(src.encode()).decode()
    ax("ssh", task, "--", "sh", "-c",
       "echo %s | base64 -d > /tmp/%s" % (b64, script), check=False)


def main():
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    ensure_forward()
    set_pools(split=(len(sys.argv) > 2 and sys.argv[2] != "local"))
    deploy_gateway()
    make_tasks()
    for t in ("coloc-a", "coloc-b"):
        push_key(t, "agent_llm.py")
    print("[probe]", ax("ssh", "coloc-a", "--", "sh", "-c",
                        "python3 -c \"print(open('/tmp/agent_llm.py').read().count('KEY = \\\"'))\"",
                        check=False).strip()[-120:])

    cmd_b = ("cd /tmp && python3 agent_llm.py --role report --name coloc-b "
             "--peer coloc-a --relay %s --rounds %d --real > /tmp/b.log 2>&1; "
             "echo BDONE" % (RELAY, rounds))
    pb = subprocess.Popen([AX, "ssh", "coloc-b", "--", "sh", "-c", cmd_b],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          stdin=subprocess.DEVNULL)
    time.sleep(6)
    cmd_a = ("cd /tmp && python3 agent_llm.py --role analysis --name coloc-a "
             "--peer coloc-b --relay %s --rounds %d --real --start" % (RELAY, rounds))
    out = ax("ssh", "coloc-a", "--", "sh", "-c", cmd_a, timeout=900, check=False)
    print(out[-3000:])
    try:
        pb.wait(timeout=180)
    except subprocess.TimeoutExpired:
        pb.kill()
    print("--- B ---")
    print(ax("ssh", "coloc-b", "--", "sh", "-c",
             "cat /tmp/result.json 2>&1 | tail -c 1200", check=False)[-1200:])


if __name__ == "__main__":
    main()
