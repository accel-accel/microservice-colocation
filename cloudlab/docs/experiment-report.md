# CloudLab 实验结果（2026-11-24）

这是旧实验的历史pilot报告。2026-11-28新实验恢复的50个健康样本独立保存在 [恢复证据](../evidence/2026-11-28-restore/summary.json)，没有并入本报告的15轮/278样本，也不作为新性能对照。最新接手步骤与AX镜像403限制见 [HANDOFF.md](HANDOFF.md)。

本报告只使用实际运行记录。历史 kind 数据保留在根 results/，本次 CloudLab 原始记录在 cloudlab/results/；可提交的汇总和图表保存于 [evidence/2026-11-24-pilot](../evidence/2026-11-24-pilot/)。

## 环境与验证

真实三物理节点：node0 控制面，node1/node2 worker；Ubuntu 24.04.5、Linux6.8、每节点40逻辑CPU/约187GiB内存；Kubernetes1.37.1、containerd2.2.6、Flannel0.28.10 host-gw。运行身份与源文件SHA256见 [environment.json](environment.json)。公网eno1的地址/DHCP/默认路由未修改，阶段前后快照一致。

三节点Ready、CoreDNS与Flannel正常，DNS及跨worker Pod HTTP双向通过。Pod RTT为node1→node2 0.340ms、反向0.298ms（每向5包，无丢包）；这是Pod RTT，与下面宿主机测试分开。详见 [Pod原始验证](../evidence/2026-11-24-pilot/cluster/pod-network.txt)。

宿主机实验网（10.10.1.0/24）初始ping，每向5包：

| 来源 | 目标 | 平均RTT ms |
|---|---|---:|
| node0 | node1 | 0.100 |
| node0 | node2 | 0.101 |
| node1 | node0 | 0.071 |
| node1 | node2 | 0.100 |
| node2 | node0 | 0.072 |
| node2 | node1 | 0.094 |

未进行iperf带宽测量，不推断物理链路带宽。

## 工作负载与放置

业务镜像与请求代码保持v0.10.7；本地src与v0.10.7标签无差异，部署manifest和Locust文件有SHA256，Pod证据含运行镜像imageID。仅email/recommendation增加startupProbe，避免冷启动被liveness杀死；资源requests/limits不变。loadgenerator为0，Locust平时idle。Istio未部署，采用已核对版本的静态SCG。

仅使用两个worker。default/default-b是新的固定分区，不是本次Kubernetes默认调度；后者单独命名scheduler-default，尚未计时测量。每轮前后核验单副本、Ready、无Terminating旧Pod及真实节点，Locust与frontend同节点。四种固定方案均已实际应用验证；default/default-b另通过首页、产品页和购物车HTTP 200检查，最后恢复colocate，见evidence中的placements/。

| 固定方案 | BrowseProduct跨节点/总RPC | ViewCart跨节点/总RPC | Checkout跨节点/总RPC |
|---|---:|---:|---:|
| colocate | 0/13 | 0/12 | 8/37 |
| default | 1/13 | 0/12 | 2/37 |
| default-b | 9/13 | 8/12 | 24/37 |
| spread | 12/13 | 11/12 | 34/37 |

colocate保留原实验侧重Browse/Cart的分组设计，不是Checkout的最优放置。两节点图存在奇环，spread无法让全部边跨节点；本次使用三种行为总权重最大割。

## 实测短测

最初3轮colocate 0ms，加上经用户批准的12轮pilot，共15轮有效数据、278个业务主请求样本，失败总数0。每轮1用户、5秒预热、20秒测量，MEAN_WAIT=1秒；所有单元仅1次。Checkout统计Checkout:total（三步之和），不使用Aggregated。P95来自相同N个原始样本的nearest-rank。

首个spread采集因SSH连接失败中止，缺VALIDATED标志，未混入下表；该目录保留用于诊断。SSH连接修复后重新执行pilot。

| placement | 行为 | 额外RTT ms | N | Fail | avg ms | P95 raw ms |
|---|---|---:|---:|---:|---:|---:|
| colocate | BrowseProduct | 0 | 16 | 0 | 39.389 | 80.745 |
| colocate | Checkout | 0 | 18 | 0 | 91.505 | 153.775 |
| colocate | ViewCart | 0 | 16 | 0 | 27.546 | 87.187 |
| colocate | BrowseProduct | 10 | 19 | 0 | 49.758 | 130.872 |
| colocate | Checkout | 10 | 21 | 0 | 168.468 | 238.175 |
| colocate | ViewCart | 10 | 29 | 0 | 23.469 | 25.122 |
| spread | BrowseProduct | 0 | 18 | 0 | 32.952 | 61.962 |
| spread | Checkout | 0 | 20 | 0 | 81.318 | 126.307 |
| spread | ViewCart | 0 | 21 | 0 | 23.436 | 24.905 |
| spread | BrowseProduct | 5 | 18 | 0 | 89.468 | 95.188 |
| spread | Checkout | 5 | 14 | 0 | 253.420 | 327.779 |
| spread | ViewCart | 5 | 16 | 0 | 78.879 | 94.525 |
| spread | BrowseProduct | 10 | 20 | 0 | 147.557 | 150.771 |
| spread | Checkout | 10 | 14 | 0 | 406.625 | 409.423 |
| spread | ViewCart | 10 | 18 | 0 | 132.522 | 135.502 |

缺少colocate +5ms、default/default-b的计时数据，以及全部3次标准重复；这些项均为未测量，不填0。最初colocate 0ms在policy-only控制器安装前采样，其余在安装后；两组绝对值对比还包含此环境差异，不能当作严格因果结果。

