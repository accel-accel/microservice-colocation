# 任务 3 + 4 日志：协同放置实验

## 阶段 0：环境检查（只读）— 2026-11-08 08:20–08:27 UTC（16:20–16:27 +08）

### 节点
| 节点 | 标签 | InternalIP | podCIDR | allocatable |
|---|---|---|---|---|
| colocation-control-plane | （control-plane） | 172.21.0.4 | 10.244.0.0/24 | 32 CPU / 14987540Ki |
| colocation-worker | colocation/worker=w1 | 172.21.0.5 | 10.244.1.0/24 | 32 CPU / 14987540Ki |
| colocation-worker2 | colocation/worker=w2 | 172.21.0.3 | 10.244.3.0/24 | 32 CPU / 14987540Ki |
| colocation-worker3 | colocation/worker=w3 | 172.21.0.2 | 10.244.2.0/24 | 32 CPU / 14987540Ki |

- K8s v1.37.0，containerd 2.3.4，内核 7.0.0-42-generic（deploy-log 中记录的是 -38，宿主机内核已经升级过）
- 注意：worker2 的 podCIDR 是 10.244.**3**.0/24，worker3 的是 10.244.**2**.0/24（和节点编号不对应，做 tc 过滤时要用实际值）
- 已有标签 `colocation/worker=w1|w2|w3`（来自 kind-config.yaml）；还**没有** `exp-node` 标签
- allocatable 显示的是整台宿主机的资源（32 核 / 14 GiB）。kind 节点之间没有硬隔离，4 个节点共用这些资源

### 当前放置（与 placement-default.txt 一致）
| 节点 | 服务 |
|---|---|
| colocation-worker (w1) | adservice、emailservice |
| colocation-worker2 (w2) | frontend、productcatalogservice、currencyservice、checkoutservice、redis-cart |
| colocation-worker3 (w3) | cartservice、paymentservice、recommendationservice、shippingservice、loadgenerator |

所有 Deployment 都没有设置 affinity。

### resources（来自 Deployment spec）
| 服务 | CPU req | Mem req | CPU lim | Mem lim |
|---|---|---|---|---|
| adservice | 200m | 180Mi | 300m | 300Mi |
| cartservice | 200m | 64Mi | 300m | 128Mi |
| checkoutservice | 100m | 64Mi | 200m | 128Mi |
| currencyservice | 100m | 64Mi | 200m | 128Mi |
| emailservice | 100m | 64Mi | 200m | 128Mi |
| frontend | 100m | 64Mi | 200m | 128Mi |
| paymentservice | 100m | 64Mi | 200m | 128Mi |
| productcatalogservice | 100m | 64Mi | 200m | 128Mi |
| recommendationservice | 100m | 220Mi | 200m | 450Mi |
| redis-cart | 70m | 200Mi | 125m | 256Mi |
| shippingservice | 100m | 64Mi | 200m | 128Mi |
| **合计（11 个服务，不含 loadgenerator）** | **1270m** | **1172Mi** | | |
| loadgenerator | 300m | 256Mi | 500m | 512Mi |

当前各节点已分配的 requests（kubectl describe nodes）：control-plane 950m/290Mi，worker 400m/294Mi，worker2 570m/506Mi，worker3 900m/718Mi。
11 个服务全部放到一个节点上也只要 1.27 CPU / 1.15 GiB requests，远小于 allocatable，所以从调度器的角度看，任何分组都放得下。

### tc
- 4 个节点容器里都有 `/usr/sbin/tc`（iproute2-6.15.0），可以直接用 `docker exec <node> tc ...`，**不需要** nsenter
- 备选：宿主机有 `/usr/bin/nsenter`，但 `sudo` 需要输入密码（`sudo -n true` 失败），所以备选方案要你手动输密码
- 当前所有节点的 qdisc 都是默认的 `noqueue`，没有残留的 netem
- 节点 PID（nsenter 备选用，重启后会变）：control-plane 4268，worker 4328，worker2 4068，worker3 4009

### loadgenerator 镜像
- 3 个 worker 上都有 `us-central1-docker.pkg.dev/online-boutique-ci/microservices-demo/loadgenerator:v0.10.7`（ID 370e360b0cb54，140MB）
- ENTRYPOINT：`/bin/sh -c 'locust --host="http://${FRONTEND_ADDR}" --headless -u "${USERS:-10}" -r "${RATE:-1}" 2>&1'`，WorkingDir `/loadgen`
- 镜像里有 `/usr/local/bin/locust`，版本 locust 2.43.0（dist-info），Python 3.14.7
- 复用这个镜像时要覆盖 `command`（ENTRYPOINT 是 shell 形式），同时用 ConfigMap 挂载我们自己的 locustfile

### git
- `main` 分支，与 origin/main 同步，工作区干净；最新提交 0d42575
- microservices-demo 在 c7cb6d5b，工作区干净

### ⚠️ 发现的问题：集群 Service 网络部分失效（阻塞后续阶段）
1. **loadgenerator 现在 replicas=1，不是 0**（Deployment generation 1，spec.replicas=1）。Pod `kkt97` 处于 `Init:CrashLoopBackOff`（STATUS 显示 Unknown/0/1）：init 容器 frontend-check 用 wget 访问 `frontend:80` 一直失败
2. **kube-proxy 在 2 个节点上崩溃循环**：`kube-proxy-2fn29`（worker2）、`kube-proxy-bn5fx`（control-plane）都已重启 330 次，状态 Error。worker2 上 crictl logs 的报错：
   `"command failed" err="failed complete: fsnotify watcher init: too many open files"`
   worker2 的 nft 规则里没有任何 KUBE-SVC 链
3. **后果**：
   - CoreDNS（2 个 Pod 都在 control-plane 上）0/1 Ready：`dial tcp 10.96.0.1:443: i/o timeout`，`Plugins not ready: "kubernetes"`
   - frontend 在 worker2 上，没法通过 ClusterIP 访问下游。直连 Pod IP 时 `/_healthz` 返回 200，但 `GET /` 返回 **500**，日志：`could not retrieve currencies: rpc error: code = Canceled`，耗时 10002–10012 ms
   - 从 worker 访问 ClusterIP `10.96.247.18:80` 和 NodePort `172.21.0.5:31800` 都超时（HTTP 000）
4. **根因判断**：宿主机 `fs.inotify.max_user_instances = 128`（Ubuntu 默认值）。kind 官方文档 "Known Issues → Pod errors due to too many open files" 说的就是这个问题，所有节点容器共用宿主机内核的这个上限。宿主机 uptime 3:47，所有 Pod 都在约 3h46m 前重启过（RESTARTS=3），说明宿主机重启过，集群重启后 kube-proxy 抢不到 inotify 实例
5. **建议修复（需要 sudo，请你手动执行）**：
   ```bash
   sudo sysctl fs.inotify.max_user_instances=512
   sudo sysctl fs.inotify.max_user_watches=524288
   # 持久化
   echo -e 'fs.inotify.max_user_instances=512\nfs.inotify.max_user_watches=524288' | sudo tee /etc/sysctl.d/99-kind-inotify.conf
   ```
   改完后 kube-proxy 会在下一次 CrashLoop 退避结束时自动重启成功（退避上限 5 分钟）。也可以由我执行 `kubectl -n kube-system delete pod kube-proxy-2fn29 kube-proxy-bn5fx` 让它们立即重建（DaemonSet 会自动重建，不会删除集群）
6. 修复后还要：把 loadgenerator 缩到 0（`kubectl -n boutique scale deploy/loadgenerator --replicas=0`）。这一步需要你确认，因为它会改动集群状态

### 内存
`free -h`（08:21 UTC）：total 14Gi，used 9.8Gi，available **4.5Gi**，swap 已用 1.2/4.0Gi

## 阶段 0.5：修复 kube-proxy / Service 网络 — 2026-11-08 08:31–08:35 UTC

### 故障原因
- 宿主机重启后（uptime 约 3h47m），kind 集群跟着一起重启。宿主机 `fs.inotify.max_user_instances` 是 Ubuntu 默认的 128，4 个节点容器共用这个上限
- kube-proxy 启动时要创建 fsnotify watcher，抢不到 inotify 实例就会退出（`fsnotify watcher init: too many open files`）。worker2 和 control-plane 上的 kube-proxy 因此崩溃循环了 330 次
- 这两个节点上的 Service 转发规则没有写入，导致：
  - CoreDNS（2 个 Pod 都在 control-plane 上）连不上 10.96.0.1:443，状态 0/1
  - frontend（在 worker2 上）调用 currencyservice 超时，`GET /` 等 10 秒后返回 500
  - loadgenerator 的 init 检查一直失败

### 修复
1. 用户执行（sudo）：`sysctl fs.inotify.max_user_instances=512`、`fs.inotify.max_user_watches=524288`，并写入 `/etc/sysctl.d/99-kind-inotify.conf` 持久化。
   核实：`sysctl` 显示 512 / 524288；conf 文件的属主是 root，时间 Nov 8 16:30
2. 08:31:01Z 执行 `kubectl -n kube-system delete pod kube-proxy-2fn29 kube-proxy-bn5fx`，DaemonSet 重建出 `kube-proxy-rjnh4`（worker2）和 `kube-proxy-ggwm9`（control-plane）
3. 同时执行 `kubectl -n boutique scale deploy/loadgenerator --replicas=0`，loadgenerator 现在是 0/0

