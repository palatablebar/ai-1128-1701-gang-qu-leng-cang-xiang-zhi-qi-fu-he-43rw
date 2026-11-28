# 港区冷藏箱滞期复核

码头结算员用这套服务处理待决单据。保留复核时段，保护已进入申诉期的箱票。模型采用Huber 稳健回归，预估「滞留小时」，派工阶段执行「海关待放单必须具备双签复核员」。申诉期冻结箱票留置复核，原单号与版本保留在台账中。

## 从样例单据走一遍

```sh
docker compose up -d --build --wait
docker compose exec -T app python -m berthclock.cli plan --summary
docker compose exec -T app pytest -q
```

运行 `docker compose exec -T app python -m berthclock.cli --help` 查看业务命令。按下方接口回读待办、预览和签发。

滞期差异复核底稿（`variance` / `variance-publish` 命令）对当前票的码头账单逐票裁决：回验支持不足或误差带过宽时不按点估计核减，只转补证；证据充分时按留出窗保守上沿核减，核减小时与证据依据同版落签。迟到账单样本隔离到下一班，不混入本次训练与回验。

## 接口

| 路径 | 结果 |
| --- | --- |
| `GET /healthz` | 进程状态、可见单据和登记版本 |
| `GET /api/inbox` | 来源摘要、冲突隔离行和迟到排除统计 |
| `POST /api/inbox/check` | 校验外部 CSV 文本，返回可接受和隔离数量 |
| `GET /api/plan?budget=0` | 零额度演练，留置保留，合规单转候补 |
| `GET /api/tickets/{key}` | 业务读数、点时版本、模型估值和退回原因 |
| `GET /api/model/backcheck` | 留出窗与历史中位数或正例率基线对照 |
| `GET /api/plan.csv` | 导出全量去向 |
| `POST /api/releases` | 提交 `budget`、`document`、`expected_version`、`operator` 签发 |
| `GET /api/releases/{version}` | 固定版本的完整计划 |
| `GET /api/variance` | 滞期差异复核底稿：逐票核减/维持/补证结论与同版证据依据 |
| `GET /api/variance.csv` | 导出含隔离行的差异复核底稿 |
| `POST /api/variance/releases` | 提交 `document`、`expected_version`、`operator` 签发底稿 |
| `GET /api/variance/releases/{version}` | 固定版本的已签底稿，保留原始账单 SHA-256 |

[数据与模型约定](docs/SPEC.md) · [模块与边界](docs/DEPTH.md) · [运行和签发](docs/OPERATIONS.md) · [样例数据](sample_data/README.md)。
