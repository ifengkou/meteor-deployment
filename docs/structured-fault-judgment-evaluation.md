# 故障工单原因研判 · 合成样本评测与回退

## 5A 隔离评测

从 icp_diag 工作区根目录运行。每次运行使用新的报告目录。两端由 Metor 正常认领工单，每对工单使用同一份合成日志。两端运行同一个经过验收的 Metor 制品，由试点开关分别进入旧场景和结构化场景。

```sh
python3 deployment/scripts/structured-fault-judgment-eval.py \
  --credentials-file runtime/structured-acceptance/phase5a/login.txt \
  --fixtures-dir runtime/structured-acceptance \
  --output-dir "runtime/structured-acceptance/phase5a/run-$(date +%Y%m%d-%H%M%S)"
```

| 依赖 | 本机隔离环境 |
|---|---|
| 旧流程 Metor | 127.0.0.1:28082，数据库 eval5a_baseline，试点关闭 |
| 试点 Metor | 127.0.0.1:28083，数据库 eval5a_candidate，仅为本轮工单临时配置名单 |
| AI Runtime / 可控模型 | 127.0.0.1:28090 / 127.0.0.1:28091 |
| 测试文件 | synthetic-fault.zip、synthetic-normal.zip，位于 runtime/structured-acceptance |

运行前确认两个 Metor 的 /actuator/health/readiness 均返回 HTTP 200，MySQL 容器 icp-structured-acceptance-mysql 正在运行，两侧 Flyway 版本均为 V27。隔离库已添加 GPP/QATESTFAULT 异常事件规则。可控模型脚本和记录位于 runtime/structured-acceptance/model.py 和 model.log。口令在本机凭据文件中。评测期间只允许这条命令向两个评测库写工单或修改试点设置。

每次重跑都会创建一组新工单。可保留此前的工单和报告。用 report.md 查看逐单结果，用 report.json 复核或汇总。技术失败照样计入样本。遇到缺少结果、超时、重复或路线不符，先看报告中的异常再重跑。

## 1A+ 候选实测

2026-12-12 使用 AI 代码 `5328d33ade960d02816ad5320a5519fc6a540806` 构建的 ARM64 开发镜像 `ai-runtime-service:qa-1aplus-5328d33`，摘要 `sha256:b5bd07bfc957a06336e1fadfb7966fee0616403dffe0129769ccee679e98aadb`。Runtime 使用隔离副本，数据库为 0010。两个 Metor 入口沿用上表，均指向本轮镜像。

运行 `D421F016E2`，旧流程与试点各 6/6 符合预期。20 个非跳过研判轮次的请求 ID 全部匹配候选容器日志。回退演练 `27662E8BD863` 已恢复设置至 revision 42。详见[交接单](../../ai-runtime-service/docs/acceptance/phase-one-plus.md)。本机复测输出在 `runtime/work/phase-a/rc/run1/`，再次运行请指定新目录。

## 关闭试点和恢复

将新认领的工单切回已修复的旧场景，保留已经认领的工单和它们的处理记录。

1. 用管理员账号读取 `GET /aerospace/settings/fault-judgment-pilot`，记录当前 `revision`、`pilotSceneId` 和 `ticketIds`。
2. 用同一路径发送 `PUT`。保留场景和名单，设置 `enabled: false`，并以第 1 步读到的值填写 `expectedRevision`。如果版本冲突，重新读取并核对最新设置后再操作。
3. 记录成功返回的设置版本和保存时间。让已认领的试点工单继续处理，再提交一张新的名单内工单。
4. 查询 `GET /aerospace/ticket/process/detail/{ticketId}`，核对已认领工单的轮次仍使用 `cause-judge-pilot`，新工单使用 `cause-judge`。核对旧场景复核耗尽时工单仍失败。保留运行中的依赖、历史报告和轮次记录。
5. 需要恢复试点时，读取最新版本，确认场景和名单，再提交 `enabled: true`。生产恢复时间由上线负责人决定。

在隔离环境重演以上操作，从工作区根目录执行：

```sh
ai-runtime-service/.venv/bin/python runtime/structured-acceptance/phase5a/rehearse-rollback.py
```

演练命令限用 127.0.0.1:28083。它会等待第一张单进入慢速模型调用再关开关，提交第二张单，等待两张都结束，并恢复演练前的设置。请在对比评测结束后运行。

## 5B 正式评测

合成样本用于验证运行流程和报告。正式评测使用独立、脱敏且已复核的真实工单。累计达到实施计划要求的 30 张后，再按约定评估正确率、引用命中率、技术失败、耗时及生产试点门槛。
