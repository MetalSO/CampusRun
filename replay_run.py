"""Replay fixed JSON request templates. XML is used only by extract_requests.py."""
from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import gzip
import json
import math
import os
from pathlib import Path
import re
import ssl
import statistics
import sys
import time
from urllib.parse import parse_qs, urlencode, urlsplit
import uuid
import zlib

try:
    import httpx
except ImportError:
    httpx = None  # Offline preview and extraction do not need transport dependencies.

ROOT = Path(__file__).resolve().parent
DEFAULT_REQUESTS = ROOT / "data" / "replay_requests.json"
PREFIX = "/adm/sport/applet/"
START, TRACK, FINISH = "start/running", "save/running/track", "finish/running"
USER, NOW = "get/user/info", "get/now/running/info"
DETAIL = "get/running/record/info/by/record"
TZ = timezone(timedelta(hours=8))
MAX_SEND_ATTEMPTS = 5


class ReplayError(Exception):
    pass


class RequestNoResponse(ReplayError):
    """A transport failure without a complete response, eligible for bounded retry."""


class RequestTimeout(RequestNoResponse):
    """A timeout while connecting, sending, or receiving."""


def check(ok, message):
    if not ok:
        raise ReplayError(message)


def timestamp():
    return datetime.now(TZ).isoformat(timespec="milliseconds")


def pretty(body):
    try:
        return json.dumps(json.loads(body), ensure_ascii=False, indent=2)
    except (ValueError, TypeError):
        return body


@dataclass
class Config:
    base_url: str = "https://mp.schoopia.com"
    mp_code: str = "FZJY"
    token: str = ""
    proxy_url: str | None = None
    expected_user_id: str | int | None = None
    timeout: float | None = None  # Compatibility with older configurations.
    connect_timeout: float = 5
    read_timeout: float = 30
    write_timeout: float = 10
    pool_timeout: float = 5
    keepalive_expiry: float = 30
    http2: bool = True

    @classmethod
    def load(cls, path=None):
        values = json.loads(Path(path).read_text(encoding="utf-8-sig")) if path else {}
        check(isinstance(values, dict), "配置必须是JSON对象")
        check(not values.keys() - cls.__dataclass_fields__.keys(), "配置有未知字段")
        legacy = values.get("timeout")
        if legacy is not None:
            for key in ("connect_timeout", "read_timeout", "write_timeout", "pool_timeout"):
                values.setdefault(key, legacy)
            values["timeout"] = None
        config = cls(**values)
        uri = urlsplit(config.base_url)
        check(uri.scheme in {"http", "https"} and uri.hostname and uri.path in {"", "/"}
              and not uri.username and not uri.password and not uri.query and not uri.fragment,
              "base_url须为不含路径或凭证的服务根地址")
        check(uri.scheme == "https" or uri.hostname in {"127.0.0.1", "localhost", "::1"},
              "本地服务以外需要HTTPS")
        check(isinstance(config.token, str), "token须为字符串")
        check(isinstance(config.mp_code, str) and config.mp_code, "mp_code不能为空")
        for key in ("connect_timeout", "read_timeout", "write_timeout", "pool_timeout", "keepalive_expiry"):
            number = getattr(config, key)
            check(type(number) in {int, float} and math.isfinite(number) and number > 0,
                  f"{key}须为正数")
        check(type(config.http2) is bool, "http2须为true或false")
        check(config.expected_user_id is None or type(config.expected_user_id) in {str, int},
              "expected_user_id须为字符串、整数或null")
        check(not config.proxy_url, "脚本仅使用直连，请将proxy_url设为null或删除该字段")
        config.base_url = config.base_url.rstrip("/")
        return config


