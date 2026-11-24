# 仓库审查（2026-11-24，修改前）

- HEAD `1edbf1b`；`git status --short` 为空；稳定标签 `task4-done` 存在。无适用 AGENTS.md。
- `microservices-demo/` 被父仓库忽略；其自身工作区干净，describe 为 `sic-jss-597-gc7cb6d5b`，不能把该源码提交等同于 v0.10.7。release YAML 的业务镜像均为 v0.10.7；部署时校验并记录源码提交、manifest 和 locustfile SHA256、运行镜像及 imageID。已有本地文件均保留。
- `k8s/deploy.sh` 的 namespace/manifest 可配；Service DNS、探针、requests/limits、ServiceAccount 可复用。frontend-external LoadBalancer 不适合直接暴露裸机，改为私有 ClusterIP + SSH 隧道。原 loadgenerator 会产生背景流量，迁移渲染时设 replicas=0。
- `apply-placement.sh`/`reset-placement.sh` 限定 kind-colocation；使用 exp-node 标签的 required nodeAffinity。verify 检查 Running 但未严格要求 Ready，缺少 Deployment 会 SKIP；CloudLab 采用完整清单和 Ready 校验。
- `netem.sh` 使用 docker exec 三个固定 worker 的 eth0，对其他 worker PodCIDR 单向加 X/2 ms；正常退出 trap 清理。clear 删除根 qdisc，不能直接用于物理网卡。CloudLab 单独实现，并保留人工批准网络变更的门禁。host-gw 需要实验网同一二层网络；不能将 VXLAN 外层包当成 PodCIDR 过滤。
- Locust 单实例 web idle；3 个 UserClass；默认 users=5、spawn=5、warmup=60s、duration=300s、MEAN_WAIT=1s。重置后记录 raw.csv；Checkout:total 是三步骤和，不能使用 Aggregated 行。CloudLab 复用原 locustfile，以 SSH node0 的 HTTP 控制替代 docker exec。
- run-batch/collect-run 固定 kind worker、Docker curl 和本地 vmstat；CloudLab 需读取真实物理节点资源。原始 run 目录含 requests/failures/raw/stats/meta、放置、netem 与资源日志。
- `analysis/crossnode.py` 可复用 BEHAVIOURS/cross_count，但 load_placement 固定根 placements。`analysis/plot.py` 固定 3 次重复并写 results/figures，不能直接用于 CloudLab。108 行 summary-all.csv 与 kind 的原始 run_dir 对应；两个历史 figures 目录均保留。
- docker/ 面向单机 compose；teardown/delete-cluster 是删除操作，不用于本次迁移。未发现独立 placement/netem/locust 根目录或根 deploy.sh。
- 本机 ~/.ssh/config 只有 fedora7 (127.0.0.1:2222)，无 CloudLab 地址；id_ed25519_cloudlab 存在，未读取私钥。没有猜测地址或声称 SSH 可达；当前硬件、OS、默认 shell、实验到期、网络均未知。
- 全仓库（排除第三方、venv 和结果）未找到 Agent Executor 项目引用。google/ax 只作为候选。

迁移选择：新增 cloudlab/，不修改 kind 脚本/历史数据。默认方案 A（2 worker，control-plane 保持 taint）；资源评估必须在部署前运行。default/default-b 是新的固定实验布局，不冒充 Kubernetes 默认调度；后者另存 scheduler-default 快照。两节点无法让原 SCG 所有边跨节点（含三角形），spread 采用加权最大割。

## 后续事实核验

- 用户截图确定 SSH：node0 c220g5-120122、node1 c220g5-120118、node2 c220g5-120116（均 wisc.cloudlab.us，qiankong）。用户本机解锁私钥后可连接。
- 实际实验网 10.10.1.1/2/3，独立于公网管理接口 eno1；严格保留公网配置的用户约束已加入所有阶段的快照复查。
- `git -C microservices-demo diff v0.10.7 --stat -- src` 无输出；本地 src 与 v0.10.7 相同，虽 HEAD 是 c7cb6d5b，v0.10.7 tag 为5b608cb1。静态调用路径因此有源码版本依据；实际运行镜像另有 imageID 记录。
- 用户已确认 Task 6 是 google/ax；官方已有集群依赖 Kubernetes 1.37+ 和 Substrate，所以最终使用实测可用的1.37.1，而非早期候选1.35。
- Kubernetes 私网规则与最多12轮内网 netem 短测均已获得会话明确批准。完整108轮、删除资源或重置节点没有获准，未执行。
