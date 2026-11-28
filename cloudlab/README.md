# CloudLab Task 4–6

组员接手入口：[HANDOFF.md](docs/HANDOFF.md)；可复制的交接消息：[HANDOFF_MESSAGE.md](docs/HANDOFF_MESSAGE.md)。接手现有环境先做文档中的只读检查，下列从零部署命令不是默认接手步骤。

本目录独立于原 kind 实验；不覆盖根 results/、figures/、placements/ 或 microservices-demo。实际进度见 [progress.md](docs/progress.md)，测量与局限见 [experiment-report.md](docs/experiment-report.md)。

## 安全边界

**公网 IP、管理接口 eno1 的地址、DHCP 和默认路由禁止修改。** Kubernetes API/节点通信使用实验 LAN；SSH 仅用于管理登录。脚本拒绝公网 NODE*_IP，并复核原网卡地址/默认路由快照。不要运行旧 kind 的 netem clear 或任何 kubeadm reset。

新节点可重复部署；遇到未经本脚本管理的现有运行时/集群会停下，不接管。网络规则变更、netem、清理与完整 108 轮需按原任务取得明确确认；当前会话已批准 Kubernetes 私网规则和最多 12 轮内网 netem 短测，未批准完整 108 轮。

## 从零部署

本机需要 Bash、Python 3.10+、OpenSSH、curl；Python 依赖见 requirements.txt。可以使用单独 venv 安装，不必更改旧 analysis/.venv。远端自动安装阶段支持 Ubuntu 22.04/24.04 和 Debian 12，必须 cgroup v2、NTP 已同步、三台节点直接处于同一实验 LAN，sudo -n 可用；不支持的环境会明确停止。

```bash
python3 -m venv cloudlab/.state/venv
cloudlab/.state/venv/bin/pip install -r cloudlab/requirements.txt
export PATH="$PWD/cloudlab/.state/venv/bin:$PATH"
cp cloudlab/config/nodes.example.env cloudlab/config/nodes.env
# 编辑实际 SSH 目标/端口、实验网 IP、SSH_KEY、当前页面的 EXPIRES_AT。
# nodes.env 是可信 Bash 文件，禁止 source 不可信来源。
ssh-add ~/.ssh/id_ed25519_cloudlab
```

节点 SSH 地址必须来自 CloudLab List View/Manifest；不要根据实验名猜测。第一次连接应核对主机身份并登记 known_hosts；之后部署脚本始终使用 StrictHostKeyChecking=yes，拒绝静默替换主机密钥。普通 SSH 配置有权限错误时可设置 SSH_CONFIG=/dev/null；ProxyJump 则放在自己合法的 SSH 配置中。

```bash
cloudlab/scripts/00-check-nodes.sh
# 检查 results/check-* 的 OS/CPU/内存/磁盘/网卡/路由/shell/时间/端口/防火墙/ping。
# 明确批准 Kubernetes 私有 Pod/Service 路由及 iptables 后，在私有 nodes.env 设置：
# K8S_NETWORK_APPROVED=yes
cloudlab/scripts/deploy-cluster.sh
```

一键入口依次执行 00–06。也可以单独运行：

```bash
cloudlab/scripts/01-prepare-nodes.sh
cloudlab/scripts/02-install-k8s.sh
cloudlab/scripts/03-init-control-plane.sh
cloudlab/scripts/04-join-workers.sh
cloudlab/scripts/05-install-cni.sh
cloudlab/scripts/06-verify-cluster.sh
```

可通过 `CLOUDLAB_CONFIG=/absolute/nodes.env` 或 cluster 脚本的 `--config` 指定配置。没有节点信息时会在联网/修改之前报错。日志与清单写入随机后缀的独立结果目录，不覆盖历史。建议用 `tee` 保存控制台，成功目录带 SUCCESS；缺少 SUCCESS 的目录不能当作成功运行。

版本固定：Kubernetes 1.37.1 / containerd.io 2.2.x（实测 2.2.6，安装后记录并 hold）/ Flannel v0.28.10 host-gw。必须以预检与 apt 可用版本为准；不自动降级或跨 minor 升级。版本选择与官方依据见 architecture.md 和 experiment-report.md。

Flannel 清单始终来自同一固定版本官方 HTTPS URL；本机下载失败时通过 node0 重试，来源和 SHA256 写入该次结果目录的 `flannel-source.json`。重新分配 CloudLab 节点后，先保留旧配置和网络基线，再建立新实验的基线；旧策略验证标记不能用于新集群。

## Online Boutique

```bash
python3 cloudlab/online-boutique/experiment.py generate
python3 cloudlab/online-boutique/experiment.py render --placement colocate > /tmp/boutique-cloudlab.yaml
python3 cloudlab/online-boutique/experiment.py capacity --placement colocate
python3 cloudlab/online-boutique/experiment.py deploy --placement colocate
python3 cloudlab/online-boutique/experiment.py verify --placement colocate
python3 cloudlab/online-boutique/experiment.py smoke --placement colocate
# 独立验证两个固定对照，最后恢复colocate；仅HTTP冒烟，无计时负载：
python3 cloudlab/online-boutique/verify-controls.py
```

smoke 为每种行为 1 用户、5 秒预热、20 秒采样，顺序执行，结束停止 Locust。支持 colocate/default/default-b/spread。`scheduler-default` 会把调度限制在两个 worker，保存真实默认调度位置；它与手工固定数据分开。Locust 若未与 frontend 同节点则拒绝用于比较的采样。

