# 签发和排查

1. `GET /api/inbox` 确认隔离原因，`GET /api/model/backcheck` 检查历史表现。
2. `GET /api/plan` 获取待签发计划。在候补和留置中抽查单据去向，核对 `opening = used + remaining + reserved`。
3. 按预览内容原样提交 `budget` 和 `document`，把读到的登记 `version` 填入 `expected_version`。`operator` 填当班签发人。重新提交同一份计划返回原版本和 `replay=true`，使用旧台账请求签发另一份计划返回 409。
4. `GET /api/releases/版本号` 读取实际落库结果。生成 CSV 可用 `docker compose exec -T app python -m berthclock.cli plan --export /tmp/plan.csv`。导出包含签发范围外的候补和留置行。
5. `docker compose down` 停止服务。卷 `register` 保留签发版本，本地服务监听环回地址，适合演练和评测。

## 滞期差异复核底稿（M9）

1. `GET /api/variance` 读取底稿预览：逐票 `核减` / `维持` / `补证后复核` 结论、核减小时与同一版证据依据、`bill_intake` 隔离与拒收统计，以及用于签发的 `document` 摘要和当前 `version`。
2. 抽查核减票：核减小时必须等于账单小时减保守上沿，且 `evidence_grade=strong`；补证票核减小时必须为 0，并核对 `supplement_priority` 的排序。`GET /api/variance.csv` 导出含隔离行的全量底稿。
3. 按预览原样提交 `document`，把读到的 `version` 填入 `expected_version`，`operator` 填当班复核员：`POST /api/variance/releases`。同稿重发返回原版本和 `replay=true`；摘要不符返回 409 `worksheet_changed`，台账版本过期返回 409 `register_changed`。
4. `GET /api/variance/releases/版本号` 逐票追查已签底稿，登记行保留原始账单文件的 SHA-256；`GET /api/variance/releases` 查看差异底稿独立版本序列（与调度台账版本互不影响）。
5. CLI 等价命令：`python -m berthclock.cli variance --summary`、`variance --export /tmp/variance.csv`、`variance-publish --expect 版本 --document 摘要 --operator 签发人`、`variance-history`、`variance-release 版本`。
