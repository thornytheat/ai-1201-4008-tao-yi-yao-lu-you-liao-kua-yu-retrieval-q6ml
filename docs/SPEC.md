# 业务接口与发布契约

`POST /substitute` 接收对象。`text` 为查询内容，`context` 包含业务参数，`limit` 限制返回条数。
`session` 与正整数 `turn` 必须一起出现。只有运营角色可以显式回放 `at`。时间为 UTC Unix 秒，区间左闭右开。
请求中的角色字段不参与授权。HTTP 角色由凭证分配，CLI 的 `--role` 由已获本地数据库访问权限的操作员传入。

`GET /healthz` 返回健康状态和当前发布游标。`GET /routes` 列出所有路由。
`POST /substitute/batch` 接收最多 30 个无会话请求，返回逐条结果与汇总。
`POST /substitute/inspect` 返回查询归一、来源、许可过滤、召回和排序的统计，需要运营角色。

`POST /substitute/pre-kiln` 与 `/substitute` 接收同一个请求对象，复用同一套查询归一、版本选择、许可过滤与召回链路，返回**开窑前替釉建议清单**。`/substitute` 的回执同时携带 `pre_kiln` 段，内容与该端点一致。任何已认证读取角色均可调用清单端点；请求角色字段不参与授权。

清单文档关键字段：

- `status`：存在至少一个通过全部领用硬规则的合格匹配时为 `pre-kiln-ready`，否则 `manual-review`（与 `/substitute` 的人工边界一致）。
- `slots`：当班可核验的格位，按分配顺序排列。每格有 `lane`（`claim` 可领替釉 / `reserve` 实验预留）、`role`（`primary`、`backup`、`experimental-reserve` 等）、卡片证据与该卡的 `claim` 复核结果；预留格另带 `retest` 补试路由。
- `claimable` / `rejected`：全部候选的逐项领用复核，`reasons` 使用稳定码：`atmosphere-mismatch`（气氛不符）、`clay-mismatch`（胎土不符）、`finish-mismatch`（釉面不符）、`trial-expired`（试片过期）、`missing-credentials`（缺凭据）、`sample-archive-incomplete`（缺样片档案）、`range-insufficient`。
- `retest_suggestions`：实验釉的补试派工。需换胎（委托胎土不在卡片 `clay_bodies` 内）时 `kind=retest-on-target-body`，在目标胎上新制试片，`reuse_existing_tile=false` 且 `forbidden` 含 `refire-existing-tile-on-original-body`；胎土匹配时 `kind=retest-on-matching-body`，同胎补烧一次。
- `pending_archive`：样片档案字段（`tile_ref`、`lot`、`clay_bodies`、`finish`、`trial_at`）不全的卡片，`kind=pending-archive`、`assignable=false`，留待补档，不派补烧、不占格。
- `allocation`：格位分配证据（`capacity`、`claim_seats`、`reserve_seats`、`protected_claim_seats`、`qualified_match_protected`、`quota_claims_before_reserves`、`ordering`）。分配策略为 claim 优先保护：先按 `config.pre_kiln.claim_quota`（默认 2：首位 + 多给一份备份）落座合格可领釉，再用 `reserve_quota`（默认 1：最贴近目标、只差复烧一次的实验釉）留格，剩余容量按 claim 再 experiment 补足。实验釉永远不能挤掉合格 claim 格；因此即使召回预算截断候选（`retrieval.truncated=true`），只要完整候选池中存在合格匹配，清单即为 `pre-kiln-ready`，不会因实验釉占满而退回人工。
- `retrieval`：召回预算与截断证据（`budget`、`total`、`returned`、`truncated`、`entry_returned`）。清单规划层使用召回融合排序后的完整候选池做 lane 判定，预算切片只影响在线决策回执的 `offers` 与证据计数。

`config.pre_kiln` 可配置 `slot_capacity`（1–20，默认 3）、`claim_quota`（0–20，默认 2）、`reserve_quota`（0–20，默认 1）、`max_trial_age`（默认 2592000 秒）与 `credential_policy`（`evidence` 默认：显式凭据标记或 `checks>0` 且有 `quality` 的检验凭据包；`strict`：只认显式凭据；`off`：不校验）。CLI 对应命令为 `python -m glazebench.cli prekiln FILE`（别名 `pre-kiln`），`cli demo` 的输出额外包含 `pre_kiln` 演示段；端到端样例档案为 `sample_data/prekiln_specs.json`。

## 发布与回滚

`POST /publications` 需要 `expected_cursor`、`effective` 和 `patch`。
`records` 用于全量档案，`changes` 接收包含 `action`、`id`、`at` 的记录级事件。`upsert` 另带 `record`。
档案记录需要 `id`、`label`，可带 `begin`、`until`、`updated`、`text`、`tags`、`roles` 与 `meta`。
发布游标单调递增。SQLite 事务并发比较当前游标。冲突返回 409，运营员可查看 `GET /versions` 后重提。
回滚请求提供 `expected_cursor`、`generation`、`effective`。回滚产生新游标，保留中间发布历史。
回执包含游标、来源摘要、原因码、匹配证据和实际业务行动。需要转人工时 `status` 为 `manual-review`。

## 身份与部署

`OPERATOR_KEY` 提供运营密钥。`READER_KEYS` 为 JSON 对象，键是读取密钥，值形如 `{"id":"reader-01","roles":["membership"]}`。
`--sample` 会加载演示角色和固定时钟，供本机操作。服务接收最大 512 KB 的请求体。持久化文件启用 SQLite WAL。
具体的档案字段、查询、变更与业务状态可以查看本工程自带的数据文件。