恢复环境时使用 `experiment.py smoke --placement colocate --purpose health-check`，采样保留完整记录，但 `analyze.py` 自动收集时会排除这些健康检查。本次2026-11-28恢复短测与11月24日pilot分别归档，不作为性能对照或基线。

单个标准运行（5 用户、60 秒预热、300 秒窗口，0ms）：

```bash
python3 cloudlab/online-boutique/experiment.py run --placement colocate --class BrowseProductUser
```

部署命令会重设该专属 namespace 的放置；先 verify 再 run。采集 requests/failures/stats/raw、源码/镜像身份、实际放置、前后物理节点资源和跨节点 RPC 数。P95 使用主请求前 N 个原始样本；Checkout 使用 Checkout:total，不使用含重复统计的 Aggregated。

```bash
python3 cloudlab/online-boutique/netem.py plan --delay 5
# 审查输出目录中的目标、apply/restore 脚本并取得批准，再设置 NETWORK_CHANGE_APPROVED=yes。
python3 cloudlab/online-boutique/netem.py run --delay 5 -- \
  python3 cloudlab/online-boutique/experiment.py smoke --placement colocate --delay 5
```

netem 只操作两个 worker 的独立实验网接口，对其他 worker PodCIDR 加 RTT/2；0ms 不安装规则。拒绝默认路由/公网地址接口、非 host-gw、未知 qdisc。先测无 netem ping，再测加延迟 ping，要求同节点增量约0、跨节点约目标 RTT（误差≤1ms）；失败立即清理，不采样。trap/finally 恢复本工具拥有的队列，远端 systemd timer 15分钟兜底；单次命令须短于15分钟。不得将本工具用于任意长期命令。计划会替换默认 mq/fq_codel，并恢复系统默认 mq，定制队列需另行审查。

本会话批准的 `run-pilot.py` 精确执行12轮新短测；不要在其他实验上未经确认重跑。完整批量必须先生成、审查计划：

```bash
python3 cloudlab/online-boutique/batch.py plan
# 108轮，预计约15.4小时，另需30分钟到期余量；用户批准具体计划后才执行：
python3 cloudlab/online-boutique/batch.py run --plan /absolute/plan.json --approval APPROVED_SHA256
```

批量固定 4×3×3×3，随机种子和顺序入档。执行时检查到期余量、审批摘要、netem 批准、实际放置和失败数；任何失败立即停止，不自动重试。必须先更新 EXPIRES_AT 为当前页面的真实时间，不延长或重建 CloudLab 实验。

```bash
MPLCONFIGDIR="$PWD/cloudlab/.state/matplotlib" python3 cloudlab/online-boutique/analyze.py
# 从已提交的CloudLab汇总重画，无需远端或本地raw目录：
python3 cloudlab/online-boutique/analyze.py --summary cloudlab/evidence/2026-11-24-pilot/summary-all.csv
```

仅分析带 VALIDATED 的真实 CloudLab run；可用原 analysis/.venv 中的 Python 运行。每次生成独立 analysis-* 目录，包含三个延迟图、存在配对延迟数据时的 RPC 增量散点图、summary CSV 与 kind 对比表。缺少数据的单元不填零，不构造虚假置信区间；短测不能当作108轮复现。

## Agent Executor

项目已由用户确认是 google/ax。使用官方 AX v0.4.0-rc.1、匹配 Substrate v1.0.0，详见 [agent-executor/README.md](agent-executor/README.md)。务必在性能采样完成后部署，避免镜像下载/建库影响样本。

```bash
cloudlab/agent-executor/deploy-agent.sh
```

该入口依次下载校验 CLI/Go、测试并构建适配器、验证 NetworkPolicy、准备 Retain local PV、部署并验证。镜像与工具 SHA256 在 versions.json；凭据只在远端 Kubernetes Secret 中，不写入 Git。所有服务为内部访问，验证任务不调用收费模型。

在 node0 管理（不必导出 kubeconfig）：

```bash
sudo kubectl --kubeconfig=/etc/kubernetes/admin.conf get nodes -o wide
sudo kubectl --kubeconfig=/etc/kubernetes/admin.conf get pods -A
sudo kubectl --kubeconfig=/etc/kubernetes/admin.conf cluster-info
```

frontend 的本机访问：先 SSH 到 node0，在远端运行 `sudo kubectl --kubeconfig=/etc/kubernetes/admin.conf -n boutique-cloudlab port-forward --address=127.0.0.1 svc/frontend 8080:80`，另开 SSH `-L 8080:127.0.0.1:8080` 隧道后访问本机 localhost:8080。不开放公网端口。

## 本地验证与数据

```bash
python3 -m unittest discover -s cloudlab/tests -v
python3 -m compileall -q cloudlab/scripts cloudlab/online-boutique cloudlab/agent-executor/deploy.py
bash -n cloudlab/scripts/deploy-cluster.sh
```

`cloudlab/config/nodes.env`、`.state/`、原始远端日志与结果被忽略；可提交汇总证据/文档/脚本。不要 git add -f 凭据、kubeconfig 或 token。所有旧 kind 功能/历史数据未修改；不自动 push。失败恢复见 [troubleshooting.md](docs/troubleshooting.md)。

答辩展示图：`cloudlab/evidence/2026-11-24-presentation/` 提供中文PNG、矢量PDF和对照数据。重绘仅读取归档CSV，无需连接服务器或运行负载：

```bash
python3 cloudlab/online-boutique/plot-defense.py
```