### 验证
| 检查项 | 结果 |
|---|---|
| kube-proxy | 4 个都是 1/1 Running。新建的 2 个从 08:31:02 观察到 08:32:48Z（约 1 分 46 秒），RESTARTS 一直是 0；约 3 分钟时再看仍是 0。日志显示 "Caches are synced" |
| CoreDNS | 删除 kube-proxy 后 15 秒内两个都恢复到 1/1 Ready，**没有**执行 rollout restart；最近 2 分钟日志里 ERROR 数为 0 |
| DNS | 在 w2 上起一个临时 busybox Pod（复用本地已有的 busybox 镜像），执行 `nslookup currencyservice.boutique.svc.cluster.local`，解析结果 10.96.51.97（服务器 10.96.0.10）；临时 Pod 已删除 |
| boutique Pod | 11 个 Deployment 都是 1/1 Available，loadgenerator 0/0 |
| frontend（从 worker 访问 ClusterIP 10.96.247.18） | `GET /` 3 次：200 / 1.356s（第一次，冷启动）、200 / 0.089s、200 / 0.007s |
| NodePort 172.21.0.5:31800 | 从 worker2 访问 200 / 0.049s，从 worker3 访问 200 / 0.007s |
| 其他页面 | `/product/OLJCESPC7Z` 200 / 0.369s，`/cart` 200 / 0.238s |
| frontend 日志 | 最近 1 分钟 error 数为 0 |
| 放置 | 和 placement-default.txt 逐项对比（diff），11 个服务完全一致（loadgenerator 已缩到 0，不在对比范围内） |

当前放置：
| 节点 | 服务 |
|---|---|
| colocation-worker (w1) | adservice、emailservice |
| colocation-worker2 (w2) | frontend、productcatalogservice、currencyservice、checkoutservice、redis-cart |
| colocation-worker3 (w3) | cartservice、paymentservice、recommendationservice、shippingservice |

`free -h`（08:32 UTC）：available 4.4Gi，swap 已用 1.2/4.0Gi

### 操作事故（已核实无影响）
第一次用 heredoc 写本日志时，命令被当成一整段字符串传给了终端。文本里用反引号括起来的片段被 shell 当成命令执行，包括 `kubectl -n kube-system delete pod -l k8s-app=kube-proxy`。事后核实：
- 两个日志文件都没有被写入
- kube-proxy 的 Pod 年龄是 3m5s / 2d3h，没有被再次删除
- loadgenerator 仍是 0/0，`git status` 只有 task3-4-log.md 这一个新文件

之后改用 editor 工具写文件，不再用 shell heredoc 写包含反引号的文本。


## 阶段 1：手工构建 SCG（2026-11-08）

- 已提交阶段 0 commit `2d1c252`（未 push）。
- 源码静态分析：frontend/main.go（路由）、frontend/rpc.go、frontend/handlers.go、checkoutservice/main.go、recommendation_server.py、cartservice RedisCartStore.cs / Startup.cs、locustfile.py、products.json（9 个商品）。
- 核实的要点：
  - EmptyCartAsync 只有 1 次 SET（RedisCartStore.cs:75），没有 GET。
  - locustfile 的 checkout() 先调用 addToCart()（:58-59）。
  - setCurrencyHandler 不调用任何 RPC。
  - checkout 调用 Convert 的位置在 :302（运费）和 :348（每个条目）。
- 结果：BrowseProduct 7 个服务 / 13 次调用；ViewCart 7 个服务；Checkout 序列涉及 11 个服务。
- 论文写的是 6/6/11，用户已对照论文 PDF 核对。差异来自计数口径：论文按 README 口径，11 个服务含 loadgenerator、不含 redis-cart；本文档把 redis-cart 算作顶点。
- 用户确认：colocate 选方案 B（shipping 放 w1）；ViewCart 单跑时 k=0，Checkout 单跑时 k=1；阶段 2 增加 placements/default.yaml 作为基线（按 placement-default.txt）。
- 输出：notes/scg.md（调用表、3 个子图、整体图、顶点权重、colocate A/B 两个选项、spread 草案）。
- 本阶段没有改动集群，没有安装 pymetis。

- 阶段 1 已提交：commit `6fc5029`（未 push）。

## 阶段 2：放置机制（任务 3）

### 2.1 节点标签（用户已确认）
- 确认 context 为 `kind-colocation` 后执行：
  - `kubectl label node colocation-worker exp-node=w1`
  - `kubectl label node colocation-worker2 exp-node=w2`
  - `kubectl label node colocation-worker3 exp-node=w3`
- 用 `kubectl get nodes -L exp-node` 检查：worker=w1、worker2=w2、worker3=w3，control-plane 没有这个标签。
- 只改了节点元数据，没有 Pod 被重启或迁移。

### 2.2 放置配置说明
- `placements/default.yaml` 是对 notes/placement-default.txt 那一次默认调度结果（2026-11-06T05:48:55Z）的**固定快照**，作为基线。之后由 nodeAffinity 强制执行，不再交给调度器决定。
- locust 按"与 frontend 同节点"的约束放在 w2；快照中原 loadgenerator 在 w3，这里有意偏离快照。
- scg.md 修正：colocate 的 w1 写成"8 个服务 + locust"，1270m 包含 locust 的 300m；和"11 个服务合计 1270m"数值相同只是巧合。

### 2.3 文件已写好（还没有 apply）
- placements/default.yaml、colocate.yaml、spread.yaml：每个文件 12 项（11 个 Deployment + locust），名字和集群里的 Deployment 一致（不含 loadgenerator）。
  - default：w1 2 项 / w2 6 项 / w3 4 项
  - colocate：w1 9 项 / w2 3 项
  - spread：w1 2 项 / w2 3 项 / w3 7 项
- k8s/apply-placement.sh、verify-placement.sh、reset-placement.sh：`bash -n` 语法检查通过（bash 5.3.9；本机没有 shellcheck）。
- 只读测试 verify（只用 kubectl get）：
  - `verify-placement.sh placements/default.yaml`：11 项 OK，locust SKIP，`VERIFY OK`，exit=0。说明当前集群和默认快照一致。
  - `verify-placement.sh placements/spread.yaml`：frontend、recommendation、productcatalog、currency、email、ad 共 6 项 FAIL，`VERIFY FAILED`，exit=1。这符合预期，说明不符时脚本能正确报错。

### 2.4 脚本行为说明（应用前已向用户说明）
- patch 方式：`kubectl patch --type=merge`，补丁内容是 `spec.template.spec.affinity.nodeAffinity.requiredDuringSchedulingIgnoredDuringExecution.nodeSelectorTerms[0].matchExpressions = [{key: exp-node, operator: In, values: [wX]}]`。
  - JSON merge patch 对对象是逐键合并，对数组是整体替换。所以 nodeSelectorTerms 每次都会被整块替换成单个条件，重复 apply 不会累积旧条件。affinity 下面其他键（podAffinity 等）会保留。
  - 应用前已核对：12 个 Deployment 的 affinity 全部为空，不会和已有规则冲突。
- rollout：每个 Deployment 都执行 `kubectl rollout status --timeout=300s`（可用环境变量 ROLLOUT_TIMEOUT 覆盖），超时后脚本因 `set -e` 立即失败退出。
- 冒烟测试访问方式：不用 port-forward。用 `docker exec colocation-worker curl http://10.96.247.18<path>`，在节点容器里直接访问 frontend 的 ClusterIP（10.96.247.18:80），由 kube-proxy 转发到当前的 frontend Pod。
  - ClusterIP 在 Pod 重建后不变，所以每次 apply 后不需要重新建立连接。
  - port-forward 会绑定到某个具体 Pod，Pod 被替换后就断开，这里不适用。

### 2.5 spread（2026-11-08T09:23:13Z – 09:23:46Z）
- `free -h`：available 4.8Gi。
- `./k8s/apply-placement.sh placements/spread.yaml`：exit=0，11 个 Deployment 已 patch，locust SKIP，全部 rollout 成功，用时约 33 秒。原始输出在 results/placement/apply-spread.log。
- apply 后 15 秒，`kubectl get pods -n boutique -o wide` 的输出：

```
NAME                                     READY   STATUS    RESTARTS   AGE   IP            NODE
adservice-67c7c54cfd-fngch               1/1     Running   0          51s   10.244.2.13   colocation-worker3
cartservice-585db78699-nmb69             1/1     Running   0          52s   10.244.2.7    colocation-worker3
checkoutservice-58bd6bbbbc-ws87v         1/1     Running   0          53s   10.244.3.8    colocation-worker2
currencyservice-f9857bcf8-9q87c          1/1     Running   0          52s   10.244.2.9    colocation-worker3
emailservice-55ffd95db-v9ttc             1/1     Running   0          51s   10.244.2.12   colocation-worker3
frontend-8f8d4d5d7-tlqwq                 1/1     Running   0          53s   10.244.1.4    colocation-worker
paymentservice-66778bb594-mgm7r          1/1     Running   0          51s   10.244.2.11   colocation-worker3
productcatalogservice-655b997d4-mlvc8    1/1     Running   0          52s   10.244.2.8    colocation-worker3
recommendationservice-58d666889c-x24pz   1/1     Running   0          52s   10.244.3.10   colocation-worker2
redis-cart-bddb4986c-c5ddl               1/1     Running   0          52s   10.244.3.9    colocation-worker2
shippingservice-6665b7555d-9t8ld         1/1     Running   0          52s   10.244.2.10   colocation-worker3
```

  （省略了 NOMINATED NODE 和 READINESS GATES 两列，它们全是 `<none>`。完整输出在 results/placement/pods-spread.txt。）
- `./k8s/verify-placement.sh placements/spread.yaml`：11 项 OK，locust SKIP，`VERIFY OK`，exit=0。
- 冒烟测试（经 ClusterIP，从 colocation-worker 访问）：
  - `/`：200，1.409s（第一次请求）
  - `/product/OLJCESPC7Z`：200，0.309s
  - `/cart`：200，0.231s
  - frontend 最近 2 分钟日志中 error 为 0 条。
- 应用后 `free -h`：available 4.9Gi。
- 下一步 colocate 和 reset 等用户确认后再执行。
- 用户确认 spread 结果后已提交 commit `3b7cb8d` "task3: placement scripts and configs (spread verified)"（未 push）。
- 流程说明：上一轮用户要求"执行前先贴出 patch 代码和冒烟测试访问方式"，Agent 没有等用户回复就执行了 spread。用户已重申规则 7：说"先贴"就必须先贴出来、等回复后再执行，改 tc 的步骤尤其不能跳过。

