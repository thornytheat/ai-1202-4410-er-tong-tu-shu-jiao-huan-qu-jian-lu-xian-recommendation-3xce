# 儿童图书交换取件路线推荐的数据处理

- 领域 AI/ML / 搜索与推荐

## 功能模块

| 模块 | 操作 | 对外入口 | 核心文件 | 测试 |
|---|---|---|---|---|
| M1 词典与上下文 | 输入“童书接力”，查找当前有效叫法“童书交换”并保留位置。 | lexicon | `src/bookrelay/exchange_intent/contracts.py` `src/bookrelay/exchange_intent/phrases.py` `src/bookrelay/exchange_intent/service.py` | `tests/test_exchange_intent.py` |
| M2 目录增量与签发 | 换书站值班员隔离坏行，签发或恢复街区童书交换取件凭单相关名册。 | stage、publish、restore | `src/bookrelay/relay_stops/contracts.py` `src/bookrelay/relay_stops/changes.py` `src/bookrelay/relay_stops/service.py` | `tests/test_relay_stops.py` |
| M3 准入和限制 | 站点闭站和童书包批量可达性过滤。窗口与限制版本按请求时刻读取。 | restrictions | `src/bookrelay/route_access/contracts.py` `src/bookrelay/route_access/eligibility.py` `src/bookrelay/route_access/service.py` | `tests/test_route_access.py` |
| M4 候选发现 | 在可见条目上构建倒排表，结合当前业务的第二个候选来源。 | relay | `src/bookrelay/walking_recall/contracts.py` `src/bookrelay/walking_recall/matching.py` `src/bookrelay/walking_recall/service.py` | `tests/test_walking_recall.py` |
| M5 特征兼容 | 按采样和到达双时点读取路段秒数，并提供明确的目录兜底。 | observations | `src/bookrelay/travel_bridge/contracts.py` `src/bookrelay/travel_bridge/history.py` `src/bookrelay/travel_bridge/service.py` | `tests/test_travel_bridge.py` |
| M6 业务裁决 | 按照目录、匹配证据和实测信号编排有路段观测或可解释兜底的取件路线。 | relay | `src/bookrelay/handoff_sorting/contracts.py` `src/bookrelay/handoff_sorting/selection.py` `src/bookrelay/handoff_sorting/service.py` | `tests/test_handoff_sorting.py` |
| M7 签发和回读 | 生成有路段观测或可解释兜底的取件路线的可追溯摘要，根据实时生效版本校验反馈与回读。 | receipt、feedback | `src/bookrelay/pickup_pass/contracts.py` `src/bookrelay/pickup_pass/audit.py` `src/bookrelay/pickup_pass/service.py` | `tests/test_pickup_pass.py` |
| M8 更正裁决 | 站点更正路段读数，按原单冻结约定与仍可核实的路段记录逐单裁决停用/照走，回读与路线确认共用结论。 | corrections、receipt、passes、confirm | `src/bookrelay/pass_review/contracts.py` `src/bookrelay/pass_review/engine.py` `src/bookrelay/pass_review/service.py` `src/bookrelay/storage.py` | `tests/test_pass_correction_review.py` |

## 边界与回归验证

