"""Local time labels from WeChat. Never use the collection clock as a send time."""

import re
import unicodedata
from datetime import datetime, timedelta

WEEK = "一二三四五六日"
ENGLISH = dict(
    zip(
        ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"),
        ("星期" + d for d in WEEK),
        strict=True,
    )
)
ENGLISH.update({name[:3]: value for name, value in ENGLISH.items()})
ENGLISH.update(today="今天", yesterday="昨天")

CLOCK = re.compile(
    r"(?:(今天|昨天|前天|(?:星期|周)[一二三四五六日天])|(?:(\d{4})[年./-])?(\d{1,2})[月./-](\d{1,2})日?)?"
    r"(凌晨|早上|上午|中午|下午|晚上)?(\d{1,2}):(\d{2})"
)


def parse_label(text, now, *, live=True):
    clean = "".join(unicodedata.normalize("NFKC", text).split())
    clean = (
        clean.replace("\u200b", "")
        .replace("禮拜", "星期")
        .replace("週", "周")
        .replace("礼拜", "星期")
    )
    clean = re.sub(r"^[a-zA-Z]+", lambda m: ENGLISH.get(m[0].lower(), m[0]), clean)
    # A weekday printed next to a calendar date is a consistency check.
    weekday = re.search(r"(?<=日)\(?(?:星期|周)([一二三四五六日天])\)?", clean)
    if weekday:
        clean = clean[: weekday.start()] + clean[weekday.end() :]
    suffix = re.search(r"(?i)(am|pm)$", clean)
    if suffix:
        clean = clean[:-2]
    # Repair only inside a clock-shaped suffix of a centered label.
    clean = re.sub(r"[Oo０〇]", "0", clean)
    clean = re.sub(r"[Il丨]", "1", clean)
    clean = re.sub(r"(?<=\d)[∶﹕](?=\d{2}$)", ":", clean)

    hit = CLOCK.fullmatch(clean)
    if not hit:
        return None
    day, year, month, date, period, hour, minute = hit.groups()
    if not live and not year:
        return None
    hour = int(hour)
    if suffix:
        if period or not 1 <= hour <= 12:
            return None
        period = "上午" if suffix[0].lower() == "am" else "下午"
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
            weekday_index = WEEK.index(day[-1].replace("天", "日"))
            when -= timedelta(days=(now.weekday() - weekday_index) % 7 or 7)
        elif day in ("昨天", "前天"):
            when -= timedelta(days=1 if day == "昨天" else 2)
    except ValueError:
        return None
    if weekday and (
        not month or when.weekday() != WEEK.index(weekday[1].replace("天", "日"))
    ):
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
        # A standalone colon is often shorter than the adjacent digits.
        min_height = 3 if t.strip() in (":", "：", "∶") else 7
        if not min_height <= h * height <= 24 or abs(x + w / 2 - 0.5) * width > 140:
            continue
        for i, (part, px, py, pw, ph, conf) in enumerate(lines):
            if (
                abs(py + ph / 2 - y - h / 2) * height <= 3
                and -2 <= (x - px - pw) * width <= 20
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
        if value and any(
            other_x + other_w <= x
            and 0 <= (x - other_x - other_w) * width <= 36
            and abs(other_y + other_h / 2 - y - h / 2) * height <= 4
            for _, other_x, other_y, other_w, other_h, _ in lines
        ):
            value = None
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