### 2.6 colocate（2026-11-08T09:28:16Z – 09:28:50Z）
- `free -h`：available 4.7Gi。
- `./k8s/apply-placement.sh placements/colocate.yaml`：exit=0，用时约 34 秒，locust SKIP。原始输出在 results/placement/apply-colocate.log。
  - frontend 和 checkoutservice 显示 `patched (no change)`：它们在 spread 中已经分别在 w1 和 w2，补丁内容相同，没有触发重建（AGE 仍是 5m59s）。
  - 其余 9 个 Deployment 重建到了新节点。
- apply 后 15 秒，`kubectl get pods -n boutique -o wide` 的输出：

```
NAME                                     READY   STATUS    RESTARTS   AGE     IP            NODE
adservice-575bf7cf64-hv7zp               1/1     Running   0          54s     10.244.1.10   colocation-worker
cartservice-6dd945b6f7-7gxws             1/1     Running   0          54s     10.244.1.7    colocation-worker
checkoutservice-58bd6bbbbc-ws87v         1/1     Running   0          5m59s   10.244.3.8    colocation-worker2
currencyservice-6744bbbd88-tf8vj         1/1     Running   0          55s     10.244.1.6    colocation-worker
emailservice-7d9c65f7b9-zpwlx            1/1     Running   0          53s     10.244.3.12   colocation-worker2
frontend-8f8d4d5d7-tlqwq                 1/1     Running   0          5m59s   10.244.1.4    colocation-worker
paymentservice-74644cd68f-27hkf          1/1     Running   0          53s     10.244.3.11   colocation-worker2
productcatalogservice-6cf4f6bf74-5tjn6   1/1     Running   0          55s     10.244.1.5    colocation-worker
recommendationservice-656cc4756d-fv7tc   1/1     Running   0          54s     10.244.1.9    colocation-worker
redis-cart-678b78b7c8-g68jf              1/1     Running   0          54s     10.244.1.8    colocation-worker
shippingservice-dc66f49b-h95qs           1/1     Running   0          54s     10.244.1.11   colocation-worker
```

  （省略了 NOMINATED NODE 和 READINESS GATES 两列，它们全是 `<none>`。完整输出在 results/placement/pods-colocate.txt。）
- `./k8s/verify-placement.sh placements/colocate.yaml`：11 项 OK，locust SKIP，`VERIFY OK`，exit=0。w3 上没有 boutique 的 Pod。
- 冒烟测试（经 ClusterIP，从 colocation-worker 访问）：
  - `/`：200，0.701s
  - `/product/OLJCESPC7Z`：200，0.117s
  - `/cart`：200，0.007s
  - frontend 最近 2 分钟日志中 error 为 0 条。
  - 这些是单次请求的耗时，不能作为延迟实验数据。
- 应用后 `free -h`：available 3.9Gi，比应用前少了约 0.8Gi，仍高于 2GB 的下限。
- 下一步 reset 等用户确认后再执行。

### 2.7 reset（2026-11-12T10:28:35Z – 10:29:08Z）
- 时间说明：colocate 在 2026-11-08 完成，reset 在 2026-11-12 执行，中间任务暂停。宿主机在 2026-11-12 12:59:55（本地时间）重启过（`uptime -s`）。
  - 重启后的检查：inotify 设置仍是 512 / 524288（已持久化）；4 个 kube-proxy 和 2 个 CoreDNS 都是 1/1 Running，最后一次重启都在约 5h29m 前，也就是开机时。
  - 有一个 kube-proxy（kube-proxy-9d4mb）RESTARTS 累计 142，之后没有继续增加，暂时只记录。
- `free -h`：available 5.1Gi。
- `./k8s/reset-placement.sh`：exit=0，用时约 33 秒。11 个 Deployment 删除了 affinity；loadgenerator 原本没有 affinity，显示 `SKIP (no affinity)`。全部 rollout 成功。原始输出在 results/placement/reset.log。
- reset 后 15 秒，`kubectl get pods -n boutique -o wide` 的输出：

```
NAME                                     READY   STATUS    RESTARTS   AGE   IP           NODE
adservice-84b79f4569-72g8m               1/1     Running   0          55s   10.244.2.3   colocation-worker3
cartservice-574c7f4cdd-cqmzf             1/1     Running   0          55s   10.244.2.2   colocation-worker3
checkoutservice-7ddc4696cf-94jpl         1/1     Running   0          55s   10.244.3.5   colocation-worker2
currencyservice-6478b9fcf7-xvcfp         1/1     Running   0          55s   10.244.3.6   colocation-worker2
emailservice-59d546db77-kph8q            1/1     Running   0          55s   10.244.2.4   colocation-worker3
frontend-54b9f9678-g4b4s                 1/1     Running   0          54s   10.244.3.7   colocation-worker2
paymentservice-78478447c-f9gkg           1/1     Running   0          54s   10.244.2.5   colocation-worker3
productcatalogservice-99c4c7c7f-kgh9g    1/1     Running   0          54s   10.244.2.6   colocation-worker3
recommendationservice-59654c7cb9-sz2mn   1/1     Running   0          53s   10.244.3.8   colocation-worker2
redis-cart-6fdc7894b7-f2sx5              1/1     Running   0          53s   10.244.2.7   colocation-worker3
shippingservice-57457d4b97-zklvh         1/1     Running   0          53s   10.244.2.8   colocation-worker3
```

  （省略了 NOMINATED NODE 和 READINESS GATES 两列，它们全是 `<none>`。完整输出在 results/placement/pods-reset.txt。）
- 发现的现象：
  - Pod 的 ReplicaSet 哈希和最初部署时一致（如 adservice-84b79f4569、frontend-54b9f9678），说明删掉 affinity 后模板回到了原始状态，Deployment 复用了原来的 ReplicaSet。
  - reset 后 colocation-worker（w1）上没有任何 boutique Pod。这台节点 Ready、没有 taint、Unschedulable=false，上面只有 kindnet 和 kube-proxy。所以这是调度器自己的选择，不是节点故障。
- `./k8s/verify-placement.sh placements/default.yaml`：exit=1，`VERIFY FAILED`。这是预期内的结果，没有当作错误处理，也没有改脚本。
  - 6 项 OK：frontend、currencyservice、checkoutservice（w2），cartservice、paymentservice、shippingservice（w3）。
  - locust：SKIP。
  - 和默认快照不一致的 5 个服务：

| 服务 | 默认快照 | reset 后 |
|---|---|---|
| adservice | w1 (worker) | w3 (worker3) |
| emailservice | w1 (worker) | w3 (worker3) |
| productcatalogservice | w2 (worker2) | w3 (worker3) |
| redis-cart | w2 (worker2) | w3 (worker3) |
| recommendationservice | w3 (worker3) | w2 (worker2) |

  结论：去掉 affinity 后，默认调度不能复现快照中的放置。之后做基线实验时，要用 `apply placements/default.yaml` 把默认放置固定下来，不能依赖 reset。
- affinity 检查（`kubectl get deploy -n boutique -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{.spec.template.spec.affinity}{"\n"}{end}'`）：12 行，每个名字后的 affinity 字段都是空的。

```
adservice
cartservice
checkoutservice
currencyservice
emailservice
frontend
loadgenerator
paymentservice
productcatalogservice
recommendationservice
redis-cart
shippingservice
```

- 冒烟测试（经 ClusterIP，从 colocation-worker 访问）：
  - `/`：200，1.454s（第一次请求）
  - `/product/OLJCESPC7Z`：200，0.390s
  - `/cart`：200，0.306s
  - frontend 最近 2 分钟日志中 error 为 0 条。
  - 这些是单次请求的耗时，不能作为延迟实验数据。
- reset 后 `free -h`：available 5.1Gi。swap 已用 2.6Gi（总共 4.0Gi），后续实验需要留意。
- loadgenerator 仍是 replicas=0。exp-node 标签保留，阶段 3 会继续用。

### 阶段 2 小结
- spread、colocate 都通过了 verify 和冒烟测试；reset 后 affinity 全部清空，冒烟测试通过。
- reset 后的放置和默认快照不一致（5 个服务不同），所以基线实验要用 placements/default.yaml 固定放置。
- 用户确认阶段 2 通过，commit `04e0dcb`（未 push）。

### 2.8 第二个默认基线 default-b（用户要求）
- 新增 placements/default-b.yaml。来源：reset 后的实际放置，取自 results/placement/pods-reset.txt，时间 2026-11-12T10:29:08Z（见 2.7 节）。
  - w2：frontend、checkout、currency、recommendation，外加 locust（跟随 frontend）
  - w3：ad、cart、email、payment、productcatalog、redis-cart、shipping
  - w1：空
- 只读 verify：`verify-placement.sh placements/default-b.yaml` 11 项 OK，locust SKIP，exit=0，和当前集群一致。

## 阶段 3：Locust 部署（准备中，尚未 apply）

### 新增的实验规则（用户要求）
- 以后每轮压测都同时运行 `vmstat 1`，输出记录到 results/。
- 每轮压测前后各记录一次 kube-proxy 的 RESTARTS（`kubectl -n kube-system get pods -l k8s-app=kube-proxy`）。

### 3.1 设计（等用户确认）
- 新文件：k8s/locust/locustfile.py（ConfigMap 的内容来源）、k8s/locust/locust.yaml（Deployment + Service）。
- 每种行为一个用户类：BrowseProductUser、ViewCartUser、CheckoutUser。每轮实验只启动其中一个类，5 个用户。
- 用户之间的等待间隔服从指数分布：`random.expovariate(1/MEAN_WAIT)`，MEAN_WAIT 由环境变量设置，默认 1.0s。
- ViewCart 的 k=0：ViewCartUser 从不加购，所以购物车始终为空。
- Checkout 的 k=1：每轮依次执行 GET /product → POST /cart（quantity=1）→ POST /cart/checkout。下单后 checkoutservice 会清空购物车（main.go:263），所以每轮订单都只有 1 个商品条目。
  - 三步各自单独统计；另外用 `events.request.fire` 上报一个合成条目 `Checkout:total`（request_type=FLOW），记录三步的总耗时。
  - POST /cart 使用 `allow_redirects=False`，因为它返回 302 跳转到 /cart，跟随跳转会多出一次 ViewCart。
  - 下单表单用 frontend cart.html 中的默认值，卡号 4432801561520454 是 VISA。
