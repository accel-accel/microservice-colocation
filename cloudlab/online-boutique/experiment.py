#!/usr/bin/env python3
"""Separate CloudLab manifest, placement and Locust controller; no kind mutations."""
import argparse
import csv
import hashlib
import itertools
import json
import math
import os
import signal
from pathlib import Path
import subprocess
import sys
import time
import urllib.parse

import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import cluster as cl
sys.path.insert(0, str(cl.ROOT.parent / 'analysis'))
import crossnode as scg

NS = 'boutique-cloudlab'
SOURCE = cl.ROOT.parent / 'microservices-demo/release/kubernetes-manifests.yaml'
LOCUST = cl.ROOT.parent / 'k8s/locust/locustfile.py'
PLACEMENTS = Path(__file__).resolve().parent / 'placements'
SERVICES = sorted({s for lists in scg.BEHAVIOURS.values() for edges in lists for a,b,n in edges for s in (a,b)})
MAIN = {'BrowseProductUser':'BrowseProduct','ViewCartUser':'ViewCart','CheckoutUser':'Checkout:total'}


def layouts():
    co = {s: ('node2' if s in ('checkoutservice','paymentservice','emailservice') else 'node1') for s in SERVICES}
    # Two fixed controls derived from the historical partitions, compressed to two workers.
    default = yaml.safe_load((cl.ROOT.parent/'placements/default.yaml').read_text())
    default = {s: 'node1' if default[s]=='w1' else 'node2' for s in SERVICES}
    old_b = yaml.safe_load((cl.ROOT.parent/'placements/default-b.yaml').read_text())
    other = {s: 'node1' if old_b[s]=='w2' else 'node2' for s in SERVICES}
    # Maximise total edge weight over the three behaviours. Keep frontend on node1.
    rest = [s for s in SERVICES if s!='frontend']
    best = max((dict(frontend='node1', **dict(zip(rest,bits))) for bits in itertools.product(('node1','node2'), repeat=len(rest))),
               key=lambda p: sum(scg.cross_count(p, edges)[0] for edges in scg.BEHAVIOURS.values()))
    for name,p in [('colocate',co),('default',default),('default-b',other),('spread',best)]:
        p['locust'] = p['frontend']
        yield name,p


def generate():
    PLACEMENTS.mkdir(exist_ok=True)
    for name,p in layouts():
        text = '# Fixed CloudLab two-worker layout; not an observed scheduler result.\n' + yaml.safe_dump(p, sort_keys=True)
        dest=PLACEMENTS/f'{name}.yaml'
        if dest.exists() and dest.read_text()!=text:
            raise ValueError(f'Refusing to overwrite edited placement {dest}')
        dest.write_text(text)
        print(name,{cls:scg.cross_count(p,edges)[:2] for cls,edges in scg.BEHAVIOURS.items()})


def placement(name):
    if name=='scheduler-default': return None
    p=yaml.safe_load((PLACEMENTS/f'{name}.yaml').read_text())
    assert set(p)==set(SERVICES+['locust'])
    assert set(p.values()) <= {'node1','node2'} and p['frontend']==p['locust']
    return p


def documents(p):
    docs=list(yaml.safe_load_all(SOURCE.read_text()))
    for d in docs:
        if not d: continue
        kind=d['kind']; name=d['metadata']['name']
        if kind=='Deployment':
            spec=d['spec']; spec['replicas']=0 if name=='loadgenerator' else 1
            if name!='loadgenerator':
                for container in spec['template']['spec']['containers']:
                    if 'microservices-demo/' in container['image']:
                        assert container['image'].endswith(':v0.10.7'), f'Unexpected image {container["image"]}'
                    if name in ('emailservice','recommendationservice'):
                        container['startupProbe']={'grpc':container['readinessProbe']['grpc'].copy(),'periodSeconds':5,'timeoutSeconds':5,'failureThreshold':60}
        if kind=='Service' and name=='frontend-external':
            d['spec']['type']='ClusterIP'
    docs += list(yaml.safe_load_all((cl.ROOT.parent/'k8s/locust/locust.yaml').read_text()))
    docs.append({'apiVersion':'v1','kind':'ConfigMap','metadata':{'name':'locustfile'},'data':{'locustfile.py':LOCUST.read_text()}})
    for d in docs:
        if d['kind']=='Deployment' and d['metadata']['name']!='loadgenerator':
            name=d['metadata']['name']
            values=[p[name]] if p else ['node1','node2']
            d['spec']['template']['spec']['affinity']={'nodeAffinity':{'requiredDuringSchedulingIgnoredDuringExecution':{
                'nodeSelectorTerms':[{'matchExpressions':[{'key':'cloudlab-node','operator':'In','values':values}]}]}}}
    return [d for d in docs if d]


