# CloudLab Task 4 到 6 审核交接

本文是2026-11-24答辩前审核的历史交接稿，其中“未推送”、旧节点及有效期均指当时状态。2026-11-28环境恢复和组员接手请读 [HANDOFF.md](HANDOFF.md)，不要依据本文操作当前集群。

## 审核目标与当前约束

请独立审核现有实测结果、计算方法、图表和答辩表述，找出数值错误、证据不足及可能夸大的结论，并给出可直接替换的措辞。答辩时间为2026年11月25日中午（Asia/Shanghai）。用户已明确要求不再跑长测；本次只整理和审核既有材料，不应把新增108轮、上线LLM或Task7完整系统当作答辩前交付的必需条件。

现阶段可陈述：真实CloudLab三节点Kubernetes已部署并验证；Online Boutique完成四种放置的实际核验和15轮pilot；AX完成两个物理worker上的运行时任务验证。完整CloudLab 108轮、统计稳健性、同一AX任务跨节点迁移、LLM驱动的多Agent应用尚未证明。

审核包内所有路径以解压目录为根。另一条ChatGPT对话不能直接访问本机绝对路径；GitHub尚未推送本次结果，请以附件而非远端main分支为依据。包内源码仅供只读审查，不要执行部署、netem、批量测试、删除或重置脚本。

本次代码和图表基准提交：`e3824decc3c695a1315bb9318b9cd584dc7d860f`，分支`cloudlab-task4-6-20261124`。原kind稳定标签`task4-done`和历史结果保留。审核交接稿及“停止长测”的文档更新晚于此基准，不改变实测数据。

CloudLab实测汇总CSV SHA256：`377eec01aaabdffd3150aa002a96686a92e9e4412ccb549628d8405a97bad406`。

## 环境与部署验证

- 实验：qiankong-327603，UKY-CloudNetSys，small-lan。
- node0为control-plane；node1/node2为worker，业务使用两个worker，保留control-plane taint。
- 实测Ubuntu 24.04.5、Linux 6.8.0-149-generic、每节点40逻辑CPU及约187GiB内存。
- Kubernetes 1.37.1、containerd 2.2.6、Flannel v0.28.10 host-gw。
- 实验LAN为10.10.1.1/2/3，专用接口enp94s0f1np1；公网管理接口eno1的地址、DHCP及默认路由未修改，保存了阶段前后快照比对结论。
- 三节点Ready，CoreDNS/Flannel就绪，跨worker Pod DNS、ping、HTTP双向通过。宿主机平均RTT约0.071–0.101ms；Pod平均RTT约0.298/0.340ms，均是小规模ping测量，没有iperf带宽结论。
- 一键集群流程已在现有集群重跑，prepare/install/init/join按预期跳过，没有重置或升级。
- Flannel不执行NetworkPolicy。AX前另加kube-router v2.12.0 policy-only，禁用CNI安装、路由和Service proxy；使用独立探针验证“策略前可达、拒绝策略后不可达”。

这些都是2026年11月24日归档的运行快照，不代表答辩当天的实时状态。截图记录到期时间为2026年11月25日06:11，早于中午答辩。若需要现场在线演示，需核对当前CloudLab页面到期时间；此次未自动延期。离线图表和证据不依赖实验继续存活。

## Online Boutique 测量定义

业务镜像为v0.10.7，运行Pod的imageID保留；本地src与v0.10.7标签对照无差异。只为email/recommendation增加startupProbe启动宽限，requests/limits不变。关闭原loadgenerator，复用仓库的Locust请求代码。Istio未部署。

- BrowseProduct：GET /product/<id>。
- ViewCart：GET /cart，独立新会话，k=0。
- Checkout：GET /product → POST /cart（不跟随302）→ POST /cart/checkout，k=1。主指标Checkout:total为三步响应时间之和，不含think time；不能使用包含子步骤与合成事件的Aggregated行。
- 每轮1用户、MEAN_WAIT=1秒、5秒预热、20秒采样，每个组合只有1次。278是业务主请求/合成流程样本数，不是278次独立重复实验，也不是底层RPC总数。
- N、均值、失败数来自requests.csv中主请求行；P95按该名称的raw.csv前N个样本取nearest-rank。CSV在stop前下载，所以raw可能多出少量结束阶段事件；不能直接要求raw总行数等于N。
- 0失败指Locust主请求/流程级失败计数为0，不能推出内部RPC、降级或超时全部为0。各格N仅14–29，部分格的P95接近或等于最大样本，不宜据此声称稳定尾延迟改善。

