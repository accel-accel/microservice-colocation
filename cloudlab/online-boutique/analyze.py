#!/usr/bin/env python3
"""Plot only verified CloudLab runs; no assumption of complete cells or three reps."""
import argparse
import csv
from collections import defaultdict
import json
import os
from pathlib import Path
import statistics
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import cluster as cl


def load(root):
    rows=[]
    for path in sorted(root.rglob('summary.csv')):
        if not (path.parent/'VALIDATED').exists(): continue
        meta=json.loads((path.parent/'meta.json').read_text())
        assert meta['environment']=='cloudlab'
        if meta.get('purpose')=='health-check': continue
        for r in csv.DictReader(path.open()):
            for k in ['avg_ms','min_ms','p95_raw_ms','failure_rate']: r[k]=float(r[k])
            for k in ['N','fail','delay_ms','rep','cross_rpc']: r[k]=int(r[k])
            rows.append(r)
    return rows


def main():
    a=argparse.ArgumentParser();a.add_argument('--runs',type=Path,default=cl.ROOT/'results')
    a.add_argument('--summary',type=Path,help='Replot an already validated CloudLab summary CSV (not kind schema)')
    v=a.parse_args()
    if v.summary:
        rows=list(csv.DictReader(v.summary.open()))
        required={'placement','class','delay_ms','rep','N','fail','failure_rate','avg_ms','min_ms','p95_raw_ms','cross_rpc','run_dir'}
        assert rows and required<=set(rows[0]), 'Expected validated CloudLab summary schema'
        for r in rows:
            for k in ['avg_ms','min_ms','p95_raw_ms','failure_rate']: r[k]=float(r[k])
            for k in ['N','fail','delay_ms','rep','cross_rpc']: r[k]=int(r[k])
    else: rows=load(v.runs)
    if not rows: raise SystemExit('No verified CloudLab samples; no figures or experimental values generated')
    out=cl.result_dir('analysis');print(out)
    with (out/'summary-all.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    os.environ.setdefault('MPLCONFIGDIR',str(cl.ROOT/'.state/matplotlib'))
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    cells=defaultdict(list)
    for r in rows: cells[r['placement'],r['class'],r['delay_ms']].append(r)
    classes={'BrowseProductUser':'BrowseProduct','ViewCartUser':'ViewCart','CheckoutUser':'Checkout'}
    for cls,label in classes.items():
        groups=[(k,v) for k,v in sorted(cells.items()) if k[1]==cls]
        if not groups: continue
        fig,ax=plt.subplots(figsize=(8,4))
        x=list(range(len(groups)));means=[statistics.mean(r['avg_ms'] for r in vs) for _,vs in groups]
        ax.bar(x,means,color='#397f9c')
        ax.scatter(x,[statistics.mean(r['p95_raw_ms'] for r in vs) for _,vs in groups],marker='x',label='mean run P95 (raw)')
        ax.set_xticks(x,[f'{k[0]}\n+{k[2]}ms, n={len(vs)}' for k,vs in groups],fontsize=8)
        ax.set_ylabel('Response time (ms)');ax.set_title(label+' — measured CloudLab samples');ax.legend();fig.tight_layout()
        fig.savefig(out/f'latency_{label}.png',dpi=150);plt.close(fig)
    points=[]
    for (p,cls,d),vs in cells.items():
        if d and (p,cls,0) in cells:
            counts={r['cross_rpc'] for r in vs+cells[p,cls,0]}
            if len(counts)!=1: continue
            delta=statistics.mean(r['avg_ms'] for r in vs)-statistics.mean(r['avg_ms'] for r in cells[p,cls,0])
            points.append((next(iter(counts)),delta,d,p,cls))
    if points:
        fig,ax=plt.subplots(figsize=(7,4))
        fits=[]
        for d in sorted({p[2] for p in points}):
            ps=[p for p in points if p[2]==d];xs=[p[0] for p in ps];ys=[p[1] for p in ps]
            ax.scatter(xs,ys,label=f'+{d}ms')
            if len(set(xs))>=2 and sum(x*x for x in xs)>0:
                mx=statistics.mean(xs);my=statistics.mean(ys)
                slope=sum((x-mx)*(y-my) for x,y in zip(xs,ys))/sum((x-mx)**2 for x in xs)
                intercept=my-slope*mx;ss=sum((y-my)**2 for y in ys)
                r2=1-sum((y-(slope*x+intercept))**2 for x,y in zip(xs,ys))/ss if ss else None
                k0=sum(x*y for x,y in zip(xs,ys))/sum(x*x for x in xs)
                ax.plot([0,max(xs)],[0,k0*max(xs)],label=f'exploratory slope={k0:.2f} ms/RPC')
                fits.append({'delay_ms':d,'points':len(xs),'slope_origin':k0,'ols_slope':slope,'intercept':intercept,'r2':r2})
        (out/'fits.json').write_text(json.dumps(fits,indent=2))
        ax.set_xlabel('Actual placement cross-node RPCs');ax.set_ylabel('Mean increase vs measured +0ms (ms)');ax.legend();fig.tight_layout()
        fig.savefig(out/'crossnode_vs_increase.png',dpi=150);plt.close(fig)
    kind=defaultdict(list)
    for r in csv.DictReader((cl.ROOT.parent/'results/summary-all.csv').open()): kind[r['placement'],r['class'],int(r['delay_ms'])].append(float(r['avg_ms']))
    lines=['# CloudLab / kind comparison','', 'Same names represent different two/three-worker layouts. CloudLab pilot uses 1 user/5s warmup/20s window; historical kind uses 5 users/60s/300s and three repeats. These are descriptive measurements; do not attribute differences to platform alone.','',
           '| placement | class | extra RTT | CloudLab mean ms | CloudLab runs | kind mean ms |','|---|---|---:|---:|---:|---:|']
    for k,vs in sorted(cells.items()):
        old=kind.get(k,[])
        lines.append(f'| {k[0]} | {k[1]} | {k[2]} | {statistics.mean(r["avg_ms"] for r in vs):.3f} | {len(vs)} | {statistics.mean(old):.3f} |' if old else f'| {k[0]} | {k[1]} | {k[2]} | {statistics.mean(r["avg_ms"] for r in vs):.3f} | {len(vs)} | unmeasured |')
    if not points: lines += ['','Cross-node RPC vs latency increase: unmeasured (no matched nonzero-delay cells).']
    (out/'comparison.md').write_text('\n'.join(lines)+'\n')


if __name__=='__main__': main()