def load_requests(path, *, offline_preview=False):
    """Validate only the fixed artifact's structure; never extract, filter or repair it."""
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ReplayError(f"固定请求文件不存在：{path}；请先单独运行 extract_requests.py") from None
    check(document.get("format_version") == 1, "不支持的固定文件版本")
    requests = document["requests"]
    check(isinstance(requests, list) and len(requests) >= 5, "请求列表不完整")
    running = requests[2:-1]
    check([r["path"] for r in requests[:2]] == [PREFIX + USER, PREFIX + NOW], "前置检查顺序错误")
    check(requests[-1]["path"] == PREFIX + DETAIL, "缺少最终详情查询")
    check(running[0]["path"] == PREFIX + START and running[-1]["path"] == PREFIX + FINISH,
          "缺少开始或结束")
    previous_offset = -1
    for index, template in enumerate(requests, 1):
        check(template["id"] == index, "请求id不连续")
        check(template["method"] == "POST", "只支持POST请求模板")
        check(isinstance(template["query"], dict) and isinstance(template["body"], str), "请求模板格式错误")
        check(isinstance(template["headers"], list) and all(
            isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) for x in pair)
            for pair in template["headers"]), "请求头格式错误")
        check(type(template["source_item"]) is int and template["source_item"] > 0, "缺少XML来源编号")
        if "original_response" in template or not offline_preview:
            response = template.get("original_response")
            check(isinstance(response, dict) and response.get("kind") == "historical_reference",
                  f"请求 #{index} 缺少有效的历史响应标记")
        if index <= 2 or index == len(requests):
            check(template["offset_seconds"] is None, "前后检查不应进入跑步调度时间线")
            check(template["phase"] == ("preflight" if index <= 2 else "after"), "阶段错误")
        else:
            offset = template["offset_seconds"]
            check(template["phase"] == "running" and type(offset) is int and offset > previous_offset,
                  "跑步时间线须为递增整数")
            previous_offset = offset
    check(running[0]["offset_seconds"] == 0, "开始偏移必须为0")
    for index, template in enumerate(running[1:-1], 1):
        check(template["path"] == PREFIX + TRACK and template["query"]["trackIndex"] == str(index),
              "轨迹路径或序号错误；重放不会自动修正文件")
    summary = document["summary"]
    check(summary["total_requests"] == len(requests) and summary["write_requests"] == len(running)
          and summary["tracks"] == len(running) - 2
          and summary["duration_seconds"] == running[-1]["offset_seconds"], "汇总与请求列表不一致")
    return document


def render_value(value, epoch, code, config):
    if value == "{{token}}":
        return config.token
    if value == "{{record_code}}":
        check(bool(code), "尚未取得新记录编号")
        return code
    match = re.fullmatch(r"\{\{start_epoch\+(-?\d+)\}\}", str(value))
    if match:
        check(epoch is not None, "请求需要本次开始时间")
        return str(epoch + int(match.group(1)))
    check("{{" not in str(value), f"未知占位符：{value}")
    return str(value)


