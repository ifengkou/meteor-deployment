#!/usr/bin/env python3
"""Compare the two fault judgment routes in the dedicated stage 5A local lab."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
import fcntl
import hashlib
from io import BytesIO
import json
import math
import os
from pathlib import Path
from secrets import token_hex
import subprocess
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo


CONTAINER = "icp-structured-acceptance-mysql"
LANES = {
    "baseline": ("http://127.0.0.1:28082", "eval5a_baseline", "cause-judge", "qa-legacy"),
    "candidate": ("http://127.0.0.1:28083", "eval5a_candidate", "cause-judge-pilot", "qa-pilot"),
}
PILOT_SETTINGS = "/aerospace/settings/fault-judgment-pilot"
FAULT_REPORT = "/aerospace/reports/fault/"
PROCESS = "/aerospace/ticket/process/detail/"
TERMINAL = {"SUCCESS", "FAILED"}
ROUND_FIELDS = (
    "roundNo", "status", "result", "includedCaseIds", "usedCaseIds", "filteredCaseCount",
    "filteredEventCount", "requestId", "traceId", "sceneId", "modelName", "configHash",
    "attemptCount", "errorCode", "failureStage",
)


class LabError(Exception):
    """Unexpected fixture, route, or infrastructure state."""


@dataclass(frozen=True)
class Fixture:
    key: str
    name: str
    terminal: str
    rounds: tuple
    archive: str = "synthetic-fault.zip"


FIXTURES = (
    Fixture("SKIP", "规则跳过", "SUCCESS", ("RULE_SKIPPED",) * 3, "synthetic-normal.zip"),
    Fixture("ZERO", "合法 0", "SUCCESS", (0, 0, 0)),
    Fixture("ONE", "合法 1", "SUCCESS", (1,)),
    Fixture("REPAIR", "首轮格式修复成功", "SUCCESS", (0, 0, 0)),
    Fixture("BAD", "首轮格式失败耗尽", "FAILED", ("UNDETERMINED",)),
    Fixture("TWO", "首轮合法 0、次轮格式失败耗尽", "FAILED", (0, "UNDETERMINED")),
)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class LocalApi:
    def __init__(self, description, origin):
        self.label = description
        self.origin = origin
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.bearer = None

    def call(self, method, path, body=None, content_type="application/json"):
        headers = {"Content-Type": content_type}
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
        if self.bearer:
            headers["Authorization"] = "Bearer " + self.bearer
        req = Request(self.origin + path, headers=headers, data=body, method=method)
        try:
            with self.opener.open(req, timeout=8) as response:
                envelope = json.load(response)
        except HTTPError as exc:
            # The body might contain a credential or user data. Record only status.
            raise LabError(f"{self.label} {method} {path} HTTP {exc.code}") from None
        except (URLError, OSError, ValueError) as exc:
            raise LabError(f"{self.label} {method} {path} {type(exc).__name__}") from None
        if not isinstance(envelope, dict):
            raise LabError(f"{self.label} {method} {path} 响应格式错误")
        if path == "/actuator/health/readiness":
            if envelope.get("status") != "UP":
                raise LabError(f"{self.label} 尚未就绪")
            return envelope
        if "data" not in envelope:
            raise LabError(f"{self.label} {method} {path} 响应缺少 data")
        return envelope["data"]

    def login(self, username, password):
        result = self.call("POST", "/platform/auth/login", {"username": username, "password": password})
        self.bearer = self.require(result, "accessToken")

    def settings(self):
        snapshot = self.call("GET", PILOT_SETTINGS)
        value = self.require(snapshot, "value")
        if set(value) != {"enabled", "pilotSceneId", "ticketIds"}:
            raise LabError(f"{self.label} 试点设置字段不符")
        return self.require(snapshot, "revision"), value

    def put(self, revision, value):
        return self.require(
            self.call("PUT", PILOT_SETTINGS, dict(value, expectedRevision=revision)),
            "revision",
        )

    def create(self, marker, archive_bytes, archive_name):
        boundary = "eval5a-" + token_hex(16)
        fields = {
            "ticketType": "0", "version": "C3.4.6", "runningState": "空中态",
            "appName": "GPIO1", "faultTime": "2026-01-01 12:00:00",
            "description": marker + " 合成日志结构化研判验收",
        }
        payload = b"".join(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
            for key, value in fields.items()
        )
        payload += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="logFile"; filename="{archive_name}"\r\n'
            "Content-Type: application/zip\r\n\r\n"
        ).encode() + archive_bytes + f"\r\n--{boundary}--\r\n".encode()
        result = self.call(
            "POST", "/aerospace/ticket/create", payload, f"multipart/form-data; boundary={boundary}"
        )
        return self.require(result, "id")

    def require(self, payload, key):
        if not isinstance(payload, dict) or payload.get(key) is None:
            raise LabError(f"{self.label} 响应缺少 {key}")
        return payload[key]


def mysql_scalar(sql):
    # All SQL is built from the two hard-coded evaluation schema names below.
    args = [
        "docker", "exec", CONTAINER, "sh", "-c",
        'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql -uroot --batch --skip-column-names -e "$1"',
        "sh", sql,
    ]
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=10, check=True)
    except (OSError, subprocess.SubprocessError):
        raise LabError(f"无法读取本机隔离容器 {CONTAINER}") from None
    return result.stdout.strip()


def next_ticket(schema):
    result = mysql_scalar(
        "SET SESSION information_schema_stats_expiry=0; "
        "SELECT AUTO_INCREMENT FROM information_schema.TABLES "
        f"WHERE TABLE_SCHEMA='{schema}' AND TABLE_NAME='tkt_ticket'"
    )
    if not result.isdecimal() or int(result) < 1:
        raise LabError(f"隔离库 {schema} 的工单序列不可用")
    return int(result)


def verify_schema(schema):
    # Both lanes must have the V27 schema; the baseline uses the legacy code route.
    if mysql_scalar(
        f"SELECT COUNT(*) FROM {schema}.flyway_schema_history WHERE version='27' AND success=1"
    ) != "1":
        raise LabError(f"隔离库 {schema} 缺少 Flyway V27")
    if mysql_scalar(
        f"SELECT COUNT(*) FROM {schema}.tkt_process WHERE process_status IN ('READY','RUNNING')"
    ) != "0":
        raise LabError(f"隔离库 {schema} 还有待处理的工单")
    next_ticket(schema)


@contextmanager
def lab_lock():
    path = Path(tempfile.gettempdir()) / f"icp-structured-acceptance-5a-{os.getuid()}.lock"
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LabError("已有 5A 运行占用本机隔离环境") from None
        yield
    finally:
        os.close(fd)


def read_archives(directory):
    archives = {}
    for name in sorted({fixture.archive for fixture in FIXTURES}):
        path = directory / name
        if path.stat().st_size > 16_384:
            raise LabError(f"{name} 超出合成样本大小")
        archive = path.read_bytes()
        with ZipFile(BytesIO(archive)) as zf:
            if zf.namelist() != ["events.csv"] or zf.getinfo("events.csv").file_size > 16_384:
                raise LabError(f"{name} 不符合合成样本 ZIP 结构")
            event = "QATESTNORMAL" if name == "synthetic-normal.zip" else "QATESTFAULT"
            lines = zf.read("events.csv").decode("utf-8").splitlines()
            if len(lines) != 4 or any(row.split(",")[5:6] != [event] for row in lines[1:]):
                raise LabError(f"{name} 不符合约定的 3 行合成事件")
        archives[name] = archive
    return archives


def make_lane_result():
    return {"ticketId": None, "processStatus": None, "rounds": [], "hasReport": None, "issues": []}


def collect_ticket(api, result, deadline):
    ticket_id = result["ticketId"]
    while time.monotonic() < deadline:
        process = api.call("GET", f"{PROCESS}{ticket_id}")
        result["processStatus"] = process.get("processStatus")
        if process.get("ticketId") != ticket_id:
            raise LabError("过程返回了不同工单")
        rounds = process.get("judgmentRounds") or []
        result["rounds"] = [{key: step.get(key) for key in ROUND_FIELDS} for step in rounds]
        if result["processStatus"] in TERMINAL:
            result["durationMs"] = process.get("duration")
            report = api.call("GET", f"{FAULT_REPORT}{ticket_id}")
            result["hasReport"] = report is not None
            if report:
                result["reportOutcome"] = report.get("diagnosisOutcome")
            return
        time.sleep(0.25)
    raise LabError(f"工单 {ticket_id} 在期限内未进入终态")


def model_activity(log, offset, marker, primary_model):
    with log.open("rb") as handle:
        handle.seek(offset)
        lines = handle.readlines()
    events = []
    for line in lines:
        if not line.startswith(b"{"):
            continue
        try:
            info = json.loads(line)
        except ValueError:
            continue
        if info.get("case") != marker:
            continue
        if info.get("model") in {primary_model, "qa-review"}:
            events.append(info)
    initial = [e for e in events if e["model"] == primary_model and not e.get("repair")]
    first_valid = None if not initial else not initial[0]["invalid"]
    return {
        "rootCauseCalls": len(events),
        "directCalls": sum(e["model"] == primary_model for e in events),
        "runtimeRepairCalls": sum(e.get("repair") is True for e in events),
        "legacyReviewCalls": sum(e["model"] == "qa-review" for e in events),
        "firstResponseValid": first_valid,
    }


def validate_result(fixture, lane, result):
    issues = result["issues"]
    scene = LANES[lane][2]
    rounds = result["rounds"]
    trace = [round_["result"] if round_["status"] == "DECIDED" else round_["status"] for round_ in rounds]
    if result["processStatus"] != fixture.terminal:
        issues.append(f"终态预期 {fixture.terminal}，实际 {result['processStatus']}")
    if tuple(trace) != fixture.rounds:
        issues.append(f"轮次预期 {fixture.rounds}，实际 {trace}")
    if [r["roundNo"] for r in rounds] != list(range(1, len(rounds) + 1)):
        issues.append("轮次缺失、重复或无序")
    if any(r["sceneId"] != scene for r in rounds):
        issues.append(f"出现非预期路线，预期 {scene}")
    if any(r["status"] != "DECIDED" and r["result"] is not None for r in rounds):
        issues.append("未执行或失败的轮次出现了判断值")
    if fixture.terminal == "FAILED" and result["hasReport"] is not False:
        issues.append("技术失败后出现本次报告")
    if fixture.terminal == "SUCCESS":
        expected = "LOCATED" if fixture.key == "ONE" else "NOT_LOCATED"
        if result.get("reportOutcome") != expected:
            issues.append(f"报告结论预期 {expected}，实际 {result.get('reportOutcome')}")
    for r in rounds:
        if r["status"] == "RULE_SKIPPED":
            continue
        if lane == "candidate" and not all(r.get(key) for key in ("traceId", "configHash", "attemptCount")):
            issues.append(f"第 {r['roundNo']} 轮缺少结构化调用证据")
        if r["status"] == "UNDETERMINED" and not r["errorCode"]:
            issues.append(f"第 {r['roundNo']} 轮缺少失败错误码")
    activity = result.get("modelActivity")
    if activity is None:
        issues.append("缺少可控模型调用记录")
        return
    if fixture.key == "SKIP":
        if activity["rootCauseCalls"]:
            issues.append("规则跳过却触发了原因研判模型")
        return
    if not activity["rootCauseCalls"]:
        issues.append("缺少原因研判模型调用")
    expected_first = fixture.key not in {"REPAIR", "BAD"}
    if activity["firstResponseValid"] != expected_first:
        issues.append("模型日志记录的首次格式结果与样本不符")
    counter = "legacyReviewCalls" if lane == "baseline" else "runtimeRepairCalls"
    if fixture.key in {"REPAIR", "BAD", "TWO"} and not activity[counter]:
        issues.append("未发现预期的复核或修复调用")
    if lane == "candidate":
        attempts = sum(r["attemptCount"] or 0 for r in rounds)
        if attempts != activity["rootCauseCalls"]:
            issues.append("Runtime 尝试次数与模型日志不一致")
        if activity["legacyReviewCalls"]:
            issues.append("试点错误进入旧复核")


def drive_lanes(options, output):
    archives = read_archives(options.fixtures_dir)
    log = options.fixtures_dir / "model.log"
    username, password = options.credentials_file.read_text(encoding="utf-8").splitlines()
    clients, original, current = {}, {}, {}
    seen = {lane: set() for lane in LANES}
    try:
        for lane, (origin, schema, _, _) in LANES.items():
            verify_schema(schema)
            api = LocalApi(lane, origin)
            api.call("GET", "/actuator/health/readiness")
            api.login(username, password)
            revision, value = api.settings()
            clients[lane], original[lane], current[lane] = api, value, revision
        baseline = clients["baseline"]
        current["baseline"] = baseline.put(
            current["baseline"], dict(original["baseline"], enabled=False, ticketIds=[])
        )
        for fixture in FIXTURES:
            marker = f"QA-EVAL-{fixture.key}-{output['runId']}"
            archive = archives[fixture.archive]
            row = {
                "sample": fixture.key, "name": fixture.name, "marker": marker,
                "inputArchive": fixture.archive, "inputSha256": hashlib.sha256(archive).hexdigest(),
                "expectedStatus": fixture.terminal, "expectedRounds": fixture.rounds,
                "baseline": make_lane_result(), "candidate": make_lane_result(),
            }
            output["pairs"].append(row)
            for lane, api in clients.items():
                _, schema, _, primary = LANES[lane]
                result = row[lane]
                try:
                    offset = log.stat().st_size
                    predicted = next_ticket(schema)
                    if lane == "candidate":
                        current[lane] = api.put(current[lane], {
                            "enabled": True, "pilotSceneId": LANES[lane][2], "ticketIds": [predicted],
                        })
                    started = time.monotonic()
                    ticket_id = api.create(marker, archive, fixture.archive)
                    result["ticketId"] = ticket_id
                    if ticket_id != predicted:
                        raise LabError(f"工单编号与隔离库序列不一致，预期 {predicted}，得到 {ticket_id}")
                    if ticket_id in seen[lane]:
                        raise LabError(f"重复工单编号 {ticket_id}")
                    seen[lane].add(ticket_id)
                    collect_ticket(api, result, started + options.timeout)
                except LabError as exc:
                    result["issues"].append(str(exc))
                    if result["processStatus"] not in TERMINAL:
                        raise
                result["modelActivity"] = model_activity(log, offset, marker, primary)
                validate_result(fixture, lane, result)
    finally:
        for lane, api in clients.items():
            try:
                fresh_revision, fresh_value = api.settings()
                if fresh_revision != current[lane]:
                    raise LabError("试点设置已被并发修改，保留对方的设置")
                if fresh_value != original[lane]:
                    api.put(fresh_revision, original[lane])
            except LabError as exc:
                output["issues"].append(f"{lane} 恢复试点设置失败：{exc}")


def tally(pairs, lane):
    results = [row[lane] for row in pairs]
    completed = [r for r in results if r["processStatus"] in TERMINAL]
    activity = [r["modelActivity"] for r in completed if "modelActivity" in r]
    first = [a["firstResponseValid"] for a in activity if a["firstResponseValid"] is not None]
    durations = sorted(r["durationMs"] for r in completed if isinstance(r.get("durationMs"), int))
    included, used = 0, 0
    for item in completed:
        for round_ in item["rounds"]:
            sent_ids = set(round_.get("includedCaseIds") or [])
            used_ids = set(round_.get("usedCaseIds") or [])
            included += len(sent_ids)
            used += len(sent_ids & used_ids)
    return {
        "expectedTickets": len(FIXTURES),
        "completedTickets": len(completed),
        "fixtureMatchTickets": sum(not r["issues"] for r in completed),
        "technicalFailures": sum(r["processStatus"] == "FAILED" for r in completed),
        "firstFormatPassed": sum(first),
        "firstFormatDenominator": len(first),
        "rootCauseModelCalls": sum(a["rootCauseCalls"] for a in activity),
        "legacyReviewCalls": sum(a["legacyReviewCalls"] for a in activity),
        "runtimeRepairCalls": sum(a["runtimeRepairCalls"] for a in activity),
        "referenceUsed": used,
        "referenceDenominator": included,
        "configHashes": sorted({r["configHash"] for item in completed for r in item["rounds"] if r.get("configHash")}),
        "p95DurationMs": durations[math.ceil(len(durations) * 0.95) - 1] if durations else None,
    }


def render_markdown(output):
    lines = [
        "# 结构化故障研判 5A · 合成样本对比",
        "",
        f"运行编号 `{output['runId']}` · {output['createdAt']}",
        "",
        "同一份合成日志分别提交给两套隔离 Metor。用例预期来自可控模型。真实模型的判断质量和生产上线门槛留待 5B。",
        "",
        "| 样本 | 旧流程工单与结果 | 试点工单与结果 |",
        "|---|---|---|",
    ]
    names = {"RULE_SKIPPED": "跳过", "UNDETERMINED": "无法判定"}
    for row in output["pairs"]:
        cells = []
        for lane in LANES:
            item = row[lane]
            rounds = " → ".join(
                str(r["result"]) if r["status"] == "DECIDED" else names.get(r["status"], r["status"])
                for r in item["rounds"]
            )
            errors = "、".join(r["errorCode"] for r in item["rounds"] if r["errorCode"])
            calls = item.get("modelActivity", {}).get("rootCauseCalls", "—")
            has_report = {True: "有", False: "无"}.get(item["hasReport"], "未知")
            duration = item.get("durationMs", "—")
            cells.append(
                f"#{item['ticketId'] or '—'} · {item['processStatus'] or '未完成'} · {rounds or '—'} "
                f"· 报告 {has_report} · 模型 {calls} 次 · {duration} ms" + (f" · {errors}" if errors else "")
            )
        lines.append(f"| {row['name']} | {cells[0]} | {cells[1]} |")
    lines.extend([
        "", "| 核对项 | 旧流程 | 试点 |", "|---|---:|---:|",
    ])
    def numerator(a, passed, total):
        return f"{a[passed]}/{a[total]}" if a[total] else "不适用（0）"

    for name, metric in (
        ("完成工单", lambda a: numerator(a, "completedTickets", "expectedTickets")),
        ("符合合成用例预期", lambda a: numerator(a, "fixtureMatchTickets", "expectedTickets")),
        ("技术失败数", lambda a: a["technicalFailures"]),
        ("首次模型回答格式合格", lambda a: numerator(a, "firstFormatPassed", "firstFormatDenominator")),
        ("原因研判模型调用次数", lambda a: a["rootCauseModelCalls"]),
        ("Java 复核调用次数", lambda a: a["legacyReviewCalls"]),
        ("Runtime 格式修复调用次数", lambda a: a["runtimeRepairCalls"]),
        ("引用命中（同轮 ID 交集）", lambda a: numerator(a, "referenceUsed", "referenceDenominator")),
        ("工单处理时长 P95（毫秒）", lambda a: a["p95DurationMs"] if a["p95DurationMs"] is not None else "—"),
    ):
        lines.append(f"| {name} | {' | '.join(str(metric(output['summary'][lane])) for lane in LANES)} |")
    lines.extend([
        "", "模型调用统计包括原因研判、模型格式修复和旧流程 Java 复核。耗时包含工单处理，六张合成工单的 P95 仅作流程记录。",
        "", "每轮场景、追踪号、请求号、配置摘要及原始统计字段见同目录 `report.json`。",
    ])
    candidate_hashes = output["summary"]["candidate"]["configHashes"]
    if candidate_hashes:
        lines.extend(["", "试点配置摘要 " + "、".join(f"`{h}`" for h in candidate_hashes) + "。"])
    failures = output["issues"] + [
        f"{row['sample']} {lane} {issue}" for row in output["pairs"]
        for lane in LANES for issue in row[lane]["issues"]
    ]
    if failures:
        lines.extend(["", "## 运行问题", "", *(f"- {issue}" for issue in failures)])
    return "\n".join(lines) + "\n"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--credentials-file", type=Path, required=True, help="本机专用账号和密码，每行一项")
    cli.add_argument("--fixtures-dir", type=Path, required=True, help="合成 ZIP 和可控模型 model.log 所在目录")
    cli.add_argument("--output-dir", type=Path, required=True, help="新建的报告目录")
    cli.add_argument("--timeout", type=float, default=40, help="每张工单最长等待秒数")
    args = cli.parse_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        cli.error("--timeout 必须为正数")
    args.output_dir.mkdir(parents=True, exist_ok=False)
    output = {
        "runId": token_hex(5).upper(),
        "createdAt": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(), "pairs": [], "issues": [],
    }
    try:
        with lab_lock():
            drive_lanes(args, output)
    except (LabError, OSError, ValueError, BadZipFile) as exc:
        output["issues"].append(str(exc))
    finally:
        existing = {row["sample"] for row in output["pairs"]}
        missing = [fixture.key for fixture in FIXTURES if fixture.key not in existing]
        if missing:
            output["issues"].append("以下样本未运行：" + "、".join(missing))
        output["summary"] = {lane: tally(output["pairs"], lane) for lane in LANES}
        if len(output["summary"]["candidate"]["configHashes"]) > 1:
            output["issues"].append("同次试点评测出现多个配置摘要")
        (args.output_dir / "report.json").write_text(
            json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (args.output_dir / "report.md").write_text(render_markdown(output), encoding="utf-8")
    errors = output["issues"] or any(r[lane]["issues"] for r in output["pairs"] for lane in LANES)
    print(f"评测报告 {args.output_dir / 'report.md'}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
