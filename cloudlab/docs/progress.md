# 进度（2026-11-24，持续更新）

| 任务 | 状态 | 已完成内容 | 验证证据 | 待解决问题 |
|---|---|---|---|---|
| Task 4 | 已部署并验证 | kubeadm + containerd + Flannel，1控制面+2worker，私网通信，自动脚本00–06 | results/verify-20261124T072221Z-t7fju3yt/SUCCESS；三节点Ready；Pod DNS/ping/HTTP双向通过 | 完整一键重跑通过；公网地址/默认路由快照一致；单控制面非HA |
| Task 5 | 迁移与pilot验证完成 | 四种布局均实际核验；15轮短测/278主样本，全部零失败；0/5/10ms校准、四图与kind对比 | evidence/2026-11-24-pilot/；results/pilot-12-20261124T074008Z-adf4exta/SUCCESS；fixed-controls-*/SUCCESS | 用户已明确不跑长测；部分单元未测量；以现有pilot和部署证据完成答辩材料 |
| Task 6 | 已部署并验证 | AX RC+Substrate1.0.0；两个物理worker；两任务分别执行并挂起；HTTP/存储/日志通过 | evidence/2026-11-24-ax/；results/ax-verify-20261124T080924Z-48su6rdk/SUCCESS | 未接LLM/Task7；未验证同一任务迁移；单节点持久化非HA，RC版本限制 |

原 kind 脚本、108轮历史CSV和图表、microservices-demo本地内容均保留；没有push。

最终状态：Kubernetes/业务/AX健康；Locust无用户；4条运行时验证任务均Suspended。没有删除实验/节点/PVC，未运行完整108轮，未push。用户已明确不再安排长测。