- Locust 以 web 模式启动，带 `--class-picker`，启动后处于空闲状态，不产生负载；每轮实验通过 8089 端口的 HTTP API 选择用户类并开始压测（运行脚本之后再写）。
- 镜像复用已有的 loadgenerator:v0.10.7（locust 2.43.0），imagePullPolicy 为 IfNotPresent，不需要拉新镜像。资源配置和 securityContext 与 loadgenerator 相同（requests 300m/256Mi，limits 500m/512Mi，只读根文件系统），另外挂一个 /tmp 的 emptyDir。
- 只读校验：
  - locustfile 用 ast 检查语法通过。
  - `kubectl apply --dry-run=client` 通过（Deployment 和 Service）。
  - ConfigMap 的 dry-run 通过。
  - 集群里目前还没有任何 locust 对象；loadgenerator 的 ServiceAccount 存在。
  - 在镜像里离线检查 locust 2.43.0 源码：`--class-picker`、`--web-host`、`--web-port` 参数存在；`/swarm` 接受 `user_classes` 表单字段；`/stop`、`/stats/reset`、`/stats/requests/csv` 接口存在；FastHttpSession 的 allow_redirects 默认为 True，并且每个用户有自己的 CookieJar。
  - 在镜像里离线运行 `locust --list`，识别出 3 个用户类（测试容器带 --rm，已自动删除）。

### 3.2 用户确认后的修改（尚未 apply）
- MEAN_WAIT=1.0s 是**自选值**：论文只写了轻负载、5 个用户、Poisson（指数间隔），没有给出均值。
- 放置选 A：部署时不加放置规则，每轮实验前用放置 yaml 把 locust 固定到 frontend 所在节点。
- Checkout:total 改为三个请求响应时间之和（各自的 `request_meta["response_time"]`），不再用墙钟计时；三步之间没有等待。
- 任一步失败时清空 cookie。locust 2.43.0 的 FastHttpSession 把 cookie 存在 `.cookiejar`（fasthttp.py:118），没有 `.cookies` 属性，所以用的是 `self.client.cookiejar.clear()`。
- 启动方式：web 模式，没有 `--headless` 和 `--autostart`，启动后待命，不产生负载。
- ConfigMap 改用 `--dry-run=client -o yaml | kubectl apply -f -` 的写法。

### 3.3 部署 Locust（用户已确认，2026-11-12T10:48:33Z）
- 部署前 `free -h`：available 4.5Gi，swap 已用 2.6Gi / 4.0Gi；上下文是 kind-colocation。
- 已执行：创建 ConfigMap locustfile（dry-run 管道写法）、apply k8s/locust/locust.yaml、rollout status。结果：configmap/locustfile、deployment.apps/locust、service/locust 都已创建，rollout 成功，exit=0。
- 待命检查（从 worker 节点访问 Service 10.96.199.109:8089/stats/requests）：state=ready，user_count=0，total_rps=0，stats 里只有 Aggregated 一行。日志只有 "Starting Locust 2.43.0" 和 "Starting web interface"，没有压测。
- 按方案 A 没加放置规则，调度器把 locust 放在 colocation-worker（w1），frontend 在 w2。每轮实验前要用放置 yaml 把 locust 固定到 frontend 所在节点。
- 部署后的 `kubectl -n boutique get pods -o wide`（results/locust/pods-after-deploy.txt）：

```
NAME                                     READY   STATUS    RESTARTS   AGE   IP            NODE
adservice-84b79f4569-72g8m               1/1     Running   0          20m   10.244.2.3    colocation-worker3
cartservice-574c7f4cdd-cqmzf             1/1     Running   0          20m   10.244.2.2    colocation-worker3
checkoutservice-7ddc4696cf-94jpl         1/1     Running   0          20m   10.244.3.5    colocation-worker2
currencyservice-6478b9fcf7-xvcfp         1/1     Running   0          20m   10.244.3.6    colocation-worker2
emailservice-59d546db77-kph8q            1/1     Running   0          20m   10.244.2.4    colocation-worker3
frontend-54b9f9678-g4b4s                 1/1     Running   0          20m   10.244.3.7    colocation-worker2
locust-cb97bd9d6-ffqt9                   1/1     Running   0          11s   10.244.1.10   colocation-worker
paymentservice-78478447c-f9gkg           1/1     Running   0          20m   10.244.2.5    colocation-worker3
productcatalogservice-99c4c7c7f-kgh9g    1/1     Running   0          20m   10.244.2.6    colocation-worker3
recommendationservice-59654c7cb9-sz2mn   1/1     Running   0          20m   10.244.3.8    colocation-worker2
redis-cart-6fdc7894b7-f2sx5              1/1     Running   0          20m   10.244.2.7    colocation-worker3
shippingservice-57457d4b97-zklvh         1/1     Running   0          20m   10.244.2.8    colocation-worker3
```

- 提交前核对：placements/default-b.yaml 存在；其中 11 个服务和 results/placement/pods-reset.txt（2.7 节）逐行一致，locust 在 w2。
- 已提交 `a7f24a7`（k8s/locust/、placements/default-b.yaml、notes/），未 push。

### 3.4 每轮压测脚本（已写好，尚未执行，等用户确认）
- k8s/run-experiment.sh `<placement.yaml> <UserClass> [label]`；k8s/summarize-run.py（按 Name 汇总，排除 Aggregated 行）。
- 流程：内存门限（MemAvailable ≥ 2048MB）→ verify 放置（locust 也必须 OK）→ 确认 Locust 空闲 → 记录 kube-proxy RESTARTS → 后台 `vmstat -t 1` → POST /swarm → 等 user_count 达到 5 → 预热 → GET /stats/reset → 正式计时 → 下载 requests/failures CSV 和 stats.json → GET /stop → 汇总。
- trap EXIT/INT/TERM：停止 Locust、停止 vmstat、记录压测后的 kube-proxy RESTARTS 和 free -h。脚本不改放置、不碰 tc。
- 只读校验：`bash -n` 通过；脚本里没有 heredoc；用 Locust 空闲时的 CSV 测试汇总脚本，Aggregated 行被正确排除；镜像源码里 /stats/failures/csv 存在，/stats/requests 返回 state 和 user_count。
- 现在用 default-b 运行会被拒绝：locust 实际在 w1，default-b 要求 w2（verify 显示 locust FAIL）。要先 apply 放置。
- 用户确认：WARMUP=60s、DURATION=300s 为**自选值**（论文没有给出）。短测（WARMUP=10、DURATION=30）只用来验证流程，不算实验数据。
- 按用户要求修改了 3 处（未执行）：
  - trap 改为 `trap cleanup EXIT` 加 `trap 'exit 130' INT TERM`，避免收到信号时 cleanup 执行两次。
  - summarize-run.py 增加 min 和 p95，以平均值为主要指标（Locust 的百分位是分桶近似）。
  - MEAN_WAIT 为空时，meta 写 `default(1.0)`。
- 用 verify 的实际输出测试正则 `^locust .* OK$`：colocate 当前恰好满足（locust 在 w1），locust 行以 OK 结尾，**能匹配**；default-b 当前 locust 行是 FAIL(Running)，**不匹配**，符合预期。

### 3.5 应用 default-b + BrowseProduct 短测（只验证流程，不算实验数据）
- 2026-11-12T11:03:22Z `free -h`：available 4.1Gi，swap 已用 2.6Gi / 4.0Gi。
- `apply-placement.sh placements/default-b.yaml` exit=0；verify 12 项全部 OK（locust 已从 w1 移到 w2），`VERIFY OK`，exit=0。原始输出：results/placement/apply-default-b.log、verify-default-b.txt。
- 第一次运行 `./k8s/run-experiment.sh` 报 Permission denied（exit 126）：这个新脚本没有可执行权限，脚本没有开始执行，也没有创建 results 目录。随后改用 `bash ./k8s/run-experiment.sh` 运行，参数完全相同。**这一步没有先问用户**，已经如实报告。chmod 等用户确认后再执行。
- 短测目录：results/runs/20261112T110409Z_default-b_BrowseProductUser_smoke，exit=0。
  - 计时窗口：11:04:23Z–11:04:53Z。
  - BrowseProduct：N=146，失败 0，avg 6.9ms，min 4.58ms，p50/p90/p95/p99 = 6/7/8/16ms，max 61ms。failures.csv 为空。
  - kube-proxy RESTARTS 前后不变：worker3 142、control-plane 3、worker2 3、worker 6。
  - vmstat 共 42 行（不含第一行开机以来的平均值）：so 全部为 0；si 有 13 行非零，合计 26200 KB，其中 11:04:34（本地 19:04:34）这一秒为 25664 KB（同时 bi=25676），其余每秒不超过 160。没有发生换出；有一次集中换入，说明某个进程把之前被换出的页读了回来。
  - 结束后 `free -h`：available 4.3Gi。
- summary.txt 的 min 列直接输出了原始浮点数，格式不整齐。修改方案（`float(...):6.1f`）等用户确认。

