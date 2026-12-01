#!/usr/bin/env python3
"""Task 7: three-role analysis pipeline on Agent Executor (2026-12-01 run).

Each role runs as a separate AX Task (own gVisor sandbox on its own worker).
Role code and intermediate data are shipped into the sandbox as base64 so the
pipeline never depends on shared storage between roles.
"""
import base64, subprocess, sys, uuid

NODE0 = "sg552@c220g5-120126.wisc.cloudlab.us"
AX = "/var/lib/cloudlab-colocation/agent-executor/bin/ax"
IMAGE = "docker.io/library/python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"

SQL = r'''
import csv, os, sqlite3, sys
rows = [
    ("2026-12-01","north","widget",120,3.50),
    ("2026-12-01","north","gadget",80,5.25),
    ("2026-12-01","south","widget",200,3.50),
    ("2026-12-01","south","gizmo",60,9.00),
    ("2026-12-02","north","widget",150,3.50),
    ("2026-12-02","south","gadget",90,5.25),
    ("2026-12-02","east","gizmo",40,9.00),
]
db = "/tmp/sales.db"
if os.path.exists(db): os.remove(db)
con = sqlite3.connect(db); cur = con.cursor()
cur.execute("CREATE TABLE sales(day TEXT, region TEXT, product TEXT, qty INT, price REAL)")
cur.executemany("INSERT INTO sales VALUES (?,?,?,?,?)", rows); con.commit()
cur.execute("SELECT day, region, product, qty, price FROM sales ORDER BY day, region")
w = csv.writer(sys.stdout)
for r in cur.fetchall(): w.writerow(r)
con.close()
'''

ANALYSIS = r'''
import csv, json, sys
rows = list(csv.reader(open(sys.argv[1])))
by_region, by_product, total = {}, {}, 0.0
for day, region, product, qty, price in rows:
    rev = int(qty) * float(price)
    total += rev
    by_region[region] = by_region.get(region, 0.0) + rev
    by_product[product] = by_product.get(product, 0.0) + rev
print(json.dumps({"total_revenue": round(total, 2),
                  "by_region": {k: round(v, 2) for k, v in sorted(by_region.items())},
                  "by_product": {k: round(v, 2) for k, v in sorted(by_product.items())}}))
'''

REPORT = r'''
import json, sys
d = json.load(open(sys.argv[1]))
lines = ["# Sales report", "", "Total revenue: %.2f" % d["total_revenue"], "",
         "| region | revenue |", "|---|---|"]
lines += ["| %s | %.2f |" % (k, v) for k, v in d["by_region"].items()]
lines += ["", "| product | revenue |", "|---|---|"]
lines += ["| %s | %.2f |" % (k, v) for k, v in d["by_product"].items()]
print("\n".join(lines))
'''


def b64(s):
    return base64.b64encode(s.encode()).decode()


def stage(base, code, infile, infile_data):
    name = f"{base}-{uuid.uuid4().hex[:6]}"
    yaml_doc = f"""apiVersion: ax.io/v1alpha1
kind: Task
metadata:
  name: {name}
  atespace: default
spec:
  profile:
    image: {IMAGE}
  commands: ['sh', '-c', 'sleep 900']
  debug: true
"""
    pre = ""
    if infile_data is not None:
        pre = f"echo {b64(infile_data)} | base64 -d > {infile}; "
    arg = f" {infile}" if infile else ""
    ssh_cmd = f"echo {b64(code)} | base64 -d > /tmp/{name}.py; {pre}python3 /tmp/{name}.py{arg}"
    return name, f"""
# ---- stage {base} as {name} ----
kubectl --kubeconfig=/etc/kubernetes/admin.conf -n ate-workers delete pods --all --force --grace-period=0 > /dev/null 2>&1 || true
for i in $(seq 1 40); do
  ready=$(kubectl --kubeconfig=/etc/kubernetes/admin.conf -n ate-workers get pods --no-headers 2>/dev/null | grep -c ' 1/1  *Running')
  [ "$ready" = "2" ] && break
  sleep 3
done
for i in $(seq 1 20); do
  [ -z "$({AX} get tasks 2>/dev/null | awk 'NR>1')" ] && break
  sleep 3
done
cat > /tmp/{name}.yaml <<'YAML'
{yaml_doc}YAML
{AX} apply -f /tmp/{name}.yaml
for i in $(seq 1 15); do
  out=$({AX} resume task {name} 2>&1)
  case "$out" in
    *"no worker has room"*) sleep 5 ;;
    *) echo "$out"; break ;;
  esac
done
sleep 2
echo "===BEGIN {base}"
{AX} ssh {name} -- sh -c '{ssh_cmd}'
echo "===END {base}"
{AX} describe task {name} 2>&1 | head -14
{AX} delete task {name} > /dev/null 2>&1 || true
sleep 20
"""


def run(script):
    return subprocess.run(["ssh", "-o", "BatchMode=yes", NODE0, "sudo -n bash -s"],
                          input=script, capture_output=True, text=True, timeout=900)


HEAD = f"""export KUBECONFIG=/etc/kubernetes/admin.conf
AX={AX}
if ! ss -H -lnt 'sport = :8080' | grep -q .; then
  kubectl --kubeconfig=/etc/kubernetes/admin.conf -n ax-system port-forward --address=127.0.0.1 svc/ax-server 8080:8080 > /tmp/ax-forward.log 2>&1 &
  for i in $(seq 1 20); do ss -H -lnt 'sport = :8080' | grep -q . && break; sleep 1; done
fi
ss -H -lnt 'sport = :8080' | head -1
"""


def section(text, tag):
    lines = text.splitlines()
    out, grab = [], False
    for ln in lines:
        if ln.startswith(f"===BEGIN {tag}"):
            grab = True; continue
        if ln.startswith(f"===END {tag}"):
            grab = False; continue
        if grab:
            out.append(ln)
    return "\n".join(out).strip()


def main():
    p = run(HEAD)
    if "8080" not in p.stdout:
        print("port-forward failed:", p.stderr[-400:]); sys.exit(1)

    n1, s1 = stage("task7-sql", SQL, None, None)
    p = run(HEAD + s1)
    sql_out = section(p.stdout, "task7-sql")
    print(f"=== sql ({n1}) ===\n{sql_out[:400]}")
    if "2026-12-01" not in sql_out:
        print("apply/resume output:\n" + p.stdout[:800] + "\nERR:" + p.stderr[-400:]); sys.exit(1)

    n2, s2 = stage("task7-analysis", ANALYSIS, "/tmp/sales.csv", sql_out + "\n")
    p = run(HEAD + s2)
    an_out = section(p.stdout, "task7-analysis")
    print(f"=== analysis ({n2}) ===\n{an_out[:500]}")
    if not an_out.startswith("{"):
        print("apply output:\n" + p.stdout[:800] + "\nERR:" + p.stderr[-400:]); sys.exit(1)

    n3, s3 = stage("task7-report", REPORT, "/tmp/summary.json", an_out + "\n")
    p = run(HEAD + s3)
    rep_out = section(p.stdout, "task7-report")
    print(f"=== report ({n3}) ===\n{rep_out[:900]}")
    if "# Sales report" not in rep_out:
        print("apply output:\n" + p.stdout[:800] + "\nERR:" + p.stderr[-400:]); sys.exit(1)


if __name__ == "__main__":
    main()