### netem真实性

只在独立实验网卡enp94s0f1np1上，对其他worker PodCIDR的单向流量加RTT/2；无VXLAN外层过滤错误。0ms不安装任何规则。

| 方案/目标RTT | 实测跨节点增量范围 ms | 同节点增量范围 ms |
|---|---:|---:|
| colocate-d10-netem | 10.013–10.051 | -0.055–0.026 |
| spread-d10-netem | 10.007–10.052 | -0.008–-0.002 |
| spread-d5-netem | 5.001–5.027 | -0.034–0.027 |

各组均通过±1ms校准，并记录tc计数；正常退出恢复mq，后置检查确认无7e10/7e40或netem残留，6个本次兜底timer已停止，公网地址与默认路由快照一致。

### 图表与探索性拟合

![BrowseProduct](../evidence/2026-11-24-pilot/latency_BrowseProduct.png)
![ViewCart](../evidence/2026-11-24-pilot/latency_ViewCart.png)
![Checkout](../evidence/2026-11-24-pilot/latency_Checkout.png)
答辩展示改用下面两张中文对照图：第一张比较相同+10ms条件下的放置收益，第二张展示固定spread下0/5/10ms的业务耗时。

![相同10ms下的放置对比](../evidence/2026-11-24-presentation/placement_comparison_10ms.png)
![网络延迟分组对比](../evidence/2026-11-24-presentation/network_delay_comparison.png)

[原RPC散点拟合图（保留为技术附图）](../evidence/2026-11-24-pilot/crossnode_vs_increase.png)

过原点斜率分别5.024与9.597 ms/RPC；普通OLS的R²分别0.99907和0.99836，点数仅3和6。在这组短测中，简化模型与观测增量大体一致；不能据此证明逐RPC因果关系、全部RPC串行或普遍规律。小样本、短预热、部分布局和环境变化限制了可信范围，不声称完整复现或给出置信区间。

### 与kind比较

见 [对比表](../evidence/2026-11-24-pilot/comparison.md)。kind为同物理机Docker中的3个worker，5用户/60秒预热/300秒窗口/3次重复；CloudLab为真实物理机上的2个worker、不同布局、1用户/5秒/20秒/1次。绝对基线差异较大，无法仅归因于跨节点网络或硬件，不能计算可推广的跨平台收益率。CPU限额被保留，额外保存容器cpu.stat审计；累计throttle不能替代测量窗口内的因果分析。

## 尚未完成的标准实验

用户已明确要求不再跑长测，优先为2026-11-25中午答辩整理现有结果。完整108轮未执行，本次不再将延期或补长测作为交付前置。保留的15.4小时加30分钟余量预算仅供未来另行开展实验时参考。现有截图记录的到期时间为2026-11-25 06:11（Asia/Shanghai），早于答辩时间；若需现场连接服务器演示，必须另行核对CloudLab页面当前到期时间。现有图表和归档证据可离线展示。

## Agent Executor

项目已确认google/ax；CLI v0.4.0-rc.1与匹配Substrate v1.0.0，工具与适配器单测、NetworkPolicy阻断和3个Retain PV准备已完成。最终服务与真实任务验证已完成，见下节和progress.md。

## AX最终验证

AX v0.4.0-rc.1 / Agent Substrate v1.0.0已在现有kubeadm集群实际部署。HTTP /healthz 返回ok；ax-server、两个PostgreSQL、RustFS、证书控制器及两个gVisor WorkerPool就绪，3个local PVC绑定。控制与数据库服务使用内部Service，不公开暴露。

| 任务 | 服务日志中的workerIP | 映射的物理节点 |
|---|---|---|
| cloudlab-smoke-cdacb7ef | 10.244.1.38 | node1 |
| cloudlab-smoke-f3508ad1 | 10.244.2.39 | node2 |

两个任务使用固定digest的官方task-runner，各限制500m CPU/512Mi内存，都实际执行了echo/uname/工作目录检查，均得到runtime-ok，并成功挂起。证据为ax-server的task successfully resumed事件→workerIP→真实PodIP→Node；不是根据副本数猜测物理分布，也不声称同一任务迁移。gVisor内看到的虚拟uname不是物理机内核版本。

见 [任务执行日志](../evidence/2026-11-24-ax/tasks.txt)、[节点关联JSON](../evidence/2026-11-24-ax/task-node-evidence.json)、[健康检查](../evidence/2026-11-24-ax/health.txt)。这些是Agent Executor运行时验证，未调用LLM API，不等同于Task7的完整多Agent应用。

首轮适配器空YAML文档校验错误已修复，并补Go回归测试。首轮CLI标准输入转发造成第二条调试命令被吞，已为ax ssh重定向/dev/null并要求两个runtime-ok，最终核验完整通过。ax-server初始化时曾因PostgreSQL Service连接被拒重启1次，后续Ready稳定，两个任务与挂起操作均通过；原始previous日志保留，不隐瞒启动错误。

最终共保留4条验证任务记录，全部Suspended；Locust为ready/stopped且user_count=0。Kubernetes完整一键流程已重跑，prepare/install/init/join按预期跳过、不升级/重置，Flannel清单unchanged；再次通过三节点Ready、跨节点DNS/ping/HTTP及原公网/默认路由快照断言。见 [最终状态](../evidence/2026-11-24-final-state/)。

局限：AX当前采用RC；数据库和快照单节点Retain local PV，不提供HA，CloudLab实验到期将丢失远端磁盘。验证namespace/Pod和已挂起任务为保留证据，未擅自删除。