def qty(value, resource):
    value=str(value)
    units={'n':1e-9,'u':1e-6,'m':.001,'Ki':1024,'Mi':1024**2,'Gi':1024**3,'Ti':1024**4,'K':1000,'M':1e6,'G':1e9}
    for suffix in sorted(units,key=len,reverse=True):
        if value.endswith(suffix): return float(value[:-len(suffix)])*units[suffix]
    return float(value)


def request(spec,resource):
    regular=sum(qty(c.get('resources',{}).get('requests',{}).get(resource,0),resource) for c in spec.get('containers',[]))
    init=max([qty(c.get('resources',{}).get('requests',{}).get(resource,0),resource) for c in spec.get('initContainers',[])]+[0])
    return max(regular,init)+qty(spec.get('overhead',{}).get(resource,0),resource)


def capacity(c,docs,p,out):
    nodes=json.loads(cl.kube(c,['get','nodes','-o','json']))
    pods=json.loads(cl.kube(c,['get','pods','-A','-o','json']))
    (out/'nodes.json').write_text(json.dumps(nodes,indent=2)); (out/'all-pods.json').write_text(json.dumps(pods,indent=2))
    report={}
    for n in nodes['items']:
        name=n['metadata']['name']
        if name not in ('node1','node2'): continue
        assert any(x['type']=='Ready' and x['status']=='True' for x in n['status']['conditions']), f'{name} not Ready'
        assert not n['spec'].get('unschedulable') and not any(t['effect'] in ('NoSchedule','NoExecute') for t in n['spec'].get('taints',[])), f'{name} tainted/cordoned'
        report[name]={}
        for r in ('cpu','memory'):
            occupied=sum(request(x['spec'],r) for x in pods['items'] if x['metadata']['namespace']!=NS and x['spec'].get('nodeName')==name and x['status']['phase'] not in ('Succeeded','Failed'))
            demand=sum(request(d['spec']['template']['spec'],r)*d['spec']['replicas'] for d in docs if d['kind']=='Deployment' and d['spec']['replicas'] and (not p or p[d['metadata']['name']]==name))
            alloc=qty(n['status']['allocatable'][r],r)
            report[name][r]={'allocatable':alloc,'other_requests':occupied,'planned_requests':demand}
            # Conservative surge allowance; scheduler-default must fit the whole app on either worker.
            assert occupied+1.25*demand < alloc, f'{name} insufficient {r}: {report[name][r]}'
    assert len(report)==2
    (out/'capacity.json').write_text(json.dumps(report,indent=2)); print(json.dumps(report,indent=2))


def guard_namespace(c,create=False):
    raw=cl.kube(c,['get','namespace',NS,'--ignore-not-found','-o','json'])
    if raw.strip():
        assert json.loads(raw)['metadata'].get('labels',{}).get('cloudlab-owner')=='colocation', 'Namespace is not ours'
    elif create:
        print(cl.kube(c,['apply','-f','-'],yaml.safe_dump({'apiVersion':'v1','kind':'Namespace','metadata':{'name':NS,'labels':{'cloudlab-owner':'colocation'}}})))


def verify(c,p,out):
    pods=json.loads(cl.kube(c,['get','pods','-n',NS,'-o','json']))
    dep=json.loads(cl.kube(c,['get','deploy','-n',NS,'-o','json']))
    actual={}
    for name in SERVICES+['locust']:
        ds=[d for d in dep['items'] if d['metadata']['name']==name]
        assert len(ds)==1 and ds[0]['spec']['replicas']==1, f'{name} must have one replica'
        matches=[x for x in pods['items'] if all(x['metadata'].get('labels',{}).get(k)==v for k,v in ds[0]['spec']['selector']['matchLabels'].items())]
        assert not any(x['metadata'].get('deletionTimestamp') for x in matches), f'{name} old pods still terminating'
        assert len(matches)==1, f'{name}: expected exactly one pod'
        pod=matches[0]; node=pod['spec'].get('nodeName')
        assert node in ('node1','node2') and (p is None or p[name]==node), f'{name} placement mismatch'
        assert any(x['type']=='Ready' and x['status']=='True' for x in pod['status'].get('conditions',[])), f'{name} unready'
        actual[name]=node
    assert next(d for d in dep['items'] if d['metadata']['name']=='loadgenerator')['spec']['replicas']==0
    # Even scheduler-default must colocate the load client with frontend for comparable measurements.
    if p: assert actual['locust']==actual['frontend']
    (out/'pods.json').write_text(json.dumps(pods,indent=2))
    (out/'actual-placement.json').write_text(json.dumps(actual,indent=2))
    counts={cls:{'cross_rpc':scg.cross_count(actual,edges)[0],'total_rpc':scg.cross_count(actual,edges)[1]} for cls,edges in scg.BEHAVIOURS.items()}
    (out/'cross-counts.json').write_text(json.dumps(counts,indent=2))
    print(json.dumps(actual,indent=2)); print(counts)
    return actual,pods