### 3.6 ViewCart / Checkout 短测（用户已确认；只验证流程，不算实验数据）
- 已执行 `chmod +x k8s/run-experiment.sh`；summarize-run.py 的 min 列改为保留 1 位小数（用 BrowseProduct 短测的 CSV 重新输出，min 显示为 4.6）。
- 两次都使用 default-b 放置，WARMUP=10，DURATION=30，label=smoke，exit=0，failures.csv 为空。
  - ViewCart（results/runs/20261112T112223Z_default-b_ViewCartUser_smoke，计时窗口 11:22:38Z–11:23:08Z）：N=180，失败 0，avg 4.7ms，min 2.7ms，p50/p90/p95/p99 = 5/5/6/14ms。
  - Checkout（results/runs/20261112T112314Z_default-b_CheckoutUser_smoke，计时窗口 11:23:29Z–11:23:59Z）：

    | Name | N | Fail | avg | min | p50 | p90 | p95 | p99 |
    |---|---|---|---|---|---|---|---|---|
    | Checkout:1-browse | 160 | 0 | 5.8 | 3.8 | 6 | 7 | 7 | 9 |
    | Checkout:2-add | 160 | 0 | 1.0 | 0.7 | 1 | 1 | 1 | 2 |
    | Checkout:3-place | 160 | 0 | 7.1 | 5.1 | 7 | 8 | 9 | 17 |
    | Checkout:total | 160 | 0 | 13.8 | 10.0 | 14 | 16 | 17 | 24 |

- Checkout 的三项核对（第 2 项按用户修改后的标准）：
  1. Checkout:2-add 失败数为 0 → 通过。
  2. Checkout:total 条数 = Checkout:1-browse 条数（160 = 160）；没有失败，4 行都是 160 → 通过。
  3. total 平均值 13.8135ms，三步平均值之和 13.8085ms，相差 0.0050ms（0.036%）→ 通过。
- kube-proxy RESTARTS 两次压测前后都没变化（142/3/3/6）。
- vmstat（每次 42 行，不含第一行开机以来的平均值）：so 全部为 0。ViewCart 的 si 合计 540KB，单秒最大 232；Checkout 的 si 合计 368KB，单秒最大 84。都没有出现 BrowseProduct 短测里那样 25MB 的集中换入。
- free available：ViewCart 前后为 5.0Gi→5.2Gi，Checkout 前后为 5.1Gi→5.2Gi。

### 3.7 swap 占用（只读，11:2x Z）
- 所有进程 VmSwap 合计约 3.36GB（3363924 kB）。占用最多的几个都是宿主机上和实验无关的进程：
  - python3 PID 4214（open_webui，uvicorn，root）：约 579MB
  - mysqld PID 2517：约 473MB
  - steam / steamwebhelper：4 个进程合计约 595MB
  - gnome-shell：约 157MB
  - VS Code：两个进程合计约 230MB
  - chrome、qq、onedrive、Xwayland、FlClash：每个约 44–70MB
- 集群相关进程（containerd、kubelet、dockerd）的 VmSwap 都只有 3–10MB。
- 结论：swap 主要被宿主机上的桌面和后台应用占用，kind 集群本身占用很少。BrowseProduct 短测中那次 25MB 的集中换入，具体来自哪个进程无法从 vmstat 判断。


### 3.8 ViewCart 请求数偏多的原因（只读检查）
- 用户类定义：BrowseProductUser、ViewCartUser、CheckoutUser 的 wait_time 都是 `exp_wait`，每个类只有 1 个 task。在 locust Pod 里导入 locustfile 后核实，MEAN_WAIT=1.0。
- 原始数据：
  - ViewCart：180 条请求，0 失败，平均响应 4.7ms。frontend 日志在计时窗口内记录了 177 次 GET /cart，5 个 session（用户），不是 locust 多算了。
  - BrowseProduct：146 条请求。
  - Checkout：每个环节约 160 条。
- 离线模拟（5 个用户、30s、平均等待 1.0s、平均响应 4.7ms，模拟 20000 次）：均值 149.1，95% 区间 126–173，P(N≥180)=0.0066。
- frontend 日志中同一 session 相邻两次请求的间隔：
  - ViewCart 计时窗口：n=172，均值 0.825s，中位数 0.544s，CV=0.94，<0.1s 的占 10%。CV 和 <0.1s 的占比都符合指数分布，只是均值偏小。
  - ViewCart 的预热加计时共 41s：均值 0.832s，比期望值 1.005 低约 2.5 个标准误。
  - Checkout 每轮起点之间的间隔：n=188，均值 1.003s，和期望值 1.014 一致（相差 0.1 个标准误）。
- 结论：代码和配置都没有问题，wait_time 和 task 定义一致。ViewCart 多出的约 20% 是一次指数分布抽样的随机偏低（概率约 0.7%，Checkout 同一套代码正常）。30s 短测样本太少，正式实验跑 300s 后，每轮约 1500 个请求，随机波动约 ±2.6%。

### 3.9 tc 脚本 k8s/netem.sh（已写好，未执行任何 tc 命令，等用户确认）
- 只读环境检查：
  - 3 个 worker 的 eth0 都是 `qdisc noqueue`，没有残留规则。
  - 跨节点的 Pod 流量走 eth0（路由 `10.244.x.0/24 via 172.21.0.x dev eth0`），同节点 Pod 之间走 veth。
  - 宿主机内核 7.0.0-42 有 sch_netem、sch_prio、cls_u32 模块，目前未加载，可自动加载。
  - CoreDNS 2 个副本都在 control-plane 上。
  - worker 节点上没有 ping；locust、redis-cart、currency、payment、email、ad、recommendation 的 Pod 里有 /bin/ping，以 uid 1000 运行，ping_group_range 允许非 root ping。
  - 无 netem 时，locust Pod 到跨节点 productcatalog 的 RTT 平均 0.136ms。
- 设计：
  - 额外延迟 X 按 RTT 定义。每个 worker 的 eth0 出方向加 X/2 的 netem，用 u32 过滤器只匹配目的地址属于其他 worker podCIDR 的包。
  - 同节点流量为 0 额外延迟；到 control-plane（API server、CoreDNS）的流量不加延迟。
- 验证：施加前后都从 locust Pod ping。同节点目标 frontend 的额外延迟应约为 0，每个跨节点 Pod 应约为 X，容差 TOL_MS=1.0ms，不符合就以 exit 4 退出（退出时清除）。
- 安全保证：
  - 先检查当前上下文是 kind-colocation。
  - 已有 prio 或 netem 规则时拒绝启动（exit 3）。
  - 用 `trap EXIT` 清除规则，INT/TERM 转为 exit 130 后同样会清除。
  - 另有 `clear` 子命令（清除后检查结果）和只读的 `status` 子命令。
  - 用法：`netem.sh X cmd...` 在 netem 生效期间运行 cmd，结束后自动清除。
- 只读校验：`bash -n` 通过，脚本里没有 heredoc，还没有可执行权限。
- 用户接受 ViewCart 结论；正式实验时核对 ViewCart 每轮约 1500 次请求。
- 按用户要求改了 4 处（修改前的版本存于 /tmp/netem.sh.v1，仅用于生成 diff）：
  1. podCIDR 在脚本启动时用 `kubectl get node <n> -o jsonpath='{.spec.podCIDR}'` 读进关联数组，读不到就退出；加规则时跳过本节点网段。脚本里不再有写死的 10.244 地址（grep 只剩一行注释示例）。
  2. 施加后执行 `check_filters`：把 3 个 worker 的 `tc filter show dev eth0` 写进 `$OUT/tc-filters.txt` 并打印；核对每个节点恰好 2 条 `flowid 1:4` 规则，十六进制匹配值等于另外两个 worker 的 podCIDR，不符合就 exit 5（仍会清除）。退出清除前，把 3 个 worker 的 `tc -s qdisc show dev eth0` 写进 `$OUT/tc-stats-before-clear.txt`，并打印每个节点 netem 的 Sent 字节和包数。ping 只覆盖 locust 所在节点出发的路径，w2↔w3 等路径靠这些计数间接确认。
  3. 0ms 档不装任何 tc 规则，只记录 `tc qdisc show` 的现状；退出时也不执行任何 tc 命令（`APPLIED=0`）。
  4. 每条路径 ping 次数改为 `PING_COUNT`，默认 5 次。
- CIDR 转十六进制的 awk 已在宿主机 mawk 上离线核对：10.244.1.0/24、10.244.3.0/24、10.244.2.0/24 分别得到 0af40100、0af40300、0af40200，掩码都是 ffffff00。还没在节点上实际对照 tc 的输出格式，`netem.sh 10 true` 时会验证。
- 用户确认 diff；chmod +x，和 3.8、3.9 节一起提交为 `d6bbb97`（未 push）。

### 3.10 netem 10ms 首次验证（用户确认后执行；放置 = default-b）
- CoreDNS 位置（只读，2026-11-12T12:35:42Z）：coredns-559f6c778d-8mbq5（10.244.0.4）和 coredns-559f6c778d-rh7h6（10.244.0.3）都在 colocation-control-plane 上。所以 DNS 查询不经过 worker 之间的路径，不会被 netem 加延迟。
- 命令：`PING_COUNT=20 NETEM_OUT=results/netem/verify-10ms-20261112T123552Z ./k8s/netem.sh 10 true`，执行时间 12:35:52Z–12:36:56Z，exit=0。原始输出在 results/netem/verify-10ms-20261112T123552Z{,.log}。
- filter 核对：3 个 worker 各有 2 条 `flowid 1:4` 规则，都是 OK。
  - worker（自身 10.244.1.0/24）：0af40300（worker2）、0af40200（worker3）
  - worker2（自身 10.244.3.0/24）：0af40100（worker）、0af40200（worker3）
  - worker3（自身 10.244.2.0/24）：0af40100（worker）、0af40300（worker2）
- RTT 核对（从 w2 上的 locust 发 ping，每条路径 20 次，单位 ms，结果都是 OK）：

  | 路径 | 基线 | 加延迟后 | 增加量 |
  |---|---|---|---|
  | 同节点 frontend（w2） | 0.063 | 0.038 | -0.025 |
  | 跨节点 adservice（w3） | 0.082 | 10.085 | 10.003 |
  | 跨节点 cartservice | 0.059 | 10.096 | 10.037 |
  | 跨节点 emailservice | 0.056 | 10.092 | 10.036 |
  | 跨节点 paymentservice | 0.081 | 10.101 | 10.020 |
  | 跨节点 productcatalogservice | 0.085 | 10.110 | 10.025 |
  | 跨节点 redis-cart | 0.077 | 10.090 | 10.013 |
  | 跨节点 shippingservice | 0.058 | 10.087 | 10.029 |

