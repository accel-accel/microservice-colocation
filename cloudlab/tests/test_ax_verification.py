import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('ax_deploy',ROOT/'agent-executor/deploy.py')
ax=importlib.util.module_from_spec(spec)
spec.loader.exec_module(ax)


class AXVerificationTests(unittest.TestCase):
    IMAGE='docker.io/library/busybox@sha256:'+'a'*64

    def test_default_image_is_preserved(self):
        with patch.object(ax.cl,'kube') as kube:
            self.assertEqual(ax.verification_image({}),ax.DEFAULT_VERIFY_IMAGE)
            kube.assert_not_called()

    def test_unpinned_base_image_rejected(self):
        with patch.object(ax.cl,'kube') as kube:
            with self.assertRaisesRegex(ValueError,'immutable'):
                ax.verification_image({'AX_VERIFY_TASK_IMAGE':'busybox:latest'})
            kube.assert_not_called()

    def test_base_image_requires_live_matching_runner(self):
        deployment={'spec':{'template':{'spec':{'containers':[{'name':'ax-server','env':[]}]}}}}
        with patch.object(ax.cl,'kube',return_value=json.dumps(deployment)):
            with self.assertRaisesRegex(ValueError,'pinned AX runner'):
                ax.verification_image({'AX_VERIFY_TASK_IMAGE':self.IMAGE})
        deployment['spec']['template']['spec']['containers'][0]['env']=[
            {'name':'AX_RUNNER_VOLUME_IMAGE','value':ax.RUNNER_VOLUME_IMAGE}]
        with patch.object(ax.cl,'kube',return_value=json.dumps(deployment)):
            self.assertEqual(ax.verification_image({'AX_VERIFY_TASK_IMAGE':self.IMAGE}),self.IMAGE)


if __name__=='__main__': unittest.main()
