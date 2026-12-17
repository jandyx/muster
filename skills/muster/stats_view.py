"""Build the JSON stats view that /muster-stats draws in Claude Code."""
import collections
import datetime
import statistics

from muster import advisor_prediction, auto_summary, stats_groups, stats_summary

TABS = ("Overview", "Repos", "Workers", "Models")
RANGES = ("All time", "Last 7 days", "Last 30 days")
RANGE_KEYS = ("a", "w", "m")  # the pane presses a range by its key
SHADES = "·░▒▓█"
SAMPLE_NOTE = "* fewer than 30 settled: small sample"
MATCHUP_MIN = 10
MATCHUP_NOTE = f"By tier and repo: models that each settled ≥{MATCHUP_MIN} there. Out tok/s uses model generation time (wall time for older runs)."
DAY = datetime.timedelta(days=1)
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def compact(value):
    for unit, suffix in ((10**9, "b"), (10**6, "m"), (1000, "k")):
        if value >= unit:
            return f"{value / unit:.1f}".removesuffix(".0") + suffix
    return f"{value:.0f}"


def first_pass(summary):
    accepted = summary["accepted"]
    return f"{100 * summary['first_pass'] / accepted:.0f}%" if accepted else "-"


def cost(summary, per_accepted=False):
    value = summary["usd"]
    if value is None or (per_accepted and not (summary["accepted"] and summary["per_accepted_priced"])):
        return "-"
    prefix = "≥" if summary["priced_partially"] else ""
    if per_accepted:
        return f"{prefix}${value / summary['accepted']:.2f}"
    dollars = f"{value:.2f}" if 0 < value < 1 else f"{value:.0f}"
    return f"{prefix or '≈'}${dollars}"


