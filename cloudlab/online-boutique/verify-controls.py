#!/usr/bin/env python3
"""Apply the two fixed controls and verify placement + HTTP; no timed load test."""
import json
import shlex
import experiment as exp
cl=exp.cl
c=cl.config();out=cl.result_dir('fixed-controls');print(out,flush=True)
for name in ('default','default-b','colocate'):
    sub=out/name;sub.mkdir();exp.deploy(c,name,sub)
    ip=json.loads(cl.kube(c,['get','svc','frontend','-n',exp.NS,'-o','json']))['spec']['clusterIP']
    results=[]
    for path in ('/','/product/OLJCESPC7Z','/cart'):
        text=cl.ssh(c,'node0','curl --fail --silent --show-error --max-time 20 --output /dev/null --write-out %{http_code} '+shlex.quote('http://'+ip+path),capture=True).stdout
        assert text=='200',text
        results.append(path+' '+text)
    (sub/'http-smoke.txt').write_text('\n'.join(results)+'\n')
(out/'SUCCESS').write_text('default/default-b actual placement and three HTTP paths verified; restored colocate\n')
