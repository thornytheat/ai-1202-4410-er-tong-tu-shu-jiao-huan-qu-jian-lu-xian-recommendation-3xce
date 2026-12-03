# 儿童图书交换取件路线推荐接口约定

## 查询

请求使用 JSON 对象。`request_id` 在同一读者下唯一，完全相同的重试读取已签发回执。`subject` 关联同一次业务，`text` 是原始查询。`district`、`category` 可限制地区与取物站点，`bag_count` 描述请求规格。`amount` 与 `limit` 为正整数。`from_request` 关联本读者同一业务的前序回执。

`at` 是 UTC Unix 秒，可省略。目录、词典和观测取当时版本。历史请求仍需通过现在的授权和禁令。目录条目、关闭令和有效期均使用 `[opens, closes)`。

## 目录与限制

一个目录条目由 `identifier`、`title`、`detail`、`source`、`district`、`category`、`tags`、`audience`、`opens`、`closes`、`capacity`、`bag_count`、`quality`、`fallback`、`flags` 和 `partner` 给出。`sequence` 为来源端单调游标，`upsert` 替换条目，`withdraw` 保留游标并移出当前目录。`fallback` 的单位为 s，在没有可用观测时使用。站点闭站和童书包批量可达性过滤。

`POST /api/admin/stage` 使用 `draft, expected_generation, changes` 准备增量，`publish` 使用 `draft, effective_at` 签发，`restore` 使用 `target_generation, expected_generation, effective_at` 恢复旧内容并保留当前游标。相同编号和版本的相同操作可重试，提交到旧世代会得到 409。`restrictions` 用 `rules` 全量替换现行限制，包含 `kind, selector, subject, opens, closes, reason`。授权的 `subject` 为 `principal:role`，角色须出现在条目 `audience`。

## 检索与在线特征

主通道采用BM25 倒排，只统计可见且通过准入的目录。第二候选来源为 `part_tokens`。系统以 `weight / (rrf_floor + rank)` 合并两个通道，原始分数不跨通道直接比较。名次和平分按标识稳定打破。

`observations` 用 `rows` 追加 `travel_seconds`，包含 `identifier, field, sampled, received, schema, unit, value, origin`。`lexicon` 用 `entries` 提交 `source, target, priority, scope`。两者均带 `expected_generation` 与 `effective_at`。第 2 版使用 s，第 1 版的 min 按 `legacy_factor` 转换。采样与交付两时刻都不晚于查询时才可用，并受 `feature_ttl` 约束。优先采用登记来源的新鲜快照，次选其他可转换来源。

## 签发与反馈

`pickup_routes` 是最终列表，`selection` 是给公益换书站管理员的业务摘要。`rejected` 给出过滤原因汇总，未授权条目不参与候选统计。`binding` 记录目录、词典、限制和观测版本。上游换版后旧回执返回 `edition_changed`，客户端以新请求编号重新查询。反馈字段为 `request_id, action_id, kind, item_id, note`，同一 `action_id` 可安全重试。

## 路段更正与凭单裁决

站点值班员通过 `POST /api/admin/corrections`（需要 `SEARCH_OPERATOR_KEY`）提交路段读数更正。文档为 `{correction_id, effective_at?, reason?, rows}`：`correction_id` 是同一份更正的幂等身份；`rows` 与观测同构（`identifier/field=travel_seconds/sampled/received/schema/unit/value/origin`），也接受只给 `seconds` 的简化行，缺省时钟取受理时刻。坏行按行隔离进 `rejected`，不拖垮整份文档。

- 同一 `correction_id` 的相同文档（按提交原文指纹）重复或并发重试只登记一次：首次返回 `duplicate:false` 与 `impact`，重试返回 `duplicate:true`；同编号不同内容返回 409 `correction_conflict`。并发请求由 `BEGIN IMMEDIATE` 写事务与主键串行化。
- 更正进入独立的 `corrections` 台账，**不**改写 `receipts` 中旧单的任何字段，也不推进目录/词典/限制/观测世代；旧单签发时的估时（`details.journeys`、各腿 `signals.value` 与 `observations` 依据）保持冻结。
- `GET /api/relay/receipt?request_id=…` 在存在更正台账时返回原回执并附加 `trip_review`（同义键 `correction_review/pass_review/route_review` 与顶层 `can_proceed/trip_verdict`）；没有更正时行为与此前完全一致（含 `edition_changed` 回读拦截）。`GET /api/relay/passes` 列出当前读者全部已签发凭单及裁决。

裁决按凭单、按路线逐条进行，输入只有两类：原单约定（回执冻结的路线腿、各腿 `until` 关站时刻、签发估时与依据、`as_of`）和裁决时刻仍可核实的路段记录（复用观测通道的双时钟、`feature_ttl`、schema/单位换算与兜底规则；更正读数仅在 `sampled/received <= evaluated_at` 且可换算时覆盖对应腿）。重算沿用签发时的路程组成：各腿秒数相加，`reason` 非空的兜底腿再加 `fallback_seconds`。可行性沿用半开约定 `evaluated_at + revised_seconds < min(until)`，边界即赶不上。

`trip_review.status` 为 `suspend`（有被更正触及的路线在当前时刻无法赶在关站前完成，原因 `corrected_travel_exceeds_station_close` 或边界码 `corrected_travel_at_close_boundary`，该凭单应停用）或 `proceed`（更正后仍满足窗口 `corrected_route_still_meets_close`、更正记录尚未到可核实时刻 `correction_not_yet_verifiable`、或更正不涉及本单路线 `correction_not_on_issued_route`）。回执的 `message` 用中文说清这趟能否照走及余量。

`POST /api/relay/confirm` 提交 `{request_id, action_id?, note?}` 确认路线：结论为 `suspend` 时返回 409 `pass_suspended` 且不留确认记录；`proceed` 时写入 `actions`（kind `confirm_route`，`action_id` 缺省为 `confirm-route-<request_id>`），同一 `action_id` 重试返回 `duplicate:true`，同编号不同备注返回 409 `action_conflict`。`POST /api/relay/feedback` 的 `kind` 为 `confirm_route` 或 `route_confirm` 时走同一裁决闸门。CLI 对应 `python3 -m bookrelay load corrections <file>`、`python3 -m bookrelay passes [--actor …]`、`python3 -m bookrelay confirm <file>`。