def prepare(template, config, epoch=None, code=None):
    query = {name: render_value(value, epoch, code, config) for name, value in template["query"].items()}
    path = template["path"] + ("?" + urlencode(query) if query else "")
    check(template["path"].startswith(PREFIX) and "?" not in template["path"], "请求路径错误")
    body_object = json.loads(template["body"])
    check(isinstance(body_object, dict), "业务请求体必须为JSON对象")
    body_object["mpCode"] = config.mp_code
    body = json.dumps(body_object, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    # Transport headers describe what is actually sent, rather than the old HTTP/2 capture.
    rebuilt = {"host", "content-length", "accept-encoding", "connection", "transfer-encoding"}
    headers = [[name, render_value(value, epoch, code, config)]
               for name, value in template["headers"] if name.lower() not in rebuilt]
    check(any(name.lower() == "token" for name, _ in headers), "请求缺少Token头")
    uri = urlsplit(config.base_url)
    headers += [["Host", uri.netloc], ["Content-Length", str(len(body))],
                ["Accept-Encoding", "gzip, deflate"]]
    check(all("\r" not in name + value and "\n" not in name + value for name, value in headers),
          "请求头含换行")
    return {"method": template["method"], "url": config.base_url + path,
            "target": path, "headers": headers, "body": body.decode("utf-8")}


class RunLogger:
    """Full file logs; track requests use a concise terminal display."""
    def __init__(self, root, emit=None):
        self.emit = emit or (lambda text: print(text, flush=True))
        self.directory = Path(root) / (datetime.now(TZ).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8])
        self.directory.mkdir(parents=True, exist_ok=False)
        self.text_file = (self.directory / "run.log").open("w", encoding="utf-8")
        self.json_file = (self.directory / "events.jsonl").open("w", encoding="utf-8")

    def record(self, kind, **fields):
        event = {"event": kind, "timestamp": timestamp(), **fields}
        label = f"[{event['timestamp']}] {kind.upper()}"
        if kind in {"request", "response", "network_error", "network_stage", "response_headers", "retry"}:
            label += f" #{fields['request_id']} XML#{fields['source_item']}"
            if "attempt" in fields:
                label += f" 尝试{fields['attempt']}/{MAX_SEND_ATTEMPTS}"
        if kind == "request":
            if fields["planned_offset_seconds"] is None:
                timing = "计时：不适用（前置检查或结束后查询）"
            else:
                timing = (f"计划偏移={fields['planned_offset_seconds']}s "
                          f"实际偏移={fields['actual_offset_seconds']:.6f}s "
                          f"偏差={fields['deviation_seconds']:.6f}s")
            text = (label + "\n" + timing
                    + f"\n{fields['method']} {fields['url']}\n"
                    + "协议：以发送阶段及响应记录中的实际协商版本为准\n"
                    + "\n".join(f"{k}: {v}" for k, v in fields["headers"])
                    + "\n\n" + pretty(fields["body"]))
        elif kind == "response_headers":
            text = (label + f"\n已收到{fields.get('http_version', 'HTTP')} {fields['status']} {fields['reason']}，正在读取正文\n"
                    + "\n".join(f"{k}: {v}" for k, v in fields["headers"]))
        elif kind == "response":
            text = (label + f"\n{fields.get('http_version', 'HTTP')} {fields['status']} {fields['reason']} 耗时={fields['elapsed_seconds']:.6f}s\n"
                    + "\n".join(f"{k}: {v}" for k, v in fields["headers"])
                    + "\n\n" + pretty(fields["body"]))
            if fields.get("decode_error"):
                text += "\n响应解码错误：" + fields["decode_error"]
                text += "\n原始响应Base64：" + fields["body_base64"]
        else:
            text = label + "\n" + fields.get("message", json.dumps(fields, ensure_ascii=False))
        self.json_file.write(json.dumps(event, ensure_ascii=False) + "\n")
        self.json_file.flush()
        self.text_file.write(text + "\n\n")
        self.text_file.flush()
        if kind == "request" and urlsplit(fields["url"]).path == PREFIX + TRACK:
            query = {key: values[0] for key, values in parse_qs(urlsplit(fields["url"]).query).items()}
            concise = (label + "\n" + timing
                       + f"\n轨迹上传 trackIndex={query.get('trackIndex')} recordCode={query.get('recordCode')}"
                       + f" status={query.get('status')} type={query.get('type')}"
                       + f"\n当前位置=({query.get('latitude')}, {query.get('longitude')})"
                       + f" 上一位置=({query.get('lastLatitude')}, {query.get('lastLongitude')})"
                       + f"\ntime={query.get('time')} lastTime={query.get('lastTime')} startTime={query.get('startTime')}")
            self.emit(concise)
        else:
            self.emit(text)

    def message(self, message):
        self.record("message", message=message)

    def close(self):
        self.text_file.close()
        self.json_file.close()


def decode_body(raw, headers):
    encoding = next((value for name, value in headers if name.lower() == "content-encoding"), "").lower()
    data = raw
    if encoding == "gzip":
        data = gzip.decompress(raw)
    elif encoding == "deflate":
        try:
            data = zlib.decompress(raw)
        except zlib.error:
            data = zlib.decompress(raw, -zlib.MAX_WBITS)
    elif encoding not in {"", "identity"}:
        raise ReplayError(f"无法解码Content-Encoding={encoding}")
    content_type = next((v for k, v in headers if k.lower() == "content-type"), "")
    match = re.search(r"charset=[\"']?([^;\s\"']+)", content_type, re.I)
    return data.decode(match.group(1) if match else "utf-8", errors="replace")