def deploy(c,name,out):
    p=placement(name); docs=documents(p)
    guard_namespace(c)
    capacity(c,docs,p,out)
    guard_namespace(c,True)
    content=yaml.safe_dump_all(docs)
    (out/'manifest.yaml').write_text(content)
    (out/'source-identity.json').write_text(json.dumps({'manifest_sha256':hashlib.sha256(SOURCE.read_bytes()).hexdigest(),'locust_sha256':hashlib.sha256(LOCUST.read_bytes()).hexdigest(),
        'source_commit':cl.run(['git','-C',str(SOURCE.parents[1]),'rev-parse','HEAD'],capture_output=True).stdout.strip()},indent=2))
    print(cl.kube(c,['apply','-n',NS,'-f','-'],content))
    for service in SERVICES+['locust']:
        print(cl.kube(c,['rollout','status','-n',NS,'deployment/'+service,'--timeout=600s']))
    for _ in range(60):
        pods=json.loads(cl.kube(c,['get','pods','-n',NS,'-o','json']))
        if not any(x['metadata'].get('deletionTimestamp') for x in pods['items']): break
        time.sleep(2)
    verify(c,p,out)


def http(c,ip,path,form=None):
    url=f'http://{ip}:8089{path}'
    import shlex
    args=['curl','--fail','--silent','--show-error','--max-time','25',url]
    if form: args+=['-X','POST','--data',urllib.parse.urlencode(form)]
    return cl.ssh(c,'node0',shlex.join(args),capture=True).stdout


def record_resources(c,out,label):
    for node in cl.NODES:
        text=cl.ssh(c,node,"date -u; free -h; cat /proc/loadavg; vmstat 1 3; df -h /var",capture=True).stdout
        (out/f'{node}-resources-{label}.txt').write_text(text)
    (out/f'deployments-{label}.json').write_text(cl.kube(c,['get','deploy','-n',NS,'-o','json']))


