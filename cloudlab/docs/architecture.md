# CloudLab 架构

下文记录2026-11-24实验 `qiankong-327603` 的架构。2026-11-28新实验为 `qiankong-328471`，沿用1控制面+2 worker及同一私网布局；当前交接以 [HANDOFF.md](HANDOFF.md) 和 [11月28日组件快照](../evidence/2026-11-28-restore/pods.txt) 为准，不将历史物理主机或状态视为实时状态。

```mermaid
flowchart LR
  local[本机控制脚本] -->|SSH管理| cp[node0 10.10.1.1<br/>control-plane 保持taint]
  subgraph lan[专用实验LAN 10.10.1.0/24]
    cp --- w1[node1 10.10.1.2<br/>Boutique · Locust · Agent worker]
    cp --- w2[node2 10.10.1.3<br/>Boutique · Agent worker]
    w1 --- w2
    w1 --- pv[Retain local PV<br/>两个PostgreSQL · RustFS快照]
  end
```

三个节点均为 Ubuntu 24.04.5 / Linux 6.8.0-149-generic、Xeon Silver 4114、40 个逻辑 CPU、约 187 GiB RAM。节点名显式设为 node0/1/2，kubelet 固定内网 IP/监听地址。API 仅监听 node0 内网，NodePort 仅配置私有地址范围；业务 Service 为 ClusterIP。SSH 地址来自用户截图，实验网 IP 来自实际 `ip -j address`。

公网管理接口 eno1 的地址、DHCP 配置及默认路由禁止修改。脚本不运行 netplan/networkctl/ip address/默认路由变更命令。`.state/network-before.json` 保存原接口地址与默认路由，阶段后精确复查；发现变化只停机报告，不自动“修复”。软件/镜像下载使用现有出站网络，不重新配置公网。

Kubernetes 1.37.1、containerd.io 2.2.6、Flannel v0.28.10 host-gw。版本来自实际 apt 仓库与发布文档；包安装后 hold，不随重复运行升级。Flannel 根据 `status.hostIP` 选择内网接口；host-gw 要求直接二层 LAN，prepare 自动检查路由。Pod CIDR 10.244.0.0/16，Service CIDR 10.96.0.0/12，与原有主机网段不重叠。

默认方案 A：业务只运行在 node1/2。保留原 v0.10.7 镜像、资源限制、Service DNS 与 Locust 请求代码；关闭 loadgenerator。两个 Python 服务增加 300 秒 startupProbe 宽限，解决冷启动被 liveness 杀死。requests/limits 与测量行为保持一致。

四种 CloudLab 固定放置使用独立 `cloudlab-node` 标签，实际 Pod Ready、单副本和位置均需验证。default/default-b 是从历史分区压缩出的新固定对照；`scheduler-default` 是独立的 Kubernetes 默认调度快照。后者若 Locust 与 frontend 不在同一节点，拒绝可比较的测量。

静态 SCG 总 RPC 为 13/12/37；跨节点数由每次实际 placement 重新计算。两节点 spread 是三种行为的总权重最大割，无法切开图中的全部三角形。拟合只能使用匹配的真实 0/+5/+10ms 数据，不能套用 kind 的斜率。

AX 使用官方 v0.4.0-rc.1 CLI/server/runner digest 和其对应 Substrate v1.0.0。选择 RC 的原因是稳定 latest v0.3.1 没有发布二进制资产，RC 提供完整校验与镜像；不能将 main 和旧镜像混装。适配器调用该固定 Go 模块的参考 Bootstrap，接入现有 kubeadm context，不创建 kind。它只替换默认对象存储凭据为随机 Kubernetes Secret 引用、去掉 kind 本地 registry 映射，并配置 worker 的节点和资源。

Flannel 本身不执行 NetworkPolicy。AX 前置步骤额外安装 kube-router v2.12.0 的 policy-only 控制器，关闭其 router 和 Service proxy，移除 CNI 安装器与 CNI 文件挂载。必须实测跨节点流量在加策略前可达、加策略后不可达，才能部署 AX。

AX 依赖 PostgreSQL，Substrate 自己也使用 PostgreSQL；不是“一个 Deployment 多开副本”即可得到执行集群。两个独立 WorkerPool 各固定一个物理 worker，gVisor 提供沙箱。PostgreSQL 和 S3 兼容 RustFS 快照存储使用 node1 上的专用 local PV（Retain），按精确 PVC 名预绑定，无需外部云账号。它们是实验级单节点持久化，实验到期仍会丢失，不提供 HA。11月24日验证采用官方 digest 固定的 task-runner；11月28日其匿名拉取403，显式以BusyBox配合同版本runner volume完成运行时验证，未更改服务默认镜像。两次最小验证均未调用LLM，实际Agent依赖仍需单独验证。

单任务成功、worker 跨物理节点、任务跨物理节点迁移是三种不同证据。报告只承认日志实际证明的范围。

官方依据（2026-11-24核查）：[Kubernetes发布支持](https://kubernetes.io/releases/)、[kubeadm安装](https://kubernetes.io/docs/setup/production-environment/tools/kubeadm/install-kubeadm/)、[容器运行时](https://kubernetes.io/docs/setup/production-environment/container-runtimes/)、[Docker官方containerd.io软件源](https://docs.docker.com/engine/install/ubuntu/)、[Flannel host-gw](https://github.com/flannel-io/flannel/blob/v0.28.10/Documentation/backends.md)、[Pod/集群证书](https://kubernetes.io/docs/reference/access-authn-authz/certificate-signing-requests/)。ClusterTrustBundle及投影、PodCertificateRequest在1.37已默认启用；生成器仍显式配置所需参数，已有集群无需为此重启。