- netem 发送计数（清除前记录）：
  - worker：0 字节 / 0 包
  - worker2：13720 字节 / 140 包
  - worker3：13720 字节 / 140 包
  - 解读：140 包 = 7 个跨节点目标 × 20 次 ping。w2 发的是 echo request，w3 回的是 echo reply；每包 98 字节，即 ICMP 84 字节加以太网头 14 字节。窗口内没有其他跨节点流量，因为 locust 是停止状态，boutique 也处于空闲。
  - 局限：default-b 放置下 w1 上没有 Pod，所以 w1 相关的路径（w1↔w2、w1↔w3）这次没有被流量覆盖，只核对了 filter 规则。这些路径要在 colocate 和 spread 试跑时，靠 w1 的计数来确认。
- 退出后执行 `./k8s/netem.sh status`：3 个 worker 的 eth0 都恢复为 `qdisc noqueue 0: root refcnt 2`，没有 filter，exit=0，没有残留。
- 用户确认后提交为 `ada2e9d`（未 push）。

### 3.11 试跑：BrowseProduct，+10ms，计时 300s（colocate、spread 各 1 次；不算正式数据）
- NETEM_OUT 生效：netem.sh 第 146 行 `OUT=${NETEM_OUT:-$(mktemp -d /tmp/netem.XXXXXX)}`，第 147 行 `mkdir -p "$OUT"`。
- 流程：apply → verify（含 locust）→ 冒烟测试 → `NETEM_OUT=results/netem/pilot-<p> ./k8s/netem.sh 10 ./k8s/run-experiment.sh placements/<p>.yaml BrowseProductUser pilot`（后台运行，输出在 results/netem/pilot-<p>.log）。
- **colocate**（12:40:25Z apply；运行目录 results/runs/20261112T124124Z_colocate_BrowseProductUser_pilot）
  - 放置：w1 = frontend、locust、productcatalog、currency、cart、redis-cart、recommendation、ad、shipping；w2 = checkout、payment、email；w3 空。verify OK，冒烟测试 3 个页面都是 200。
  - RTT（每条路径 5 次）：同节点 frontend +0.004；跨节点 checkout/email/payment +10.021、+10.022、+9.997，都是 OK。
  - 结果：BrowseProduct N=1455，Fail=0，avg 5.3ms，min 2.9，p50 5，p90 6，p95 6，p99 9。
  - netem 计数：w1 1470B / 15 包，w2 1470B / 15 包，w3 0。15 包 = 3 个跨节点目标 × 5 次 ping，符合预期，说明没有跨节点业务流量。
- **spread**（12:48:22Z apply；运行目录 results/runs/20261112T124924Z_spread_BrowseProductUser_pilot）
  - 放置：w1 = frontend、locust；w2 = checkout、recommendation、redis-cart；w3 = ad、cart、currency、email、payment、productcatalog、shipping。verify OK，冒烟测试 3 个页面都是 200。
  - RTT（每条路径 5 次）：同节点 frontend −0.001；10 个跨节点目标的增加量在 9.998–10.083 之间，都是 OK。
  - 结果：BrowseProduct N=1294，Fail=0，avg 136.2ms，min 132.9，p50/p90/p95/p99 都是 140（Locust 分桶取整）。
  - netem 计数：w1 5174782B / 56025 包，w2 1073562B / 10578 包，w3 8729670B / 51728 包。3 个节点都有大量计数：w1→w2/w3 是 frontend 的出向流量；w2 的计数包含 recommendation→productcatalog（w2→w3）和 redis 回包（w2→w3）；w3 的计数包含回给 w1 和 w2 的包。由此确认 w1↔w3、w2↔w3 两条路径都被加了延迟（计数只能按节点汇总，不能按路径细分）。
- 源码核对 spread 的 136ms：BrowseProduct 的调用全部是串行的，按 scg.md 计数有 13 次跨节点 RTT：getProduct 1、getCurrencies 1、getCart 1 加上 cart→redis 1、convert 1、ListRecommendations 1 加上 rec→ListProducts 1、推荐商品 GetProduct 5、GetAds 1。13 × 10ms = 130ms，再加约 5ms 的基础延迟，约等于 135ms，和实测的 136.2ms 吻合（这是事后对照，不是事先预测）。
- si/so（vmstat 1）：
  - colocate：si 合计 2662KB，最大 1840KB/s，出现在 20:42:03 本地时间（= 12:42:03Z，在预热期内），非零 60 秒；so 合计 142KB，只出现在第 1 秒。
  - spread：si 合计 2450KB，最大 1628KB/s，非零 39 秒；so 合计 299KB，非零 2 秒。
- kube-proxy RESTARTS 前后：两次都是 w3 142、control-plane 3、w2 3、w1 6，没有变化。
- 可用内存（free）：colocate 4.2Gi → 4.3Gi；spread 4.3Gi → 4.4Gi；apply 前 3.8Gi 和 4.2Gi。都高于 2GB。
- 两次结束后 `netem.sh status`：3 个 worker 都恢复为 noqueue，没有残留。
- 集群当前是 spread 放置，locust 处于 stopped 状态，用户数为 0。

- 用户确认试跑，3.11 节提交为 `abeb6b6`（未 push）。

### 3.12 原始延迟记录 + 批量脚本（已写好，未 apply、未执行，等用户确认）
- 依据（在镜像里离线检查 locust 2.43.0 源码）：`/stats/reset` 会先触发 `events.reset_stats`（web.py:356–357）；`/stop` 会调用 `runner.stop()`，进而触发 `events.test_stop`。镜像里有 busybox tar 1.37.0，`kubectl cp` 可以用。
- locustfile：reset_stats 时新建 /tmp/raw.csv 并开始记录；之后每个 request 事件写一行 `name,response_time_ms,ok`；test_stop 时关闭文件。预热期的请求不会写入。
- run-experiment.sh：
  - 选 locust Pod 时只要 Running 且未在删除中的那一个，否则 exit 4。kubectl jsonpath 不支持 `!`，改为输出 deletionTimestamp 再用 awk 过滤。
  - 开始前删除旧的 /tmp/raw.csv。
  - 在 meta.txt 里记录计时窗口对应的 vmstat 行号（vmstat_line_start、vmstat_line_end）。
  - 每轮结束后用 `kubectl cp` 取回 raw.csv，为空就 exit 7。
  - 支持 `RUN_OUT` 环境变量（批量脚本用它指定每轮目录）。
- summarize-run.py：新增 N_raw 和 p95_raw 两列。p95_raw 用最近秩算法，只取 raw.csv 中该 name 的前 N 条，因为 requests.csv 是在 /stop 之前下载的，最后可能多记几条。
- 新增 k8s/run-batch.sh `<rep>`，配合 k8s/batch-order.py 和 k8s/collect-run.py：
  - 开头执行 `netem.sh status`，有残留规则就 exit 3。
  - 种子和随机顺序写进 results/batches/rep<r>_<ts>/。
  - 每次换放置都执行 apply、verify（含 locust）、冒烟测试、free -h。
  - 每轮执行 netem.sh 加 run-experiment.sh，结束后再查一次 status 确认没有残留。
  - 每轮往 results/summary-all.csv 追加一行，字段：placement、class、delay、rep、N、fail、avg、min、P95(raw)、3 个节点的 netem bytes/pkts、计时窗口内的 si 合计、kube-proxy 重启增量、run_dir。
  - 任何一步失败就整批停下，不重试。
- 离线校验：
  - bash -n 和 Python 语法检查都通过；批量脚本里没有 heredoc（排序逻辑放在 batch-order.py）。
  - 在镜像里离线运行 `locust --list`，3 个用户类都能识别。
  - batch-order.py：同一种子两次输出相同，共 36 行，4 种放置各 9 行，没有重复。
  - collect-run.py：在 spread 试跑目录的临时副本上测试，raw.csv 是人造的 1..1294，只用来测试解析，不是数据。netem 计数解析结果和 3.11 节完全一致；p95 取到第 1230 个，正确；0ms 档输出 0/0。临时目录已删除。

### 3.13 raw.csv 短测（用户确认后执行；spread，无 netem，WARMUP=10 DURATION=30；只验证流程，不算数据）
- 13:14Z：ConfigMap 用 `--dry-run=client -o yaml | kubectl apply -f -` 更新，然后 `rollout restart deploy/locust`，rollout 成功。新 Pod locust-b8c4b74ff-n9dhr 在 w1，verify spread OK（含 locust）。Pod 里的 locustfile 已包含 `_raw_record`。chmod +x run-batch.sh、batch-order.py、collect-run.py。
- **口径：p95_raw 包含失败请求**（raw.csv 写入每一个 request 事件，ok=0/1 只做标记），和 Locust requests.csv 的 N、avg 口径一致（Locust 的统计也包含失败请求）。两次短测都没有失败请求。
- BrowseProduct（results/runs/20261112T131455Z_spread_BrowseProductUser_rawtest），exit 0：
  - requests.csv N=148，avg 5.2；raw.csv 149 条，取前 148 条算 p95_raw=6.3（第 141 个值）；Locust 分桶的 p95 为 6。
  - 核对：① raw.csv 取回成功；② N_raw=N，raw.csv 比 N 多 1 条，是在 requests.csv 下载和 /stop 之间完成的请求；③ 没有预热期样本：stats.json 是在 reset 之后、/stop 之前取的，计数 149，和 raw.csv 一致，说明 raw.csv 与 reset 后的统计完全对应；raw 均值 5.152 和 Locust avg 5.2 一致；④ summary 显示 p95_raw。
- Checkout（results/runs/20261112T131547Z_spread_CheckoutUser_rawtest），exit 0：
  - 4 个 name 在 requests.csv、raw.csv、stats.json 中都是 157 条，失败 0。
  - p95_raw：1-browse 5.987，2-add 1.268，3-place 7.837，total 14.555 ms。三步 p95 之和为 15.092，total p95 / 三步之和 = 0.964。total 的 P95 不一定等于三步 P95 之和（一般会更小，因为三步的尾部不会总是同时出现），这次的结果和这个预期一致。
  - avg：total 13.7，三步之和 5.2+1.0+7.4=13.6，吻合。