class Client:
    def __init__(self, config, logger, monotonic=time.monotonic):
        check(not config.proxy_url, "脚本仅使用直连，请清空proxy_url")
        check(httpx is not None, "缺少传输依赖，请运行 .venv\\Scripts\\python.exe -m pip install -r requirements.txt，并使用该Python运行脚本")
        self.config, self.logger, self.monotonic = config, logger, monotonic
        self.last_retry_delay = 0.0
        self.connection_count = 0
        self.last_attempt_count = 0
        self.last_http_version = None
        self.last_connection_reused = False
        self._context = ssl.create_default_context()
        self._http = self._new_http_client()

    def _new_http_client(self):
        config = self.config
        duration = lambda key: config.timeout if config.timeout is not None else getattr(config, key)
        timeout = httpx.Timeout(connect=duration("connect_timeout"), read=duration("read_timeout"),
                                write=duration("write_timeout"), pool=duration("pool_timeout"))
        transport = httpx.HTTPTransport(
            verify=self._context, trust_env=False, http1=True, http2=config.http2, retries=0,
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=1,
                               keepalive_expiry=config.keepalive_expiry))
        client = httpx.Client(transport=transport, trust_env=False, follow_redirects=False, timeout=timeout)
        client.headers.clear()
        return client

    def close(self):
        self._http.close()

    def send(self, template, epoch=None, code=None, origin=None):
        self.last_retry_delay = 0.0
        prepared = prepare(template, self.config, epoch, code)
        # Freeze all actual headers (including cookies) once for identical retransmission.
        prepared["headers"].sort(key=lambda pair: pair[0].lower() != "host")
        initial_request = self._http.build_request(prepared["method"], prepared["url"],
                                                    headers=prepared["headers"], content=prepared["body"].encode("utf-8"))
        prepared["headers"] = [[k.decode("ascii"), v.decode("latin-1")] for k, v in initial_request.headers.raw]
        started = self.monotonic()
        for attempt in range(1, MAX_SEND_ATTEMPTS + 1):
            self.last_attempt_count = attempt
            try:
                result = self._send_once(template, epoch, code, origin, attempt, prepared)
                if attempt > 1:
                    self.last_retry_delay = self.monotonic() - started
                return result
            except RequestNoResponse:
                if attempt == MAX_SEND_ATTEMPTS:
                    raise
                # A timed-out connection is not a candidate for pooling.
                cookies = self._http.cookies
                self._http.close()
                self._http = self._new_http_client()
                self._http.cookies.update(cookies)
                self.logger.record("retry", request_id=template["id"], source_item=template["source_item"],
                                   attempt=attempt + 1,
                                   message=f"未收到完整响应，停留当前请求重传：第{attempt + 1}/{MAX_SEND_ATTEMPTS}次；"
                                           "参数、时间和轨迹序号不变，使用新连接，不跳过当前数据包。")

    def _send_once(self, template, epoch, code, origin, attempt, prepared):
        request = httpx.Request(prepared["method"], prepared["url"],
                                headers=prepared["headers"], content=prepared["body"].encode("utf-8"))
        offset = template["offset_seconds"]
        now = self.monotonic()
        actual = now - origin if origin is not None and offset is not None else None
        meta = {"request_id": template["id"], "source_item": template["source_item"], "attempt": attempt}
        self.logger.record("request", **meta, planned_offset_seconds=offset, actual_offset_seconds=actual,
                           deviation_seconds=actual - offset if actual is not None else None,
                           **{key: value for key, value in prepared.items() if key != "target"})
        started = self.monotonic()
        stage = "pool_wait"
        fresh_connection = False
        actual_version = None
        raw = b""

        def trace(name, info):
            nonlocal stage, fresh_connection, actual_version
            if name == "connection.connect_tcp.started":
                stage, fresh_connection = "dns_tcp_connect", True
                self.connection_count += 1
                message = "新建TCP连接（直连，不使用系统或配置代理）"
            elif name == "connection.start_tls.started":
                stage = "tls_handshake"
                message = "TCP已连接，开始TLS握手"
            elif name.endswith(".send_request_headers.started"):
                stage = "send_request"
                actual_version = "HTTP/2" if name.startswith("http2.") else "HTTP/1.1"
                message = f"开始发送{actual_version}请求；" + ("本次新建连接" if fresh_connection else "复用已有连接")
            elif name.endswith(".receive_response_headers.started"):
                stage = "wait_response_headers"
                message = "请求已发送，等待响应状态及响应头"
            elif name.endswith(".receive_response_body.started"):
                stage = "read_response_body"
                message = "响应头已收到，开始读取正文"
            else:
                return
            self.logger.record("network_stage", **meta, stage=stage, message=message,
                               http_version=actual_version, elapsed_seconds=self.monotonic() - started)

        request.extensions["trace"] = trace
        response = None
        try:
            response = self._http.send(request, stream=True)
            status, reason = response.status_code, response.reason_phrase
            actual_version = response.http_version
            self.last_http_version = actual_version
            self.last_connection_reused = not fresh_connection
            headers = [[k.decode("ascii"), v.decode("latin-1")] for k, v in response.headers.raw]
            self.logger.record("response_headers", **meta, status=status, reason=reason, headers=headers,
                               http_version=actual_version, connection_reused=not fresh_connection,
                               elapsed_seconds=self.monotonic() - started)
            stage = "read_response_body"
            chunks = []
            for chunk in response.iter_raw():
                chunks.append(chunk)
            raw = b"".join(chunks)
        except httpx.TransportError as exc:
            message = f"{type(exc).__name__}: {exc}"
            certificate_error = "certificate verify failed" in str(exc).lower() or "certificate_verify_failed" in str(exc).lower()
            retryable = isinstance(exc, (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)) and not certificate_error
            exception_type = RequestTimeout if isinstance(exc, httpx.TimeoutException) else RequestNoResponse if retryable else ReplayError
            suffix = (f"累计{MAX_SEND_ATTEMPTS}次仍未收到完整响应，停止，不发送后续数据包"
                      if attempt == MAX_SEND_ATTEMPTS and retryable else "结果可能未知")
            self.logger.record("network_error", **meta, stage=stage,
                               message=f"失败阶段={stage}；{message}；{suffix}",
                               elapsed_seconds=self.monotonic() - started)
            raise exception_type(f"请求失败，阶段={stage}，{suffix}；" + message) from exc
        finally:
            if response is not None:
                response.close()
        decode_error = None
        try:
            body = decode_body(raw, headers)
        except (OSError, ValueError, LookupError, zlib.error, ReplayError) as exc:
            decode_error = f"{type(exc).__name__}: {exc}"
            body = raw.decode("utf-8", errors="replace")
        self.logger.record("response", **meta, status=status, reason=reason, headers=headers,
                           body=body, body_base64=base64.b64encode(raw).decode("ascii"),
                           http_version=actual_version, connection_reused=not fresh_connection,
                           decode_error=decode_error, elapsed_seconds=self.monotonic() - started)
        check(status == 200, f"HTTP {status} {reason}，完整响应见上方和日志；停止，不重试")
        check(decode_error is None, "响应解码失败，原始数据已记录；停止")
        try:
            result = json.loads(body)
        except ValueError:
            raise ReplayError("响应不是JSON，原文已记录；停止") from None
        check(isinstance(result, dict) and result.get("success") is True and result.get("code") == 0,
              "业务失败，完整响应已记录；停止，不重试")
        return result


