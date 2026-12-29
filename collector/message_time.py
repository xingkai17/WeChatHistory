"""Local time labels from WeChat. Never use the collection clock as a send time."""

import re
import unicodedata
from datetime import datetime, timedelta

CLOCK = re.compile(
    r"(?:(今天|昨天|前天|(?:星期|周)[一二三四五六日天])|(?:(\d{4})[年./-])?(\d{1,2})[月./-](\d{1,2})日?)?"
    r"(凌晨|早上|上午|中午|下午|晚上)?(\d{1,2}):(\d{2})"
)


def parse_label(text, now, *, live=True):
    clean = "".join(unicodedata.normalize("NFKC", text).split())
    # Repair only inside a clock-shaped suffix of a centered label.
    clean = re.sub(r"[Oo０〇]", "0", clean)
    clean = re.sub(r"[Il丨]", "1", clean)
    clean = re.sub(r"(?<=\d)[∶﹕](?=\d{2}$)", ":", clean)
    clean = clean.replace("礼拜", "星期")
    hit = CLOCK.fullmatch(clean)
    if not hit:
        return None
    day, year, month, date, period, hour, minute = hit.groups()
    if not live and not year:
        return None
    hour = int(hour)
    if period:
        if hour > 12:
            return None
        if period in ("下午", "晚上") or (period == "中午" and hour < 11):
            hour = hour % 12 + 12
        elif period != "中午":
            hour %= 12
    try:
        when = now.replace(hour=hour, minute=int(minute), second=0, microsecond=0)
        if month:
            y = (
                int(year)
                if year
                else now.year - int((int(month), int(date)) > (now.month, now.day))
            )
            when = when.replace(year=y, month=int(month), day=int(date))
        elif day and day.startswith(("周", "星期")):
            weekday = "一二三四五六日".index(day[-1].replace("天", "日"))
            when -= timedelta(days=(now.weekday() - weekday) % 7 or 7)
        elif day in ("昨天", "前天"):
            when -= timedelta(days=1 if day == "昨天" else 2)
    except ValueError:
        return None
    if when > now or when.year < 2011:
        return None
    return int(when.timestamp())


def markers(text, height, width, *, live=True, now=None):
    now = now or datetime.now()
    result = []
    # Vision can split a date and its clock. Never interpret a detached
    # clock as today when the adjacent date was illegible.
    lines = []
    for box in sorted(text, key=lambda b: b[1]):
        t, x, y, w, h, score = box
        if not 7 <= h * height <= 24 or abs(x + w / 2 - 0.5) * width > 120:
            continue
        for i, (part, px, py, pw, ph, conf) in enumerate(lines):
            if (
                abs(py + ph / 2 - y - h / 2) * height <= 3
                and -2 <= (x - px - pw) * width <= 12
            ):
                top = min(py, y)
                lines[i] = (
                    part + t,
                    px,
                    top,
                    x + w - px,
                    max(py + ph, y + h) - top,
                    min(conf, score),
                )
                break
        else:
            lines.append(box)
    for t, x, y, w, h, score in lines:
        if (
            abs(x + w / 2 - 0.5) * width > 32
            or not 7 <= h * height <= 24
            or not 0 < y < y + h < 1
        ):
            continue
        value = parse_label(t, now, live=live) if score >= 0.3 else None
        # An unreadable central label also ends the preceding time group.
        result.append((round((y + h) * height), value))
    return sorted(result, key=lambda pair: pair[0])


def bracket_times(messages):
    """Display only. Never write guesses back into evidence used by dedup."""
    last = None
    for i, m in enumerate(messages):
        if not m.get("message_at"):
            continue
        if m["time_source"] not in ("wechat", "import"):
            last = None
            continue
        if last is not None and 1 < i - last <= 6:
            a = messages[last]
            if a["segment"] == m["segment"] and a["message_at"] == m["message_at"]:
                for mid in messages[last + 1 : i]:
                    mid.update(
                        message_at=m["message_at"],
                        time_source="inferred",
                        bracketed=True,
                    )
        last = i


def assign(entries, labels):
    """Align by bubble position, including bubbles whose text OCR may fail."""
    index = 0
    value = None
    last_bottom = None
    for top, _, _, height, _ in entries:
        direct = False
        while index < len(labels) and labels[index][0] <= top:
            bottom, value = labels[index]
            index += 1
            direct = bool(value) and 2 <= top - bottom <= 64
            if not direct:
                value = None
        if not direct and last_bottom is not None and top - last_bottom > 90:
            value = None
        last_bottom = top + height
        yield (value, "wechat" if direct else "inferred" if value else "unknown")
