# 业务模块与运行边界

## 功能模块

| 模块 | 业务模块 | 功能 | 核心代码 | 单元测试 |
|---|---|---|---|---|
| M1 | glaze_notation | 解析请求、约束与可检索词 | `src/glazebench/glaze_notation/interpretation.py` | `tests/test_glaze_notation.py` |
| M2 | kiln_readings | 按发布时钟选择当前版本 | `src/glazebench/kiln_readings/selection.py` | `tests/test_kiln_readings.py` |
| M3 | pigment_channels | 编制候选与来源证据 | `src/glazebench/pigment_channels/ranking_signals.py` | `tests/test_pigment_channels.py` |
| M4 | firing_match | 过滤不符合执行约束的记录 | `src/glazebench/firing_match/restrictions.py` | `tests/test_firing_match.py` |
| M5 | glaze_order | 择优与明确降级 | `src/glazebench/glaze_order/ordering.py` | `tests/test_glaze_order.py` |
| M6 | tile_trial | 产出操作回执并汇总 | `src/glazebench/tile_trial/outcome.py` | `tests/test_tile_trial.py` |
| M7 | pre_kiln | 开窑前替釉建议清单与格位分配、补试路由 | `src/glazebench/pre_kiln/service.py` | `tests/test_pre_kiln.py` |

## 退化边界

| 边界 | 输入 | 风险 | 处理 | 代码位置 | 测试 |
|---|---|---|---|---|---|
| TRAP-45 | 组合字符、全角符号与 Emoji 混排 | 重写前后无法定位原文 | 保留原文 Unicode 区间 | `src/glazebench/glaze_notation/service.py` | `tests/test_glaze_notation.py::TestRequest::test_unicode_offsets` |
| TRAP-42 | 未来记录已到达但还未生效 | 提前参与结果 | 在读视图和候选来源按事件时间裁剪 | `src/glazebench/kiln_readings/selection.py` | `tests/test_kiln_readings.py::TestEdition::test_future_record_is_absent_at_query_time` |
| TRAP-26 | 旧游标与新游标竞争发布 | 覆盖当班变更 | 事务内对比游标并拒绝旧写入 | `src/glazebench/kiln_readings/service.py` | `tests/test_kiln_readings.py::TestEdition::test_stale_publication_is_rejected` |
| TRAP-54 | 规则或档案切换后复用旧检索结果 | 用旧来源生成新回执 | 当前来源摘要与可见列表共同标识，发布和回滚重算 | `src/glazebench/kiln_readings/selection.py` | `tests/test_kiln_readings.py::TestEdition::test_version_replay_restores_old_index` |
| TRAP-43 | 召回源空集 | 除零或误发一个兜底条目 | 明确零覆盖与空召回 | `src/glazebench/pigment_channels/service.py` | `tests/test_pigment_channels.py::TestCandidate::test_empty_corpus_remains_defined` |
| TRAP-23 | 临时限制结束时刻 | 相邻窗口被重复禁用 | 使用半开窗口 | `src/glazebench/firing_match/contracts.py` | `tests/test_firing_match.py::TestGate::test_half_open_control_window` |
| TRAP-19 | 全局和单记录限制同时命中 | 规则顺序改变处理结果 | 统一按阶段过滤并对结果归因 | `src/glazebench/firing_match/service.py` | `tests/test_firing_match.py::TestGate::test_overlapping_rules_are_order_independent` |
| TRAP-53 | 长短和空查询混合批请求 | 候选统计相互影响 | 独立计算候选和排序证据 | `src/glazebench/tile_trial/service.py` | `tests/test_tile_trial.py::TestWorkflow::test_online_and_separate_batch_agree` |
| PK-1 | 实验釉占满当班格位 | 有合格匹配的单子被误退回人工 | claim 格位先于 reserve 落座并受配额保护；清单状态只由合格 claim 决定 | `src/glazebench/pre_kiln/allocation.py` | `tests/test_pre_kiln.py::TestAllocationInvariant::test_experiments_cannot_fill_slots_ahead_of_qualified_claim` |
| PK-2 | 召回预算截断候选 | 截断后只看到实验釉 | 规划层追踪预算前完整融合池并上报 `truncated`，分配仍保护合格 claim | `src/glazebench/pigment_channels/service.py`、`src/glazebench/pre_kiln/service.py` | `tests/test_pre_kiln.py::TestTruncationAtEngineEntry::test_small_recall_budget_does_not_force_manual_with_qualified_match` |
| PK-3 | 胎土/釉面/气氛不符、试片过期、缺凭据 | 不合格釉被领走 | 逐项硬复核并归因，claim  lane 只收全部通过者 | `src/glazebench/pre_kiln/eligibility.py` | `tests/test_pre_kiln.py::TestShiftListOnDedicatedFixture` |
| PK-4 | 需换胎的试片被派去原胎补烧 | 补烧胎土错误、浪费一窑 | 路由到目标胎新制试片，显式禁止复用原试片/原胎 | `src/glazebench/pre_kiln/eligibility.py` | `tests/test_pre_kiln.py::TestShiftListOnDedicatedFixture::test_body_change_tile_is_never_rerouted_to_original_body` |
| PK-5 | 缺样片档案的实验釉 | 无卡可核却派补烧 | 进入 `pending_archive`，`assignable=false`，留待补档 | `src/glazebench/pre_kiln/eligibility.py` | `tests/test_pre_kiln.py::TestShiftListOnDedicatedFixture::test_missing_sample_archive_waits_for_archiving` |

运营员可使用 inspect 查看切换前后的诊断。人工处理、禁售和权限缺失由服务使用同一套查询链路产生。