@dataclass
class Progress:
    record_code: str | None = None
    last_step: str = "尚未开始"


def replay(document, client, progress, *, monotonic=time.monotonic, wall_time=time.time, sleep=time.sleep):
    templates = document["requests"]
    user = client.send(templates[0]).get("data")
    check(isinstance(user, dict) and user.get("id") is not None, "身份查询缺少用户ID")
    expected = client.config.expected_user_id
    check(expected is None or str(user["id"]) == str(expected), "用户ID与配置不匹配")
    progress.last_step = "身份核对完成"
    client.logger.message(f"当前用户：ID={user['id']}，姓名={user.get('name', '')}")
    state = client.send(templates[1]).get("data")
    check(isinstance(state, dict) and type(state.get("runningFlag")) in {bool, int}
          and state["runningFlag"] in (False, True, 0, 1), "无法识别当前跑步状态")
    check(not state["runningFlag"] and not state.get("runningCode"), "已有进行中的跑步记录")
    progress.last_step = "当前状态检查完成"
    epoch, origin = int(wall_time()), monotonic()
    finish_result = None
    delay_seconds = 0
    previous_time = None
    previous_target = origin
    for template in templates[2:-1]:
        offset = template["offset_seconds"] + delay_seconds
        target = origin + offset
        if offset:
            now = monotonic()
            if now >= target:
                extra = math.ceil(now - previous_target)
                delay_seconds += extra
                offset += extra
                target += extra
                client.logger.message(f"上一请求响应较慢，当前及后续计划顺延{extra}秒；继续下一条，不重传已成功请求。")
            while (remaining := target - monotonic()) > 0:
                sleep(min(remaining, 0.5))
            lateness = monotonic() - target
            if lateness >= 1:
                extra = math.floor(lateness)
                delay_seconds += extra
                offset += extra
                target += extra
                client.logger.message(f"系统唤醒延迟，当前及后续时间顺延{extra}秒，不跳过数据包。")
        runtime_template = dict(template)
        runtime_template["offset_seconds"] = offset
        runtime_template["query"] = dict(template["query"])
        runtime_template["query"]["time"] = str(epoch + offset)
        if previous_time is not None:
            runtime_template["query"]["lastTime"] = str(previous_time)
        result = client.send(runtime_template, epoch, progress.record_code, origin)
        previous_target = target
        previous_time = epoch + offset
        retry_delay = getattr(client, "last_retry_delay", 0.0)
        if retry_delay > 0:
            extra = math.ceil(retry_delay)
            delay_seconds += extra
            client.logger.message(f"请求#{template['id']}重传成功，后续计划顺延{extra}秒，保持后续原始间隔。")
        if template["path"] == PREFIX + START:
            data = result.get("data")
            info = data.get("runningInfo") if isinstance(data, dict) else None
            code = info.get("code") if isinstance(info, dict) else None
            check(isinstance(code, str) and code, "开始响应缺少新编号，请在小程序核对状态")
            progress.record_code = code
        if template["path"] == PREFIX + FINISH:
            finish_result = result.get("data")
            check(isinstance(finish_result, dict), "结束响应缺少成绩")
        progress.last_step = f"#{template['id']} +{offset}s {template['path']}"
    detail = client.send(templates[-1], epoch, progress.record_code).get("data")
    check(isinstance(detail, dict) and isinstance(detail.get("runningInfo"), dict),
          "结束已提交，但详情缺少成绩，请在小程序核对")
    progress.last_step = "详情查询完成"
    client.logger.message("流程完成，结束结果：" + json.dumps(finish_result, ensure_ascii=False)
                          + "\n持久化详情：" + json.dumps(detail["runningInfo"], ensure_ascii=False))
    return finish_result, detail["runningInfo"]


