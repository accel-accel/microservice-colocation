import contextlib
import importlib.util
import io
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import cluster
spec=importlib.util.spec_from_file_location('experiment',ROOT/'online-boutique/experiment.py')
exp=importlib.util.module_from_spec(spec); spec.loader.exec_module(exp)


class CloudLabTests(unittest.TestCase):
    def test_workloads_preserved(self):
        source=list(exp.yaml.safe_load_all(exp.SOURCE.read_text()))
        old={d['metadata']['name']:d for d in source if d and d['kind']=='Deployment'}
        for _,p in exp.layouts():
            docs=exp.documents(p)
            deployments={d['metadata']['name']:d for d in docs if d['kind']=='Deployment'}
            for name in exp.SERVICES:
                a=old[name]['spec']['template']['spec']['containers']
                b=deployments[name]['spec']['template']['spec']['containers']
                self.assertEqual(a,[{k:v for k,v in c.items() if k!='startupProbe'} for c in b])  # steady workload unchanged
                if name in ('emailservice','recommendationservice'): self.assertEqual(b[0]['startupProbe']['failureThreshold'],60)
            self.assertEqual(deployments['loadgenerator']['spec']['replicas'],0)
            self.assertEqual(deployments['locust']['spec']['replicas'],1)
            self.assertTrue(all(d['spec'].get('type')!='LoadBalancer' for d in docs if d['kind']=='Service'))
            cm=next(d for d in docs if d['kind']=='ConfigMap' and d['metadata']['name']=='locustfile')
            self.assertEqual(cm['data']['locustfile.py'],exp.LOCUST.read_text())

    def test_two_worker_layouts(self):
        layouts=dict(exp.layouts())
        self.assertEqual(len({json.dumps(p,sort_keys=True) for p in layouts.values()}),4)
        for name,p in layouts.items():
            self.assertEqual(set(p),set(exp.SERVICES+['locust']))
            self.assertLessEqual(set(p.values()),{'node1','node2'})
            self.assertEqual(p['frontend'],p['locust'])
        self.assertEqual([exp.scg.cross_count(layouts['spread'],e)[0] for e in exp.scg.BEHAVIOURS.values()],[12,11,34])
        self.assertEqual([exp.scg.cross_count(layouts['colocate'],e)[0] for e in exp.scg.BEHAVIOURS.values()],[0,0,8])

    def test_remote_scripts_parse(self):
        c={'NODE0_IP':'10.10.1.1','NODE1_IP':'10.10.1.2','NODE2_IP':'10.10.1.3',
           'K8S_VERSION':'1.37.1','POD_CIDR':'10.244.0.0/16','SERVICE_CIDR':'10.96.0.0/12'}
        scripts=[]
        def ssh(c,node,script,*a,**kw):
            scripts.append(script)
            return subprocess.CompletedProcess([],0,stdout='fresh\n',stderr='')
        with patch.object(cluster,'ssh',side_effect=ssh):
            cluster.ownership(c,'node0'); cluster.prepare(c,'node1'); cluster.install(c,'node2'); cluster.init(c)
        for script in scripts:
            result=subprocess.run(['bash','-n'],input=script,text=True,capture_output=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertNotIn('kubeadm reset',script)
            self.assertNotIn('ip addr add',script)
            self.assertNotIn('ip route replace default',script)
        install=next(s for s in scripts if 'apt-get' in s)
        self.assertIn('DEBIAN_FRONTEND=noninteractive',install)
        self.assertIn('--force-confold',install)
        self.assertNotIn('print $3;exit',install)

    def test_public_ip_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            config=Path(td)/'nodes.env'
            config.write_text("NODE0_SSH='u@host'\nNODE1_SSH='u@host1'\nNODE2_SSH='u@host2'\nNODE0_IP='128.105.144.32'\nNODE1_IP='10.10.1.2'\nNODE2_IP='10.10.1.3'\n")
            with self.assertRaisesRegex(AssertionError,'RFC1918'): cluster.config(config)

    def test_cni_download_fallback_preserves_pinned_url_and_private_iface(self):
        upstream = exp.yaml.safe_dump_all([
            {'kind':'ConfigMap','metadata':{'name':'kube-flannel-cfg'},
             'data':{'net-conf.json':json.dumps({'Network':'10.244.0.0/16','Backend':{'Type':'vxlan'}})}},
            {'kind':'DaemonSet','metadata':{'name':'kube-flannel-ds'},
             'spec':{'template':{'spec':{'containers':[{'name':'kube-flannel','args':['--kube-subnet-mgr']}]}}}},
        ])
        config={'FLANNEL_VERSION':'v0.28.10','POD_CIDR':'10.244.0.0/16'}
        captured=[]
        def ssh(c,node,script,**kw):
            captured.append((node,script))
            return subprocess.CompletedProcess([],0,stdout=upstream if script.startswith('curl ') else '',stderr='')
        with tempfile.TemporaryDirectory() as td, \
             patch.object(cluster,'run',side_effect=subprocess.CalledProcessError(28,['curl'])), \
             patch.object(cluster,'ssh',side_effect=ssh), \
             patch.object(cluster,'kube',return_value=''), contextlib.redirect_stdout(io.StringIO()):
            cluster.cni(config,Path(td))
            source=json.loads((Path(td)/'flannel-source.json').read_text())
            docs=list(exp.yaml.safe_load_all((Path(td)/'flannel.yaml').read_text()))
        self.assertEqual(source['url'],'https://github.com/flannel-io/flannel/releases/download/v0.28.10/kube-flannel.yml')
        self.assertEqual(captured[0],('node0','curl -fsSL --max-time 60 '+source['url']))
        self.assertEqual(source['delivery'],'node0')
        self.assertEqual(source['upstream_sha256'],hashlib.sha256(upstream.encode()).hexdigest())
        self.assertEqual(json.loads(docs[0]['data']['net-conf.json'])['Backend'],{'Type':'host-gw'})
        self.assertIn('--iface=$(NODE_IP)',docs[1]['spec']['template']['spec']['containers'][0]['args'])

    def test_cni_both_downloads_fail_without_applying(self):
        failure=subprocess.CalledProcessError(28,['curl'])
        with tempfile.TemporaryDirectory() as td, \
             patch.object(cluster,'run',side_effect=failure), \
             patch.object(cluster,'ssh',side_effect=failure), \
             patch.object(cluster,'kube') as kube, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(subprocess.CalledProcessError):
                cluster.cni({'FLANNEL_VERSION':'v0.28.10'},Path(td))
            kube.assert_not_called()

    def test_probe_namespace_accepts_tempfile_underscores(self):
        paths=[Path('/tmp/verify-20261128T0522Z-krbk63_p'),
               Path('/tmp/verify-20261128T0522Z-foo_bar_')]
        names=[cluster.probe_namespace(p) for p in paths]
        for name in names:
            self.assertRegex(name,r'^[a-z0-9]([-a-z0-9]*[a-z0-9])?$')
            self.assertLessEqual(len(name),63)
        self.assertNotEqual(*names)

    def test_analysis_excludes_health_checks_but_keeps_legacy_experiments(self):
        spec=importlib.util.spec_from_file_location('cloudlab_analysis',ROOT/'online-boutique/analyze.py')
        analysis=importlib.util.module_from_spec(spec);spec.loader.exec_module(analysis)
        with tempfile.TemporaryDirectory() as td:
            for name,purpose in (('old-experiment',None),('restore-health','health-check')):
                run=Path(td)/name;run.mkdir()
                meta={'environment':'cloudlab'}
                if purpose: meta['purpose']=purpose
                (run/'meta.json').write_text(json.dumps(meta))
                (run/'VALIDATED').touch()
                (run/'summary.csv').write_text('avg_ms,min_ms,p95_raw_ms,failure_rate,N,fail,delay_ms,rep,cross_rpc\n10,9,12,0,5,0,0,1,0\n')
            rows=analysis.load(Path(td))
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['N'],5)

    def test_resource_units(self):
        self.assertEqual(exp.qty('250m','cpu'),.25)
        self.assertEqual(exp.qty('1Gi','memory'),1024**3)
        self.assertEqual(exp.request({'containers':[{'resources':{'requests':{'cpu':'250m'}}}],
                                      'initContainers':[{'resources':{'requests':{'cpu':'2'}}}]},'cpu'),2)

    def fixture(self):
        p=dict(exp.layouts())['colocate']
        deps=[]; pods=[]
        for name,node in p.items():
            deps.append({'metadata':{'name':name},'spec':{'replicas':1,'selector':{'matchLabels':{'app':name}}}})
            pods.append({'metadata':{'name':name+'-pod','labels':{'app':name}},'spec':{'nodeName':node},'status':{'conditions':[{'type':'Ready','status':'True'}]}})
        deps.append({'metadata':{'name':'loadgenerator'},'spec':{'replicas':0}})
        return p,{'items':deps},{'items':pods}

    def check_fixture(self,p,deps,pods):
        with tempfile.TemporaryDirectory() as td,patch.object(cluster,'kube',side_effect=[json.dumps(pods),json.dumps(deps)]),contextlib.redirect_stdout(io.StringIO()):
            return exp.verify({},p,Path(td))

    def test_verify_ready(self): self.check_fixture(*self.fixture())

    def test_verify_missing_fails(self):
        p,deps,pods=self.fixture(); pods['items'].pop()
        with self.assertRaises(AssertionError): self.check_fixture(p,deps,pods)

    def test_verify_unready_fails(self):
        p,deps,pods=self.fixture(); pods['items'][0]['status']['conditions'][0]['status']='False'
        with self.assertRaises(AssertionError): self.check_fixture(p,deps,pods)

    def test_verify_wrong_node_fails(self):
        p,deps,pods=self.fixture(); pods['items'][0]['spec']['nodeName']='node0'
        with self.assertRaises(AssertionError): self.check_fixture(p,deps,pods)

    def test_verify_terminating_fails(self):
        p,deps,pods=self.fixture(); pods['items'][0]['metadata']['deletionTimestamp']='now'
        with self.assertRaises(AssertionError): self.check_fixture(p,deps,pods)

    def test_verify_duplicate_fails(self):
        p,deps,pods=self.fixture(); pods['items'].append(pods['items'][0])
        with self.assertRaises(AssertionError): self.check_fixture(p,deps,pods)

    def test_policy_has_no_cni_installer_or_router(self):
        docs=list(exp.yaml.safe_load_all((ROOT/'agent-executor/policy-only.yaml').read_text()))
        ds=next(d for d in docs if d['kind']=='DaemonSet')['spec']['template']['spec']
        self.assertNotIn('initContainers',ds)
        self.assertEqual({v['name'] for v in ds['volumes']},{'lib-modules','xtables-lock'})
        args=ds['containers'][0]['args']
        self.assertIn('--run-router=false',args)
        self.assertIn('--run-service-proxy=false',args)
        self.assertIn('--run-firewall=true',args)

    def test_netem_restore_only_owned_handle(self):
        path=ROOT/'online-boutique/netem.py'
        spec=importlib.util.spec_from_file_location('netem',path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
        text=m.restore_script('enp94s0f1np1')
        self.assertIn("grep -q '^qdisc prio 7e10: root'",text)
        self.assertNotIn('qdisc del',text)
        self.assertNotIn('eno1',text)
        self.assertEqual(subprocess.run(['bash','-n'],input=text,text=True).returncode,0)


if __name__=='__main__': unittest.main()
