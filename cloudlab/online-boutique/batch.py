#!/usr/bin/env python3
"""108-run plan first. Execute only after the user approves the exact printed plan."""
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys
import time
import experiment as exp
import netem
cl=exp.cl


def expiry(c):
    value=c.get('EXPIRES_AT','')
    assert value, 'Fill EXPIRES_AT from the current CloudLab page, with timezone'
    end=dt.datetime.fromisoformat(value)
    assert end.tzinfo, 'EXPIRES_AT needs timezone'
    return (end-dt.datetime.now(dt.timezone.utc)).total_seconds()


def main():
    a=argparse.ArgumentParser();a.add_argument('action',choices=['plan','run']);a.add_argument('--plan',type=Path);a.add_argument('--approval');a.add_argument('--seed',type=int,default=20261124);v=a.parse_args()
    c=cl.config()
    if v.action=='plan':
        out=cl.result_dir('batch-plan');order=[];rng=random.Random(v.seed)
        for rep in range(1,4):
            placements=['colocate','default','default-b','spread'];rng.shuffle(placements)
            for p in placements:
                combos=[(cls,d) for cls in exp.MAIN for d in (0,5,10)];rng.shuffle(combos)
                order.extend({'placement':p,'class':cls,'delay_ms':d,'rep':rep} for cls,d in combos)
        # 108 x (60s warmup + 300s window + 120s SSH/capture/calibration/gap), plus 1h rollout allowance.
        seconds=len(order)*480+3600
        plan={'environment':'cloudlab','users':5,'spawn_rate':5,'warmup_s':60,'duration_s':300,'seed':v.seed,'run_count':len(order),
              'overhead_seconds_per_run':120,'estimated_seconds':seconds,'remaining_seconds_at_plan':expiry(c),'expires_at':c['EXPIRES_AT'],
              'resources':'12 single-replica experiment deployments on node1/node2; node0 HTTP control; private NIC netem',
              'network_approval_required':'NETWORK_CHANGE_APPROVED=yes only after explicit review of netem plan', 'order':order}
        plan['sha256']=hashlib.sha256(json.dumps(plan,sort_keys=True).encode()).hexdigest()
        path=out/'plan.json';path.write_text(json.dumps(plan,indent=2)+'\n')
        (out/'nodes.json').write_text(cl.kube(c,['get','nodes','-o','json']))
        (out/'pods.json').write_text(cl.kube(c,['get','pods','-A','-o','json']))
        print(f'Plan: {path}\n108 runs; estimated {seconds/3600:.2f} h, plus 30 min expiry margin; uses 5 users, two workers.\nApproval ID: {plan["sha256"]}')
        return
    assert v.plan and v.approval, 'Read the plan and obtain user approval before --approval SHA256'
    plan=json.loads(v.plan.read_text());digest=plan.pop('sha256')
    assert hashlib.sha256(json.dumps(plan,sort_keys=True).encode()).hexdigest()==digest==v.approval, 'Plan changed or not approved'
    assert plan['expires_at']==c['EXPIRES_AT'], 'Expiry changed; create a new reviewed plan'
    assert expiry(c)>plan['estimated_seconds']+1800, 'Insufficient CloudLab lifetime; extend/replan first'
    assert c.get('NETWORK_CHANGE_APPROVED')=='yes', 'Netem interface change requires separate approval'
    out=cl.result_dir('batch');current=None
    for i,row in enumerate(plan['order']):
        if current!=row['placement']:
            dest=out/f'{i:03d}-placement';dest.mkdir();exp.deploy(c,row['placement'],dest);current=row['placement']
        command=[sys.executable,str(Path(__file__).parent/'experiment.py'),'run','--placement',current,'--class',row['class'],'--delay',str(row['delay_ms']),'--rep',str(row['rep'])]
        if row['delay_ms']:
            dest=out/f'{i:03d}-netem';dest.mkdir();netem.execute(c,row['delay_ms'],command,dest)
        else:
            state=netem.inspect(c)
            assert all(all(q['kind'] not in ('prio','netem') for q in t['qdiscs']) for t in state.values()), 'Leftover shaping; inspect'
            cl.run(command)
        (out/f'{i:03d}-complete.json').write_text(json.dumps(row))
        time.sleep(10)
    (out/'SUCCESS').write_text('108 runs complete\n')


if __name__=='__main__':
    try: main()
    except (AssertionError,ValueError,subprocess.CalledProcessError) as e:
        print('ERROR: '+(str(e) if not isinstance(e,subprocess.CalledProcessError) else 'command failed; inspect run logs'),file=sys.stderr);sys.exit(1)