跨节点调用数由静态SCG与真实Pod位置计算，包括cart→Redis操作，不是Istio动态trace计数。

| 固定布局 | BrowseProduct 跨节点/总调用 | ViewCart 跨节点/总调用 | Checkout 跨节点/总调用 |
|---|---:|---:|---:|
| colocate | 0/13 | 0/12 | 8/37 |
| default | 1/13 | 0/12 | 2/37 |
| default-b | 9/13 | 8/12 | 24/37 |
| spread | 12/13 | 11/12 | 34/37 |

四布局都实际应用并核验。default/default-b只做放置和HTTP冒烟，没有计时数据；它们是固定手工布局，不是CloudLab默认调度。scheduler-default也未计时。colocate沿用侧重Browse/Cart的分组，不是Checkout全局最优：default的Checkout跨节点数反而更低。spread是三行为边权合计的两节点最大割，因此本次降幅的比较基线必须明确为spread。

## 全部有效短测数据

| placement | 行为 | 额外RTT ms | N | fail | avg ms | P95 raw ms |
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

15轮 = colocate 0ms三轮 + spread 0/5/10ms九轮 + colocate 10ms三轮。colocate 5ms、default/default-b各延迟格及所有标准重复均未测量，不能补0、插值或冒充完整108轮。最初一个spread采集因SSH失败中止，没有VALIDATED标记，未纳入汇总，原失败记录保留在本机。

初始colocate 0ms在policy-only控制器安装前测量，其余在安装后。该控制器及执行顺序、短预热和资源节流可能影响比较。这里只确认存在环境差异，并未定量证明其影响。累计cpu.stat的throttle审计不等于测量窗口内的因果证据。

## 网络延迟与拟合审核

netem作用于两个worker的专用实验NIC egress，只匹配对端PodCIDR，单向加RTT/2。使用host-gw，无VXLAN外层过滤问题；0ms不安装规则。已测跨节点增量：spread 5ms为5.001–5.027ms，spread 10ms为10.007–10.052ms，colocate 10ms为10.013–10.051ms。同节点变化绝对值小于0.06ms。采样后恢复mq，检查无netem遗留，6个本次恢复timer已停止。

模型假设为ΔL≈C_cross×ΔRTT，其中C_cross为静态跨节点调用次数。请核查：调用次数是否等于关键路径上的串行往返次数，哪些并行/超时/缓存行为会限制这个模型；不能用高R²反推全部调用串行。

斜率和R²口径如下，不能把不同拟合的数值混在一个方程里：

| 额外RTT | 点数 | 过原点斜率 ms/RPC | 含截距OLS斜率 | OLS截距 ms | OLS R² |
|---|---:|---:|---:|---:|---:|
| 5 ms | 3 | 5.024288 | 5.154955 | -3.257487 | 0.999072 |
| 10 ms | 6 | 9.596861 | 9.479537 | 2.680409 | 0.998361 |

colocate的浏览商品静态跨节点调用为0，但10ms相对0ms的观测均值变化为+10.369ms；请正面评价此残差，不把观测值强行改成0。

colocate的查看购物车静态跨节点调用为0，但10ms相对0ms的观测均值变化为-4.077ms；请正面评价此残差，不把观测值强行改成0。

## 答辩主图及降幅

中文主图：cloudlab/evidence/2026-11-24-presentation/placement_comparison_10ms.png。
辅助分组图：同目录network_delay_comparison.png。均有PDF、重绘脚本与来源哈希，无新增性能测试。

主图是相同额外10ms RTT下的均值比较：

- 浏览商品：spread 147.557ms → colocate 49.758ms，均值降低66.3%。

- 查看购物车：spread 132.522ms → colocate 23.469ms，均值降低82.3%。

- 结账：spread 406.625ms → colocate 168.468ms，均值降低58.6%。

百分比公式为(spread−colocate)/spread，不是P95降幅、吞吐提升、全局调度收益或相对Kubernetes默认调度的收益。没有误差条或置信区间。原散点拟合图保留为技术附图。

历史kind的108轮是同一物理机中3个kind worker，5用户/60秒预热/300秒采样/3重复；CloudLab是两个物理worker、不同布局、1用户/5秒/20秒/1次。只能做描述性对照，不能把绝对差异全部归因于平台或硬件，也不能把kind历史数据当作CloudLab测量。

## AX 运行时验证

