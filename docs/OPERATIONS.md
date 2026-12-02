# 影像授权续期规程问答运行演练

当文化档案授权专员验证一次变更时，先用命令行运行 `PYTHONPATH=src python3 -m image_licensing demo`，核对初始回执和异常回执的 `release` 与 `state`。正常请求为 `archive reproduction`。缩小合同方权限后，已保存会话和旧发布版本无法再次引用原文。

随后启动容器并调用 `/api/rights/answer`。用样例请求确认当前版本和 `license_section`，再用管理员凭据发布 `sample_data/amendment.json`。正常场景返回 `license-cited`。样例事故后预期状态为 `ask-rights-team`，恢复请求预期为 `ask-rights-team`。

完成时，检查正常与事故状态的原因和观测版本都能对账。重新启动同一数据目录，确认服务继续读取最后版本。遇到 409 时先读取 `/healthz`，审查操作的版本与标识再决定重试。

## 复查演练

先出具一份带稳定请求标识的答复，再登记签审批次撤回并复查：

```sh
PYTHONPATH=src python3 -m image_licensing --db var/catalog.json seed
PYTHONPATH=src python3 -m image_licensing --db var/catalog.json request - <<'JSON'
{"query": "archive reproduction", "at": 1796100000, "request_id": "try-before", "options": {"collection": "photographs", "territory": "domestic"}}
JSON
PYTHONPATH=src python3 -m image_licensing --db var/catalog.json publish sample_data/batch_withdrawal.json
PYTHONPATH=src python3 -m image_licensing --db var/catalog.json review sample_data/review.json
```

撤回 `readings-1` 后，复查单 `recheck-try-before` 的更正回执状态为 `answer-corrected`：仅 `territory` 用途仍有依据，`standalone_issuable` 为 `true`，原答复不可再用。回滚目录后重试同一复查单，返回的仍是同一份更正回执。