def sample(c,name,cls,out,users=1,warmup=5,duration=20,delay=0,rep=1,purpose='experiment'):
    assert purpose in ('experiment','health-check'), 'Unknown sample purpose'
    p=placement(name); guard_namespace(c)
    actual,pods=verify(c,p,out)
    assert actual['locust']==actual['frontend'], 'Client must share frontend node for comparison; pin locust first'
    lp=next(x['metadata']['name'] for x in pods['items'] if x['metadata']['labels'].get('app')=='locust')
    svc=json.loads(cl.kube(c,['get','service','locust','-n',NS,'-o','json']))['spec']['clusterIP']
    state=json.loads(http(c,svc,'/stats/requests'))
    assert state['state'] in ('ready','stopped') and state['user_count']==0, 'Locust already active'
    record_resources(c,out,'before')
    started=False
    try:
        cl.kube(c,['exec','-n',NS,lp,'-c','locust','--','rm','-f','/tmp/raw.csv'])
        response=json.loads(http(c,svc,'/swarm',{'user_count':users,'spawn_rate':5,'host':'http://frontend:80','user_classes':cls}))
        assert response.get('success'), response
        started=True
        for _ in range(30):
            if json.loads(http(c,svc,'/stats/requests'))['user_count']==users: break
            time.sleep(1)
        else: raise ValueError('Locust did not reach target users')
        time.sleep(warmup); http(c,svc,'/stats/reset'); begin=time.time()
        # Short chunks keep resource windows and cancellation responsive.
        remaining=duration
        while remaining:
            chunk=min(remaining,30); time.sleep(chunk); remaining-=chunk
        for endpoint,filename in [('/stats/requests/csv','requests.csv'),('/stats/failures/csv','failures.csv'),('/stats/requests','stats.json')]:
            (out/filename).write_text(http(c,svc,endpoint))
        http(c,svc,'/stop'); started=False; time.sleep(1)
        (out/'raw.csv').write_text(cl.kube(c,['exec','-n',NS,lp,'-c','locust','--','cat','/tmp/raw.csv']))
        (out/'meta.json').write_text(json.dumps({'environment':'cloudlab','placement':name,'class':cls,'delay_ms':delay,'rep':rep,'users':users,'warmup_s':warmup,'duration_s':duration,'measure_start_unix':begin,'mean_wait_s':1.0,'purpose':purpose},indent=2))
        rows=list(csv.DictReader((out/'requests.csv').open()))
        row=next(r for r in rows if r['Name']==MAIN[cls]); n=int(row['Request Count']); fail=int(row['Failure Count'])
        raw=[float(r['response_time_ms']) for r in csv.DictReader((out/'raw.csv').open()) if r['name']==MAIN[cls]][:n]
        assert n>0 and len(raw)==n, 'Missing/raw sample mismatch'
        result={'placement':name,'class':cls,'delay_ms':delay,'rep':rep,'N':n,'fail':fail,'failure_rate':fail/n,
                'avg_ms':float(row['Average Response Time']),'min_ms':float(row['Min Response Time']),
                'p95_raw_ms':sorted(raw)[math.ceil(.95*n)-1],'cross_rpc':scg.cross_count(actual,scg.BEHAVIOURS[cls])[0],'run_dir':str(out)}
        with (out/'summary.csv').open('w') as f:
            w=csv.DictWriter(f,fieldnames=list(result)); w.writeheader(); w.writerow(result)
        assert fail==0, f'{fail}/{n} failures; retained evidence'
    finally:
        if started: http(c,svc,'/stop')
        record_resources(c,out,'after')
        # Recheck placement/readiness after sampling; never silently accept a reschedule.
        end=out/'after'; end.mkdir(exist_ok=True); final,_=verify(c,p,end)
        assert final==actual, 'Placement changed during measurement'
    (out/'VALIDATED').write_text('Placement, raw sample count, failures verified\n')


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    a=argparse.ArgumentParser()
    a.add_argument('action',choices=['generate','render','capacity','deploy','verify','smoke','run'])
    a.add_argument('--placement',choices=['colocate','default','default-b','spread','scheduler-default'],default='colocate')
    a.add_argument('--class',dest='cls',choices=list(MAIN),default='BrowseProductUser')
    a.add_argument('--users',type=int,default=5);a.add_argument('--warmup',type=int,default=60);a.add_argument('--duration',type=int,default=300)
    a.add_argument('--delay',type=int,choices=[0,5,10],default=0);a.add_argument('--rep',type=int,default=1)
    a.add_argument('--purpose',choices=['experiment','health-check'],default='experiment',help='Health checks are excluded from performance analysis')
    args=a.parse_args()
    if args.action=='generate': generate(); return
    p=placement(args.placement)
    if args.action=='render': print(yaml.safe_dump_all(documents(p))); return
    c=cl.config(); out=cl.result_dir('boutique-'+args.action+'-'+args.placement); print(out,flush=True)
    if args.action=='deploy': deploy(c,args.placement,out)
    elif args.action=='capacity': capacity(c,documents(p),p,out)
    elif args.action=='verify': guard_namespace(c); verify(c,p,out)
    elif args.action=='run':
        assert 1<=args.users<=5 and 0<=args.warmup<=60 and 1<=args.duration<=300, 'Use reviewed small-run limits'
        if args.delay:
            evidence=Path(os.environ.get('CLOUDLAB_NETEM_EVIDENCE','/nonexistent'))
            assert (evidence/'RTT_VERIFIED').read_text().strip()==str(args.delay), 'Use the netem wrapper; measured calibration required'
        sample(c,args.placement,args.cls,out,args.users,args.warmup,args.duration,args.delay,args.rep,purpose=args.purpose)
    else:
        if args.delay:
            evidence=Path(os.environ.get('CLOUDLAB_NETEM_EVIDENCE','/nonexistent'))
            assert (evidence/'RTT_VERIFIED').read_text().strip()==str(args.delay), 'Use calibrated netem wrapper'
        for cls in MAIN:
            sub=out/cls; sub.mkdir(); sample(c,args.placement,cls,sub,delay=args.delay,purpose=args.purpose)
    (out/'SUCCESS').write_text(args.action+' complete\n')


if __name__=='__main__':
    try: main()
    except (ValueError, AssertionError, subprocess.CalledProcessError) as e:
        print('ERROR: '+(str(e) if not isinstance(e,subprocess.CalledProcessError) else f'SSH/kubectl failed rc={e.returncode}; '+(e.stderr or 'inspect .state/ssh.log')),file=sys.stderr); sys.exit(1)