用户已确认项目为google/ax。采用官方AX v0.4.0-rc.1及其匹配的Substrate v1.0.0，镜像固定digest，工具保留SHA256。AX状态使用PostgreSQL；Substrate也有自己的PostgreSQL，并使用RustFS快照存储。三个Retain local PV固定在node1，已绑定，但不提供HA，CloudLab到期远端数据可能丢失。

AX server和两个gVisor WorkerPool Ready，HTTP /healthz返回ok。最终验证任务如下：

| Task | workerIP | 物理节点 |
|---|---|---|
| cloudlab-smoke-cdacb7ef | 10.244.1.38 | node1 |
| cloudlab-smoke-f3508ad1 | 10.244.2.39 | node2 |

证据链为ax-server的task successfully resumed日志 → workerIP → Kubernetes PodIP → spec.nodeName。两个任务各500m CPU/512Mi，实际执行echo/uname/工作目录检查，两次runtime-ok，之后都成功挂起。最终共4条验证任务记录均Suspended，Locust user_count=0。

这证明两个物理节点上的Agent Executor运行时任务执行。任务未调用LLM，不等同于Task7完整多Agent应用，未实现Task8协同优化，也没有证明同一任务跨节点迁移。gVisor中的虚拟uname不代表物理内核版本。

已修复适配器把空YAML文档重新编码为null的问题，并补Go回归测试；已修复AX CLI读取bash标准输入导致第二个调试命令被吞的问题，最终验证显式要求两次runtime-ok。AX初启因PostgreSQL Service连接拒绝重启过1次，之后Ready稳定，日志保留。请以最终验证目录为准，不把中间失败或不完整尝试当作最终成功证据。

## 审核证据导航

1. cloudlab/docs/experiment-report.md：完整报告；progress.md：状态；architecture.md：架构；troubleshooting.md：问题与修复；environment.json：身份和哈希。
2. cloudlab/evidence/2026-11-24-pilot/summary-all.csv、fits.json：全部15轮汇总与拟合；netem/：原始ping校准与tc计数；placements/：固定布局的实际Pod分布及HTTP检查。
3. cloudlab/evidence/2026-11-24-presentation/：中文主图、PDF和百分比数据表。
4. cloudlab/evidence/2026-11-24-ax/：最终tasks.txt、task-node-evidence.json、worker-pods.json、health.txt及挂起状态。
5. cloudlab/evidence/2026-11-24-final-state/：一键重跑、节点/Pod/PVC、Locust空闲和公网配置保持结论；previous日志保留启动错误。
6. cloudlab/evidence/2026-11-24-validation/：13项Python测试、3项Go测试、图表重绘一致性记录。测试通过不等同于统计显著性。
7. run-records/：本次审核额外附上的15轮requests.csv、raw.csv、meta.json、实际放置和VALIDATED标记；不需要从另一台机器访问绝对run_dir路径。
8. notes/scg.md、analysis/crossnode.py、k8s/locust/locustfile.py，以及microservices-demo中的选定源码：调用口径和工作负载检查。results/summary-all.csv只用于历史对照。
9. cloudlab/online-boutique/与cloudlab/agent-executor/：采集、绘图、netem、AX适配代码，只读审查即可。
10. MANIFEST.json列出压缩包文件SHA256，支持核对完整性。

## 请审核模型重点回答

按严重程度列出问题，每条引用包内具体文件、数字或代码，区分“已确认错误”“可能混杂”“尚缺证据”，不要虚构现场状态或实验值。

- 上表15轮、278主样本、均值、P95、0失败及三个降幅是否与原始CSV一致？raw多余尾部事件和Checkout合成事件是否正确处理？
- 静态SCG、两节点分区、关键路径模型与真实放置能否支撑当前趋势解释？是否混淆静态计数和动态观测？
- 高R²、少量点、共享基线、零跨节点残差与policy安装前后差异如何限制结论？建议怎样改写？
- 图中颜色、坐标、百分比基线和文字是否准确？是否把均值误说成P95或显著改善？
- AX证据是否足以证明两个物理worker执行？是否误称完成LLM应用、迁移、HA或Task7/8？
- 到期时间早于答辩这一记录对“可以现场实时演示”的说法有何影响？只基于快照不能保证明天在线。

请输出：总体判定；必须修改项；建议修改项；一段可直接用于答辩的结论；老师最可能追问的5个问题及仅基于现有证据的回答。用户已决定不跑长测，优先给出不新增实验即可完成的口径/材料修正。
