# Agent Executor 内的 agent co-location 初步测量（2026-12-02 夜）

本轮目标：在 Agent Executor（AX）内部真实运行多个 agent，测量「agent 同节点 vs 跨节点」
对端到端完成时间的影响，作为第二阶段任务 7、任务 8 的证据。

## 1. 平台约束（实测）

| 事实 | 证据 |
| --- | --- |
| 沙箱之间没有网络 | 每个沙箱 `hostname -i` 都是 `169.254.17.2`，出网只经 `169.254.17.1` |
| 默认无任何出网 | `http://1.1.1.1/` 返回 403，`api.deepseek.com` 域名解析失败，`ax get gateways` 为空 |
| 出网由 Gateway 规则控制 | 为 `probe-http.default.svc.cluster.local` 建 http 规则后，沙箱内取到 `200 hello-from-cluster` |
| 规则不允许写 IP | 官方 schema：`hostnames` 必须是 DNS 名，`*` 只能替代最左 label |
| 规则在 Task 创建时拷贝 | 之后修改 Gateway 不影响已存在的 Task |

因此 agent 之间不能直接建连，必须经过一个集群内服务。

## 2. 系统结构

```
        ┌──────────── node1 ────────────┐        ┌──── node2 ────┐
        │  ax-worker (sandbox)          │        │ ax-worker     │
        │   └─ coloc-a: 三角色驱动       │        │  └─ coloc-b   │
        └───────────┬───────────────────┘        └───────┬───────┘
                    │  HTTP 长轮询                        │
                    ▼                                     ▼
              relay service (ClusterIP, node1)  ←─ 同样的长轮询
```

- `relay.py`：`/send`、`/poll`（长轮询，HTTP/1.1 保活）、`/stats`、`/reset`。沙箱没有入站端口，
  所以由 relay 把消息沿着 agent 自己建立的那条连接推回去。
- `agent_llm.py`：三角色（SQL → 分析 → 报告）的 prompt 循环；模型是速率固定的 mock（25 ms），
  驱动角色 `--start` 发起 N 轮，每轮把 32 KB 数据交给下一个角色并等回复。
- `run_ax.py`：部署 relay 与 Gateway、按布局增删 WorkerPool、生成 Task、推送脚本、跑一轮并存 JSON。
- `measure.sh`：1 次预热 + 3 轮 × 2 布局。

## 3. 实验设计

| 项 | 同节点（local） | 跨节点（split） |
| --- | --- | --- |
| `ax-workers`（node1） | 2 副本 | 1 副本 |
| `cloudlab-node2`（node2） | 0 副本 | 1 副本 |
| 轮数 | 50 | 50 |
| 每轮消息 | 32 KB | 32 KB |
| 模型延迟 | mock 25 ms | mock 25 ms |
| 重复 | 3 次（交错执行） | 3 次 |

## 4. 结果

| 布局 | n | 均值 (ms) | 标准差 | 各次 |
| --- | --- | --- | --- | --- |
| local | 4 | 6943.7 | 245.8 | 6792 / 6698 / 7241 / 7043 |
| split | 3 | 6751.0 | 213.6 | 6965 / 6750 / 6538 |

差值 **−192.7 ms（−2.78%）**，即「跨节点更快」——这在物理上不成立，说明差异来自运行间波动。

## 5. 为什么不显著（量级分析）

- 每轮 50 次往返约 6.9 s ⇒ **单轮 ~139 ms**，其中绝大部分是沙箱网络栈 + relay 的固定开销。
- 跨节点一跳的物理代价约 **0.1 ms**（第一阶段在 Pod 层测得 TCP 握手 p50 0.281 ms → 0.379 ms）。
- 因此本轮实验的期望信号约为每轮 0.2 ms（50 轮共 10 ms，占 0.14%），
  而运行间标准差是 200+ ms（3%）。**信噪比差两个数量级**，该设计无法分辨。

此外，两布局的复本数不同（4 vs 3），且首跑是冷启动，均值本身不可直接比。

## 6. 结论

1. 在 AX 里「把 agent 放到同一节点」目前测不出收益，原因是**平台每跳开销（~70 ms 量级）
   比节点间物理差异（~0.1 ms）大两个数量级**，而不是因为 co-location 无效。
2. 要得到可用的结论，必须先放大量级（与第一阶段用 netem 注入延迟的方法一致），
   或者把测量对象从「端到端完成时间」换成「单跳消息延迟」。
3. 本轮同时确认了三件可复用的能力：沙箱经 Gateway 访问集群内服务、沙箱间经 relay 双向通信、
   三角色 prompt 循环在真实沙箱中运行。

## 7. 下一步（2026-12-03 新实验）

1. 在 node1/node2 的实验网口注入 5 ms netem，重跑两布局——预期 split 每轮 +10 ms（+7%），
   足以覆盖噪声。
2. 在 `run_ax.py` 中记录 Task 实际落点，断言 split 布局确实跨节点。
3. 轮数从 50 提到 200，重复 3 次，交错执行。
4. 把 mock 换成真实小模型（本地部署的 Qwen），验证 prompt 驱动下的行为差异。

## 8. 复现

```bash
# 节点上（node0，需 root：kubeconfig 仅 root 可读）
cd /tmp/agentx
sudo -n python3 run_ax.py --layout local --rounds 50 --outdir /tmp/coloc
sudo -n python3 run_ax.py --layout split --rounds 50 --outdir /tmp/coloc --skip-deploy
python3 analyze_coloc.py '/tmp/coloc/*.json'
```

原始数据：`cloudlab/results/ax-coloc-20261202/`（9 个 JSON + 运行日志）。
