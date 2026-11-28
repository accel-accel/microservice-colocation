# 故障与恢复

所有操作先确认 config 指向当前 CloudLab 实验。禁止自动 kubeadm reset、删除集群/PVC、改公网 IP、改默认路由或关闭防火墙。

| 已遇到的问题 | 定位与修复 |
|---|---|
| 本机 ssh 系统配置权限错误 | `/etc/ssh/ssh_config.d/20-systemd-ssh-proxy.conf` 被 SSH 拒绝；通过配置 `SSH_CONFIG=/dev/null` 绕开，不改系统文件。需要 ProxyJump 时使用自己的合法 SSH 配置文件。 |
| DNS 在沙箱中不可用 | 只对用户截图中的确切地址申请联网工具权限；没有猜测 IP。普通本机终端不受此工具沙箱限制。 |
| agent refused operation / Permission denied | 私钥有口令；用户在本机 `ssh-add ~/.ssh/id_ed25519_cloudlab` 解锁后恢复。口令与私钥未进入仓库。 |
| 重启后 agent 可列出密钥但签名失败 | `ssh-add -l` 不等于可签名；本次三台均报 communication with agent failed。用户在本机重新 `ssh-add` 后，三台认证通过；不收集口令或复制私钥。 |
| CloudLab 重新分配了物理节点 | 先从新截图确认 SSH 目标，登录后发现真实私网 IP。旧 nodes.env、network-before.json 和 policy-enforced 证据先归档，再为新实验建立基线、重新验证策略；不能把旧成功标记当作新集群的证据。 |
| Flannel 官方清单下载超时 | 仅重试同一个固定版本 HTTPS URL；控制端下载失败时，可通过 node0 获取，保留 TLS 校验。结果目录的 flannel-source.json 记录 URL、下载路径与原始清单 SHA256。2026-11-28 首次超时，恢复步骤中控制端重试成功；node0 备用路径通过回归测试。 |
| 验证 namespace 名含下划线被拒绝 | tempfile 随机后缀允许 `_`，Kubernetes namespace 不允许。探针名称改用结果路径的 SHA256 前12位，保留独立结果目录，并覆盖含下划线、末尾下划线的回归用例。修复后重跑验证，不重置集群。 |
| SSH 复用 socket 路径过长 | 使用短路径连接复用与独立 -E SSH 日志，避免长度限制与频繁认证；仅建连阶段重试，不盲目重试远端修改。 |
| apt-cache + pipefail 返回 141 | awk 提前 exit 导致上游 SIGPIPE；改为消费完整输入，只输出首次匹配。 |
| apt 询问覆盖 kubelet 配置 | 使用 DEBIAN_FRONTEND=noninteractive、--force-confold、安装 stdin=/dev/null；安装后明确写入 kubelet 内网参数。 |
| 临时 HTTP 探针失败 | BusyBox httpd 原来没有首页；创建 /tmp/www/index.html 后双向 HTTP/DNS/ping 通过。失败目录保留。 |
| email/recommendation CrashLoopBackOff，退出137 | events 显示 liveness 在服务尚未监听时反复重启，不是已证实的 OOM。为两个 Python 服务添加 startupProbe，资源限额/镜像不变，随后成功 Ready。 |
| AX清单报apiVersion/kind未设置 | 官方多文档bundle含空文档，适配器重新编码为null；过滤空文档并加入Go回归测试后重试，不关闭校验。 |
| AX ssh后续命令未执行 | CLI会转发stdin，消耗bash -s剩余脚本；为无交互任务显式加</dev/null，并断言两个runtime-ok输出后才标记验证成功。 |
| AX初启连接PostgreSQL被拒 | 服务端previous日志确认连接Service 5432被拒，重启1次后Ready稳定；最终两任务及挂起验证通过，保留原始日志，不清空数据库。 |
| 官方 task-runner 拉取被拒 | 2026-11-28 三台匿名请求均403，ax-server对照请求均200；保留拒绝响应和失败任务记录。确认同版 runner volume 已实际启用后，显式用固定 digest 的 BusyBox 做运行时验证，两个物理节点执行并挂起通过。默认任务镜像仍未恢复匿名访问，实际 Agent 需自选依赖齐全的镜像，不把该短测当完整 Agent 应用验证。 |

恢复原则：

1. `00-check-nodes.sh` 只读检查；查看本次唯一 results 目录与控制台日志。真实退出码不会被当成成功。
2. prepare/install 失败后可重跑对应步骤；已标记管理的安装不会自动升级或接管其他运行时。若已有 `/etc/kubernetes` 或 containerd 且无 ownership 标记，脚本拒绝继续。
3. 已完成 init 时验证 API 后跳过；部分 init 或 kubelet 已存在但不属于本 API 时拒绝自动重置。先保留 kubelet journal、静态 Pod 清单、crictl 日志，再形成针对该节点的人工恢复方案。
4. `ImagePullBackOff`：读取 describe/events 和镜像域名解析、出口连通性。不要为了下载改公网网卡/IP；可以通过已批准的镜像代理单独配置，但必须记录镜像 digest。
5. worker NotReady：检查 containerd、kubelet journal、Flannel 日志、br_netfilter、实验网 LAN。host-gw 路由若经过 gateway，停止并改设计，不能改默认路由来强行通过。
6. CIDR 冲突或公网快照不一致：停止。检查用户/CloudLab 是否重建节点。不要自动写回旧地址；重新核实目标与影响范围。
7. netem 只可在人工批准后操作独立实验网卡，拒绝默认路由接口/公网地址接口/非默认 qdisc。正常退出恢复本工具 handle；远程 15 分钟 timer 在控制端断线时兜底。`tc` 与 RTT 校准不通过时不采样。非默认 qdisc 不自动覆盖。
8. AX：先 tools（含三个适配器单测）→ policy（实测隔离）→ storage → deploy → verify。没有 Ready WorkerPool 会报 no free workers；PVC Pending 检查 Retain local PV 的精确 claimRef 和 node1 亲和性。镜像卷需 Kubernetes 1.37，PodCertificate/ClusterTrustBundle feature gates 由 kubeadm 明确配置。
9. AX 失败时先保存 `kubectl -n ate-system/ax-system/ate-workers get pods -o wide`、events、相关 logs；Secret、token、admin.conf 不复制到文档。Secret 不重建，已有数据不清空。数据库和快照目录不自动删除。
10. 验证 namespace 保留证据；新探针有 600s activeDeadlineSeconds。清理既有验证资源、终止 CloudLab 实验或重置节点前，需要明确确认对象与影响。