def comparison(summary):
    added = summary["lines_added"]
    if added:
        value, verb, unit = added, "added", "lines"
        size, title = 9000, "the original UNIX v6 kernel"
    else:
        value = summary["tokens_in"] + summary["tokens_out"]
        verb, unit = "used", "tokens"
        size, title = 800000, "War and Peace"
    multiple = int(value // size)
    if multiple:
        return f"Workers {verb} ~{multiple}× the {unit} of {title} (~{compact(size)} {unit})"
    return f"Workers {verb} {compact(value)} of the ~{compact(size)} {unit} in {title}."


def advisor_metrics(advisor):
    """One trial per question. Only labelled, decisive scores can be right or wrong."""
    counts = collections.defaultdict(collections.Counter)
    for row in advisor:
        c = counts[row["check"]]
        c["total"] += 1
        if row["outcome"] != "scored":
            c[row["outcome"]] += 1
            continue
        c["valid"] += 1
        prediction = advisor_prediction(row["score"])
        if prediction is None:
            c["uncertain"] += 1
            continue
        c["decisive"] += 1
        actual = row["actual"]
        if actual is None:
            c["pending"] += 1
            continue
        c["verified"] += 1
        c[row["source"]] += 1
        c["positive" if actual else "negative"] += 1
        if prediction == actual:
            c["correct"] += 1
        else:
            c["fn" if actual else "fp"] += 1

    if not counts:
        return []

    def rate(n, total):
        return f"{100 * n / total:.1f}%" if total else "-"

    c = collections.Counter()
    for group in counts.values():
        c.update(group)
    unavailable = c["total"] - c["valid"]
    metrics = [
        ["Decision Advisor", "1 evaluation" if c["total"] == 1 else f"{c['total']} evaluations"],
        ["Valid scores", str(c["valid"])],
        ["Decisive", str(c["decisive"])],
        ["Coverage", rate(c["decisive"], c["valid"])],
        ["Uncertain", str(c["uncertain"])],
        ["Unavailable", f"{unavailable} ({rate(unavailable, c['total'])})"],
        ["Skipped / invalid / discarded", f"{c['skipped']} / {c['invalid']} / {c['discarded']}"],
        ["Pending verification", str(c["pending"])],
        ["Verified", str(c["verified"])],
        ["Auto / manual", f"{c['auto']} / {c['manual']}"],
        ["Correct / incorrect", f"{c['correct']} / {c['fp'] + c['fn']}"],
        ["Accuracy", rate(c["correct"], c["verified"])],
        ["False positive rate", rate(c["fp"], c["negative"])],
        ["False negative rate", rate(c["fn"], c["positive"])],
    ]
    for check, c in sorted(counts.items()):
        metrics.append([f"Advisor: {check}",
                        f"{rate(c['correct'], c['verified'])} accuracy ({c['verified']} verified), "
                        f"{c['uncertain']} uncertain, {c['pending']} pending, "
                        f"{c['total'] - c['valid']} unavailable, FPR {rate(c['fp'], c['negative'])}, "
                        f"FNR {rate(c['fn'], c['positive'])}"])
    return metrics


def range_view(name, records, counts, span, today, goals, advisor=()):
    hotkey = RANGE_KEYS[RANGES.index(name)]
    g = stats_summary(records)
    longest = current = streak = 0
    previous = None
    for date in sorted(counts):
        streak = streak + 1 if previous and date - previous == DAY else 1
        longest = max(longest, streak)
        if date in (today, today - DAY):
            current = streak
        previous = date
    types = list(stats_groups(records, ("type",)))
    favorite = max(types, key=lambda item: len(item[1]))[0][0] if types else "-"
    busiest = max(sorted(counts), key=counts.get).isoformat() if counts else "-"
    attempts = f"{g['attempts'] / g['settled']:.1f}" if g["settled"] else "-"
    minutes = f"{g['median_minutes']:.1f}" if g["median_minutes"] is not None else "-"
    metrics = [
        ["Pieces of work", f"{len(records)} ({g['settled']} settled/{g['open']} open)"],
        ["First pass", first_pass(g)],
        ["Accepted", str(g["accepted"])],
        ["Attempts per work", attempts],
        ["Sent back", str(g["needs_fixes"])],
        ["Claude fixed", str(g["claude_fixed"])],
        ["Blocked", str(g["blocked"])],
        ["Check failed", str(g["check_failed"])],
        ["Outside failures", str(g["outside_failures"])],
        ["Active days", f"{len(counts)}/{span}"],
        ["Busiest day", busiest],
        ["Longest streak", str(longest)],
        ["Favorite worker type", favorite],
        ["Current streak", str(current)],
        ["Median minutes", minutes],
        ["Tokens used", compact(g["tokens_in"] + g["tokens_out"])],
        ["Tokens per accepted", per_accepted(g, g["tokens_in"] + g["tokens_out"])],
    ]
    if goals:
        auto = auto_summary(goals)
        metrics.extend([
            ["Auto goals", auto["goals"]],
            ["Goal success rate", auto["goal_success"]],
            ["Auto wall duration", auto["wall"]],
            ["Auto accepted", str(auto["accepted"])],
            ["Auto task success rate", auto["task_success"]],
            ["Auto decisions", str(auto["decisions"])],
        ])
    metrics.extend(advisor_metrics(advisor))
    usage = f"Input {compact(g['tokens_in'])} · Output {compact(g['tokens_out'])} · Cost {cost(g)}"
    changed = f"Lines +{compact(g['lines_added'])} -{compact(g['lines_removed'])}"
    # Name the rate once so the type comparison reads as a single sentence.
    rates = []
    for (kind,), group in sorted(types, key=lambda item: item[0] != ("codex",)):
        totals = stats_summary(group)
        label = "" if rates else " first pass"
        rates.append(f"{kind} {first_pass(totals)}{label} (n={totals['accepted']})")
    tables = {"Repos": table_view(grouped(records, ("repo", "type")), ["Repo", "Type"], OUTCOMES),
              "Workers": workers_table(records), "Models": models_table(records)}
    small = any(table["has_small"] for table in tables.values())
    return {"name": name, "hotkey": hotkey, "metrics": metrics, "usage": usage + " · " + changed, "types": " · ".join(rates) or None,
            "fun": comparison(g), "tables": tables, "sample_note": SAMPLE_NOTE if small else None}


def per_accepted(g, value):
    return compact(value / g["accepted"]) if g["accepted"] else "-"


def tokens_per_second(group):
    settled = [r for r in group if r["settled"] and r["tokens_out"]]
    api = [r for r in settled if r.get("api_s")]
    if api:
        return f"{sum(r['tokens_out'] for r in api) / sum(r['api_s'] for r in api):.0f}"
    worker = [r for r in settled if r.get("worker_s")]
    if worker:
        return f"{sum(r['tokens_out'] for r in worker) / sum(r['worker_s'] for r in worker):.0f}"
    timed = [r for r in settled if r["minutes"]]
    seconds = sum(r["minutes"] for r in timed) * 60
    return f"{sum(r['tokens_out'] for r in timed) / seconds:.0f}" if seconds else "-"


# Column name, short name, cell. Settled and First pass come first: the pane draws the bar after First pass.
FIELDS = {
    "sent_back": ("Sent back", "Back", lambda g, _: str(g["needs_fixes"])),
    "claude_fixed": ("Claude fixed", "Fix", lambda g, _: str(g["claude_fixed"])),
    "blocked": ("Blocked", "Blk", lambda g, _: str(g["blocked"])),
    "check_failed": ("Check failed", "Chk", lambda g, _: str(g["check_failed"])),
    "outside": ("Outside failures", "Out", lambda g, _: str(g["outside_failures"])),
    "minutes": ("Median minutes", "Min", lambda g, _: f"{g['median_minutes']:.1f}" if g["median_minutes"] is not None else "-"),
    "tokens": ("Tokens/accepted", "Tok/ok", lambda g, _: per_accepted(g, g["tokens_in"] + g["tokens_out"])),
    "tps": ("Out tok/s", "Tok/s", lambda _, group: tokens_per_second(group)),
    "cost": ("Cost/accepted", "$/ok", lambda g, _: cost(g, per_accepted=True)),
}
OUTCOMES = ("sent_back", "claude_fixed", "blocked", "check_failed", "cost")
SPEED = ("check_failed", "outside", "minutes", "tokens", "tps", "cost")


def table_view(groups, labels, fields, note=None):
    """groups: (section or None, key cells, records); a new section starts a titled block of rows."""
    rows = []
    has_small = False
    for section, key, group in groups:
        g = stats_summary(group)
        small = g["settled"] < 30
        has_small |= small
        rate = first_pass(g).rjust(4) + ("*" if small else " ")
        bars = round(10 * g["first_pass"] / g["accepted"]) if g["accepted"] else 0
        cells = [*key, str(g["settled"]), rate, *(FIELDS[f][2](g, group) for f in fields)]
        rows.append({"cells": cells, "bar": bars, "small": small, "section": section})
    return {
        "columns": labels + ["Settled", "First pass"] + [FIELDS[f][0] for f in fields],
        "short": labels + ["Set", "First pass"] + [FIELDS[f][1] for f in fields],
        "keys": len(labels), "rows": rows, "has_small": has_small, "note": note,
    }


def grouped(records, by, section=None):
    return [(section, list(key), group) for key, group in stats_groups(records, by)]


def workers_table(records):
    groups = []
    for (worker,), group in stats_groups(records, ("worker",)):
        models = [r["model"] for r in group]
        groups.append((None, [worker, max(sorted(set(models)), key=models.count)], group))
    return table_view(groups, ["Worker", "Model"], OUTCOMES)


def models_table(records):
    groups = grouped(records, ("model",), "All work")
    for field, label in (("tier", "Same tier"), ("repo", "Same repo")):
        for (value,), part in stats_groups(records, (field,)):
            if value == "-":
                continue
            rivals = [g for g in grouped(part, ("model",), f"{label}: {value}")
                      if sum(r["settled"] for r in g[2]) >= MATCHUP_MIN]
            if len(rivals) > 1:
                groups.extend(rivals)
    # Indent the models under their section titles.
    return table_view([(s, ["  " + k[0]], g) for s, k, g in groups], ["Model"], SPEED, MATCHUP_NOTE)


def view(records, legacy, today, goals=(), advisor=()):
    counts = {}
    for record in records:
        if record["started"]:
            day = record["started"].date()
            if day <= today:
                counts[day] = counts.get(day, 0) + 1
    values = list(counts.values())
    cuts = statistics.quantiles(values, method="inclusive") if len(values) > 1 else []
    days = {day.isoformat(): 1 + sum(count > q for q in cuts) for day, count in counts.items()
            if day > today - 371 * DAY}
    monday = today - today.weekday() * DAY
    weeks = []
    for offset in reversed(range(53)):
        start = monday - offset * 7 * DAY
        end = min(today, start + 6 * DAY)
        weeks.append({"days": [(start + i * DAY).isoformat() for i in range(7)], "month": MONTHS[end.month - 1],
                      "starts_month": start.day == 1 or start.month != end.month,
                      "first_label": (end + 7 * DAY).month == end.month})
    span = (today - min(counts)).days + 1 if counts else 0
    ranges = [range_view(RANGES[0], records, counts, span, today, goals, advisor)]
    for name, span in zip(RANGES[1:], (7, 30)):
        since = today - span * DAY
        recent = [r for r in records if r["started"] and since < r["started"].date() <= today]
        recent_goals = [g for g in goals if since < g["started"].date() <= today]
        recent_advisor = [a for a in advisor if since < a["started"].date() <= today]
        ranges.append(range_view(name, recent, {day: n for day, n in counts.items() if day > since},
                                 span, today, recent_goals, recent_advisor))
    labels = {"tabs": list(TABS), "weekdays": ["Mon", "", "Wed", "", "Fri", "", ""],
              "less": "Less", "more": "More", "shades": SHADES,
              "pane_hint": "the keys shown or tab select · ↑/↓ scroll · esc to prompt"}
    return {"version": 3, "today": today.isoformat(), "days": days, "weeks": weeks, "ranges": ranges, "labels": labels,
            "legacy_note": f"{legacy} pieces from before reviews were recorded are left out." if legacy else None}
