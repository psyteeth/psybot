"""Расшифровки облачных записей Zoom (Server-to-Server OAuth).

Ключи в .env: ZOOM_ACCOUNT_ID, ZOOM_CLIENT_ID, ZOOM_CLIENT_SECRET. Без них модуль молча
возвращает пустой список — бот работает дальше на расшифровках Телемоста.

Расшифровка Zoom — файл VTT: реплики с отметкой времени от начала записи и подписью
говорящего. Переводим её в текст «[ЧЧ:ММ:СС] Говорящий: реплика» по времени Таиланда —
тот же вид, что у расшифровок Телемоста, поэтому дальше работают assign_transcripts и
cut_transcript без изменений.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import time as _time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

from bot import secretary as S

logger = logging.getLogger(__name__)

API = "https://api.zoom.us/v2"
TOKEN_URL = "https://zoom.us/oauth/token"
_DEFAULT_TOPIC = re.compile(r"(^|'s\s+)zoom meeting$|^персональная конференция|zoom-конференция", re.I)
_CUE_TIME = re.compile(r"^(\d+):(\d{2}):(\d{2})[.,]\d{3}\s*-->")

_token: tuple[str, float] | None = None


def configured() -> bool:
    return all(os.environ.get(k) for k in ("ZOOM_ACCOUNT_ID", "ZOOM_CLIENT_ID", "ZOOM_CLIENT_SECRET"))


def _access_token() -> str:
    global _token
    if _token and _token[1] > _time.time() + 60:
        return _token[0]
    q = urllib.parse.urlencode({"grant_type": "account_credentials", "account_id": os.environ["ZOOM_ACCOUNT_ID"]})
    basic = base64.b64encode(f"{os.environ['ZOOM_CLIENT_ID']}:{os.environ['ZOOM_CLIENT_SECRET']}".encode()).decode()
    req = urllib.request.Request(f"{TOKEN_URL}?{q}", method="POST", headers={"Authorization": "Basic " + basic})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    _token = (data["access_token"], _time.time() + int(data.get("expires_in", 3600)))
    return _token[0]


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + _access_token()})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def vtt_to_lines(vtt: str, start_th: datetime) -> list[str]:
    """VTT Zoom → строки «[ЧЧ:ММ:СС] Говорящий: реплика» по времени Таиланда."""
    out, offset = [], None
    for raw in vtt.splitlines():
        line = raw.strip()
        m = _CUE_TIME.match(line)
        if m:
            h, mi, s = (int(x) for x in m.groups())
            offset = timedelta(hours=h, minutes=mi, seconds=s)
            continue
        if not line or offset is None or line.isdigit() or line.startswith("WEBVTT"):
            continue
        ts = (start_th + offset).strftime("%H:%M:%S")
        out.append(f"[{ts}] {line}")
        offset = None
    return out


def recording_name(topic: str, start_th: datetime) -> str:
    """Имя «файла» для материалов. Тема встречи по умолчанию («… 's Zoom Meeting») не несёт
    имени участника — её не берём, чтобы метка не сбивала привязку к слоту."""
    topic = (topic or "").strip()
    stamp = start_th.strftime("%d.%m %H-%M")
    if not topic or _DEFAULT_TOPIC.search(topic):
        return f"Zoom {stamp}"
    return f"{topic} · Zoom {stamp}"


def _to_th(iso_utc: str) -> datetime:
    t = datetime.strptime(iso_utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return t.astimezone(S.TZ_TH).replace(tzinfo=None)


def transcripts(day: date) -> list[S.Transcript]:
    """Расшифровки облачных записей, начавшихся в этот день по Таиланду."""
    if not configured():
        return []
    try:
        q = urllib.parse.urlencode({"from": (day - timedelta(days=1)).isoformat(), "to": (day + timedelta(days=1)).isoformat(), "page_size": 300})
        meetings = json.loads(_get(f"{API}/users/me/recordings?{q}")).get("meetings", [])
    except (urllib.error.URLError, KeyError, ValueError) as e:
        logger.warning("Zoom: не получил список записей (%s)", type(e).__name__)
        return []
    out = []
    for m in meetings:
        files = [f for f in m.get("recording_files", []) if f.get("file_type") == "TRANSCRIPT" and f.get("status") == "completed"]
        for f in files:
            start_th = _to_th(f.get("recording_start") or m["start_time"])
            if start_th.date() != day:
                continue
            try:
                vtt = _get(f["download_url"]).decode("utf-8", "replace")
            except urllib.error.URLError as e:
                logger.warning("Zoom: не скачал расшифровку (%s)", type(e).__name__)
                continue
            end = f.get("recording_end")
            dur = int((_to_th(end) - start_th).total_seconds()) if end else int(m.get("duration", 0)) * 60
            text = "\n".join(vtt_to_lines(vtt, start_th))
            if text:
                out.append(S.Transcript(file=recording_name(m.get("topic", ""), start_th), start_th=start_th, duration_sec=dur, text=text))
    out.sort(key=lambda t: t.start_th)
    logger.info("Zoom: расшифровок за %s — %d", day, len(out))
    return out