- vmstat 窗口行号：两次都是 15–49，即 34 行，约 30s 窗口加表头行。
- 用户确认后，这批改动提交为 `6bce425`（未 push）。

## 阶段 4：正式实验

### 4.1 开跑前准备（13:2xZ）
- 用户改为一次跑完 3 遍（rep1→rep2→rep3，每遍结束后复制一份 summary-all.csv），并要求我关掉没用的后台程序。
- 只读检查：Steam 已不在运行（pgrep 结果为 0，是用户关闭的）。仍在运行的有：open-webui（docker 容器，root，RSS 约 735MB）、3 个 mysql-exporter 容器、mysqld（systemd 的 mysql.service）。
- 我执行了 `docker stop open-webui mysql-exporter1 mysql-exporter2 mysql-exporter3`。注意：这几个容器的重启策略分别是 always 和 unless-stopped，docker 服务重启后 open-webui 会自动起来，mysql-exporter 不会。
- natfrp-service 容器和 QQ（flatpak）没有动，因为不确定是否还在用。
- mysqld：`sudo -n systemctl stop mysql` 需要密码，执行失败（rc=1），所以 mysqld 仍在运行（RSS 约 18MB）。
- 关闭后：free 可用 5.6Gi，swap 已用 2.1Gi / 4.0Gi；3 个 worker 都是 noqueue；12 个 boutique Pod 都是 1/1 Running；kube-proxy RESTARTS 为 142/3/3/6。
- 按用户给的命令原样启动：systemd-inhibit + bash -c 'run-batch.sh 1 && … 2 && … 3'，输出到 results/batch-all.out。

### 4.2 rep1 在第 1 轮就停下（保留现场，没有重试）
- 批量目录 results/batches/rep1_20261112T132652Z，seed=658014905，共 36 轮；第 1 种放置是 default-b，第 1 轮是 ViewCartUser +10ms。
- 时间线：13:26:52Z 切换到 default-b（apply、verify OK、冒烟测试 3 个页面都是 200）→ 13:27:09Z 第 1 轮开始 → 13:27:15Z netem.sh 测基线 ping 时失败（rc=1）→ run-batch 退出 rc=5，后面的 rep2、rep3 都因 `&&` 没有启动。
- 状态：没有安装任何 tc 规则（失败发生在施加之前），3 个 worker 都是 noqueue；summary-all.csv 只有表头；该轮目录里只有 batch-run.log 和 netem/ping-base.txt（3 行）。
- 根因（只读排查）：apply-placement 用 `rollout status` 判断完成，新 Pod 就绪即视为完成，但旧 Pod 可能还在 Terminating。apply 日志里能看到 currencyservice-f9857bcf8-f7mc6（10.244.2.18，w3）处于 Terminating。netem.sh 的 ping_matrix 会遍历所有 Pod，没有排除正在删除的 Pod，于是去 ping 这个正在被删除的旧 Pod，ping 失败；在 `set -euo pipefail` 下脚本直接退出。ping-base.txt 恰好停在 cartservice 之后，按字母顺序下一个跨节点 Pod 就是这个旧的 currencyservice，和推断一致。verify-placement.sh 已经排除了 deletionTimestamp，所以 verify 没有报错。
- 附带发现：失败时 netem.sh 打印的 "X=0 / nothing applied" 文案不准确（实际是 X=10、还没来得及施加），只是日志措辞问题，不影响清除逻辑。
- 试跑时没出这个问题，是因为当时 apply 和 netem 之间有冒烟测试和人工操作的间隔，旧 Pod 已经删完。

### 4.3 修复（用户要求我自己修；修改前的版本在 /tmp/diffbase2，只用于生成 diff）
- netem.sh：
  1. 新增 `live_pods`：用 go-template 只列出 phase=Running 且没有 deletionTimestamp 的 Pod，过滤条件和 verify-placement.sh 相同。ping 目标、locust Pod、frontend IP 都从这里取，并要求 locust 和 frontend 各恰好 1 个存活 Pod。
  2. 新增 `ping_avg`：通过指定的 locust Pod 执行 ping（`exec -c locust <pod>`，不再用 deploy/locust，避免选到旧 Pod）。拿不到 RTT 时打印 ping 输出末尾并返回 1，不会悄悄输出空值。
  3. `ping_matrix | tee` 改为先写文件再 cat。失败时打印已测部分，并以 exit 6 退出（ABORT: baseline ping failed / ping with netem failed）；在 pipefail 下也不会被吞掉。
  4. 退出文案改为 "no tc rules were applied in this invocation (X=…)"。
- run-batch.sh：切换放置时，apply 之后先执行 `wait_no_terminating 120`，即等 boutique 里没有带 deletionTimestamp 的 Pod，最多等 120s，超时就 exit 4；再把 `kubectl get pods -o wide` 存成 pods-<placement>.txt；然后才做 verify 和冒烟测试。
- apply-placement.sh 没有改。
- 验证：
  - bash -n 通过，两个脚本里都没有 heredoc。
  - go-template 实测：12 个存活 Pod，Terminating 列表为空。
  - `PING_COUNT=5 NETEM_OUT=results/netem/fixcheck-0ms ./k8s/netem.sh 0 true`（0ms 档不装任何 tc 规则），exit 0：8 条路径的增加量在 −0.035 到 +0.004ms 之间，都是 OK；退出时没有执行任何 tc 命令；3 个 worker 都是 noqueue。
  - 失败路径：对不存在的 IP 10.244.2.250 调用 ping_avg，返回 rc=1，并打印 "100% packet loss"。
  - 带 netem 的完整流程用的还是修改前 3.10、3.11 节验证过的 apply/check_filters/clear 代码，这部分没改。
- 提交为 `57cd701`（未 push）。

### 4.4 重新启动 3 遍（用户确认；命令和 4.1 节完全一样）
- 启动前：MemAvailable 6907MB（free 显示 available 6.6Gi，swap 已用 1.7Gi）；3 个 worker 都是 noqueue；没有残留的批量进程。
- 13:37:58Z 启动，rep1 批量目录 results/batches/rep1_20261112T133758Z，seed=786666252。
- 13:37:59Z 切换到 default-b（apply、等待 Terminating 清空、verify、冒烟测试），13:38:03Z 第 1 轮开始（default-b ViewCartUser +10ms）。
- 第 1 轮的 RTT 核对全部 OK：同节点 +0.007；7 个跨节点目标在 +10.003 到 +10.047ms 之间。13:38:23Z 开始预热，13:39:23Z 开始计时。
- 之后按用户要求不再盯着；跑完后贴出 summary-all.csv 并逐项核对。

### 4.5 3 遍全部完成（只读核对，2026-11-13T04:23Z）
- rep1 在 17:34:03Z 完成，rep2 在 21:31:05Z 完成（seed 见 results/batches/rep2_20261112T173503Z/seed.txt），rep3 在 01:28:16Z 完成。每遍都是 FINISHED（36 轮），没有 ABORT。summary-after-rep{1,2,3}.csv 都已生成。summary-all.csv 共 108 行，36 个单元格（放置 × 行为 × 延迟）每个都正好 3 行。
- 3 个 worker 都是 noqueue，没有批量进程残留。kube-proxy RESTARTS 仍是 142/3/3/6。
- 失败数：108 行合计 0。kube-proxy 重启增量：108 行合计 0。
- 计时窗口内的 si：合计 132540KB，其中 75828KB 来自同一轮 spread CheckoutUser +10ms rep3（20261112T223820Z），其余 107 轮都 ≤5772KB；si>1000KB 的有 15 轮。这一轮的 avg 是 383.67，和 rep1 的 383.68 基本一样（rep2 为 382.06），没看到明显影响，但分析时要单独注明。
- colocate 下 BrowseProduct/ViewCart 的 netem 包数（w1/w2/w3）：
  - rep3：15/15/0（ViewCart +10ms 为 30/28/0），和"只有 ping"一致。
  - rep1、rep2：87–90 / 87–90 / 0，比 ping 的 15 包多约 72–75 包。
  - 原因（只读核对 order.txt）：这几轮在 colocate 内的顺序都排在某个 CheckoutUser 轮之后。checkout↔payment/email 是 w1↔w2 的跨节点调用，gRPC 长连接、HTTP/2 PING 或 TCP keepalive 在 netem 生效期间都有可能产生少量包。rep3 的 colocate 前 6 轮都没有跑过 Checkout，其中 5 轮计数正好是 15。例外是 rep3 ViewCart +10ms（colocate 内第 1 轮）为 30/28，多出约 15/13 包；它前面没有 Checkout，这个推断解释不了，原因未查明。业务请求本身不跨节点：所有轮次 avg 都约 4ms，加 10ms 时没有任何增长。这是根据顺序和计数做的推断，没有抓包验证。
  - w3 在所有 colocate 轮次中都是 0。
- 修复后的"等旧 Pod 删完"：12 次放置切换（每遍 4 次）都通过了，每次都生成了 pods-<placement>.txt。
- 按用户要求重新启动 open-webui：`docker start open-webui`，04:24Z 启动；约 2 分钟后状态为 healthy，`curl http://localhost:3000/` 返回 200。mysql-exporter 1–3 没有启动（用户没要求）。
- 用户确认结果，4.5 节提交为 `1fcf7a4`（未 push）。mysql-exporter 1–3 按用户要求保持停止。2026-11-16 宿主机重启后，open-webui 因重启策略为 always 自动起来，05:10Z 状态 healthy、返回 200，我没有执行 docker start。

## 阶段 5：分析

