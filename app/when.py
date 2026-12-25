import calendar
import datetime as dt
import re

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
_MONTH = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_MD_NAME = re.compile(rf"\b{_MONTH}\.? (\d{{1,2}})(?:st|nd|rd|th)?\b(?:,? (20\d\d))?")
_MD_DAYFIRST = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)? (?:of )?{_MONTH}\b\.?(?:,? (20\d\d))?")
_MD_NUM = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?\b")
_WD = {"monday": 0, "mon": 0, "tuesday": 1, "tues": 1, "tue": 1, "wednesday": 2, "weds": 2, "wed": 2, "thursday": 3, "thurs": 3, "thur": 3,
       "thu": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6}
_WD_RE = "(" + "|".join(sorted(_WD, key=len, reverse=True)) + ")"
_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
        "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
        "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "forty five": 45, "forty-five": 45, "fifty": 50, "sixty": 60, "ninety": 90,
        "a couple of": 2, "a couple": 2, "half an": 0.5, "half a": 0.5}
_N = r"(\d+(?:\.\d+)?|" + "|".join(sorted(_NUM, key=len, reverse=True)) + ")"
_UNIT = r"(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|wks?|fortnights?|months?|years?)"
_ONE = rf"{_N} ?{_UNIT}(?: and a half)?"
_OFFSET = re.compile(rf"\bin (?:about |around |another )?{_ONE}(?:(?: and)? {_ONE})*\b|\b{_ONE}(?:(?: and)? {_ONE})* from (?:now|today)\b")
_PART_HOURS = {"morning": 9, "first thing": 9, "lunchtime": 12, "lunch time": 12, "afternoon": 15, "evening": 18, "tonight": 20, "night": 20,
               "end of day": 17, "end of the day": 17, "close of business": 17, "eod": 17, "cob": 17}
_PART_RE = re.compile(r"\b(" + "|".join(sorted(_PART_HOURS, key=len, reverse=True)) + r")\b")
_FILLER = set("""a an the at on by of in for and to from due before this coming around about approximately roughly sometime please just exactly
sharp ish o clock time local am pm pst pdt mst mdt cst cdt est edt utc gmt""".split())
_UNREAD = set("""january february march april june july august september october november december jan feb mar apr jun jul aug sep sept oct nov dec
monday tuesday wednesday thursday friday saturday sunday next last week weeks month months year years day days weekend weekends after
every each tomorrow yesterday""".split())
EXAMPLE = "Try 'tomorrow at 9am', 'on the 30th at 3pm' or 'in 2 weeks'."


class DateError(ValueError):
    pass


def _unread(text):
    return DateError(f"I couldn't read the date or time in '{text.strip()[:60]}'. {EXAMPLE}")


