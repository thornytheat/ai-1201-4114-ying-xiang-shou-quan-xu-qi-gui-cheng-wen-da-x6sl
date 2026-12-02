# 影像授权续期规程问答接口与数据

按正式合同段落和章节标题召回，过期、重叠冲突或多份合同不明确时交给授权组。

## 请求与回复

`POST /api/rights/answer` 传入 `query`、整数 Unix 秒 `at`、可选 `request_id`、`limit`、`revision`、`previous` 和 `options`。`collection` 选择查询区，示例用 `photographs`。`options.license_renewal_need` 可加边界条件。`affiliated_archive_filter` 只能选择发布配置登记的来源。完整可运行请求在 `sample_data/request.json`。

输出结果包含判定时刻、发布版、当前生效版、状态、候选脱落原因与结果凭据。每个 `license_section` 都指向明确的行版本。业务测量字段可随记录携带 `duration_months`、`allowed_copies`、`contract_use_pct`、`renewal_review_days`。额外计算值 `monthly_copy_allowance` 的单位是 `copies/month`，并注明规则版本和参与计算的观察批次。

搜索尽量使用发布版与请求时刻确定的输入。相同请求标识携带不同内容或跨当前版本重放时返回 409。分页游标随目录版本失效。问答引用以 Unicode 字符位置切取原文。

## 复查与更正回执

`POST /api/rights/review` 传入 `review_id`、`request_id`（已出具答复的请求标识）和整数 Unix 秒 `at`，按当前发布版复查该答复引用的条款，出具更正回执。回执状态为 `answer-confirmed`、`answer-corrected` 或 `answer-voided`，并列出恢复与撤下的用途、逐条原因、`review_before` 与 `promised_review_before`。更正只恢复仍有依据的用途：不新增原答复之外的用途，截止日不晚于原答复承诺。剩余签审只能证明一项用途时，回执给出 `standalone_issuable` 与 `original_answer_usable` 的系统裁定；发布配置 `correction_allow_single_use` 为 `false` 时该项不得单独出具。复查只能由出具原答复的读者或操作员发起，其余身份得到与答复不存在相同的 404。

同一 `review_id` 携带不同内容返回 409；跨版本重试同一复查单返回原更正回执，不新增回执。发布可用 `retire_batches` 登记签审批次撤回：撤回追溯到用过该批次的旧答复并记入回执的 `affected_batches`，目录回滚后已撤回的批次仍不能作为更正依据，新答复也不再引用该批次的观察证据。完整可运行请求在 `sample_data/review.json` 与 `sample_data/batch_withdrawal.json`。

## 发布与查询状态

持久化采用加锁、写入临时文件并同步后原子替换的 JSON。`base` 控制预期版本，`operation_id` 使写入可重试。`upsert` 写入完整行，`remove` 从目录中撤下，`ban` 是不可由回滚恢复的撤销。`settings` 是合并进版本配置的完整顶层字段集合。普通有效窗口统一使用左闭右开区间。`POST /api/rollbacks` 需要 `base`、`to` 与 `operation_id`，回滚生成新版本。

`GET /healthz` 返回就绪状态和版本。`GET /routes` 返回已启用接口。读取请求须用 `application/json`，变更通过环境变量配置的操作员凭据授权。成功为 200，校验错误包含 `error` 与 `message`，过期游标和状态冲突为 409。
