# 影像授权续期规程问答变更回执

`sample_data/request.json` 是完整查询实例。`sample_data/field_catalog.json` 包含初始目录和演练变更。选择任一已记录的行更正，会在后续回执里看到该行的新版本。

运维需要对比 `image_license_term` 数据时，先查看 `release`、`live_release` 和记录的 `row_version`，再检查观察证据的 `rules_revision`。目录回滚可以恢复正常旧索引，永久撤回保持生效。

`retire_batches` 登记的签审批次撤回同样不可由回滚恢复。发布撤回时会追溯用过该批次的旧答复，答复的观察批次与撤回批次交集记入 `affected_batches`。复查单通过 `/api/rights/review` 出具更正回执：仍有效的条款恢复其用途，失去依据的条款逐条注明原因；回执的 `review_before` 不晚于原答复承诺的截止日，恢复用途不超出原答复的组合。跨版本重试同一复查单返回原更正回执，不新增回执。