def add_months(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return d.replace(year=y, month=m + 1, day=min(d.day, calendar.monthrange(y, m + 1)[1]))


def _safe_date(y, m, d):
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def _yearless(mo, d, base, past_keeps_year):
    this = _safe_date(base.year, mo, d)
    if this and (this >= base or past_keeps_year and (base - this).days <= 60):
        return this
    for year in range(base.year + 1, base.year + 9):
        later = _safe_date(year, mo, d)
        if later:
            return later if mo == 2 and d == 29 or this else None
    return None


def month_day(text, base, past_keeps_year=False):
    s = text.lower()
    m = _MD_NAME.search(s)
    if m:
        mo, d, y = _MONTHS[m.group(1)[:3]], int(m.group(2)), m.group(3)
    else:
        m = _MD_DAYFIRST.search(s)
        if m:
            d, mo, y = int(m.group(1)), _MONTHS[m.group(2)[:3]], m.group(3)
        else:
            m = _MD_NUM.search(s)
            if not m:
                return None
            mo, d, y = int(m.group(1)), int(m.group(2)), m.group(3)
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    if y:
        return _safe_date(int(y) + (2000 if len(y) == 2 else 0), mo, d)
    return _yearless(mo, d, base, past_keeps_year)


def _normal(text):
    s = (text or "").lower().replace("’", "'").replace(",", " ")
    s = re.sub(r"\b([ap])\.m\.?", r"\1m", s)
    s = re.sub(r"[?!;]+|\.(?=\s|$)", " ", s)
    return " ".join(s.split())


class _Found:
    def __init__(self, text):
        self.text = text
        self.s = _normal(text)
        self.iso = None
        self.offset = None
        self.times = []
        self.parts = []
        self.dates = []

    def take(self, pattern):
        m = re.search(pattern, self.s)
        if m:
            self.s = self.s[:m.start()] + " _ " + self.s[m.end():]
        return m

    def each(self, pattern):
        while True:
            m = self.take(pattern)
            if not m:
                return
            yield m

    def leftover_ok(self, loose=False):
        words = re.findall(r"[a-z]+|\d+", self.s)
        if loose:
            return not any(w.isdigit() or w in _UNREAD for w in words)
        return all(w in _FILLER for w in words)

    def empty(self):
        return not (self.iso or self.offset or self.times or self.parts or self.dates)


def _read_offset(found):
    m = found.take(_OFFSET)
    if not m:
        return
    months, days, secs, clock_units, amounts = 0, 0.0, 0.0, False, []
    for n, unit, half in re.findall(rf"{_N} ?{_UNIT}( and a half)?", m.group(0)):
        v = (float(n) if n[0].isdigit() else _NUM[n]) + (0.5 if half else 0)
        amounts.append(v)
        if unit.startswith(("sec", "min", "h")):
            clock_units = True
            secs += v * (1 if unit.startswith("sec") else 60 if unit.startswith("min") else 3600)
        elif unit.startswith(("mon", "year")):
            if v != int(v):
                raise _unread(found.text)
            months += int(v) * (12 if unit.startswith("year") else 1)
        else:
            days += v * (7 if unit.startswith(("w",)) else 14 if unit.startswith("fort") else 1)
    if max(amounts) > 5000 or months > 120:
        raise DateError("That time is out of range.")
    found.offset = {"months": months, "days": days, "secs": secs, "clock": clock_units, "amounts": amounts}


def _clock_value(txt):
    h, _, mi = txt.partition(":")
    return int(h), int(mi or 0)


def _add_time(found, h, mi, ap, explicit):
    if mi > 59 or h > 23:
        raise DateError("That doesn't look like a valid time.")
    if ap:
        if not 1 <= h <= 12:
            raise DateError("With am/pm the hour must be 1 to 12.")
        h = h % 12 + (12 if ap == "pm" else 0)
    bare = not ap and not explicit and 1 <= h <= 12
    found.times.append((h, mi, bare))


def _read_times(found):
    for m in found.each(r"(?:\b(?:at|from) )?\b(\d{1,2}(?::\d\d)?) ?(am|pm)? ?(?:-|–|to|until|till) ?(\d{1,2}(?::\d\d)?) ?(am|pm)\b"):
        (h, mi), (h2, _) = _clock_value(m.group(1)), _clock_value(m.group(3))
        ap = m.group(2) or m.group(4)
        if not m.group(2) and h % 12 > h2 % 12:
            ap = "am" if ap == "pm" else "pm"
        _add_time(found, h, mi, ap, False)
    for m in found.each(r"(?:\bat |@ ?)?(?<![\d:/.])(\d{1,2})(?::(\d\d))?(?::\d\d)? ?(am|pm)(?![a-z])"):
        _add_time(found, int(m.group(1)), int(m.group(2) or 0), m.group(3), False)
    for m in found.each(r"(?:\b(?:12 )?)\b(noon|midday|midnight)\b"):
        found.times.append((0 if m.group(1) == "midnight" else 12, 0, False))
    for m in found.each(r"(?:\bat )?(?<![\d/.])\b(\d{1,2}):(\d\d)(?::\d\d)?\b"):
        h = int(m.group(1))
        _add_time(found, h, int(m.group(2)), None, h == 0 or h > 12)
    for m in found.each(r"(?:\bat |@ ?)(\d{1,2})(?: ?o'?clock)?(?![\d/:]|st\b|nd\b|rd\b|th\b|\.\d)\b|\b(\d{1,2}) ?o'?clock\b"):
        _add_time(found, int(m.group(1) or m.group(2)), 0, None, False)


def _read_iso(found, now):
    m = found.take(r"\b(\d{4}-\d{2}-\d{2})(?:[t ](\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)(z|[+-]\d\d:?\d\d)?)?\b")
    if not m:
        return
    try:
        day = dt.date.fromisoformat(m.group(1))
        if not m.group(2):
            found.dates.append(("date", day))
            return
        h, mi = map(int, m.group(2).split(":")[:2])
        at = dt.datetime.combine(day, dt.time(h, mi), tzinfo=now.tzinfo if now else None)
        zone = m.group(3)
        if zone and at.tzinfo:
            at = dt.datetime.fromisoformat(f"{m.group(1)}T{h:02d}:{mi:02d}{'+00:00' if zone == 'z' else zone}").astimezone(at.tzinfo)
    except ValueError:
        raise _unread(found.text) from None
    found.iso = at


def _read_dates(found, base, past_keeps_year):
    for pattern in (_MD_NAME, _MD_DAYFIRST, _MD_NUM):
        for m in found.each(pattern):
            day = month_day(m.group(0), base, past_keeps_year)
            if not day:
                raise DateError(f"There is no date '{m.group(0)}'. {EXAMPLE}")
            found.dates.append(("date", day))
    monday = base + dt.timedelta(days=7 - base.weekday())
    for m in found.each(rf"\b(?:the )?end of (?:(this|next) |the )?(week|month|year|{_MONTH[1:-1]})\b|\b(eow|eom|eoy)\b"):
        which, unit = m.group(1), m.group(2) or {"eow": "week", "eom": "month", "eoy": "year"}[m.group(3)]
        if unit == "week":
            start = monday if which == "next" else monday - dt.timedelta(days=7)
            day = start + dt.timedelta(days=4)
            if day < base:
                day = start + dt.timedelta(days=6)
        elif unit == "month":
            first = add_months(base.replace(day=1), 1 if which == "next" else 0)
            day = first.replace(day=calendar.monthrange(first.year, first.month)[1])
        elif unit == "year":
            day = dt.date(base.year + (1 if which == "next" else 0), 12, 31)
        else:
            mo = _MONTHS[unit[:3]]
            year = base.year + (1 if mo < base.month else 0)
            day = dt.date(year, mo, calendar.monthrange(year, mo)[1])
        found.dates.append(("date", day))
    if found.take(r"\b(?:the )?day after tomorrow\b"):
        found.dates.append(("date", base + dt.timedelta(days=2)))
    for _ in found.each(r"\b(?:tomorrow|tmrw|tmr)\b"):
        found.dates.append(("date", base + dt.timedelta(days=1)))
    for _ in found.each(r"\byesterday\b"):
        found.dates.append(("date", base - dt.timedelta(days=1)))
    m = found.take(r"\b(today|tonight|this (?:morning|afternoon|evening))\b")
    if m:
        found.dates.append(("date", base))
        if m.group(1) != "today":
            found.parts.append(m.group(1).split()[-1])
    for m in found.each(r"\b(?:(this|next|the) )?weekend\b"):
        if m.group(1) == "next":
            day = monday + dt.timedelta(days=5)
        else:
            day = base if base.weekday() >= 5 else base + dt.timedelta(days=5 - base.weekday())
        found.dates.append(("date", day))
    month_shift = None
    m = found.take(r"\b(?:the )?(\d{1,2})(?:st|nd|rd|th)(?: of)? (next|this) month\b|\b(next|this) month (?:on )?the (\d{1,2})(?:st|nd|rd|th)?\b")
    if m:
        number = int(m.group(1) or m.group(4))
        month_shift = 1 if (m.group(2) or m.group(3)) == "next" else 0
        first = add_months(base.replace(day=1), month_shift)
        day = _safe_date(first.year, first.month, number)
        if not day:
            raise DateError(f"There is no day {number} in {first:%B}. {EXAMPLE}")
        found.dates.append(("date", day))
    for _ in found.each(r"\bnext week\b"):
        found.dates.append(("week", monday))
    for _ in found.each(r"\bnext month\b"):
        found.dates.append(("date", add_months(base, 1)))
    for _ in found.each(r"\bnext year\b"):
        found.dates.append(("date", add_months(base, 12)))
    for m in found.each(r"\b(?:the )?(\d{1,2})(?:st|nd|rd|th)\b|\bthe (\d{1,2})\b"):
        number = int(m.group(1) or m.group(2))
        days = []
        for shift in range(14):
            first = add_months(base.replace(day=1), shift)
            day = _safe_date(first.year, first.month, number)
            if day and day >= base:
                days.append(day)
            if len(days) == 2:
                break
        if not days:
            raise DateError(f"There is no day {number} in any month. {EXAMPLE}")
        found.dates.append(("ordinal", days))
    for m in found.each(rf"\b(?:(this coming|this|next|coming) )?{_WD_RE}\b"):
        found.dates.append(("weekday", (_WD[m.group(2)], m.group(1) or "")))


def _scan(text, now, base, past_keeps_year=False):
    found = _Found(text)
    _read_iso(found, now)
    _read_offset(found)
    _read_dates(found, base, past_keeps_year)
    _read_times(found)
    for m in found.each(_PART_RE):
        found.parts.append(m.group(1))
    return found


def _day_choices(found, base):
    kinds = {}
    for kind, value in found.dates:
        kinds.setdefault(kind, []).append(value)
    if found.offset:
        if found.dates:
            raise _unread(found.text)
        o = found.offset
        return [add_months(base, o["months"]) + dt.timedelta(days=int(o["days"]))]
    weekdays = kinds.get("weekday", [])
    if len(weekdays) > 1:
        raise DateError(f"I can only use one day at a time. {EXAMPLE}")
    exact = set(kinds.get("date", []))
    if len(exact) > 1 or len(kinds.get("ordinal", [])) > 1:
        raise DateError(f"I found more than one date in '{found.text.strip()[:60]}'. {EXAMPLE}")
    if "week" in kinds:
        if exact or "ordinal" in kinds:
            raise _unread(found.text)
        return [kinds["week"][0] + dt.timedelta(days=weekdays[0][0] if weekdays else 0)]
    if exact:
        if "ordinal" in kinds:
            raise _unread(found.text)
        return list(exact)
    if "ordinal" in kinds:
        return kinds["ordinal"][0]
    if weekdays:
        index, how = weekdays[0]
        ahead = (index - base.weekday()) % 7
        if how == "next":
            return [base + dt.timedelta(days=ahead or 7)]
        if how == "this":
            return [base + dt.timedelta(days=ahead)]
        return [base + dt.timedelta(days=ahead)] + ([base + dt.timedelta(days=7)] if not ahead else [])
    return []


def _past(text):
    return re.search(rf"\b(yesterday|ago|last (?:night|week|month|year|{'|'.join(DAYS)}))\b", _normal(text))


def due_date(text, base, loose=False):
    if not _normal(text):
        return base
    if re.search(rf"\b(ago|last (?:night|week|month|year|{'|'.join(DAYS)}))\b", _normal(text)):
        raise DateError(f"That date is in the past. {EXAMPLE}")
    found = _scan(text, None, base, past_keeps_year=True)
    now_words = found.take(r"\b(?:right now|now|asap|today)\b")
    if not found.leftover_ok(loose) or (found.empty() and not now_words):
        raise _unread(text)
    if found.iso:
        return found.iso.date()
    days = _day_choices(found, base)
    if not days:
        return base
    how = found.dates[0][1][1] if found.dates and found.dates[0][0] == "weekday" else ""
    return days[-1] if len(days) > 1 and found.dates[0][0] == "weekday" and how != "this" else days[0]


def has_date(text, base):
    found = _scan(text, None, base, past_keeps_year=True)
    return bool(found.dates or found.iso or found.offset)


def _hours_for(found, hour):
    part = found.parts[0] if found.parts else ""
    if part in ("morning", "first thing"):
        return [(0, hour % 12)]
    if part in ("tonight", "night"):
        return [(1, hour % 12)] if hour % 12 < 5 else [(0, hour % 12 + 12)]
    if part:
        return [(0, hour % 12 + 12)]
    return [(0, h) for h in (hour % 12, hour % 12 + 12) if h >= 7]


def moment(text, now, loose=False, literal=False):
    now = now.replace(second=0, microsecond=0)
    if not _normal(text):
        raise DateError("I need a time, like 'in 20 minutes' or 'at 3pm'.")
    if _past(text):
        raise DateError("That time is in the past. When should I remind you?")
    found = _scan(text, now, now.date())
    if not found.leftover_ok(loose):
        raise _unread(text)
    if len(set(found.times)) > 1:
        raise DateError(f"I found more than one time in '{text.strip()[:60]}'. {EXAMPLE}")
    o = found.offset
    if o and o["clock"]:
        if found.dates or found.times or found.iso:
            raise _unread(text)
        seconds = o["secs"]
        day = add_months(now, o["months"]) + dt.timedelta(days=o["days"])
        return day + dt.timedelta(minutes=max(1, round(seconds / 60)))
    if found.iso:
        if found.dates or found.times:
            raise _unread(text)
        if found.iso <= now:
            raise DateError("That time has already passed.")
        return found.iso
    clock = found.times[0] if found.times else None
    if not clock and found.parts:
        clock = (_PART_HOURS[found.parts[0]], 0, False)
    if not clock:
        if o:
            if found.dates:
                raise _unread(text)
            return add_months(now, o["months"]) + dt.timedelta(days=o["days"])
        raise DateError("I couldn't tell what time you mean. Try 'in 20 minutes', 'at 3pm' or 'tomorrow at 9am'.")
    hour, minute, bare = clock
    days = _day_choices(found, now.date())
    given = bool(days)
    days = days or [now.date(), now.date() + dt.timedelta(days=1)]
    if bare and not (literal and not found.parts):
        hours = _hours_for(found, hour)
    elif hour == 0 and found.parts and found.parts[0] in ("tonight", "night"):
        hours = [(1, 0)]
    else:
        hours = [(0, hour)]
    for day in days:
        for extra, h in hours:
            at = dt.datetime.combine(day + dt.timedelta(days=extra), dt.time(h, minute), tzinfo=now.tzinfo)
            if at > now:
                return at
    if given:
        raise DateError("That time has already passed.")
    raise DateError("I couldn't work out that time. Try 'at 3pm' or 'tomorrow at 9am'.")


_REPEATS = re.compile(r"\b(every|each|daily|everyday|nightly|weekly|weekdays|weekends|(?:mon|tues|wednes|thurs|fri|satur|sun)days)\b")
_UNSUPPORTED = re.compile(r"\b(?:every|each) (?:other|second|third|\d+|two|three|few)\b|\b(monthly|yearly|hourly|fortnightly|biweekly)\b|"
                          r"\b(?:every|each) (?:hour|minute|month|year)\b")
_NEED_CLOCK = "I need a time like 8am or 7:30."


def _repeating(text, now):
    found = _Found(text)
    _read_times(found)
    days = set()
    if found.take(r"\bweekdays?\b"):
        days |= {0, 1, 2, 3, 4}
    if found.take(r"\bweekends?\b"):
        days |= {5, 6}
    for m in found.each(rf"\b{_WD_RE}s?\b"):
        days.add(_WD[m.group(1)])
    nightly = found.take(r"\b(?:every|each) (?=morning|evening|night\b|afternoon)|\bnightly\b")
    if found.take(r"\b(?:daily|everyday|(?:every|each) day)\b") or nightly:
        days |= set(range(7))
    for m in found.each(_PART_RE):
        found.parts.append(m.group(1))
    weekly = found.take(r"\b(?:weekly|(?:every|each) week)\b")
    for _ in found.each(r"\b(?:every|each)\b"):
        pass
    if not found.leftover_ok():
        raise _unread(text)
    if len(set(found.times)) > 1:
        raise DateError("I can only use one time per schedule. Add a second schedule for the other time.")
    if found.times and not (found.times[0][2] and not found.parts and not _has_meridiem(text)):
        hour, minute, bare = found.times[0]
        if bare and found.parts:
            hour = _hours_for(found, hour)[0][1]
    elif not found.times and found.parts:
        hour, minute = _PART_HOURS[found.parts[0]], 0
    else:
        raise DateError(_NEED_CLOCK)
    if not days:
        if not weekly:
            raise _unread(text)
        today = dt.datetime.combine(now.date(), dt.time(hour, minute), tzinfo=now.tzinfo)
        days = {(now.weekday() + (0 if today > now else 1)) % 7}
    return {"kind": "weekly", "days": sorted(days), "time": f"{hour:02d}:{minute:02d}"}


def _has_meridiem(text):
    return bool(re.search(r"\d ?(?:am|pm)(?![a-z])|\d:\d\d", _normal(text)))


def schedule(text, now):
    s = _normal(text)
    if not s:
        raise DateError(_NEED_CLOCK)
    if _UNSUPPORTED.search(s):
        raise DateError("I can only repeat daily or on set weekdays. Try 'every day at 8am' or 'fridays at 3pm'.")
    if _REPEATS.search(s):
        return _repeating(text, now)
    found = _scan(text, now, now.date())
    o = found.offset
    if o:
        if min(o["amounts"]) <= 0 or max(o["amounts"]) > 400:
            raise DateError("That time is out of range.")
    elif not found.leftover_ok():
        raise _unread(text)
    elif found.times and found.times[0][2] and not found.parts and not _has_meridiem(text):
        raise DateError(_NEED_CLOCK)
    elif not (found.times or found.parts or found.iso):
        raise DateError(_NEED_CLOCK if found.dates or found.empty() else _unread(text).args[0])
    return {"kind": "once", "at": moment(text, now, literal=_has_meridiem(text)).isoformat()}
