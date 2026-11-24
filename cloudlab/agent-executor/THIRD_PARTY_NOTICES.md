# Third-party sources

`policy-only.yaml` is adapted from cloudnativelabs/kube-router v2.12.0's
`daemonset/kubeadm-kuberouter.yaml`, under Apache License 2.0. The adaptation
removes CNI installation/mounts, disables routing and service proxying, limits
health checks to loopback, and adds explicit CloudLab ownership metadata.

The external Go adapter imports google/ax v0.4.0-rc.1 and its pinned Agent
Substrate v1.0.0 dependency, both Apache-2.0 projects. Their source checkouts
remain unmodified and are excluded from this repository. Go module checksums
and release asset hashes are retained for reproducibility.

See [Apache-2.0](licenses/Apache-2.0.txt).
