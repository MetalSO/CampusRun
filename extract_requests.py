"""One-time extraction and cleaning of data2.xml; no network operations."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
import xml.etree.ElementTree as ET
from xml.parsers import expat

PREFIX = "/adm/sport/applet/"
ROOT = Path(__file__).resolve().parent
DEFAULT_CAPTURE = ROOT / "data" / "captures" / "data2.xml"
DEFAULT_OUTPUT = ROOT / "data" / "replay_requests.json"
START, TRACK, FINISH = "start/running", "save/running/track", "finish/running"
USER, NOW = "get/user/info", "get/now/running/info"
DETAIL = "get/running/record/info/by/record"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def read_xml(path):
    check(path.stat().st_size <= 64 * 1024 * 1024, "XML 超过 64 MiB")
    builder = ET.TreeBuilder()
    parser = expat.ParserCreate()
    parser.StartElementHandler = builder.start
    parser.EndElementHandler = builder.end
    parser.CharacterDataHandler = builder.data

    def deny(*_):
        raise ValueError("拒绝 XML 实体声明或外部实体")

    parser.EntityDeclHandler = deny
    parser.ExternalEntityRefHandler = deny
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    with path.open("rb") as stream:
        while block := stream.read(65536):
            parser.Parse(block, False)
        parser.Parse(b"", True)
    return builder.close()


def decode_http(node):
    check(node is not None, "缺少 HTTP 数据")
    raw = node.text or ""
    if node.get("base64") == "true":
        raw = base64.b64decode(raw, validate=True).decode("utf-8")
    head, separator, body = raw.partition("\r\n\r\n")
    check(separator, "HTTP 头体分隔符缺失")
    lines = head.split("\r\n")
    headers = []
    for line in lines[1:]:
        name, colon, value = line.partition(":")
        check(colon, "HTTP 头格式错误")
        headers.append([name, value.strip()])
    return lines[0], headers, body


def packets(path):
    root = read_xml(path)
    check(root.tag == "items", "不是 Burp items XML")
    found = []
    for index, item in enumerate(root.findall("item"), 1):
        uri = urlsplit(item.findtext("url", ""))
        if uri.hostname != "mp.schoopia.com" or not uri.path.startswith(PREFIX):
            continue
        endpoint = uri.path.removeprefix(PREFIX)
        if endpoint not in {START, TRACK, FINISH, USER, NOW, DETAIL}:
            continue
        req_line, headers, body = decode_http(item.find("request"))
        method = req_line.split()[0]
        check(method == "POST", "业务方法不是 POST")
        pairs = parse_qsl(uri.query, keep_blank_values=True)
        query = dict(pairs)
        check(len(pairs) == len(query), "存在重复查询参数")
        check(json.loads(body) == {"mpCode": "FZJY"}, "请求体与预期不符")
        status_line, resp_headers, resp_body = decode_http(item.find("response"))
        status = int(status_line.split()[1])
        response = json.loads(resp_body)
        check(status == 200 and response.get("code") == 0 and response.get("success") is True,
              "样本业务请求失败")
        found.append({
            "source_item": index, "source_time": item.findtext("time"),
            "endpoint": endpoint, "query": query, "method": method,
            "headers": headers, "body": body, "response": response,
            "original_response": {"kind": "historical_reference", "status": status,
                                  "status_line": status_line, "headers": resp_headers,
                                  "body": resp_body},
        })
    return found


def point(query, previous=False):
    keys = ("lastLatitude", "lastLongitude") if previous else ("latitude", "longitude")
    lat, lon = (query[k] for k in keys)
    check(-90 <= float(lat) <= 90 and -180 <= float(lon) <= 180, "坐标范围错误")
    return lat, lon


def extract(path):
    records = packets(path)

    def one(endpoint):
        selected = [p for p in records if p["endpoint"] == endpoint]
        check(len(selected) == 1, f"需要且只能有一次 {endpoint}")
        return selected[0]

    start, finish, detail = one(START), one(FINISH), one(DETAIL)
    tracks = sorted((p for p in records if p["endpoint"] == TRACK), key=lambda p: int(p["query"]["time"]))
    check(len(tracks) == 183, "仅支持已确认的 183 次上传样本")
    original_code = start["response"]["data"]["runningInfo"]["code"]
    check(detail["query"].get("record") == original_code, "详情记录不一致")
    original_start = int(start["query"]["time"])
    prev = start
    for index, record in enumerate([*tracks, finish], 1):
        query = record["query"]
        check(query["recordCode"] == original_code and query["type"] == start["query"]["type"] == "1",
              "记录或跑步类型不一致")
        check(int(query["startTime"]) == original_start, "startTime 不一致")
        check(int(query["lastTime"]) == int(prev["query"]["time"]), "时间链不连续")
        check(int(query["time"]) > int(query["lastTime"]), "时间没有递增")
        check(point(query, True) == point(prev["query"], record["endpoint"] == FINISH), "位置链不连续")
        point(query)
        if record["endpoint"] == TRACK:
            check(int(query["trackIndex"]) == (124 if index == 125 else index), "原始序号与样本不符")
            check(query["status"] == "0", "样本含暂停或继续状态")
        prev = record
    segments = [s for s in detail["response"]["data"]["trackInfo"] if int(s["type"]) == 1]
    by_time = {int(s["createTime"]): s for s in segments}
    check(len(by_time) == len(segments) == 183, "详情上传段数量或时间不符")
    removed = []
    for index, record in enumerate(tracks):
        segment = by_time[int(record["query"]["time"])]
        check(int(segment["isException"]) == (1 if index < 2 else 0), "异常段分布与方案不符")
        if index < 2:
            distance = float(segment["distance"])
            check(abs(distance - (637528.6 if index == 0 else 186.4)) < 0.1, "异常距离不符")
            removed.append({"source_item": record["source_item"], "original_track_index": index + 1,
                            "distance_m": distance, "reason": "服务端 isException=1，按确认方案删除"})

    baseline = int(tracks[1]["query"]["time"])
    pre_users = [p for p in records if p["endpoint"] == USER and p["source_item"] > start["source_item"]]
    pre_states = [p for p in records if p["endpoint"] == NOW and p["query"].get("type") == "1"
                  and p["source_item"] > start["source_item"]]
    check(pre_users and pre_states, "缺少跑步前身份/当前状态请求样本")
    # Burp export is descending: minimum item index before start is the closest preflight sample.
    user = min(pre_users, key=lambda p: p["source_item"])
    state = min(pre_states, key=lambda p: p["source_item"])
    output = []

    def template(record, phase, offset=None, override=None):
        query = dict(record["query"] if override is None else override)
        for key in ("time", "lastTime", "startTime"):
            if key in query:
                query[key] = "{{start_epoch+" + str(int(query[key]) - baseline) + "}}"
        for key in ("recordCode", "record"):
            if key in query:
                query[key] = "{{record_code}}"
        headers = [[name, "{{token}}" if name.lower() == "token" else value]
                   for name, value in record["headers"]]
        output.append({"id": len(output) + 1, "phase": phase,
                       "source_item": record["source_item"], "source_time": record["source_time"],
                       "offset_seconds": offset, "method": record["method"],
                       "path": PREFIX + record["endpoint"], "headers": headers, "query": query,
                       "body": record["body"], "original_response": record["original_response"]})

    template(user, "preflight")
    template(state, "preflight")
    query = dict(start["query"])
    lat, lon = point(tracks[1]["query"])
    query.update(time=str(baseline), latitude=lat, longitude=lon, lastLatitude=lat, lastLongitude=lon)
    template(start, "running", 0, query)
    for index, record in enumerate([*tracks[2:], finish], 1):
        query = dict(record["query"])
        query["startTime"] = str(baseline)
        if record["endpoint"] == TRACK:
            query["trackIndex"] = str(index)
        template(record, "running", int(query["time"]) - baseline, query)
    template(detail, "after")
    check(len(output) == 186 and output[3]["offset_seconds"] == 6
          and output[-3]["offset_seconds"] == 1231 and output[-2]["offset_seconds"] == 1234,
          "清理后数量或边界错误")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else None
    if digest is None:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"format_version": 1, "source": {"filename": path.name, "sha256": digest,
            "baseline_epoch": baseline, "historical_responses_are_not_live_results": True},
            "summary": {"original_tracks": 183, "removed_tracks": 2, "tracks": 181,
                        "write_requests": 183, "total_requests": 186, "duration_seconds": 1234},
            "removed_requests": removed,
            "modifications": [
                "开始位置与时间改用原第2次上传，开始当前位置和前一位置设为相同。",
                "按time恢复顺序；原trackIndex=124出现两次，保留不同轨迹并重新编号1～181。",
                "时间字段转为本次start_epoch的偏移模板；记录编号和Token替换为动态占位符。",
                "保留原始业务请求头；发送时重算Host/Content-Length，协商gzip/deflate，支持连接复用。",
                "历史响应原文保留供对照，其中原始详情仍含被删除段，不属于待发送数据。",
            ], "requests": output}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, default=DEFAULT_CAPTURE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    try:
        document = extract(args.capture)
        check(args.capture.resolve() != args.output.resolve(), "输出文件不能覆盖输入 XML")
        args.output.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"已生成：{args.output.resolve()}")
        print(json.dumps(document["summary"], ensure_ascii=False))
        print("已删除：" + ", ".join(f"XML第{x['source_item']}条 / {x['distance_m']}米" for x in document["removed_requests"]))
        return 0
    except (OSError, ValueError, KeyError, TypeError, IndexError, expat.ExpatError) as exc:
        print(f"提取失败：{type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