| 编号 | 场景 | 常见错误 | 处理方式 | 实现 | 用例 |
|---|---|---|---|---|---|
| TRAP-19 | 同一短语有多个词条 | 解析顺序左右最终词 | 显式优先级和稳定平局规则 | `src/bookrelay/exchange_intent/service.py` | `tests/test_exchange_intent.py::TestGlossary::test_competing_rules_have_deterministic_priority` |
| TRAP-23 | 相邻窗口共用边界 | 边界时刻重复放行 | 按半开区间读取有效窗口 | `src/bookrelay/route_access/eligibility.py` | `tests/test_route_access.py::TestEligibility::test_adjacent_windows_are_half_open` |
| TRAP-26 | 两位审核员准备同一版增量 | 迟到签发覆盖新目录 | 发布时比较目录世代 | `src/bookrelay/relay_stops/service.py` | `tests/test_relay_stops.py::TestEdition::test_concurrent_review_cannot_overwrite_newer_generation` |
| TRAP-35 | 准入条件过滤全部候选 | 空候选仍计算相关性或回退旧结果 | 掩码后无结果直接返回原因 | `src/bookrelay/walking_recall/service.py` | `tests/test_service_entry.py::TestBusinessEntry::test_rollback_must_not_resurrect_suspended_result` |
| TRAP-42 | 特征已采集但请求时尚未交付 | 事后看到的读数改变历史顺序 | 同时检查采样与接收时刻 | `src/bookrelay/travel_bridge/history.py` | `tests/test_travel_bridge.py::TestSignal::test_future_and_late_arrival_never_enter_early_decision` |
| TRAP-43 | 可见目录为空或没有相关条目 | 空集上错误打分 | 为全过滤与无召回分别编码 | `src/bookrelay/walking_recall/service.py` | `tests/test_walking_recall.py::TestRecall::test_empty_corpus_and_zero_relevant_terms_are_distinct` |
| TRAP-45 | 混用全角标识、组合重音与符号 | 替换时偏移落在相邻词 | 每个词保留原文位置范围 | `src/bookrelay/exchange_intent/phrases.py` | `tests/test_exchange_intent.py::TestGlossary::test_original_offsets_with_fullwidth_and_combining_mark` |
| TRAP-50 | 两个通道原始分数尺度不同 | 原始分值较大的路线盖过其他候选 | 按名次融合并用固定输入对账 | `src/bookrelay/walking_recall/matching.py` | `tests/test_walking_recall.py::TestRecall::test_reciprocal_rank_resists_raw_score_scale` |
| TRAP-53 | 无关的长查询和当前请求混跑 | 跨请求状态影响当前分数 | 每个查询用自己的词集合与上下文 | `src/bookrelay/walking_recall/service.py` | `tests/test_walking_recall.py::TestRecall::test_prior_query_does_not_change_scores_for_current_request` |
| TRAP-54 | 更新词典、目录或权限后继续使用旧回执 | 新版本仍返回旧候选或旧证据 | 为索引键和回执绑定上游版本 | `src/bookrelay/pickup_pass/audit.py` | `tests/test_pickup_pass.py::TestReceipt::test_stale_receipt_rejected_even_on_repeat` |
| TRAP-55 | 同一份更正并发重试 | 重试各生效一次或跨进程同文被误判冲突 | `correction_id` 主键 + `BEGIN IMMEDIATE` 串行，去重签名只取提交原文 | `src/bookrelay/pass_review/service.py` | `tests/test_pass_correction_review.py::TestPassCorrectionAdjudication::test_same_correction_concurrent_retries_take_effect_once` |
| TRAP-56 | 迟到更正改写旧单估时与依据 | 直接覆写 receipts 或用新数据重算替换旧回执 | 更正独立台账，裁决只读冻结快照，签发估时/信号依据原样回显 | `src/bookrelay/pass_review/engine.py` | `tests/test_pass_correction_review.py::TestPassCorrectionAdjudication::test_correction_selectively_suspends_only_touched_broken_pass` |
| TRAP-57 | 更正涉及已签发路线 | 整批停用让预约者白跑，或无条件放行赶不上关站 | 逐凭单逐路线重算半开关站余量，只停用被触及且超时的凭单；回读与确认共用裁决 | `src/bookrelay/pass_review/engine.py` `src/bookrelay/desk.py` | `tests/test_pass_correction_review.py::TestCorrectionHttpEntry::test_http_readback_confirm_passes_and_admin_idempotency` |

版本、金额和数量均以响应中的来源数据复核。单候选倒排分数与解析式对账，放大一路分数后名次融合结果须保持稳定。