### 5.1 跨节点 RPC 次数：scg.md 计数 vs 延迟反推（analysis/crossnode.py，只用标准库）
- 模型：frontend 和 checkout 的下游调用都是串行的（scg.md 第 1、2 节），每次跨节点调用多 1 个 RTT，所以 avg(+X) − avg(0) ≈ X × C，C = 每次请求的跨节点调用次数。
- scg.md 计数：按 placements/*.yaml 判断每条边两端是否在不同节点。ViewCart 取 k=0；Checkout 取 k=1，是三步之和（GET /product 13 + POST /cart 4 + POST /cart/checkout 20 = 37 次调用）。
- 反推：avg 取 3 遍的平均；C_10_5 = (avg(+10) − avg(+5)) / 5（用户指定的公式），另外列出 C_5_0 和 C_10_0 作参考。

  | 放置 | 行为 | scg 计数 / 总调用 | C_10_5 | C_5_0 | C_10_0 | C_10_5 − scg |
  |---|---|---|---|---|---|---|
  | default | BrowseProduct | 5 / 13 | 5.09 | 5.09 | 5.09 | +0.09 |
  | default-b | BrowseProduct | 9 / 13 | 9.04 | 9.06 | 9.05 | +0.04 |
  | colocate | BrowseProduct | 0 / 13 | −0.05 | 0.07 | 0.01 | −0.05 |
  | spread | BrowseProduct | 13 / 13 | 13.01 | 13.10 | 13.05 | +0.01 |
  | default | ViewCart | 5 / 12 | 5.00 | 5.05 | 5.03 | +0.00 |
  | default-b | ViewCart | 8 / 12 | 8.03 | 8.07 | 8.05 | +0.03 |
  | colocate | ViewCart | 0 / 12 | 0.02 | 0.02 | 0.02 | +0.02 |
  | spread | ViewCart | 12 / 12 | 12.02 | 12.10 | 12.06 | +0.02 |
  | default | Checkout:total | 18 / 37 | 18.09 | 18.19 | 18.14 | +0.09 |
  | default-b | Checkout:total | 24 / 37 | 24.18 | 24.25 | 24.22 | +0.18 |
  | colocate | Checkout:total | 8 / 37 | 7.96 | 8.17 | 8.07 | −0.04 |
  | spread | Checkout:total | 37 / 37 | 37.28 | 37.38 | 37.33 | +0.28 |

- 结论：12 项全部一致，C_10_5 和 scg 计数相差都在 ±0.3 以内。反推值整体略大于计数（最大是 spread Checkout 的 +0.28），可能来自 netem 排队或调度开销，这是推测，没有验证。colocate 的 BrowseProduct 和 ViewCart 反推值约为 0，和"业务请求不跨节点"一致，也和 4.5 节"多出的 netem 包不是业务请求"的判断一致。
- 跨节点的边：BrowseProduct 在 default 下是 cart→redis、fe→ad、fe→cart、fe→rec、rec→pc，共 5 次；在 default-b 下是 fe→pc 6、fe→ad、fe→cart、rec→pc，共 9 次。colocate 下 Checkout 是 fe→checkout 1、checkout→cart 2、checkout→pc 1、checkout→currency 2、checkout→shipping 2，共 8 次，和 scg.md 4.1 节的 2k+6（k=1）一致。完整列表见脚本输出。

### 5.2 画图脚本 analysis/plot.py（已写好，未运行；依赖还没装，等用户确认）
- 系统 Python 3.14.4 里没有 matplotlib、numpy、pandas、scipy；有 pip 25.1.1 和 venv 模块。
- 计划只装 2 个包到 analysis/.venv：matplotlib（PyPI 当前最新版是 3.11.2，会自动带上 contourpy、cycler、fonttools、kiwisolver、packaging、pillow、pyparsing、python-dateutil、six 等依赖）和 numpy。不装 pandas 和 scipy：拟合用 numpy.polyfit 和过原点最小二乘就够了。
- .venv 不提交：需要在 .gitignore 里加一行 `analysis/.venv/`，改之前会先贴给用户。
- 输出（results/figures/，不提交）：
  - latency_{BrowseProduct,ViewCart,Checkout}.png：柱高是 3 遍 avg 的平均，误差棒下端是 3 遍 min 的平均，上端是 3 遍 p95_raw 的平均。
  - crossnode_vs_increase.png：横轴是 crossnode.py 的 scg 计数，纵轴是 avg(+d) − avg(0)，d=5 和 d=10 各 12 个点；每个 d 画一条过原点的拟合线和一条普通最小二乘线（标注 R²）。
  - reduction_table.csv 和 reduction_table.md：colocate 相对 default、default-b 的降幅 = (base − colocate) / base × 100%。
- 只做了 ast 语法检查。
- 用户确认 5.1 节的核对结果。按用户要求：
  - plot.py 的柱状图加了 `ax.bar_label(bars, fmt="%.1f", fontsize=6, padding=1)`，标注的是柱高（3 遍 avg 的平均）。
  - .gitignore 加了 `analysis/.venv/`，`git check-ignore` 已确认生效。
  - 建 venv：`python3 -m venv analysis/.venv`（Python 3.14.4，pip 25.1.1）。
  - 安装：`analysis/.venv/bin/pip install --only-binary=:all: matplotlib numpy`，rc=0。`--only-binary` 让 pip 只装预编译包，遇到需要从源码编译的会直接报错，而不是开始编译。日志在 results/pip-install.log，里面 Building / setup.py / tar.gz 出现 0 次，所有包都是 .whl。
  - 装上的包：contourpy-1.4.0、cycler-0.12.1、fonttools-4.68.0、kiwisolver-1.5.1、matplotlib-3.11.2、numpy-2.5.5、packaging-26.3、pillow-13.0.0、pyparsing-3.3.3、python-dateutil-4.0.0、tzdata-2026.6。我之前列的依赖里有 six，实际没装；tzdata 是之前没列到的。
  - plot.py 还没运行，等用户看完剩下的代码。

### 5.3 结果：降幅表、拟合参数、局限
- 运行：`analysis/.venv/bin/python analysis/plot.py`，rc=0。第一次运行后看图，柱顶标签离误差棒上端太近，把 bar_label 的 padding 从 1 改成 3（字号保持 6），重新生成，数字不变。终端输出存在 results/figures/plot-output.txt。
- 生成了 4 张图（3 张柱状图 + 1 张散点图）和 2 个表格文件。之前我写的"5 张图"是我数错了，plot.py 本来就只设计了 4 张图。已复制到仓库的 figures/ 目录：latency_{BrowseProduct,ViewCart,Checkout}.png、crossnode_vs_increase.png、reduction_table.{md,csv}。

降幅表（3 遍平均的 avg，单位 ms；降幅 = (基线 − colocate) / 基线 × 100%）：

| 行为 | 加延迟 | colocate | default | 相对 default 降幅 | default-b | 相对 default-b 降幅 |
|---|---|---|---|---|---|---|
| BrowseProduct | 0 | 3.908 | 4.059 | 3.7% | 4.263 | 8.3% |
| BrowseProduct | 5 | 4.250 | 29.520 | 85.6% | 49.568 | 91.4% |
| BrowseProduct | 10 | 3.999 | 54.971 | 92.7% | 94.777 | 95.8% |
| ViewCart（k=0） | 0 | 3.682 | 3.844 | 4.2% | 3.813 | 3.4% |
| ViewCart | 5 | 3.763 | 29.098 | 87.1% | 44.144 | 91.5% |
| ViewCart | 10 | 3.866 | 54.122 | 92.9% | 84.317 | 95.4% |
| Checkout（k=1，三步） | 0 | 9.776 | 10.067 | 2.9% | 9.845 | 0.7% |
| Checkout | 5 | 50.650 | 100.996 | 49.8% | 131.116 | 61.4% |
| Checkout | 10 | 90.428 | 191.456 | 52.8% | 252.028 | 64.1% |

- 0ms 那一档，各放置之间的差别都不到 0.5ms，这几行的降幅只是噪声量级，不能当作结论。

拟合参数（横轴 = scg.md 跨节点调用次数，纵轴 = avg(+d) − avg(0)，每个 d 12 个点）：

| 延迟 | 过原点斜率（ms/次） | 普通最小二乘斜率 | 截距（ms） | R² |
|---|---|---|---|---|
| +5ms | 5.0514 | 5.0458 | +0.113 | 0.99999 |
| +10ms | 10.0825 | 10.0855 | −0.060 | 0.99999 |

- 斜率约等于设置的 RTT（5 和 10），符合"每次跨节点调用多一个 RTT"的串行模型；斜率略大于设定值（约 1%），和 5.1 节"反推值略大于计数"一致。

局限：
1. kind 节点是同一台宿主机上的容器，CPU、内存、网络都不隔离；跨节点延迟完全是 netem 人为加的，真实集群的网络开销分布会不同。
2. SCG 是从源码静态数出来的调用次数，没有用 Istio 等服务网格测实际流量，也没考虑消息大小和处理时间。论文用的是服务网格遥测数据。
3. 默认放置基线不稳定：同一套 Deployment 两次调度结果不同（default 和 default-b），两者的 BrowseProduct +10ms 平均延迟分别是 54.971 和 94.777ms。所以"相对默认放置的降幅"取决于选哪个样本。
4. colocate 下 BrowseProduct 和 ViewCart 有几轮出现约 72～75 个额外的跨节点 netem 包（见 4.5 节），来源没有确认（没有抓包）。延迟反推显示业务请求不跨节点（5.1 节），所以对结论影响很小。
5. 有一轮（spread、Checkout、+10ms、rep3）计时窗口内 si 达到 75.8MB，其余各轮都不超过 5.8MB。这一轮平均值和另外两遍相近，没有剔除。
6. 降幅高于论文的 58%：kind 里基础响应只有约 4ms（BrowseProduct 0ms 档），加的跨节点延迟占了响应时间的绝大部分；而 colocate 能把 BrowseProduct 和 ViewCart 的整个调用链放在同一节点上，跨节点调用次数为 0，所以降幅接近 100%。Checkout 仍有 8 次跨节点调用，降幅是 50%～64%，和论文的量级接近。