def compare_http(document, config, logger, sample_count=3):
    """Only user-info reads: compare negotiation and reuse without touching a run."""
    reports = []
    for enabled in (False, True):
        name = "HTTP/2优先" if enabled else "仅HTTP/1.1"
        logger.message(f"只读传输对比：{name}，同一客户端连续查询用户信息{sample_count}次，不开始跑步。")
        client = Client(replace(config, http2=enabled), logger)
        samples = []
        try:
            for number in range(1, sample_count + 1):
                started = time.monotonic()
                try:
                    client.send(document["requests"][0])
                    samples.append({"sample": number, "success": True,
                                    "elapsed_seconds": time.monotonic() - started,
                                    "http_version": client.last_http_version,
                                    "attempts": client.last_attempt_count,
                                    "connection_reused": client.last_connection_reused})
                except ReplayError as exc:
                    samples.append({"sample": number, "success": False,
                                    "elapsed_seconds": time.monotonic() - started,
                                    "attempts": client.last_attempt_count, "error": str(exc)})
                    logger.record("error", message=f"{name}只读对比失败：{exc}")
                    break
        finally:
            client.close()
        successful = [x["elapsed_seconds"] for x in samples if x["success"]]
        reports.append({"mode": name, "samples": samples, "new_connections": client.connection_count,
                        "median_seconds": statistics.median(successful) if successful else None})
    path = logger.directory / "transport_comparison.json"
    path.write_text(json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.message("只读传输对比结果：" + json.dumps(reports, ensure_ascii=False) + f"\n结果文件：{path}")
    return reports


def preview(document, history=False, summary_only=False):
    print("离线预览：以下为固定模板，尚未发送。", flush=True)
    print(json.dumps(document["summary"], ensure_ascii=False, indent=2), flush=True)
    print("删除清单：" + json.dumps(document["removed_requests"], ensure_ascii=False), flush=True)
    if summary_only:
        return
    if history and not any("original_response" in row for row in document["requests"]):
        print("此样本未保存历史响应。")
    for template in document["requests"]:
        print(f"\n[TEMPLATE #{template['id']} XML#{template['source_item']}] "
              f"{template['phase']} offset={template['offset_seconds']}")
        print(json.dumps({key: template[key] for key in ("method", "path", "headers", "query", "body")},
                         ensure_ascii=False, indent=2))
        if history and "original_response" in template:
            print("[HISTORICAL REFERENCE：原始响应，不是本次运行结果]")
            print(json.dumps(template["original_response"], ensure_ascii=False, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=Path, default=DEFAULT_REQUESTS)
    parser.add_argument("--config", type=Path, help="支持明文token的JSON配置；默认读取replay_config.json（若存在）")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--execute", action="store_true", help="实际重放完整流程；默认离线预览")
    mode.add_argument("--probe", action="store_true", help="仅请求get/user/info排查连通性，不开始跑步")
    mode.add_argument("--compare-http", action="store_true", help="只读对比HTTP/1.1与HTTP/2，各查询用户信息3次")
    parser.add_argument("--history", action="store_true", help="离线预览中显示原始响应")
    parser.add_argument("--summary", action="store_true", help="离线仅显示数量与清理摘要")
    parser.add_argument("--log-dir", type=Path, default=ROOT / "replay_logs")
    args = parser.parse_args(argv)
    logger, client, progress = None, None, Progress()
    try:
        offline_preview = not (args.execute or args.probe or args.compare_http)
        document = load_requests(args.requests, offline_preview=offline_preview)
        if offline_preview:
            preview(document, args.history, args.summary)
            return 0
        check(not args.history and not args.summary, "--history/--summary仅用于离线预览")
        default_config = ROOT / "replay_config.json"
        config = Config.load(args.config or (default_config if default_config.exists() else None))
        config.token = config.token.strip() or os.environ.get("CAMPUS_RUN_TOKEN", "").strip()
        if not config.token:
            config.token = input("请输入当前账号Token（明文）：").strip()
        check(config.token and "\r" not in config.token and "\n" not in config.token, "Token为空或含换行")
        logger = RunLogger(args.log_dir)
        logger.message(f"固定文件：{args.requests.resolve()}\n服务地址：{config.base_url}\n"
                       f"连接方式：直连\n日志目录：{logger.directory.resolve()}")
        if args.compare_http:
            reports = compare_http(document, config, logger)
            return 0 if all(len(row["samples"]) == 3 and all(x["success"] for x in row["samples"]) for row in reports) else 1
        client = Client(config, logger)
        if args.probe:
            logger.message("只读连通性诊断：仅请求get/user/info，不开始跑步、不上传轨迹。")
            client.send(document["requests"][0])
            progress.last_step = "只读身份查询完成"
        else:
            replay(document, client, progress)
        return 0
    except KeyboardInterrupt:
        message = "用户中断；不自动重试或结束记录"
        if logger:
            logger.record("interrupted", message=message)
        else:
            print(message, file=sys.stderr)
        return 130
    except (ReplayError, OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        message = f"停止：{type(exc).__name__}: {exc}"
        if logger:
            logger.record("error", message=message)
        else:
            print(message, file=sys.stderr)
        return 1
    finally:
        if client is not None:
            client.close()
        if logger:
            logger.close()


if __name__ == "__main__":
    raise SystemExit(main())
