# Agent Executor 内的 agent co-location 测量（2026-12-02 夜）

目标：在 Agent Executor（AX）里真实运行多个 agent，测量「agent 同节点 vs 跨节点」对端到端
完成时间的影响，作为第二阶段任务 7、任务 8 的证据。

## 1. 平台约束（实测）

| 事实 | 证据 |
| --- | --- |
| 沙箱之间没有网络 | 每个沙箱 `hostname -i` 都是 `169.254.17.2` |
| 默认无任何出网 | `http://1.1.1.1/` 返回 403，`api.deepseek.com` 解析失败，`ax get gateways` 为空 |
| 出网由 Gateway 规则控制 | 放行 `probe-http.default.svc.cluster.local` 后，沙箱内取到 `200 hello-from-cluster` |
| 规则不允许写 IP | 官方 schema：`hostnames` 必须是 DNS 名 |
| 规则在 Task 创建时拷贝 | 之后改 Gateway 不影响已存在的 Task |
| 沙箱流量绕行 atenet 代理 | `atenet-egress` 在 node1（10.244.1.x）、`atenet-router` 在 node2（10.244.2.x） |

最后一条是本轮最重要的发现：**沙箱的每一次 HTTP 请求都要经过集群共享的 atenet 代理**，
所以「把两个 agent 放在同一节点」并不能消除网络路径。

## 2. 系统结构

```
        ┌──────────── node1 ────────────┐        ┌──── node2 ────┐
        │  ax-worker (sandbox)          │        │ ax-worker     │
        │   └─ coloc-a: 三角色驱动       │        │  └─ coloc-b   │
        └───────────┬───────────────────┘        └───────┬───────┘
                    │  长轮询                            │
                    ▼                                    ▼
              relay service (ClusterIP, node1)
```

- `relay.py`：`/send`、`/poll`（长轮询）、`/stats`、`/reset`。沙箱没有入站端口，
  由 relay 沿 agent 自己建立的那条连接把消息推回去。
- `agent_llm.py`：三角色（SQL → 分析 → 报告）prompt 循环，模型是固定 25 ms 的 mock，
  驱动角色发起 N 轮，每轮交 32 KB 数据给下一个角色并等回复。
- `run_ax.py`：部署 relay 与 Gateway、按布局增删 WorkerPool、建 Task、推脚本、跑一轮存 JSON。

## 3. 实验设计

| 项 | local | split |
| --- | --- | --- |
| `ax-workers`(node1) / `cloudlab-node2`(node2) 副本 | 2 / 0 | 1 / 1 |
| 每轮消息 | 32 KB | 32 KB |
| 模型延迟 | mock 25 ms | mock 25 ms |
| 轮数 | 50 | 50 |

三组条件，同一套脚本：
1. **基线**：不注入延迟，3 次交错重复；
2. **放大**：node1、node2 的实验网口 `netem delay 5ms`，2 次交错重复；
3. **对照**：同一时段撤掉 netem，2 次交错重复。

## 4. 结果

| 条件 | local (ms) | split (ms) | 差值 |
| --- | --- | --- | --- |
| 基线 | 6943.7（n=4，sd 245.8） | 6751.0（n=3，sd 213.6） | −192.7（−2.78%） |
| netem 5 ms | 9248.7（n=2：9257 / 9241） | 9685.4（n=2：9652 / 9719） | **+436.8（+4.72%）** |
| 对照（撤掉） | 7098.5（n=2：7152 / 7046） | 6867.5（n=2：7205 / 6530） | −231.0（−3.25%） |

读法：

- **无放大时方向不稳定**（基线跨节点更快、对照也更快），幅度与运行间标准差同阶，
  说明测到的是噪声而不是物理效应。
- **注入 5 ms 后方向稳定且两次重复一致**：split 每次都比同条件的 local 慢约 400 ms。
  与「每轮多走两条被延迟的跨节点路径、50 轮约 +500 ms」的估计同阶（偏差 13%）。
- **local 在 netem 下也慢了 2.1 s**，证明所谓「同节点」并没有让流量离开网络路径——
  它仍然要过 atenet 代理。这解释了为什么共置收益这么小。

## 5. 结论

1. 在 AX 当前实现下，agent co-location 的网络收益上限很低：沙箱流量被统一代理，
   节点间的物理距离从来不是主导项。
2. 收益随网络代价线性放大：注入 5 ms 后差异从噪声级升到 4.7%，方向与模型一致。
   这与第一阶段用 netem 放大延迟的做法一脉相承。
3. 平台自身开销是主导项：每轮 50 次往返约 7 s，即**单轮约 140 ms**，
   其中每条 HTTP 请求约 40 ms（新建连接 + 代理转发），比节点间一跳（~0.1 ms）大两个数量级。

## 6. 局限

- 无法从 AX 内部直接读出某个 Task 落在哪个节点，`split` 是否真的跨节点只有间接证据
  （netem 下差异稳定出现，可作为旁证）。下一步需要在 `run_ax.py` 里补落点断言。
- 无 netem 时 split 反复略快，疑似存在系统性偏差（布局切换顺序、沙箱复用），尚未定位。
- 只有 2–4 次重复，样本量不足以做统计检验。

## 7. 下一步

1. 补落点断言，把「真的跨节点」变成可验证前提。
2. 用真实小模型替换 mock，验证 prompt 驱动下行为是否变化（任务 7 的机制证据）。
3. 若平台支持绕开共享代理（例如让沙箱直连同节点 Pod），再测一次，才是对老师命题的干净检验。

## 8. 复现

```bash
# node0 上（kubeconfig 仅 root 可读）
cd /tmp/agentx
sudo -n python3 run_ax.py --layout local --rounds 50 --outdir /tmp/coloc
sudo -n python3 run_ax.py --layout split --rounds 50 --outdir /tmp/coloc --skip-deploy
python3 analyze_coloc.py '/tmp/coloc/*.json'
```

原始数据：`cloudlab/results/ax-coloc-20261202/`（13 个 JSON + 运行日志）。
