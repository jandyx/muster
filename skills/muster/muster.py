#!/usr/bin/env python3
"""Muster worker runner: run one task on one configured worker and record what happened.

    muster.py run <worker[,worker…]> <task-dir> <cwd> [--after A,B] [--priority N] [--check CMD] [--retry-of TASK-DIR]
                                              [--tier low|standard|high] [--goal-id ID]
                                              queue until deps are done and one of the workers has a free slot
                                              (first in the list wins a tie), then run prompt.md on it; then run
                                              CMD (sh -c, in cwd) and fail the task if it fails;
                                              --goal-id binds the launch to an active auto goal (required while
                                              one is active for this session; terminal goals are refused forever);
                                              exit 3 refused (`only`, `routing`, or auto limit/state), 5 dependency
                                              failed, 1 the worker reported BLOCKED or NEEDS_CONTEXT
    muster.py wait <task-dir>                 wait for a detached task to finish (or mark it lost), print its
                                              runner.log and exit with the task's exit code (2 if no meta/status)
    muster.py cancel <task-dir> [reason]      stop a queued or running task; status becomes "canceled: reason"
    muster.py recheck <task-dir> [--check CMD]
                                              rerun the done check of a check-failed task (defaults to meta's
                                              check_cmd); updates status to done on pass
    muster.py watch <run-dir> [--stall-min N] wait until every task has finished, a running worker's log has been
                                              silent for N minutes (default 10), or its context reaches 80% of its
                                              window, and say which (with any open tool call on a stall); stops nothing
    muster.py advise plan <task-dir> <repo> <tier> <scope> <complexity> <overlap>
    muster.py advise monitor|result <task-dir>
    muster.py advise progress <session>       record optional local evaluation scores; never act on them
    muster.py advise pending                 list unverified decisive questions without scores
    muster.py advise label <ref> <candidate> <check> yes|no|clear
                                              record or clear the observed answer locally
    muster.py usage <task-dir>                (re)compute <task-dir>/usage for a finished task
    muster.py worktree <repo> <task-id> [--base REF]
                                              pick or create a reusable slot worktree (<repo>-muster-<n>, up to
                                              `slots`, default 3) on muster/<task-id> at REF (default HEAD), keeping
                                              ignored build output; exit 4 when all slots are busy
    muster.py clean [--days N] [--apply [--only PATH]]
                                              write settled work to the stats ledger, then list what could be
                                              removed (logs and work files of 1 MB and up in runs untouched for N
                                              days, default 14; task worktrees and reusable slots with build output
                                              size; muster/* branches). Without --apply deletes nothing; --apply
                                              trims those runs (keeping the run folders and every file the pane
                                              reads), removes only merged, clean non-slot task worktrees and merged
                                              muster/* branches (--only limits it to one worktree and its branch,
                                              and trims no runs) and never removes slot worktrees
    muster.py worktrees <session-id>            JSON for the pane: each worktree that session's tasks ran in, with
                                              its state (in use, dirty, unmerged, merged, removed), commits not in
                                              the trunk and size. Read-only: git status, git log and du
    muster.py stats [--days N] [--since D] [--until D] [--by FIELDS | --json]
                                              group work by repo, type, tier, worker or model; filter by run
                                              folder age and first attempt's start date or time. Use --json
                                              for the stats screen's view model. Reads the ledger
                                              (~/.muster/ledger.db, config `ledger`) so stats outlive deleted
                                              runs; `stats --json`, `stats --by` with `repo`, and `clean` write
                                              settled work to it. Auto goals are selected by start time.
    muster.py auto start <session> --goal-file PATH [--title T] [--hours N | --until DATETIME] [--max-tasks N]
                                              [--budget-tokens N] [--acceptance-total N]
                                              start a managed auto goal for <session>, archiving any ended goal
                                              (--budget-tokens is a pre-launch gate on recorded worker tokens, not
                                              an absolute ceiling)
    muster.py auto cycle <session> progress|verified_wait|no_progress [--blocker KEY] [--acceptance K]
                                              record one auto loop cycle, update streaks and acceptance progress
    muster.py auto decide <session> [--task T] [--question Q] [--choice C] --why W [--alternatives A] [--risk R]
                                              atomically append one decision entry to decisions.jsonl
    muster.py auto status <session> [--json]  read-only live status (remaining time, tasks, attempts, worker tokens)
    muster.py auto end <session> complete|blocked|stopped --reason TEXT [--summary-file PATH]
                                              end an active auto goal and cancel its queued/running tasks (refuses
                                              runner-owned limit statuses and overwriting *_limited states)
    muster.py workers [--worker NAME] [--json] [--refresh]
                                              list worker quota (5m cache; --refresh bypasses)
    muster.py detect                          JSON: Codex homes and claude-like CLIs found on this machine
    muster.py doctor                          check the config; exit 1 when something is wrong

Config: ~/.muster/config.json (MUSTER_CONFIG overrides). Prices: prices.json at the repo
root, overridden key by key by ~/.muster/prices.json. Events: ~/.muster/events.jsonl
(config `events`, append-only). Standard library only.
"""
import collections
import concurrent.futures
import contextlib
import datetime
import email.utils
import fcntl
import filecmp
import fnmatch
import functools
import glob
import hashlib
import http.client
import json
import math
import os
import re
import shutil
import shlex
import signal
import sqlite3
import stat
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

HOME = os.path.expanduser("~")
CONFIG = os.path.expanduser(os.environ.get("MUSTER_CONFIG", "~/.muster/config.json"))
REPO_PRICES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "prices.json")
USER_PRICES = os.path.expanduser("~/.muster/prices.json")
# Task ids are directory names and triple as the pane label, `--after` name and worktree branch suffix, so they
# follow the usual slug rule (DNS-1123 label, same as k8s resource names and Docker tags).
TASK_ID = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
TIERS = ("low", "standard", "high")
# Failure kinds that say nothing about the task: rerun at the same tier, and do not count the attempt as a round.
NOT_TASK = ("provider", "infra", "interrupted")


def expand(p):
    return os.path.expanduser(os.path.expandvars(p))


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


# A string, or a `//` comment up to the end of the line. Comments go; strings stay, so `"https://…"` survives.
# hooks/register.tsx strips comments with the same pattern.
JSON_COMMENT = re.compile(r'"(?:\\.|[^"\\\n])*"|//[^\n]*')


def load_config():
    try:
        with open(CONFIG, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        sys.exit(f"muster: no config at {CONFIG} (copy examples/config.example.json there)")
    except (OSError, ValueError) as e:  # unreadable, a directory, not UTF-8
        sys.exit(f"muster: cannot read {CONFIG}: {e}")
    try:
        cfg = json.loads(JSON_COMMENT.sub(lambda m: m[0] if m[0][0] == '"' else "", text))
    except ValueError as e:
        sys.exit(f"muster: {CONFIG} is not valid JSON: {e}")
    if not isinstance(cfg, dict):
        sys.exit(f"muster: {CONFIG} must hold a JSON object")
    return cfg


def tier_config(cfg, name):
    """The settings for `--tier name`; exits when the name is unknown or the config has no such tier."""
    if name not in TIERS:
        sys.exit(f"muster: --tier {name}: expected one of {', '.join(TIERS)}")
    tiers = cfg.get("tiers") or {}
    if name not in tiers:
        sys.exit(f"muster: --tier {name}: no tiers.{name} in {CONFIG}")
    if not isinstance(tiers[name], dict):
        sys.exit(f"muster: --tier {name}: tiers.{name} is not an object; run doctor")
    return tiers[name]


def tier_args(tier, name, kind):
    """A tier's extra arguments for this worker: the worker's own key wins over its type's, as caps do."""
    args = (tier or {}).get("args") or {}
    return args.get(name, args.get(kind, []))


def load_prices():
    prices = load_json(REPO_PRICES, {})
    prices.update(load_json(USER_PRICES, {}))
    return prices


def read_text(path, limit=None):
    with open(path, "rb") as f:
        return f.read(limit).decode("utf-8", "replace") if limit else f.read().decode("utf-8", "replace")


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def read_meta(task):
    try:
        text = read_text(os.path.join(task, "meta"))
    except OSError:
        return {}
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


def append_meta(task, **kv):
    with open(os.path.join(task, "meta"), "a") as f:
        for k, v in kv.items():
            f.write(f"{k}={v}\n")


DEFAULT_EVENTS = "~/.muster/events.jsonl"


def _optional_config():
    cfg_file = expand(os.environ.get("MUSTER_CONFIG", "~/.muster/config.json"))
    try:
        with open(cfg_file, encoding="utf-8") as f:
            text = f.read()
        cfg = json.loads(JSON_COMMENT.sub(lambda m: m[0] if m[0][0] == '"' else "", text))
    except (OSError, ValueError, RecursionError):
        return {}
    return cfg if isinstance(cfg, dict) else {}


def events_path(cfg=None):
    if cfg is None:
        cfg = _optional_config()
    raw = DEFAULT_EVENTS if "events" not in cfg else cfg["events"]
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"expected a path string, got {raw!r}")
    return expand(raw)


def task_ref(task):
    p = os.path.abspath(task)
    return f"{os.path.basename(os.path.dirname(p))}/{os.path.basename(p)}"


def log_event(task, event, *, cfg=None, **fields):
    path = cfg.get("events", DEFAULT_EVENTS) if isinstance(cfg, dict) else DEFAULT_EVENTS
    try:
        path = events_path(cfg)
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        line = (json.dumps({"ts": now(), "task": task_ref(task), "event": event, **fields},
                           ensure_ascii=False) + "\n").encode("utf-8")
        fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o666)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
    except (OSError, ValueError, TypeError) as e:
        print(f"muster: events {path}: {e}", file=sys.stderr)


# ---------- pricing ----------

def price_for(prices, model):
    return prices.get(re.sub(r"\[.*?\]$", "", model or ""))  # deepseek-flash[1m] -> deepseek-flash


def is_peak(p, when_utc):
    # shortcut: the task's start time picks peak/off-peak for the whole task; public holidays are ignored.
    if "peak" not in p or when_utc.weekday() >= 5:
        return False
    return any(a <= when_utc.hour < b for a, b in p.get("peak_utc_weekdays", []))


def cost(rate, inp, cached, out):
    return ((inp - cached) * rate["input"] + cached * rate["cached"] + out * rate["output"]) / 1e6


QUOTA_CACHE_TTL = 5 * 60
QUOTA_ERR_TTL = 60
QUOTA_BACKOFFS = (60, 120, 300, 900, 3600)
QUOTA_LIVE_TIMEOUT = 5
AGY_USAGE_TIMEOUT = 15
CODEX_USAGE_URL = "https://chatgpt.com/backend-api/wham/usage"
DEEPSEEK_BALANCE_URL = "https://api.deepseek.com/user/balance"
OPENCODE_GO_USAGE_URL = "https://opencode.ai/inference/go/v1/usage"
BALANCE_BUCKETS = {"deepseek": "balance", "opencode-go": "opencode-go"}


def _parse_iso_utc(text):
    if not isinstance(text, str) or not text:
        return 0
    try:
        dt = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        ts = dt.timestamp()
        datetime.datetime.fromtimestamp(ts)
        return ts
    except (ValueError, OverflowError, OSError):
        return 0


def _window_label(seconds=None, name=None):
    if name == "5h":
        return "5h"
    if name == "weekly":
        return "7d"
    if isinstance(seconds, (int, float)) and seconds > 0:
        if seconds >= 86400:
            return f"{round(seconds / 86400)}d"
        if seconds >= 3600:
            return f"{round(seconds / 3600)}h"
    return str(name or "")


def _clean_percent(value):
    clamped = max(0.0, min(100.0, float(value)))
    rounded = round(clamped, 1)
    return int(rounded) if rounded == int(rounded) else rounded


def _pick_bottleneck(windows):
    return min(windows, key=lambda w: (w["left_percent"], -(w.get("resets_at") or 0)))


def _has_usable_credits(credits):
    if not isinstance(credits, dict):
        return False
    return bool(credits.get("unlimited") or (credits.get("has_credits") and not credits.get("overage_limit_reached")))


def codex_billing(home):
    # A ChatGPT login is a subscription (no per-token bill); an API key is metered.
    auth = load_json(os.path.join(home, "auth.json"), {})
    return "subscription" if auth.get("auth_mode") == "chatgpt" else "metered"


def codex_rollouts(home, session_id=""):
    return glob.iglob(os.path.join(home, "sessions", "**", f"rollout-*{session_id}.jsonl"), recursive=True)


def _rollout_snapshot_from_limits(limits, observed):
    windows = []
    for w in (limits.get("primary"), limits.get("secondary")):
        if (isinstance(w, dict) and type(w.get("used_percent")) in (int, float)
                and 0 <= w["used_percent"] <= sys.float_info.max
                and type(w.get("resets_at")) in (float, int)):
            try:
                datetime.datetime.fromtimestamp(w["resets_at"])
            except (ValueError, OverflowError, OSError):
                continue
            used = w["used_percent"]
            left = _clean_percent(100.0 - used)
            mins = w.get("window_minutes")
            label = _window_label(seconds=mins * 60 if isinstance(mins, (int, float)) else None)
            windows.append({"label": label, "left_percent": left, "used_percent": used, "resets_at": w["resets_at"]})
    if not windows:
        return None
    window = _pick_bottleneck(windows)
    has_credits = _has_usable_credits(limits.get("credits"))
    reached = limits.get("rate_limit_reached_type") is not None or (window["left_percent"] <= 0 and not has_credits)
    return {
        "left_percent": window["left_percent"],
        "used_percent": window["used_percent"],
        "resets_at": window["resets_at"],
        "reached": reached,
        "plan": limits.get("plan_type"),
        "observed": observed,
        "source": "rollout",
        "credits": has_credits,
        "windows": [{"label": w["label"], "left_percent": w["left_percent"], "resets_at": w["resets_at"]}
                    for w in windows],
    }


@functools.lru_cache(maxsize=64)
def rollout_quota(path, mtime_ns, size):
    limit = 512 * 1024
    with open(path, "rb") as f:
        f.seek(max(0, size - limit))
        lines = f.read(limit).splitlines()
    observed = mtime_ns / 1_000_000_000
    fallback = None
    for line in reversed(lines):
        if b'"rate_limits"' not in line:
            continue
        try:
            pending = [json.loads(line)]
        except (ValueError, RecursionError):
            continue
        while pending:
            node = pending.pop()
            if isinstance(node, list):
                pending.extend(node)
            if not isinstance(node, dict):
                continue
            limits = node.get("rate_limits")
            if not isinstance(limits, dict):
                pending.extend(node.values())
                continue
            snap = _rollout_snapshot_from_limits(limits, observed)
            if not snap:
                continue
            limit_id = limits.get("limit_id")
            if limit_id in (None, "codex"):
                return snap
            if fallback is None:
                fallback = snap
    return fallback


def codex_rollout_quota(home, now_ts=None):
    newest = None
    for path in codex_rollouts(home):
        try:
            stat = os.stat(path)
        except OSError:
            continue
        if newest is None or stat.st_mtime_ns > newest[1]:
            newest = (path, stat.st_mtime_ns, stat.st_size)
    try:
        snapshot = rollout_quota(*newest) if newest else None
    except OSError:
        return None
    current = time.time() if now_ts is None else now_ts
    return snapshot if snapshot and snapshot["resets_at"] > current else None


def parse_codex_usage(body, now_ts=None):
    if not isinstance(body, dict):
        return None
    current = time.time() if now_ts is None else now_ts
    rl = body.get("rate_limit")
    if not isinstance(rl, dict):
        return None
    windows = []
    for w in (rl.get("primary_window"), rl.get("secondary_window")):
        if not isinstance(w, dict) or type(w.get("used_percent")) not in (int, float):
            continue
        if not (0 <= w["used_percent"] <= sys.float_info.max):
            continue
        resets_at = w.get("reset_at")
        if type(resets_at) not in (int, float):
            after = w.get("reset_after_seconds")
            resets_at = current + after if type(after) in (int, float) else 0
        if resets_at:
            try:
                datetime.datetime.fromtimestamp(resets_at)
            except (ValueError, OverflowError, OSError):
                continue
        used = w["used_percent"]
        left = _clean_percent(100.0 - used)
        label = _window_label(seconds=w.get("limit_window_seconds"))
        windows.append({"label": label, "left_percent": left, "used_percent": used, "resets_at": resets_at})
    if not windows:
        return None
    window = _pick_bottleneck(windows)
    has_credits = _has_usable_credits(body.get("credits"))
    allowed = rl.get("allowed")
    if allowed is False:
        reached = True
    elif allowed is True:
        reached = False
    else:
        reached = (bool(rl.get("limit_reached"))
                   or body.get("rate_limit_reached_type") is not None
                   or (window["left_percent"] <= 0 and not has_credits))
    return {
        "left_percent": window["left_percent"],
        "used_percent": window["used_percent"],
        "resets_at": window["resets_at"],
        "reached": reached,
        "plan": body.get("plan_type"),
        "observed": current,
        "source": "live",
        "credits": has_credits,
        "windows": [{"label": w["label"], "left_percent": w["left_percent"], "resets_at": w["resets_at"]}
                    for w in windows],
    }


def _codex_auth_tokens(home):
    auth = load_json(os.path.join(home, "auth.json"), {})
    if not isinstance(auth, dict) or auth.get("auth_mode") != "chatgpt":
        return None
    tokens = auth.get("tokens")
    if not isinstance(tokens, dict):
        return None
    access = tokens.get("access_token")
    if not isinstance(access, str) or not access.strip():
        return None
    account_id = tokens.get("account_id")
    return access.strip(), account_id.strip() if isinstance(account_id, str) else ""


def fetch_codex_live_quota(home, *, timeout=QUOTA_LIVE_TIMEOUT, opener=urllib.request.urlopen):
    creds = _codex_auth_tokens(home)
    if not creds:
        return None
    access, account_id = creds
    headers = {
        "Authorization": f"Bearer {access}",
        "User-Agent": "codex-cli",
        "Accept": "application/json",
    }
    if account_id:
        headers["ChatGPT-Account-Id"] = account_id
    req = urllib.request.Request(CODEX_USAGE_URL, headers=headers)
    with opener(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8", errors="replace"))
    return parse_codex_usage(body)


def parse_deepseek_balance(body):
    if not isinstance(body, dict):
        raise ValueError("malformed DeepSeek balance response")
    available = body.get("is_available")
    if not isinstance(available, bool):
        raise ValueError("malformed DeepSeek balance: is_available")
    infos = body.get("balance_infos")
    if not isinstance(infos, list) or not infos or not isinstance(infos[0], dict):
        raise ValueError("malformed DeepSeek balance: balance_infos")
    first = infos[0]
    currency = first.get("currency")
    if not isinstance(currency, str) or not currency.strip():
        raise ValueError("malformed DeepSeek balance: currency")
    raw_total = first.get("total_balance")
    if isinstance(raw_total, bool) or not isinstance(raw_total, (str, int, float)):
        raise ValueError("malformed DeepSeek balance: total_balance")
    total = float(raw_total)
    if not math.isfinite(total):
        raise ValueError("malformed DeepSeek balance: total_balance")
    return {"available": available, "currency": currency.strip(), "total": total}


def parse_opencode_go_usage(body, *, now_ts=None):
    usage = body.get("usage") if isinstance(body, dict) else None
    windows = []
    for name, label in (("rolling", "5h"), ("weekly", "7d"), ("monthly", "month")):
        meter = usage.get(name) if isinstance(usage, dict) else None
        if not isinstance(meter, dict) or meter.get("status") not in ("ok", "rate-limited"):
            raise ValueError(f"malformed OpenCode Go meter: {name}")
        used = meter.get("percent")
        reset = _parse_iso_utc(meter.get("resetsAt"))
        if type(used) is not int or not 0 <= used <= 100 or reset <= 0:
            raise ValueError(f"malformed OpenCode Go usage: {name}")
        left = 0 if meter["status"] == "rate-limited" else 100 - used
        windows.append({"label": label, "left_percent": left, "resets_at": reset})
    main = _pick_bottleneck(windows)
    return {
        "left_percent": main["left_percent"], "resets_at": main["resets_at"],
        "reached": main["left_percent"] == 0, "plan": "OpenCode Go", "source": "live",
        "observed": time.time() if now_ts is None else now_ts, "windows": windows,
    }


def _fetch_balance_json(key_file, url, timeout, opener):
    with open(expand(key_file)) as f:
        key = next((line.strip() for line in f if line.strip()), "")
    if not key:
        raise ValueError("empty balance key file")
    if key.startswith("oc_sk_") != (url == OPENCODE_GO_USAGE_URL):
        raise ValueError("balance key does not match provider")
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "Muster/1.0"})
    req.add_unredirected_header("Authorization", f"Bearer {key}")
    try:
        with opener(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        e.close()
        raise


def fetch_deepseek_balance(key_file, *, timeout=QUOTA_LIVE_TIMEOUT, opener=urllib.request.urlopen):
    return parse_deepseek_balance(_fetch_balance_json(key_file, DEEPSEEK_BALANCE_URL, timeout, opener))


def fetch_opencode_go_usage(key_file, *, now_ts=None, timeout=QUOTA_LIVE_TIMEOUT, opener=urllib.request.urlopen):
    body = _fetch_balance_json(key_file, OPENCODE_GO_USAGE_URL, timeout, opener)
    return parse_opencode_go_usage(body, now_ts=now_ts)


def balance_provider(worker):
    path = worker.get("balanceKeyFile")
    if worker.get("type") != "claude" or not isinstance(path, str) or not path.strip():
        return None
    provider = worker.get("balanceProvider", "deepseek")
    return provider if isinstance(provider, str) and provider in BALANCE_BUCKETS else None


def agy_model_group(args):
    model = ""
    items = list(args or [])
    for i, a in enumerate(items):
        if a in ("--model", "-m") and i + 1 < len(items):
            model = items[i + 1]
        elif a.startswith("--model="):
            model = a.split("=", 1)[1]
    if re.search(r"claude|gpt|openai|\bo[134]\b", model, re.I):
        return "3p"
    return "gemini"


def parse_agy_usage(groups, args=(), observed=None):
    if not isinstance(groups, list) or not groups:
        return None
    target = agy_model_group(args)
    chosen = None
    for g in groups:
        if not isinstance(g, dict):
            continue
        buckets = g.get("buckets") or []
        ids = [str(b.get("id", "")) for b in buckets if isinstance(b, dict)]
        name = str(g.get("name", "")).lower()
        if target == "3p" and (any(i.startswith("3p-") for i in ids) or "claude" in name or "gpt" in name):
            chosen = g
            break
        if target == "gemini" and (any(i.startswith("gemini-") for i in ids) or "gemini" in name):
            chosen = g
            break
    if chosen is None:
        chosen = groups[0] if isinstance(groups[0], dict) else None
    if not chosen:
        return None
    windows = []
    for b in chosen.get("buckets") or []:
        if not isinstance(b, dict) or b.get("disabled") is True:
            continue
        frac = b.get("remaining_fraction")
        if type(frac) not in (int, float):
            continue
        left = round(max(0.0, min(1.0, float(frac))) * 100)
        resets_at = _parse_iso_utc(b.get("reset_time"))
        label = _window_label(name=b.get("window"))
        windows.append({"label": label, "left_percent": left, "used_percent": 100 - left, "resets_at": resets_at})
    if not windows:
        return None
    window = _pick_bottleneck(windows)
    obs = time.time() if observed is None else observed
    plan = "claude/gpt" if target == "3p" else "gemini"
    return {
        "left_percent": window["left_percent"],
        "used_percent": window["used_percent"],
        "resets_at": window["resets_at"],
        "reached": window["left_percent"] <= 0,
        "plan": plan,
        "observed": obs,
        "source": "live",
        "credits": False,
        "windows": [{"label": w["label"], "left_percent": w["left_percent"], "resets_at": w["resets_at"]}
                    for w in windows],
    }


def fetch_agy_live_usage(command, *, timeout=AGY_USAGE_TIMEOUT):
    r = subprocess.run([command, "usage", "--json"], stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"agy usage exited {r.returncode}")
    data = json.loads(r.stdout)
    cmd = data.get("command") if isinstance(data, dict) else None
    groups = (cmd.get("data") or {}).get("groups") if isinstance(cmd, dict) and cmd.get("name") == "usage" else None
    if data.get("status") != "SUCCESS" or not isinstance(groups, list):
        raise ValueError("unrecognized agy usage output")
    return groups


def _live_snapshot_valid(snapshot, now_ts):
    if not isinstance(snapshot, dict) or type(snapshot.get("left_percent")) not in (int, float):
        return False
    resets_at = snapshot.get("resets_at") or 0
    return resets_at == 0 or resets_at > now_ts


def codex_quota(home, *, cache_entry=None, now_ts=None):
    current = time.time() if now_ts is None else now_ts
    rollout = codex_rollout_quota(home, now_ts=current)
    live = cache_entry.get("snapshot") if isinstance(cache_entry, dict) else None
    if not _live_snapshot_valid(live, current):
        live = None
    if live and rollout:
        return rollout if rollout["observed"] > live.get("observed", 0) else live
    return live or rollout


def agy_quota(worker, *, cache_entry=None, now_ts=None):
    if not isinstance(cache_entry, dict):
        return None
    groups = cache_entry.get("groups")
    if not isinstance(groups, list):
        return None
    current = time.time() if now_ts is None else now_ts
    obs = cache_entry.get("observed") or cache_entry.get("fetched_at") or current
    snap = parse_agy_usage(groups, worker.get("args", []), observed=obs)
    return snap if _live_snapshot_valid(snap, current) else None


def quota_cache(runs):
    data = load_json(os.path.join(runs, ".quota-cache.json"), {})
    if not isinstance(data, dict) or data.get("version") != 1:
        data = {}
    return {
        "version": 1,
        "codex": data["codex"] if isinstance(data.get("codex"), dict) else {},
        "agy": data["agy"] if isinstance(data.get("agy"), dict) else {},
        "balance": data["balance"] if isinstance(data.get("balance"), dict) else {},
        "opencode-go": data["opencode-go"] if isinstance(data.get("opencode-go"), dict) else {},
    }


def _parse_retry_after(err, now_ts):
    headers = getattr(err, "headers", None)
    raw = headers.get("Retry-After") if headers else None
    if not isinstance(raw, str) or not raw.strip():
        return 0.0
    raw = raw.strip()
    try:
        return max(0.0, min(3600.0, float(raw)))
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return max(0.0, min(3600.0, dt.timestamp() - now_ts))
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _cache_entry_fresh(entry, now_ts, *, force=False):
    if not isinstance(entry, dict):
        return False
    hard_wait = entry.get("hard_wait_until")
    if isinstance(hard_wait, (int, float)) and hard_wait > now_ts:
        return True
    if force:
        return False
    fetched = entry.get("fetched_at")
    if type(fetched) not in (int, float):
        return False
    if "error" in entry:
        retry_until = entry.get("retry_until")
        if isinstance(retry_until, (int, float)):
            return now_ts < retry_until
        return (now_ts - fetched) < QUOTA_ERR_TTL
    return (now_ts - fetched) < QUOTA_CACHE_TTL


def refresh_quota_cache(cfg, runs, names=None, *, force=False, now_ts=None,
                        codex_fetcher=fetch_codex_live_quota, agy_fetcher=fetch_agy_live_usage,
                        balance_fetcher=fetch_deepseek_balance):
    current = time.time() if now_ts is None else now_ts
    cache = quota_cache(runs)
    workers_cfg = cfg.get("workers") or {}
    targets = []
    seen = set()
    for name in (names if names is not None else workers_cfg.keys()):
        w = workers_cfg.get(name)
        if not isinstance(w, dict):
            continue
        kind = w.get("type")
        if kind == "codex":
            home = expand(w.get("codexHome", "~/.codex"))
            if ("codex", home) not in seen and _codex_auth_tokens(home):
                seen.add(("codex", home))
                if not _cache_entry_fresh(cache["codex"].get(home), current, force=force):
                    targets.append(("codex", home))
        elif kind == "agy":
            cmd = expand(w.get("command", "agy")) if w.get("command") else shutil.which("agy")
            if cmd and ("agy", cmd) not in seen:
                seen.add(("agy", cmd))
                if not _cache_entry_fresh(cache["agy"].get(cmd), current, force=force):
                    targets.append(("agy", cmd))
        elif kind == "claude":
            provider = balance_provider(w)
            if not provider:
                continue
            bucket = BALANCE_BUCKETS[provider]
            key_path = expand(w["balanceKeyFile"])
            if (bucket, key_path) not in seen:
                seen.add((bucket, key_path))
                if not _cache_entry_fresh(cache[bucket].get(key_path), current, force=force):
                    targets.append((bucket, key_path))
    if not targets:
        return cache

    def error_entry(prev, ts, reason, err=None):
        failures = (prev.get("failures") if isinstance(prev.get("failures"), int) else 0) + 1
        backoff = QUOTA_BACKOFFS[min(failures - 1, len(QUOTA_BACKOFFS) - 1)]
        retry_after = _parse_retry_after(err, ts) if err is not None else 0.0
        entry = {
            "fetched_at": ts,
            "error": short(reason, 120),
            "failures": failures,
            "retry_until": ts + max(backoff, retry_after),
        }
        if isinstance(err, urllib.error.HTTPError) and err.code == 429 and retry_after > 0:
            entry["hard_wait_until"] = ts + retry_after
        # Keep the last good snapshot/groups on transient errors (stale-while-revalidate).
        for keep in ("snapshot", "groups", "observed"):
            if keep in prev:
                entry[keep] = prev[keep]
        return entry

    def probe(item):
        kind, key = item
        ts = time.time() if now_ts is None else now_ts
        prev = cache[kind].get(key) if isinstance(cache[kind].get(key), dict) else {}
        try:
            if kind == "codex":
                snap = codex_fetcher(key)
                if snap:
                    return kind, key, {"fetched_at": ts, "snapshot": snap}
                return kind, key, error_entry(prev, ts, "empty")
            if kind in ("balance", "opencode-go"):
                snap = balance_fetcher(key) if kind == "balance" else fetch_opencode_go_usage(key, now_ts=ts)
                if snap:
                    return kind, key, {"fetched_at": ts, "observed": ts, "snapshot": snap}
                return kind, key, error_entry(prev, ts, "empty")
            groups = agy_fetcher(key)
            return kind, key, {"fetched_at": ts, "observed": ts, "groups": groups}
        except Exception as e:
            try:
                return kind, key, error_entry(prev, ts, redact(str(e)), e)
            finally:
                if isinstance(e, urllib.error.HTTPError):
                    e.close()

    updates = []
    if len(targets) == 1:
        updates.append(probe(targets[0]))
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(targets))) as pool:
            updates = list(pool.map(probe, targets))

    os.makedirs(runs, exist_ok=True)
    with open(os.path.join(runs, ".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        merged = quota_cache(runs)
        for kind, key, entry in updates:
            merged[kind][key] = entry
        path = os.path.join(runs, ".quota-cache.json")
        with open(path + ".tmp", "w") as f:
            json.dump(merged, f)
        os.replace(path + ".tmp", path)
    return merged


def _codex_api_seconds(first_ts, last_ts, tool_spans):
    if first_ts is None or last_ts is None or last_ts <= first_ts:
        return None
    tool_spans.sort()
    merged = []
    for a, b in tool_spans:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    api_s = (last_ts - first_ts) - sum(b - a for a, b in merged)
    return round(api_s, 1) if api_s > 0 else None


def _pos_int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None


def _nonneg_int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def _read_new_lines(path, state, *, final=True):
    """Lines appended to `path` since state['offset']; when not `final`, holds back any trailing incomplete line."""
    if state is not None and state.get("path") != path:
        state["path"] = path
        state["offset"] = 0
    offset = state.get("offset", 0) if state is not None else 0
    try:
        size = os.path.getsize(path)
    except OSError:
        return []
    if size < offset:
        offset = 0
    if size == offset:
        return []
    try:
        with open(path, "rb") as f:
            f.seek(offset)
            chunk = f.read()
    except OSError:
        return []
    if not chunk:
        return []
    if not final:
        nl = chunk.rfind(b"\n")
        if nl == -1:
            return []
        chunk = chunk[:nl]
        new_offset = offset + nl + 1
    else:
        new_offset = offset + len(chunk)
    if state is not None:
        state["offset"] = new_offset
    return chunk.decode("utf-8", "replace").splitlines()


def _codex_ctx_step(pl):
    if pl.get("type") != "token_count":
        return None, None
    info = pl.get("info")
    if not isinstance(info, dict):
        return None, None
    last = info.get("last_token_usage")
    ctx = _pos_int(last.get("input_tokens")) if isinstance(last, dict) else None
    win = _pos_int(info.get("model_context_window"))
    return ctx, win


def _claude_ctx_step(o):
    typ = o.get("type")
    ctx, model, model_usage = None, None, None
    if typ == "system" and o.get("subtype") == "init":
        if isinstance(o.get("model"), str) and o["model"]:
            model = o["model"]
    elif typ == "assistant":
        msg = o.get("message")
        if isinstance(msg, dict):
            if isinstance(msg.get("model"), str) and msg["model"]:
                model = msg["model"]
            u = msg.get("usage")
            if isinstance(u, dict) and any(
                k in u for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
            ):
                total = (
                    _nonneg_int(u.get("input_tokens"))
                    + _nonneg_int(u.get("cache_read_input_tokens"))
                    + _nonneg_int(u.get("cache_creation_input_tokens"))
                )
                if total > 0:
                    ctx = total
    if typ == "result" or "modelUsage" in o:
        mu = o.get("modelUsage")
        if isinstance(mu, dict):
            model_usage = mu
    return ctx, model, model_usage


def _claude_ctx_window(model, model_usage):
    if isinstance(model_usage, dict):
        if isinstance(model, str) and isinstance(model_usage.get(model), dict):
            cw = _pos_int(model_usage[model].get("contextWindow"))
            if cw is not None:
                return cw
        cws = [_pos_int(u.get("contextWindow")) for u in model_usage.values() if isinstance(u, dict)]
        cws = [w for w in cws if w is not None]
        if cws:
            return max(cws)
    if isinstance(model, str) and model.lower().endswith("[1m]"):
        return 1_000_000
    if isinstance(model_usage, dict) and any(isinstance(k, str) and k.lower().endswith("[1m]") for k in model_usage):
        return 1_000_000
    return None


def _agy_ctx_step(o):
    if o.get("event") != "step_update":
        return None
    su = o.get("step_update")
    if not isinstance(su, dict):
        return None
    u = su.get("usage")
    if not isinstance(u, dict) or ("input_tokens" not in u and "cache_read_tokens" not in u):
        return None
    total = _nonneg_int(u.get("input_tokens")) + _nonneg_int(u.get("cache_read_tokens"))
    return total if total > 0 else None


def ctx_codex(task, home, state=None, *, final=True):
    """(now, peak, window) per-call context tokens from a codex task's rollout."""
    st = state if state is not None else {}
    now_tok, peak_tok, win = st.get("now", 0), st.get("peak", 0), st.get("window")
    path = st.get("path")
    if not path:
        try:
            log = read_text(os.path.join(task, "log.txt"))
        except OSError:
            return now_tok, peak_tok, win
        m = re.search(r"^session id: (\S+)", log, re.M)
        path = next(codex_rollouts(home, m.group(1)), None) if m else None
        if not path:
            return now_tok, peak_tok, win
    for line in _read_new_lines(path, st, final=final):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        pl = d.get("payload")
        if not isinstance(pl, dict):
            continue
        c, w = _codex_ctx_step(pl)
        if c is not None:
            now_tok = c
            if c > peak_tok:
                peak_tok = c
        if w is not None:
            win = w
    st["now"], st["peak"], st["window"] = now_tok, peak_tok, win
    return now_tok, peak_tok, win


def ctx_claude(task, state=None, *, final=True):
    """(now, peak, window) per-call context tokens from a claude task's stream.jsonl."""
    st = state if state is not None else {}
    now_tok, peak_tok = st.get("now", 0), st.get("peak", 0)
    model, model_usage = st.get("model"), st.get("model_usage")
    path = os.path.join(task, "stream.jsonl")
    for line in _read_new_lines(path, st, final=final):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if not isinstance(o, dict):
            continue
        c, m, mu = _claude_ctx_step(o)
        if m:
            model = m
        if mu is not None:
            model_usage = mu
        if c is not None:
            now_tok = c
            if c > peak_tok:
                peak_tok = c
    st["now"], st["peak"], st["model"], st["model_usage"] = now_tok, peak_tok, model, model_usage
    return now_tok, peak_tok, _claude_ctx_window(model, model_usage)


def ctx_agy(task, state=None, *, final=True):
    """(now, peak, window) per-call context tokens from an agy task's stream.jsonl."""
    st = state if state is not None else {}
    now_tok, peak_tok = st.get("now", 0), st.get("peak", 0)
    path = os.path.join(task, "stream.jsonl")
    for line in _read_new_lines(path, st, final=final):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if not isinstance(o, dict):
            continue
        c = _agy_ctx_step(o)
        if c is not None:
            now_tok = c
            if c > peak_tok:
                peak_tok = c
    st["now"], st["peak"] = now_tok, peak_tok
    return now_tok, peak_tok, None


def _worker_ctx_window(worker):
    return _pos_int(worker.get("contextWindow")) if isinstance(worker, dict) else None


def task_ctx(task, kind, worker=None, state=None, *, final=True):
    worker = worker if isinstance(worker, dict) else {}
    if kind == "codex":
        now_tok, peak_tok, win = ctx_codex(task, expand(worker.get("codexHome", "~/.codex")), state=state, final=final)
    elif kind == "agy":
        now_tok, peak_tok, win = ctx_agy(task, state=state, final=final)
    else:
        now_tok, peak_tok, win = ctx_claude(task, state=state, final=final)
    override = _worker_ctx_window(worker)
    if override is not None:
        win = override
    return now_tok, peak_tok, win


def write_ctx(task, now_tok, peak_tok, window):
    tmp = os.path.join(task, "ctx.tmp")
    with open(tmp, "w") as f:
        json.dump({"now": now_tok, "peak": peak_tok, "window": window}, f)
    os.replace(tmp, os.path.join(task, "ctx"))


def fmt_tokens(n):
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{round(n / 1_000)}k"
    return str(n)


def usage_codex(task, home, prices, billing):
    log = read_text(os.path.join(task, "log.txt"))
    m = re.search(r"^session id: (\S+)", log, re.M)
    path = next(codex_rollouts(home, m.group(1)), None) if m else None
    if not path:
        return None
    model, prev, p, usd = "?", None, None, 0.0
    tot = dict(input=0, cached=0, output=0, reasoning=0)
    first_ts, last_ts, starts, tool_spans = None, None, {}, []
    ctx_peak, ctx_win = 0, None
    for line in read_text(path).splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        ts = _parse_iso_utc(d.get("timestamp"))
        if ts:
            if first_ts is None:
                first_ts = ts
            last_ts = ts
        pl = d.get("payload") or {}
        if isinstance(pl, dict):
            if d.get("type") == "response_item" and ts:
                pt, cid = pl.get("type"), pl.get("call_id")
                if pt in ("function_call", "custom_tool_call") and cid:
                    starts[cid] = ts
                elif pt in ("function_call_output", "custom_tool_call_output") and cid in starts:
                    t0 = starts.pop(cid)
                    if ts > t0:
                        tool_spans.append((t0, ts))
            if isinstance(pl.get("model"), str):
                model, p = pl["model"], price_for(prices, pl["model"])
            c, w = _codex_ctx_step(pl)
            if c is not None and c > ctx_peak:
                ctx_peak = c
            if w is not None:
                ctx_win = w
            info = pl.get("info") if pl.get("type") == "token_count" else None
        else:
            info = None
        if not info:
            continue
        total = info["total_token_usage"]["total_tokens"]
        if total == prev:  # the same count emitted twice
            continue
        prev = total
        last = info["last_token_usage"]
        inp, cached, out = last["input_tokens"], last["cached_input_tokens"], last["output_tokens"]
        tot["input"] += inp
        tot["cached"] += cached
        tot["output"] += out
        tot["reasoning"] += last.get("reasoning_output_tokens", 0)
        if p:
            rate = p["long"] if "long" in p and inp > p.get("long_context_over", 1 << 62) else p
            usd += cost(rate, inp, cached, out)
    res = dict(model=model, **tot, usd=round(usd, 4) if p else None, billing=billing)
    api_s = _codex_api_seconds(first_ts, last_ts, tool_spans)
    if api_s:
        res["api_s"] = api_s
    if ctx_peak > 0:
        res["ctx_peak"] = ctx_peak
    if ctx_win is not None:
        res["ctx_window"] = ctx_win
    return res


def usage_claude(task, prices, billing, started_utc):
    # Reads `claude -p --output-format stream-json` (last "result" line) or plain json output.
    d = None
    ctx_peak, ctx_model, ctx_mu = 0, None, None
    for line in read_text(os.path.join(task, "stream.jsonl")).splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            o = json.loads(line)
        except ValueError:
            continue
        c, m, mu = _claude_ctx_step(o)
        if m:
            ctx_model = m
        if mu is not None:
            ctx_mu = mu
        if c is not None and c > ctx_peak:
            ctx_peak = c
        if o.get("type") == "result" or (d is None and "modelUsage" in o):
            d = o
    if d is None:
        return None
    with open(os.path.join(task, "result.md"), "w") as f:
        f.write(d.get("result") or "")
    tot = dict(input=0, cached=0, output=0, reasoning=0)
    usd, priced, models, peak = 0.0, True, [], False
    for model, u in (d.get("modelUsage") or {}).items():
        models.append(model)
        cached = u.get("cacheReadInputTokens", 0)
        inp = u.get("inputTokens", 0) + u.get("cacheCreationInputTokens", 0) + cached
        out = u.get("outputTokens", 0)
        tot["input"] += inp
        tot["cached"] += cached
        tot["output"] += out
        tot["reasoning"] += u.get("thinkingTokens", 0)
        p = price_for(prices, model)
        if p:
            pk = is_peak(p, started_utc)
            peak = peak or pk
            usd += cost(p["peak"] if pk else p, inp, cached, out)
        elif u.get("costBasis") not in (None, "unknown") and u.get("costUSD") is not None:
            usd += u["costUSD"]  # Claude Code priced a model it knows
        else:
            priced = False
    res = dict(model=",".join(models) or "?", **tot, usd=round(usd, 4) if priced else None,
               billing=billing, peak=peak, is_error=bool(d.get("is_error")))
    api_ms = d.get("duration_api_ms")
    if isinstance(api_ms, (int, float)) and api_ms > 0:
        res["api_s"] = round(api_ms / 1000.0, 1)
    ctx_win = _claude_ctx_window(ctx_model, ctx_mu)
    if ctx_peak > 0:
        res["ctx_peak"] = ctx_peak
    if ctx_win is not None:
        res["ctx_window"] = ctx_win
    return res


def usage_agy(task, prices, billing, model):
    # Reads `agy --output-format stream-json`: the final {"event": "result"} line. agy's input_tokens leave out cache reads.
    d = None
    api_s = 0.0
    ctx_peak = 0
    for line in read_text(os.path.join(task, "stream.jsonl")).splitlines():
        try:
            o = json.loads(line) if line.startswith("{") else {}
        except ValueError:
            continue
        c = _agy_ctx_step(o)
        if c is not None and c > ctx_peak:
            ctx_peak = c
        if o.get("event") == "result" and isinstance(o.get("result"), dict):
            d = o["result"]
        su = o.get("step_update")
        if (isinstance(su, dict) and su.get("state") == "DONE"
                and su.get("step_type") == "agent_response"
                and isinstance(su.get("duration_seconds"), (int, float)) and su["duration_seconds"] > 0):
            api_s += float(su["duration_seconds"])
    if d is None:
        return None
    with open(os.path.join(task, "result.md"), "w") as f:
        f.write(d.get("response") or "")
    u = d.get("usage") or {}
    cached = u.get("cache_read_tokens", 0)
    tot = dict(input=u.get("input_tokens", 0) + cached, cached=cached, output=u.get("output_tokens", 0),
               reasoning=u.get("thinking_tokens", 0))
    p = price_for(prices, model)
    res = dict(model=model or "?", **tot, usd=round(cost(p, tot["input"], cached, tot["output"]), 4) if p else None,
               billing=billing, peak=False, is_error=d.get("status") != "SUCCESS")
    if api_s > 0:
        res["api_s"] = round(api_s, 1)
    if ctx_peak > 0:
        res["ctx_peak"] = ctx_peak
    return res


def record_model(task, kind):
    """meta `model` and `effort`, from the worker's own log: codex prints `model:` and `reasoning effort:`
    in a header after its banner (MCP errors can precede it, and no banner means no header); a claude worker names its model in the stream's init event."""
    found = {}
    try:
        if kind == "codex":
            text = read_text(os.path.join(task, "log.txt"))
            banner = re.search(r"^OpenAI Codex", text, re.M)
            head = text[banner.start():][:8192] if banner else ""
            for key, label in (("model", "model"), ("effort", "reasoning effort")):
                hit = re.search(rf"^{label}: (\S+)", head, re.M)
                if hit:
                    found[key] = hit[1]
        else:
            with open(os.path.join(task, "stream.jsonl"), errors="replace") as f:
                for _, line in zip(range(200), f):
                    o = json.loads(line) if line.startswith("{") else {}
                    if o.get("type") == "system" and o.get("subtype") == "init" and isinstance(o.get("model"), str):
                        found["model"] = o["model"]
                        break
    except (OSError, ValueError):
        pass
    if found:
        append_meta(task, **found)


def write_usage(task, cfg):
    meta = read_meta(task)
    worker = cfg["workers"].get(meta.get("worker", ""), {})
    prices = load_prices()
    started = datetime.datetime.strptime(meta["started"], "%Y-%m-%d %H:%M:%S").astimezone(datetime.timezone.utc)
    if meta.get("type") == "codex":
        home = expand(worker.get("codexHome", "~/.codex"))
        u = usage_codex(task, home, prices, worker.get("billing") or codex_billing(home))
    elif meta.get("type") == "agy":
        u = usage_agy(task, prices, worker.get("billing", "subscription"), meta.get("model", ""))
    else:
        u = usage_claude(task, prices, meta.get("billing") or _worker_billing(worker), started)
        if u and meta.get("balance_provider"):
            u["balance_provider"] = meta["balance_provider"]
    if u:
        override = _worker_ctx_window(worker)
        if override is not None:
            u["ctx_window"] = override
        with open(os.path.join(task, "usage"), "w") as f:
            json.dump(u, f)
    return u


# ---------- guards ----------

DEFAULT_CAPS = {"codex": 3, "claude": 5, "agy": 3}
DEFAULT_MIN_FREE_GB = 10
TYPES = ("codex", "claude", "agy")
STREAM_TYPES = ("claude", "agy")  # workers that write stream.jsonl


def _cwd_matches(cwd, globs):
    paths = {os.path.abspath(cwd), os.path.realpath(cwd)}
    pats = [os.path.abspath(expand(g)) for g in globs]
    return any(fnmatch.fnmatch(p, pat) or fnmatch.fnmatch(p, pat + "/*") for p in paths for pat in pats)


def allowed_here(cfg, name, cwd):
    # `only`: a fenced worker runs only where one of its globs matches the cwd (as given or resolved).
    globs = (cfg.get("only") or {}).get(name)
    return not globs or _cwd_matches(cwd, globs)


def route_workers(cfg, cwd):
    """The first `routing` entry matching the cwd gives the workers a task there may use; None when no entry matches."""
    for r in cfg.get("routing") or []:
        if isinstance(r, dict) and isinstance(r.get("match"), str) and (r["match"] == "*" or _cwd_matches(cwd, [r["match"]])):
            return r.get("workers") or []
    return None


def pid_alive(pid):
    if pid <= 0:  # no pid recorded; kill(0) would signal our own process group and look alive
        return False
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def running_on(cfg, name):
    # Tasks of this worker still running: status says so and the runner's pid is alive.
    runs = expand(cfg.get("runsDir", "~/.muster/runs"))
    n = 0
    for meta in glob.glob(os.path.join(runs, "*", "*", "meta")):
        task = os.path.dirname(meta)
        m = read_meta(task)
        if m.get("worker") != name or "finished" in m:
            continue
        try:
            status = read_text(os.path.join(task, "status")).strip()
        except OSError:
            continue
        if status == "running" and pid_alive(int(m.get("pid", "0") or 0)):
            n += 1
    return n


LOST_STATUS = "failed: lost (runner exited without a final status)"


def meta_pid(m):
    try:
        return int(m.get("pid", "0") or 0)
    except ValueError:
        return 0


def live(m, status):
    # A queued or running task whose runner process is still there.
    return status.startswith(("queued", "running")) and "finished" not in m and pid_alive(meta_pid(m))


def _is_lost(task):
    try:
        status = read_text(os.path.join(task, "status")).strip()
    except OSError:
        return False
    m = read_meta(task)
    return status.startswith(("queued", "running")) and "finished" not in m and not pid_alive(meta_pid(m))


def reap_lost(task, cfg=None):
    """When a queued or running task's runner pid is gone without a final status, mark it failed: lost."""
    if not _is_lost(task):
        return False
    time.sleep(0.05)  # re-read once after a short pause so a runner rewriting meta/status is not misread as lost
    if not _is_lost(task):
        return False
    append_meta(task, failure="interrupted")
    log_event(task, "lost", cfg=cfg)
    finish(task, 1, LOST_STATUS, cfg=cfg)
    return True


def dep_state(task, after, cfg=None):
    """'ready' when every task in `after` (sibling ids) is done, 'wait: …' while one is not, 'broken: …' when one never will be."""
    waiting = []
    for dep in after:
        d = os.path.join(os.path.dirname(task), dep)
        reap_lost(d, cfg=cfg)
        try:
            status = read_text(os.path.join(d, "status")).strip()
        except OSError:
            status = ""
        if status == "done":
            continue
        if status.startswith("failed: lost"):
            return f"broken: {dep} lost"
        if status.startswith(("failed", "canceled")):
            return f"broken: {dep} {status.split(':')[0]}"
        if status.startswith(("queued", "running")) and not live(read_meta(d), status):
            return f"broken: {dep} lost"
        waiting.append(dep)
    return f"wait: {', '.join(waiting)}" if waiting else "ready"


def queue_head(cfg, name):
    # Queued tasks that may start on this worker and whose deps are done, in start order:
    # higher priority first, then first queued.
    runs = expand(cfg.get("runsDir", "~/.muster/runs"))
    ready = []
    for meta in glob.glob(os.path.join(runs, "*", "*", "meta")):
        task = os.path.dirname(meta)
        m = read_meta(task)
        if name not in m.get("workers", "").split(","):
            continue
        try:
            status = read_text(os.path.join(task, "status")).strip()
        except OSError:
            continue
        after = [a for a in m.get("after", "").split(",") if a]
        if status.startswith("queued") and live(m, status) and dep_state(task, after, cfg=cfg) == "ready":
            ready.append((-int(m.get("priority", "0") or 0), m.get("queued", ""), os.path.realpath(task)))
    return [t for _, _, t in sorted(ready)]


def cap_of(cfg, name):
    caps, kind = cfg.get("caps") or {}, cfg["workers"][name]["type"]
    return int(caps.get(name, caps.get(kind, DEFAULT_CAPS.get(kind, 3))))


ENGLISH_MONTHS = {name: number for number, month in enumerate(
    "january february march april may june july august september october november december".split(), 1)
    for name in (month, month[:3])}


def quota_retry_at(line, now):
    match = re.search(r"\btry again at\s+(?:([A-Za-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?,\s+(\d{4})\s+)?"
                      r"(\d{1,2}):(\d{2})\s+([AP]M)\b", line, re.I)
    if not match:
        return None
    month, day, year, hour, minute, period = match.groups()
    if not 1 <= int(hour) <= 12:
        return None
    try:
        local_time = datetime.time(int(hour) % 12 + (12 if period.upper() == "PM" else 0), int(minute))
        if month:
            number = ENGLISH_MONTHS.get(month.lower())
            if number is None:
                return None
            date = datetime.date(int(year), number, int(day))
            return datetime.datetime.combine(date, local_time).timestamp()
        retry = datetime.datetime.combine(now.date(), local_time)
        if retry <= now:
            retry += datetime.timedelta(days=1)
        return retry.timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def quota_records(runs):
    records = load_json(os.path.join(runs, ".quota.json"), {})
    if not isinstance(records, dict):
        return {}
    current = time.time()
    return {name: row for name, row in records.items() if isinstance(row, dict)
            and isinstance(row.get("until"), (int, float)) and row["until"] > current}


def _write_quota_records(runs, records):
    path = os.path.join(runs, ".quota.json")
    with open(path + ".tmp", "w") as f:
        json.dump(records, f)
    os.replace(path + ".tmp", path)


def clear_quota_records(runs, names):
    if not names or not os.path.exists(os.path.join(runs, ".quota.json")):
        return
    with open(os.path.join(runs, ".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        records = quota_records(runs)
        changed = False
        for name in names:
            if name in records:
                del records[name]
                changed = True
        if changed:
            _write_quota_records(runs, records)


def record_quota(runs, name, worker, line):
    current = datetime.datetime.now()
    now_ts = current.timestamp()
    # A rate limit (429, "too many requests", a per-minute quota) passes in moments; a spent quota does not.
    brief = not EXHAUSTED.search(line) or bool(re.search(r"per.?minute|per.?second", line, re.I))
    until = quota_retry_at(line, current)
    if until is None or until <= now_ts:
        snapshot = None
        if not brief:
            snapshot, _ = worker_quota(worker, {}, cache=quota_cache(runs), now_ts=now_ts)
        if not brief and snapshot and snapshot.get("resets_at", 0) > now_ts:
            until = snapshot["resets_at"]
        else:
            until = now_ts + (RATE_SKIP_S if brief else QUOTA_SKIP_S)
    with open(os.path.join(runs, ".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        records = quota_records(runs)
        if until > time.time():
            records[name] = {"until": until, "reason": short(line), "recorded_at": now_ts, "brief": brief}
        _write_quota_records(runs, records)


def _record_healed(record, snapshot):
    if not record or record.get("brief") or not snapshot or snapshot.get("reached"):
        return False
    recorded_at = record.get("recorded_at", 0)
    if snapshot.get("source") == "live":
        return snapshot.get("observed", 0) > recorded_at
    if snapshot.get("source") == "rollout" and recorded_at > 0:
        return snapshot.get("observed", 0) > recorded_at + 5
    return False


def worker_quota(worker, record, *, cache=None, now_ts=None):
    """(Quota snapshot or None, epoch until which the worker is out of quota or 0). Any worker type can carry a
    record from a failed run; Codex, agy and OpenCode Go also supply live snapshots."""
    current = time.time() if now_ts is None else now_ts
    kind = worker.get("type")
    snapshot = None
    if kind == "codex":
        home = expand(worker.get("codexHome", "~/.codex"))
        entry = (cache or {}).get("codex", {}).get(home)
        snapshot = codex_quota(home, cache_entry=entry, now_ts=current)
    elif kind == "agy":
        cmd = expand(worker.get("command", "agy")) if worker.get("command") else shutil.which("agy")
        entry = (cache or {}).get("agy", {}).get(cmd) if cmd else None
        snapshot = agy_quota(worker, cache_entry=entry, now_ts=current)
    elif balance_provider(worker) == "opencode-go":
        entry = (cache or {}).get("opencode-go", {}).get(expand(worker["balanceKeyFile"]))
        live = entry.get("snapshot") if isinstance(entry, dict) else None
        if _live_snapshot_valid(live, current):
            snapshot = live
    until = record.get("until", 0) if record else 0
    if until > current and _record_healed(record, snapshot):
        until = 0
    if snapshot and snapshot["reached"]:
        until = max(until, snapshot.get("resets_at") or (current + QUOTA_SKIP_S))
    return snapshot, until if until > current else 0


def mount_of(path):
    path = os.path.realpath(path)
    while not os.path.ismount(path):
        path = os.path.dirname(path)
    return path


def free_gb(path):
    return shutil.disk_usage(path).free / 1e9


ERROR_LINE = re.compile(r"ENOSPC|no space left on device|error|panic|traceback|quota|usage limit|rate.?limit", re.I)
# A failure of the provider, not of the task: rerunning on another worker at the same tier is the right response.
PROVIDER = re.compile(r"usage limit|quota|rate.?limit|too many requests|"
                      r"\b(?:HTTP|status|code)\W{0,3}(?:429|401|403|529)\b|"
                      r"\b(?:429|401|403|529)\s+(?:too many|unauthori|forbidden|overloaded)|"
                      r"overloaded|billing|credits|access token|unauthorized|authentication|codex_login|"
                      r"resource.?exhausted", re.I)
# Of those, the ones that say the account is out for a while, whatever the worker type: skip it until it is back.
QUOTA = re.compile(r"usage limit|quota|rate.?limit|too many requests|\b429\b|resource.?exhausted", re.I)
EXHAUSTED = re.compile(r"usage limit|quota", re.I)  # out for hours; the rest of QUOTA is a rate limit
QUOTA_SKIP_S, RATE_SKIP_S = 30 * 60, 2 * 60  # how long to skip a worker whose error names no time
ENOSPC = re.compile(r"ENOSPC|no space left on device", re.I)
SECRET = re.compile(r"(?i)\b(bearer\s+|(?:api[_-]?key|token|secret|password)\s*[=:]\s*)\S+"
                    r"|\b(oc_sk_|sk-|xox[a-z]?-|ghp_|gho_|ghs_|github_pat_)[A-Za-z0-9_\-]+")


def redact(text):
    return SECRET.sub(lambda m: (m.group(1) or m.group(2)) + "***", text)


def tail_lines(path, size=65536):
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - size))
            return f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []


def last_error(paths, echoed=()):
    """(line, path): the last line that looks like an error in the tails of `paths`, first path first;
    an ENOSPC line anywhere wins. stream-json lines count through their error text only. Lines in `echoed`
    (the prompt, which codex copies into its log) are skipped: a brief that mentions an error is not one."""
    echoed = {e.strip() for e in echoed if e.strip()}
    hits = []
    for path in paths:
        for line in tail_lines(path):
            line = line.strip()
            flagged = False  # a stream-json error result is an error whatever its words ("usage limit reached")
            if line.startswith("{"):
                try:
                    o = json.loads(line)
                except ValueError:
                    o = {}
                flagged = isinstance(o, dict) and bool(o.get("is_error") or o.get("error"))
                line = str(o.get("result") or o.get("error") or "") if flagged else ""
            if line and (flagged or ERROR_LINE.search(line)) and line not in echoed:
                hits.append((re.sub(r"^\d{4}-\d\d-\d\dT[\d:.]+Z\s+", "", line), path))  # drop codex log timestamps
    disk = [h for h in hits if ENOSPC.search(h[0])]
    if disk:
        return disk[-1]
    for path in paths:
        mine = [h for h in hits if h[1] == path]
        if mine:
            return mine[-1]
    return None, None


def short(text, n=160):
    text = redact(re.sub(r"\s+", " ", text)).strip()
    return text if len(text) <= n else text[:n - 1] + "…"


def refuse(task, why, code, cfg=None):
    with open(os.path.join(task, "status"), "w") as f:
        f.write(f"failed: refused, {why}\n")
    log_event(task, "refused", cfg=cfg, reason=why, code=code)
    print(f"muster: refused: {why}", file=sys.stderr)
    return code


# ---------- setup helpers ----------

def detect():
    """What an agent needs to propose a config: Codex homes and claude-like commands on PATH or in ~/.local/bin."""
    homes = []
    for home in [os.environ.get("CODEX_HOME"), "~/.codex", *sorted(glob.glob(expand("~/.codex-homes/*")))]:
        if not home:
            continue
        home = expand(home)
        if os.path.isfile(os.path.join(home, "auth.json")) or os.path.isfile(os.path.join(home, "config.toml")):
            homes.append({"codexHome": home.replace(HOME, "~", 1), "billing": codex_billing(home),
                          "logged_in": os.path.isfile(os.path.join(home, "auth.json"))})
    seen, commands = set(), []
    dirs = os.environ.get("PATH", "").split(os.pathsep) + [expand("~/.local/bin")]
    for d in dirs:
        for f in sorted(glob.glob(os.path.join(d, "*"))):
            name = os.path.basename(f)
            if name in seen or not os.access(f, os.X_OK) or os.path.isdir(f):
                continue
            if name in TYPES:
                kind = name
            elif "." in name:
                continue  # backups such as tool.bak-2026...
            else:
                # A small script that sets ANTHROPIC_BASE_URL and execs a claude binary: Claude Code on another backend.
                try:
                    head = read_text(f, 16384) if os.path.getsize(f) < 65536 else ""
                except OSError:
                    head = ""
                if not ("ANTHROPIC_BASE_URL" in head and re.search(r"\bclaude\b", head)):
                    continue
                kind = "claude-wrapper"
            seen.add(name)
            commands.append({"name": name, "kind": kind, "path": f.replace(HOME, "~", 1)})
    return {"codex_homes": homes, "commands": commands, "config": CONFIG.replace(HOME, "~", 1),
            "config_exists": os.path.isfile(CONFIG)}


KEYS = {"": {"runsDir", "ledger", "events", "slots", "minFreeGB", "workers", "routing", "only", "caps", "tiers", "preamble", "decision"},
        "decision": {"provider", "enabled", "repositories", "checks"},
        "worker": {"type", "command", "args", "codexHome", "billing", "role", "balanceKeyFile", "balanceProvider", "contextWindow"},
        "route": {"match", "workers", "preamble", "tiers"}}


def decision_problems(d):
    if not isinstance(d, dict):
        return ["decision: expected an object"]
    probs = [f"decision.{k}: unknown key" for k in d if k not in KEYS["decision"] and not k.startswith("_")]
    if d.get("provider") != "opencode-go":
        probs.append("decision.provider: expected 'opencode-go'")
    if type(d.get("enabled")) is not bool:
        probs.append("decision.enabled: expected a boolean")
    repos = d.get("repositories")
    if not isinstance(repos, list) or not repos or not all(
            isinstance(p, str) and p.strip() and not glob.has_magic(p) for p in repos):
        probs.append("decision.repositories: expected a non-empty list of paths without globs")
    checks = d.get("checks")
    names = [name for phase in ADVISOR_PHASES.values() for name in phase]
    if (not isinstance(checks, list) or not checks or any(c not in names for c in checks)
            or len(set(checks)) != len(checks)):
        probs.append("decision.checks: expected a non-empty list of distinct checks: " + ", ".join(names))
    return probs


def doctor(cfg):
    """Problems with the config, one line each; empty when it is usable."""
    probs = []

    def strings(v):
        return v is None or (isinstance(v, list) and all(isinstance(x, str) for x in v))

    def unknown(where, d, kind):
        # A typo such as "preambel" would otherwise be ignored without a word. Keys starting with "_" are notes.
        for k in d:
            if k not in KEYS[kind] and not k.startswith("_"):
                probs.append(f"{where}{k}: unknown key (expected one of {', '.join(sorted(KEYS[kind]))})")

    unknown("", cfg, "")
    if "decision" in cfg:
        probs.extend(decision_problems(cfg["decision"]))
    runs_ok = isinstance(cfg.get("runsDir", ""), str)
    if not runs_ok:
        probs.append("runsDir: expected a path string")
    ledger_ok = "ledger" not in cfg or (isinstance(cfg["ledger"], str) and bool(cfg["ledger"].strip()))
    if not ledger_ok:
        probs.append("ledger: expected a path string")
    events_ok = "events" not in cfg or (isinstance(cfg["events"], str) and bool(cfg["events"].strip()))
    if not events_ok:
        probs.append("events: expected a path string")
    if "minFreeGB" in cfg and (isinstance(cfg["minFreeGB"], bool) or not isinstance(cfg["minFreeGB"], (int, float))
                               or cfg["minFreeGB"] < 0):
        probs.append(f"minFreeGB: {cfg['minFreeGB']!r}, expected a number of at least 0 (0 turns the check off)")
    if "slots" in cfg:
        v = cfg["slots"]
        if not isinstance(v, int) or isinstance(v, bool) or v < 1:
            probs.append(f"slots: {v!r}, expected a whole number of at least 1")
    if runs_ok:
        runs_real = os.path.realpath(expand(cfg.get("runsDir") or "~/.muster/runs"))
        for key, ok, default in (("ledger", ledger_ok, DEFAULT_LEDGER), ("events", events_ok, DEFAULT_EVENTS)):
            if not ok:
                continue
            target = os.path.realpath(expand(cfg.get(key) or default))
            try:
                if os.path.commonpath([runs_real, target]) == runs_real:
                    probs.append(f"{key}: {target} must not sit inside runsDir ({runs_real})")
            except ValueError:
                pass
    workers = cfg.get("workers") or {}
    if not isinstance(workers, dict):
        probs.append("workers: expected an object of name -> worker")
        workers = {}
    if not workers:
        probs.append("workers: none configured")
    for name, w in list(workers.items()):
        if not isinstance(w, dict):
            probs.append(f"workers.{name}: expected an object")
            del workers[name]
            continue
        unknown(f"workers.{name}.", w, "worker")
        if "args" in w and not (isinstance(w["args"], list) and strings(w["args"])):
            probs.append(f"workers.{name}.args: expected a list of strings")
        if w.get("billing") not in (None, "metered", "subscription"):
            probs.append(f"workers.{name}.billing: {w['billing']!r}, expected 'metered' or 'subscription'")
        if "role" in w and not (isinstance(w["role"], str) and w["role"].strip()):
            probs.append(f"workers.{name}.role: expected a sentence")
        if "contextWindow" in w:
            cw = w["contextWindow"]
            if not isinstance(cw, int) or isinstance(cw, bool) or cw < 1:
                probs.append(f"workers.{name}.contextWindow: {cw!r}, expected a whole number of at least 1")
        for key in ("command", "codexHome"):
            if key in w and not isinstance(w[key], str):
                probs.append(f"workers.{name}.{key}: expected a path string")
                w = {k: v for k, v in w.items() if k != key}
        bkf = w.get("balanceKeyFile")
        if "balanceProvider" in w:
            if not isinstance(w["balanceProvider"], str) or w["balanceProvider"] not in BALANCE_BUCKETS:
                probs.append(f"workers.{name}.balanceProvider: expected 'deepseek' or 'opencode-go'")
            if not bkf:
                probs.append(f"workers.{name}.balanceProvider: requires balanceKeyFile")
        if "balanceKeyFile" in w and not (isinstance(bkf, str) and bkf.strip()):
            probs.append(f"workers.{name}.balanceKeyFile: expected a path string")
            bkf = None
        kind = w.get("type")
        if kind not in TYPES:
            probs.append(f"workers.{name}.type: {kind!r}, expected one of {', '.join(TYPES)}")
            continue
        cmd = expand(w.get("command", kind))
        if shutil.which(cmd) is None:
            probs.append(f"workers.{name}.command: {cmd} not found or not executable")
        if kind == "codex":
            home = expand(w.get("codexHome", "~/.codex"))
            if not os.path.isfile(os.path.join(home, "auth.json")):
                probs.append(f"workers.{name}.codexHome: no auth.json in {home} (log in with CODEX_HOME={home} codex login)")
        if "balanceKeyFile" in w:
            if kind != "claude":
                probs.append(f"workers.{name}.balanceKeyFile: only supported on claude workers")
            elif bkf:
                key_path = expand(bkf)
                if not os.path.isfile(key_path):
                    probs.append(f"workers.{name}.balanceKeyFile: {key_path} not found")
                elif not os.access(key_path, os.R_OK):
                    probs.append(f"workers.{name}.balanceKeyFile: {key_path} is not readable")
                else:
                    try:
                        with open(key_path, "rb"):
                            pass
                    except OSError:
                        probs.append(f"workers.{name}.balanceKeyFile: {key_path} is not readable")
    if not strings(cfg.get("preamble")):
        probs.append("preamble: expected a list of strings")
    routing = cfg.get("routing") or []
    if not isinstance(routing, list) or not all(isinstance(r, dict) for r in routing):
        probs.append("routing: expected a list of { match, workers } objects")
        routing = []
    for i, r in enumerate(routing):
        unknown(f"routing[{i}].", r, "route")
        if not isinstance(r.get("match"), str):
            probs.append(f"routing[{i}].match: expected a glob string")
        if not r.get("workers") or not strings(r.get("workers")):
            probs.append(f"routing[{i}] ({r.get('match')}).workers: expected a non-empty list of worker names")
            continue
        for w in r["workers"]:
            if w not in workers:
                probs.append(f"routing[{i}] ({r.get('match')}): unknown worker {w!r}")
        if not strings(r.get("preamble")):
            probs.append(f"routing[{i}] ({r.get('match')}).preamble: expected a list of strings")
        # A route may only restate when each tier fits these repos; workers and arguments stay global.
        rt = r.get("tiers")
        if rt is not None and not isinstance(rt, dict):
            probs.append(f"routing[{i}] ({r.get('match')}).tiers: expected an object of tier -> {{ when }}")
        for name, t in (rt if isinstance(rt, dict) else {}).items():
            where = f"routing[{i}] ({r.get('match')}).tiers.{name}"
            if name.startswith("_"):
                continue
            if name not in TIERS:
                probs.append(f"{where}: unknown tier (expected one of {', '.join(TIERS)})")
            elif not isinstance(t, dict) or set(k for k in t if not k.startswith("_")) - {"when"}:
                probs.append(f"{where}: expected {{ when }}")
            elif not isinstance(t.get("when", ""), str):
                probs.append(f"{where}.when: expected a string")
    if routing and not any(r.get("match") == "*" for r in routing):
        probs.append("routing: no '*' fallback entry; tasks outside every match have no default worker")
    only, caps = cfg.get("only") or {}, cfg.get("caps") or {}
    if not isinstance(only, dict):
        probs.append("only: expected an object of worker -> globs")
        only = {}
    if not isinstance(caps, dict):
        probs.append("caps: expected an object of worker or type -> number")
        caps = {}
    for w, globs in only.items():
        if w not in workers:
            probs.append(f"only.{w}: unknown worker")
        if not globs or not strings(globs):
            probs.append(f"only.{w}: expected a non-empty list of globs")
    for k, v in caps.items():
        if k not in workers and k not in TYPES:
            probs.append(f"caps.{k}: not a worker name or type")
        elif not isinstance(v, int) or isinstance(v, bool) or v < 1:
            probs.append(f"caps.{k}: {v!r}, expected a whole number of at least 1")
    tiers = cfg.get("tiers") or {}
    if not isinstance(tiers, dict):
        probs.append("tiers: expected an object of tier -> settings")
        tiers = {}
    for name, t in tiers.items():
        if name.startswith("_"):
            continue
        if name not in TIERS:
            probs.append(f"tiers.{name}: unknown tier (expected one of {', '.join(TIERS)})")
            continue
        if not isinstance(t, dict):
            probs.append(f"tiers.{name}: expected an object")
            continue
        for k in t:
            if k not in ("prefer", "args", "when") and not k.startswith("_"):
                probs.append(f"tiers.{name}.{k}: unknown key (expected args, prefer, when)")
        if not isinstance(t.get("when", ""), str):
            probs.append(f"tiers.{name}.when: expected a string")
        prefer = t.get("prefer")
        if prefer is not None and not (isinstance(prefer, list)
                                       and all(isinstance(w, str) and w in workers for w in prefer)):
            probs.append(f"tiers.{name}.prefer: expected a list of known worker names")
        args = t.get("args")
        if args is not None and not isinstance(args, dict):
            probs.append(f"tiers.{name}.args: expected an object of worker or type -> arguments")
        elif args:
            for k, v in args.items():
                if k not in workers and k not in TYPES:
                    probs.append(f"tiers.{name}.args.{k}: not a worker name or type")
                if not (isinstance(v, list) and strings(v)):
                    probs.append(f"tiers.{name}.args.{k}: expected a list of strings")
            # Codex refuses `-m` twice, so a tier's model flag breaks a Codex worker that already pins one.
            for wname, w in workers.items():
                if not isinstance(w, dict) or w.get("type") != "codex":
                    continue
                extra = args.get(wname, args.get(w.get("type"), []))
                if isinstance(extra, list) and isinstance(w.get("args"), list) and \
                        {"-m", "--model"} & set(extra) and {"-m", "--model"} & set(w["args"]):
                    probs.append(f"tiers.{name}.args: adds -m to worker {wname}, which already sets it; "
                                 f"Codex refuses it twice (use -c model=\"...\" or drop one)")
    return probs


# ---------- clean ----------

BUILD_DIRS = ("target", "build", ".build", "node_modules", "DerivedData")


def du_kb(paths):
    if isinstance(paths, str):
        paths = [paths]
    existing = [p for p in paths if os.path.exists(p)]
    if not existing:
        return 0
    try:
        out = subprocess.run(["du", "-sk", *existing], capture_output=True, text=True).stdout
    except OSError:
        return 0
    return sum(int(parts[0]) for line in out.splitlines() if (parts := line.split()) and parts[0].isdigit())


def du_mb(path):
    return du_kb(path) // 1024


# What the pane, the review step and stats read from a task folder; trimming an old run keeps these.
RUN_KEEP = {".decision-advisor.json", "status", "meta", "prompt.md", "result.md", "usage", "ctx", "review.md", "decision.md", "changes.diff", "check.txt"}


def run_trimmable(run_dir):
    """[(path, kb)]: files and folders of 1 MB or more in `run_dir`'s task folders that the pane does not read
    (worker logs, copies a worker made). A failed task keeps log.txt and stream.jsonl."""
    paths = []
    for t in sorted(glob.glob(os.path.join(run_dir, "*"))):
        if not os.path.isdir(t) or os.path.islink(t):
            continue
        failed = read_text(os.path.join(t, "status")).startswith("failed") if os.path.isfile(os.path.join(t, "status")) else False
        paths += [os.path.join(t, n) for n in os.listdir(t)
                  if n not in RUN_KEEP and not (n in ("log.txt", "stream.jsonl") and failed)
                  and not os.path.islink(os.path.join(t, n))]
    if not paths:
        return []
    try:
        out = subprocess.run(["du", "-sk", *paths], capture_output=True, text=True).stdout
    except OSError:
        return []
    found = [(path, int(kb)) for line in out.splitlines() for kb, _, path in [line.partition("\t")] if kb.isdigit()]
    return [(path, kb) for path, kb in found if kb >= 1024]


def _is_thinking_tick(line):
    if b"thinking_tokens" not in line:
        return False
    try:
        ev = json.loads(line)
    except ValueError:
        return False
    return isinstance(ev, dict) and ev.get("type") == "system" and ev.get("subtype") == "thinking_tokens"


def compact_stream(path):
    """Rewrite a stream.jsonl without Claude's system/thinking_tokens progress lines; returns bytes saved."""
    tmp = None
    try:
        with open(path, "rb") as src:
            if not any(_is_thinking_tick(line) for line in src):
                return 0
            src.seek(0)
            mode = stat.S_IMODE(os.fstat(src.fileno()).st_mode)
            fd, tmp = tempfile.mkstemp(prefix=".stream-compact-", dir=os.path.dirname(os.path.abspath(path)))
            saved = 0
            with os.fdopen(fd, "wb") as dst:
                for line in src:
                    if _is_thinking_tick(line):
                        saved += len(line)
                        continue
                    dst.write(line)
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
        os.replace(tmp, path)
        tmp = None
        return saved
    except OSError:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return 0


def trim_run(run_dir):
    """Delete what run_trimmable lists and compact kept stream.jsonl files; returns the KB freed."""
    freed = 0
    for path, kb in run_trimmable(run_dir):
        try:
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
            freed += kb
        except OSError:
            pass
    saved_bytes = 0
    for t in sorted(glob.glob(os.path.join(run_dir, "*"))):
        if not os.path.isdir(t) or os.path.islink(t):
            continue
        st = os.path.join(t, "status")
        status = read_text(st).strip() if os.path.isfile(st) else ""
        if status.startswith(("queued", "running")):
            continue
        stream = os.path.join(t, "stream.jsonl")
        if os.path.isfile(stream) and not os.path.islink(stream):
            saved_bytes += compact_stream(stream)
    if saved_bytes:
        freed += (saved_bytes + 1023) // 1024
    return freed


def build_output_kb(path):
    existing = [d for name in BUILD_DIRS if os.path.isdir(d := os.path.join(path, name)) and not os.path.islink(d)]
    return du_kb(existing) if existing else None


def fmt_size(kb):
    if kb >= 1024 * 1024:
        return f"{kb / (1024 * 1024):.1f} GB"
    if kb >= 1024:
        return f"{kb // 1024} MB"
    if kb > 0:
        return "<1 MB"
    return "0 MB"


def path_in_use(wt_real, active_cwds):
    prefix = wt_real.rstrip(os.sep) + os.sep
    return any(c == wt_real or c.startswith(prefix) for c in active_cwds)


def trunk_of(repo):
    """The branch work lands on: origin's HEAD, else main or master."""
    ref = (git(repo, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD") or "").strip()
    if ref:
        return ref
    for b in ("main", "master"):
        if git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{b}") is not None:
            return b
    return None


def unmerged(repo, trunk, branch):
    """Commits of branch with no equivalent in trunk (by patch, so rebased and cherry-picked work counts as merged),
    or None when git cannot tell. `git cherry` skips merge commits, so a branch with merges of its own counts as
    merged only when trunk already contains it."""
    if git(repo, "merge-base", "--is-ancestor", branch, trunk, ok=(0, 1)) is None:
        return None
    if git(repo, "merge-base", "--is-ancestor", branch, trunk) is not None:
        return 0
    merges = git(repo, "rev-list", "--merges", f"{trunk}..{branch}")
    out = git(repo, "cherry", trunk, branch)
    if merges is None or out is None:
        return None
    return sum(1 for line in out.splitlines() if line.startswith("+")) + len(merges.split())


def local_head_of(repo):
    """The branch checked out in `repo`, or None when HEAD is detached."""
    return (git(repo, "symbolic-ref", "-q", "--short", "HEAD") or "").strip() or None


def unmerged_against(repo, ref, trunk, local_head=None):
    """Commits of `ref` with no equivalent in `trunk` or `local_head` (the main checkout's current branch).
    Returns (count, target) where count == 0 means merged into either target, or (None, target) when unknown."""
    n, target = (unmerged(repo, trunk, ref), trunk) if trunk else (None, None)
    if n == 0:
        return 0, target
    if local_head and local_head not in (trunk, ref):
        n_local = unmerged(repo, local_head, ref)
        if n_local == 0:
            return 0, local_head
        if n_local is not None:
            return n_local, local_head
    return n, target


DEFAULT_SLOTS = 3
LEASE_TTL_S = 30 * 60


def slots_count(cfg):
    v = cfg.get("slots", DEFAULT_SLOTS)
    if not isinstance(v, int) or isinstance(v, bool) or v < 1:
        raise ValueError(f"slots: {v!r}, expected a whole number of at least 1")
    return v


def slot_path_for(repo_real, n):
    return os.path.join(os.path.dirname(repo_real), f"{os.path.basename(repo_real)}-muster-{n}")


def is_slot(repo_real, path):
    wt_real = os.path.realpath(path)
    if os.path.dirname(wt_real) != os.path.dirname(repo_real):
        return False
    prefix = os.path.basename(repo_real) + "-muster-"
    base = os.path.basename(wt_real)
    if not base.startswith(prefix):
        return False
    suffix = base[len(prefix):]
    return suffix.isdigit() and not suffix.startswith("0")


def worktree_blocks(repo):
    porcelain = git(repo, "worktree", "list", "--porcelain") or ""
    return [dict(line.split(" ", 1) for line in block.splitlines() if " " in line)
            for block in porcelain.strip().split("\n\n") if block.strip()]


def scan_run_tasks(runs):
    """Return (active_cwds, tasks) across all runs in `runs`.
    `active_cwds`: real paths of cwds used by a live queued or running task.
    `tasks`: list of (real_cwd, task_id, meta, status) for every task with a cwd."""
    active_cwds, tasks = set(), []
    for name in sorted(os.listdir(runs)) if os.path.isdir(runs) else []:
        d = os.path.join(runs, name)
        if name.startswith(".") or not os.path.isdir(d):
            continue
        for t in sorted(glob.glob(os.path.join(d, "*"))):
            if not os.path.isdir(t):
                continue
            m = read_meta(t)
            cwd = m.get("cwd")
            if not cwd:
                continue
            real_cwd = os.path.realpath(cwd)
            st = os.path.join(t, "status")
            status = read_text(st).strip() if os.path.isfile(st) else ""
            tasks.append((real_cwd, os.path.basename(t), m, status))
            if live(m, status):
                active_cwds.add(real_cwd)
    return active_cwds, tasks


def lease_path(runs, slot_real):
    return os.path.join(runs, ".slots", os.path.basename(slot_real))


def write_lease(runs, slot_real, task_id, now_ts):
    slots_dir = os.path.join(runs, ".slots")
    os.makedirs(slots_dir, exist_ok=True)
    path = lease_path(runs, slot_real)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"task": task_id, "time": now_ts, "cwd": slot_real}, f)
    os.replace(path + ".tmp", path)


def live_lease(runs, slot_real, tasks, now_ts):
    """Return the lease dict if `slot_real` currently holds a live lease, else None.
    A lease lives for LEASE_TTL_S unless a task dir whose meta `cwd` is that slot has taken over."""
    lease = load_json(lease_path(runs, slot_real), None)
    if not isinstance(lease, dict):
        return None
    lease_cwd = lease.get("cwd")
    if isinstance(lease_cwd, str) and os.path.realpath(lease_cwd) != slot_real:
        return None
    lease_time = lease.get("time")
    if not isinstance(lease_time, (int, float)) or isinstance(lease_time, bool):
        return None
    if now_ts - lease_time >= LEASE_TTL_S:
        return None
    lease_task = lease.get("task")
    prefix = slot_real.rstrip(os.sep) + os.sep
    for real_cwd, tid, m, _ in tasks:
        if not (real_cwd == slot_real or real_cwd.startswith(prefix)):
            continue
        dt = stats_when(m.get("queued")) or stats_when(m.get("started"))
        if dt is not None:
            if dt.timestamp() >= lease_time - 1:
                return None
        elif lease_task and tid == lease_task:
            return None
    return lease


def uncommitted(path, repo_real):
    """Count uncommitted changes in worktree `path`, or None if git fails. Untracked symlinks into the main checkout
    `repo_real` (shared node_modules, .env files) do not count: removing the worktree removes only the link."""
    out = git(path, "status", "--porcelain", "--untracked-files=normal")
    if out is None:
        return None
    prefix = repo_real.rstrip(os.sep) + os.sep
    def shared_link(line):
        rel = line[3:]
        full = os.path.join(path, rel)
        return line.startswith("?? ") and os.path.islink(full) and \
            (os.path.realpath(full) + os.sep).startswith(prefix)
    return sum(1 for line in out.splitlines() if not shared_link(line))


def slot_state(repo_real, slot_path, branch, trunk, active_cwds, tasks, runs, now_ts, local_head=None):
    """Return (state, detail) for an existing worktree slot of `repo_real`: free, busy, dirty or unmerged."""
    wt_real = os.path.realpath(slot_path)
    if not os.path.isdir(slot_path):
        return "busy", "folder is gone"
    if path_in_use(wt_real, active_cwds):
        return "busy", "in use by a queued or running task"
    lease = live_lease(runs, wt_real, tasks, now_ts)
    if lease:
        return "busy", f"leased by {lease.get('task') or 'unknown'}"
    dirty = uncommitted(slot_path, repo_real)
    if dirty is None:
        return "dirty", "could not check git status"
    if dirty:
        return "dirty", f"{dirty} uncommitted changes"
    if branch:
        if not branch.startswith("muster/"):
            return "busy", f"branch {branch} is not muster/*"
        ref = branch
    else:
        ref = (git(slot_path, "rev-parse", "--verify", "-q", "HEAD^{commit}") or "").strip()
    n, target = unmerged_against(repo_real, ref, trunk, local_head) if ref else (None, None)
    if n != 0:
        reason = f"{n} commits not in {target}" if n else "merge state unknown"
        return "unmerged", reason
    return "free", "free"


def worktree(cfg, repo, task_id, base=None, *, now_fn=time.time):
    """Pick or create a reusable slot worktree for `repo` on branch `muster/<task_id>` at `base` (default HEAD).
    Returns (0, slot_path) on success, (4, reason) when no slot can be used, or (2, reason) on invalid input/git error."""
    try:
        max_slots = slots_count(cfg)
    except ValueError as e:
        return 2, f"muster: {e}"
    repo_path = expand(repo)
    if not os.path.isdir(repo_path):
        return 2, f"muster: {repo} is not a directory"
    repo_main = main_checkout(repo_path)
    if not repo_main:
        return 2, f"muster: {repo} is not a git repository"
    repo_main = os.path.realpath(repo_main)
    new_branch = f"muster/{task_id}"
    if not task_id or git(repo_main, "check-ref-format", "--branch", new_branch) is None:
        return 2, f"muster: invalid task id {task_id!r}"
    ref = base if base is not None else "HEAD"
    ref_sha = (git(repo_main, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}") or "").strip()
    if not ref_sha:
        return 2, f"muster: cannot resolve base ref {ref!r} in {repo_main}"
    runs = expand(cfg.get("runsDir", "~/.muster/runs"))
    os.makedirs(runs, exist_ok=True)
    with open(os.path.join(runs, ".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        now_ts = now_fn()
        blocks = worktree_blocks(repo_main)
        by_real, checked_out = {}, {}
        for kv in blocks:
            p = kv.get("worktree", "")
            if not p:
                continue
            p_real = os.path.realpath(p)
            b = kv.get("branch", "").removeprefix("refs/heads/")
            by_real[p_real] = b
            if b:
                checked_out.setdefault(b, set()).add(p_real)
        active_cwds, tasks = scan_run_tasks(runs)
        trunk = trunk_of(repo_main)
        local_head = local_head_of(repo_main)

        chosen_existing = None
        chosen_new = None
        reasons = []
        for n in range(1, max_slots + 1):
            slot = slot_path_for(repo_main, n)
            slot_real = os.path.realpath(slot)
            name = os.path.basename(slot)
            if slot_real in by_real:
                branch = by_real[slot_real]
                state, detail = slot_state(repo_main, slot, branch, trunk, active_cwds, tasks, runs, now_ts, local_head)
                if state == "free":
                    if chosen_existing is None:
                        chosen_existing = (slot, slot_real, branch)
                else:
                    reasons.append(f"  {name}: {state} ({detail})")
            elif os.path.exists(slot):
                reasons.append(f"  {name}: busy (path exists and is not a worktree of this repo)")
            else:
                lease = live_lease(runs, slot_real, tasks, now_ts)
                if lease:
                    reasons.append(f"  {name}: busy (leased by {lease.get('task') or 'unknown'})")
                elif chosen_new is None:
                    chosen_new = (slot, slot_real)

        if chosen_existing is None and chosen_new is None:
            header = f"muster: no free worktree slot for {repo_main} (slots={max_slots}):"
            return 4, "\n".join([header, *reasons])

        target_real = chosen_existing[1] if chosen_existing is not None else None
        other_wts = checked_out.get(new_branch, set()) - ({target_real} if target_real else set())
        if other_wts:
            return 2, f"muster: branch {new_branch} is already checked out at {next(iter(sorted(other_wts)))}"
        if git(repo_main, "rev-parse", "--verify", "-q", f"refs/heads/{new_branch}") is not None:
            if unmerged_against(repo_main, new_branch, trunk, local_head)[0] != 0:
                return 2, f"muster: branch {new_branch} exists with unmerged commits"

        if chosen_existing is not None:
            slot, slot_real, prev_branch = chosen_existing
            if git(slot, "switch", "-C", new_branch, ref_sha) is None:
                return 2, f"muster: git switch -C {new_branch} failed in {slot}"
            if git(slot, "clean", "-fd") is None:
                return 2, f"muster: git clean -fd failed in {slot}"
            if prev_branch.startswith("muster/") and prev_branch != new_branch:
                if unmerged_against(repo_main, prev_branch, trunk, local_head)[0] == 0 and \
                        not (checked_out.get(prev_branch, set()) - {slot_real}):
                    git(repo_main, "branch", "-D", prev_branch)
            write_lease(runs, slot_real, task_id, now_ts)
            return 0, slot_real

        slot, slot_real = chosen_new
        if git(repo_main, "worktree", "add", "--detach", slot, ref_sha) is None:
            return 2, f"muster: git worktree add failed for {slot}"
        if git(slot, "switch", "-C", new_branch, ref_sha) is None:
            return 2, f"muster: git switch -C {new_branch} failed in {slot}"
        write_lease(runs, slot_real, task_id, now_ts)
        return 0, slot_real


def clean(cfg, days=14, apply=False, only=None):
    """What could be removed: logs and work files in runs untouched for `days` (never the run folders or what the pane
    reads), task worktrees (with build output size) and muster/* branches.
    Writes settled work to the stats ledger first. Without `apply`, deletes nothing; with `apply`, trims those runs
    (not with `only`) and removes only merged,
    clean non-slot task worktrees (not used by a queued or running task) and merged muster/* branches not checked out
    anywhere. Reusable slot worktrees (<repo>-muster-<n>) are never removed and are listed with build size and state."""
    ledger_errors = []
    stats_records(cfg, ledger_errors=ledger_errors)
    runs = expand(cfg.get("runsDir", "~/.muster/runs"))
    now_ts = time.time()
    cutoff, lines = now_ts - days * 86400, []
    if ledger_errors:
        lines.append(f"Warning: could not update stats ledger ({ledger_errors[0]}).")
    old, old_runs, total, repos, task_cwds, active_cwds, run_tasks = [], [], 0, {}, set(), set(), []
    for name in sorted(os.listdir(runs)) if os.path.isdir(runs) else []:
        d = os.path.join(runs, name)
        if name.startswith(".") or not os.path.isdir(d):
            continue
        tasks = [t for t in sorted(glob.glob(os.path.join(d, "*"))) if os.path.isdir(t)]
        busy = False
        for t in tasks:
            m = read_meta(t)
            st = os.path.join(t, "status")
            status = read_text(st).strip() if os.path.isfile(st) else ""
            is_live = live(m, status)
            busy = busy or is_live
            cwd = m.get("cwd")
            if cwd:
                real_cwd = os.path.realpath(cwd)
                run_tasks.append((real_cwd, os.path.basename(t), m, status))
                if os.path.isdir(cwd):
                    task_cwds.add(real_cwd)
                    if is_live:
                        active_cwds.add(real_cwd)
            repo_probe = cwd if cwd and os.path.isdir(cwd) else m.get("main_repo")
            if repo_probe and os.path.isdir(repo_probe):
                repo = main_checkout(repo_probe)
                if repo:
                    repos.setdefault(os.path.realpath(repo), set())
        if not apply:
            total += du_mb(d)
        if only is None:
            newest = max((os.path.getmtime(f) for f in glob.glob(os.path.join(d, "**"), recursive=True)), default=0)
            if newest < cutoff and not busy:
                if apply:
                    old_runs.append(name)
                else:
                    trim_kb = sum(kb for _, kb in run_trimmable(d))
                    if trim_kb:
                        old.append((name, int((now_ts - newest) // 86400), trim_kb // 1024, len(tasks)))
    slots_dir = os.path.join(runs, ".slots")
    if os.path.isdir(slots_dir):
        for name in sorted(os.listdir(slots_dir)):
            if name.startswith(".") or name.endswith(".tmp"):
                continue
            lease = load_json(os.path.join(slots_dir, name), None)
            cwd = lease.get("cwd") if isinstance(lease, dict) else None
            if isinstance(cwd, str) and os.path.isdir(cwd):
                repo = main_checkout(cwd)
                if repo:
                    repos.setdefault(os.path.realpath(repo), set())
    if apply:
        only_real = None
        if only is not None:
            only_expanded = expand(only)
            only_real = os.path.realpath(only_expanded)
            if os.path.isdir(only_real):
                repo = main_checkout(only_real)
                if repo:
                    repos.setdefault(os.path.realpath(repo), set())
        trimmed = False
        for n in old_runs:
            freed_kb = trim_run(os.path.join(runs, n))
            if freed_kb:
                trimmed = True
                lines.append(f"trimmed run {n}: {fmt_size(freed_kb)} of logs and work files")
        matched_only = False
        for repo in sorted(repos):
            trunk = trunk_of(repo)
            local_head = local_head_of(repo)

            blocks = worktree_blocks(repo)
            checked_out = {}
            for kv in blocks:
                p, b = kv.get("worktree", ""), kv.get("branch", "").removeprefix("refs/heads/")
                if b and p:
                    checked_out.setdefault(b, set()).add(os.path.realpath(p))
            repo_real = os.path.realpath(repo)
            if only_real is not None:
                if only_real == repo_real or (blocks and os.path.realpath(blocks[0].get("worktree", "")) == only_real):
                    matched_only = True
                    if lines:
                        lines.append("")
                    lines.append(f"{repo} (trunk {trunk or 'unknown'}):")
                    lines.append(f"  kept worktree {only_real}: main checkout")
                    continue
                target_blocks = [kv for kv in blocks[1:] if os.path.realpath(kv.get("worktree", "")) == only_real]
                if not target_blocks:
                    continue
                matched_only = True
                work_blocks = target_blocks
            else:
                work_blocks = blocks[1:]
            repo_lines, handled_branches = [], set()
            for kv in work_blocks:
                path, branch = kv.get("worktree", ""), kv.get("branch", "").removeprefix("refs/heads/")
                wt_real = os.path.realpath(path)
                slot = is_slot(repo_real, path)
                if only_real is None and not (slot or branch.startswith("muster/") or wt_real in task_cwds):
                    continue
                if branch:
                    handled_branches.add(branch)
                if slot:
                    state, detail = slot_state(repo_real, path, branch, trunk, active_cwds, run_tasks, runs, now_ts, local_head)
                    build_kb = build_output_kb(path)
                    extra = f" ({detail})" if detail and detail != state else ""
                    repo_lines.append(f"  kept slot {path} [{branch or 'detached'}]: {state}{extra}, {fmt_size(build_kb or 0)} build")
                    continue
                label = f"worktree {path} [{branch or 'detached'}]"
                if wt_real == repo_real:
                    repo_lines.append(f"  kept {label}: main checkout")
                    continue
                if not os.path.isdir(path):
                    repo_lines.append(f"  kept {label}: folder is gone")
                    continue
                if not branch.startswith("muster/"):
                    reason = "detached HEAD" if not branch else f"branch {branch} is not muster/*"
                    repo_lines.append(f"  kept {label}: {reason}")
                    continue
                if path_in_use(wt_real, active_cwds):
                    repo_lines.append(f"  kept {label}: in use by a queued or running task")
                    continue
                dirty = uncommitted(path, os.path.realpath(repo))
                if dirty is None:
                    repo_lines.append(f"  kept {label}: could not check git status")
                    continue
                if dirty:
                    repo_lines.append(f"  kept {label}: {dirty} uncommitted changes")
                    continue
                n, target = unmerged_against(repo, branch, trunk, local_head)
                if n != 0:
                    reason = f"{n} commits not in {target}" if n else "merge state unknown"
                    repo_lines.append(f"  kept {label}: {reason}")
                    continue
                if git(repo, "worktree", "remove", "--force", path) is None:
                    repo_lines.append(f"  kept {label}: git worktree remove failed")
                    continue
                repo_lines.append(f"  removed {label}")
                if branch in checked_out:
                    checked_out[branch].discard(wt_real)
                if not checked_out.get(branch):
                    if git(repo, "branch", "-D", branch) is not None:
                        repo_lines.append(f"  removed branch {branch}")
                    else:
                        repo_lines.append(f"  kept branch {branch}: git branch -D failed")
                else:
                    repo_lines.append(f"  kept branch {branch}: checked out elsewhere")
            if only_real is None:
                refs = git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads/muster/") or ""
                for branch in refs.splitlines():
                    if branch in handled_branches:
                        continue
                    if checked_out.get(branch):
                        repo_lines.append(f"  kept branch {branch}: checked out")
                        continue
                    n, target = unmerged_against(repo, branch, trunk, local_head)
                    if n == 0:
                        if git(repo, "branch", "-D", branch) is not None:
                            repo_lines.append(f"  removed branch {branch}")
                        else:
                            repo_lines.append(f"  kept branch {branch}: git branch -D failed")
                    else:
                        reason = f"{n} commits not in {target}" if n else "merge state unknown"
                        repo_lines.append(f"  kept branch {branch}: {reason}")
            if lines:
                lines.append("")
            lines.append(f"{repo} (trunk {trunk or 'unknown'}):")
            lines += repo_lines or ["  nothing to clean"]
        if only_real is not None and not matched_only:
            reason = "not found" if not os.path.exists(expand(only)) else "not a git worktree"
            lines.append(f"kept worktree {only}: {reason}")
        elif not repos and only_real is None and not trimmed:
            lines.append("Nothing to clean.")
        return "\n".join(lines)
    lines.append(f"Runs in {runs}: {total} MB in all. Untouched for {days}+ days, none running, with logs and work "
                 f"files the pane does not read (--apply deletes these; run folders and what the pane shows stay):")
    lines += [f"  {n}  {age}d  {mb} MB to trim  {k} tasks" for n, age, mb, k in old] or ["  none"]
    for repo in sorted(repos):
        trunk = trunk_of(repo)
        local_head = local_head_of(repo)
        lines.append(f"\n{repo} (trunk {trunk or 'unknown'}):")
        listed, seen_branches, merged = [], set(), []
        repo_real = os.path.realpath(repo)
        for kv in worktree_blocks(repo)[1:]:  # the first one is the main checkout
            path, branch = kv.get("worktree", ""), kv.get("branch", "").removeprefix("refs/heads/")
            slot = is_slot(repo_real, path)
            if not (slot or branch.startswith("muster/") or os.path.realpath(path) in task_cwds):
                continue
            seen_branches.add(branch)
            if slot:
                state, detail = slot_state(repo_real, path, branch, trunk, active_cwds, run_tasks, runs, now_ts, local_head)
                build_kb = build_output_kb(path)
                extra = f" ({detail})" if detail and detail != state else ""
                size_note = f", {du_mb(path)} MB ({fmt_size(build_kb or 0)} build)" if os.path.isdir(path) else ""
                listed.append(f"  slot {path} [{branch or 'detached'}]: {state}{extra}{size_note}")
                continue
            if not os.path.isdir(path):
                listed.append(f"  worktree {path}: folder is gone   git -C {shlex.quote(repo)} worktree prune")
                continue
            dirty = uncommitted(path, repo_real) or 0
            n, target = unmerged_against(repo, branch, trunk, local_head) if branch else (None, None)
            state = ("merged" if n == 0 else f"{n} commits not in {target}" if n else "merge state unknown") + \
                (f", {dirty} uncommitted changes" if dirty else "")
            cmd = f"git -C {shlex.quote(repo)} worktree remove {shlex.quote(path)}" + \
                (f" && git -C {shlex.quote(repo)} branch -D {shlex.quote(branch)}" if n == 0 and branch else "")
            build_kb = build_output_kb(path)
            build_note = f" ({fmt_size(build_kb)} build)" if build_kb is not None else ""
            listed.append(f"  worktree {path} [{branch or 'detached'}]: {state}, {du_mb(path)} MB{build_note}   "
                          + (cmd if n == 0 and not dirty else f"# keep or check first: {cmd}"))
        refs = git(repo, "for-each-ref", "--format=%(refname:short)\t%(committerdate:unix)", "refs/heads/muster/") or ""
        for line in refs.splitlines():
            branch, when = line.split("\t")
            if branch in seen_branches:
                continue
            n, target = unmerged_against(repo, branch, trunk, local_head)
            age = int((now_ts - int(when)) // 86400)
            cmd = f"git -C {shlex.quote(repo)} branch -D {shlex.quote(branch)}"
            if n == 0:
                merged.append(branch)
            listed.append(f"  branch {branch}: " + ("merged" if n == 0 else f"{n} commits not in {target}" if n else
                                                     "merge state unknown") + f", last commit {age}d ago   "
                          + (cmd if n == 0 else f"# keep or check first: {cmd}"))
        lines += listed or ["  nothing to clean"]
        if len(merged) > 1:
            lines.append(f"  all {len(merged)} merged branches without a worktree:   git -C {shlex.quote(repo)} branch -D "
                         + " ".join(shlex.quote(b) for b in merged))
    lines.append("\nNothing was deleted. Lines starting with a command are safe to run; '# keep or check first' ones "
                 "hold work that is not in the trunk or current branch, or not committed. Snapshot objects from changes.diff need no "
                 "cleanup: git's gc drops them.")
    return "\n".join(lines)


# ---------- stats ----------

VERDICT = re.compile(r"^\W*Verdict\W*:\W*(.*?)\W*$", re.I | re.M)
DEFAULT_STATS_FIELDS = ("tier", "worker", "model")


def stats_bound(value, *, until=False):
    if value is None:
        return None
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}( [0-9]{2}:[0-9]{2})?", value):
        raise ValueError(value)
    bound = datetime.datetime.strptime(value, "%Y-%m-%d" if len(value) == 10 else "%Y-%m-%d %H:%M")
    if until and len(value) == 10:  # started is recorded to the second; include the entire day.
        return datetime.datetime.combine(bound.date(), datetime.time.max)
    return bound


def session_disk(cfg, items):
    """Free space on the volume of the session's first worktree (else runsDir), with the runner's `minFreeGB`."""
    paths = [w["path"] for w in items if w.get("state") != "removed" and os.path.isdir(w["path"])]
    try:
        free = free_gb(paths[0] if paths else expand(cfg.get("runsDir", "~/.muster/runs")))
    except OSError:
        return None
    return {"free_gb": round(free, 1), "min_free_gb": cfg.get("minFreeGB", DEFAULT_MIN_FREE_GB)}


def session_worktrees(cfg, session):
    """The worktrees `session`'s tasks ran in, one entry per worktree: `state` is `in use` (a task of the session
    still runs or waits there), `dirty`, `unmerged`, `merged`, `unknown`, or `removed` (the folder is gone). Read-only."""
    runs = expand(cfg.get("runsDir", "~/.muster/runs"))
    cwds, active = {}, set()
    for task in sorted(glob.glob(os.path.join(runs, "[!.]*", "*"))):
        m = read_meta(task) if os.path.isdir(task) else {}
        if m.get("session") != session or not m.get("cwd"):
            continue
        real = os.path.realpath(m["cwd"])
        st = os.path.join(task, "status")
        cwds.setdefault(real, m["cwd"])
        if live(m, read_text(st).strip() if os.path.isfile(st) else ""):
            active.add(real)
    out, seen, repos = [], set(), {}
    for real, cwd in sorted(cwds.items()):
        if not os.path.isdir(real):
            out.append({"path": cwd, "state": "removed"})
            continue
        top = (git(real, "rev-parse", "--show-toplevel") or "").strip()
        repo = main_checkout(real)
        if not top or not repo or os.path.realpath(top) == os.path.realpath(repo) or top in seen:
            continue  # not in git, the main checkout itself, or a worktree already listed
        seen.add(top)
        repo_real = os.path.realpath(repo)
        if repo_real not in repos:
            repos[repo_real] = (trunk_of(repo), local_head_of(repo))
        trunk, head = repos[repo_real]
        branch = (git(top, "symbolic-ref", "-q", "--short", "HEAD") or "").strip()
        entry = {"path": top, "branch": branch, "slot": is_slot(repo_real, top), "mb": du_mb(top)}
        dirty = uncommitted(top, repo_real)
        if path_in_use(os.path.realpath(top), active):
            entry["state"] = "in use"
        elif dirty:
            entry["state"] = "dirty"
        elif dirty is None or not branch:
            entry["state"] = "unknown"
        else:
            n, _ = unmerged_against(repo, branch, trunk, head)
            entry["state"] = "merged" if n == 0 else "unmerged" if n else "unknown"
            if n:
                entry["commits"] = n
        out.append(entry)
    return out


def main_checkout(path):
    common = git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common:
        return os.path.dirname(os.path.normpath(common.rstrip("\n")))


def resolve_stats_repos(attempts):
    names = {}
    resolved = set()
    missing = []
    for a in attempts:
        meta = a["meta"]
        path = meta.get("repo") or meta.get("cwd")
        if path:
            if meta.get("main_repo"):
                name = os.path.basename(os.path.normpath(meta["main_repo"]))
                a["repo_name"] = names[path] = name
                resolved.add(name)
            else:
                missing.append((a, path))

    for _, path in missing:
        if path in names:
            continue
        if not os.path.isdir(path):
            names[path] = None
            continue
        checkout = main_checkout(path)
        if checkout:
            names[path] = os.path.basename(checkout)
            resolved.add(names[path])
        else:
            names[path] = os.path.basename(os.path.normpath(path))
    for a, path in missing:
        if names[path] is None:
            base = os.path.basename(os.path.normpath(path))
            names[path] = max((n for n in resolved if base.startswith(n + "-")), key=len, default=base)
        a["repo_name"] = names[path]


def stats_billing(kinds):
    if len(kinds) == 1:
        return next(iter(kinds))
    return "mixed" if kinds else "-"


LEDGER_SCHEMA = 3
AUTO_GOAL_SCHEMA = 1
AUTO_GOAL_COUNTS = ("new_tasks", "retries", "attempts", "settled", "accepted", "open", "first_pass",
                    "blocked", "check_failed", "decisions", "tokens_in", "tokens_out")
DEFAULT_LEDGER = "~/.muster/ledger.db"
LEDGER_TABLE = """
CREATE TABLE IF NOT EXISTS pieces (
  key     TEXT PRIMARY KEY,
  run     TEXT NOT NULL,
  started TEXT,
  schema  INTEGER NOT NULL,
  data    TEXT NOT NULL,
  updated TEXT NOT NULL
)
"""
AUTO_GOAL_TABLE = """
CREATE TABLE IF NOT EXISTS auto_goals (
  id      TEXT PRIMARY KEY,
  session TEXT NOT NULL,
  started TEXT NOT NULL,
  ended   TEXT,
  status  TEXT NOT NULL,
  schema  INTEGER NOT NULL,
  data    TEXT NOT NULL,
  updated TEXT NOT NULL
)
"""
RECORD_DEFAULTS = {
    "tier": "-", "worker": "-", "type": "-", "model": "-", "repo": "-",
    "goal_id": None,
    "started": None, "settled": False, "accepted": False, "open": False, "first_pass": False,
    "attempts": 0, "outside_failures": 0, "needs_fixes": False, "claude_fixed": False,
    "blocked": False, "check_failed": False, "tokens_in": 0, "tokens_out": 0,
    "lines_added": 0, "lines_removed": 0, "usd": None, "attempt_costs": [],
    "priced_partially": False, "minutes": None, "api_s": None, "worker_s": None, "billing": "-",
}


def ledger_path(cfg):
    raw = DEFAULT_LEDGER if "ledger" not in cfg else cfg["ledger"]
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"expected a path string, got {raw!r}")
    return expand(raw)


def open_ledger(path, *, create=True):
    if create:
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5.0)
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        if create:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute(LEDGER_TABLE)
            conn.execute(AUTO_GOAL_TABLE)
        return conn
    except Exception:
        conn.close()
        raise


def stats_when(value):
    try:
        return datetime.datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def run_in_days(run, days, today):
    if days is None:
        return True
    hit = re.match(r"(\d{8})", run)
    try:
        date = datetime.datetime.strptime(hit[1], "%Y%m%d").date() if hit else None
    except ValueError:
        date = None
    return date is not None and (today - date).days < days


def decode_ledger_row(data_text, schema):
    row = json.loads(data_text)
    if not isinstance(row, dict):
        raise ValueError("ledger row is not a JSON object")
    row.pop("_attempts", None)
    if row.get("legacy") is True:
        return None
    if schema != LEDGER_SCHEMA:
        row = {k: (list(v) if isinstance(v, list) else v) if k not in row else row[k]
               for k, v in RECORD_DEFAULTS.items()}
    row["started"] = stats_when(row.get("started"))
    return row


def _stats_auto_states(runs):
    """Stats can recover an end from state.json alone, even without the goal card."""
    states = {}
    for folder in glob.glob(os.path.join(glob.escape(runs), ".auto-*")):
        session = os.path.basename(folder)[len(".auto-"):]
        for directory in [*glob.glob(os.path.join(glob.escape(folder), "history", "*")), folder]:
            st = load_json(os.path.join(directory, "state.json"), None)
            if _validate_auto_state_dict(st, session):
                continue
            if not stats_when(st["started"]) or not stats_when(st["deadline"]):
                continue
            if st["status"] != AUTO_ACTIVE and not stats_when(st["ended"]):
                continue
            if directory != folder and (st["status"] == AUTO_ACTIVE or os.path.basename(directory) != st["id"]):
                continue
            states[st["id"]] = (st, directory)
    return states


def _read_auto_goals(conn, ledger_fail):
    goals = {}
    for gid, started, ended, status, data in conn.execute("SELECT id, started, ended, status, data FROM auto_goals"):
        try:
            snapshot = json.loads(data)
            start, end = stats_when(started), stats_when(ended)
            if not start or status not in AUTO_STATUSES or (status == AUTO_ACTIVE) != (end is None):
                raise ValueError(f"invalid auto goal state for {gid}")
            if not isinstance(snapshot, dict):
                raise ValueError(f"invalid auto goal snapshot for {gid}")
            for key in (*AUTO_GOAL_COUNTS, "usd"):
                value = snapshot.get(key, 0)
                if key == "usd" and value is None:
                    continue
                if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                    raise ValueError(f"invalid auto goal {key} for {gid}")
            goals[gid] = dict(started=start, ended=end, status=status, data=snapshot)
        except (ValueError, TypeError, OverflowError) as e:
            ledger_fail(e)
    return goals


def _write_auto_goal(conn, st, data):
    # Only an active row can change. A concurrent start or backfill must never thaw an end.
    conn.execute(
        "INSERT INTO auto_goals (id, session, started, ended, status, schema, data, updated) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
        "session=excluded.session, started=excluded.started, ended=excluded.ended, status=excluded.status, "
        "schema=excluded.schema, data=excluded.data, updated=excluded.updated WHERE auto_goals.status='active'",
        (st["id"], st["session_id"], st["started"], st["ended"] or None, st["status"],
         AUTO_GOAL_SCHEMA, json.dumps(data), now()),
    )


def _record_auto_ledger(cfg, start=None):
    """After releasing .lock, insert a start or freeze ends using the same scan as stats."""
    path = cfg.get("ledger", DEFAULT_LEDGER)
    try:
        if start is None:
            stats_records(cfg, resolve_repos=False)
        else:
            path = ledger_path(cfg)
            with contextlib.closing(open_ledger(path)) as conn, conn:
                _write_auto_goal(conn, start, {})
    except (sqlite3.Error, OSError, ValueError, TypeError) as e:
        print(f"muster: ledger {path}: {e}", file=sys.stderr)


def _auto_attempt_usage(attempts):
    tokens_in = tokens_out = 0
    usd = 0.0
    priced = 0
    complete = True
    for a in attempts:
        usage = a["usage"] or {}
        tokens = _valid_usage_tokens(usage)
        if tokens is None:
            complete = False
        else:
            tokens_in += tokens[0]
            tokens_out += tokens[1]
        if type(usage.get("usd")) in (float, int) and math.isfinite(usage["usd"]):
            usd += usage["usd"]
            priced += 1
    return tokens_in, tokens_out, usd, priced, complete


def _auto_snapshot(st, directory, pieces, attempts, saved):
    """Outcomes follow the first counted attempt. Starts and usage follow each worker launch."""
    data = {field: sum(r[field] for r in pieces)
            for field in ("settled", "accepted", "open", "first_pass", "blocked", "check_failed")}
    entries = _read_decisions_file(os.path.join(directory, "decisions.jsonl"))
    data["decisions"] = sum(e.get("kind") == "decision" and e.get("goal_id") == st["id"] for e in entries)
    tokens_in, tokens_out, usd, priced, complete = _auto_attempt_usage(attempts)
    # Subtract surviving attempts from each saved aggregate. Their usage follows their own goal.
    recorded = len(attempts)
    saved_starts = 0
    for r, surviving in saved:
        recorded += r["attempts"] + r["outside_failures"] - len(surviving)
        if all(a["meta"].get("retry_of") for a in surviving):
            saved_starts += 1
        inp, out, cost, prices, valid = _auto_attempt_usage(surviving)
        tokens_in += r["tokens_in"] - inp
        tokens_out += r["tokens_out"] - out
        usd += (r["usd"] or 0) - cost
        priced += len(r["attempt_costs"]) - prices
        complete = complete and valid
    # Slot claims are authoritative, including launches whose folders have disappeared.
    total, new_tasks = st["attempts_started"], st["tasks_started"]
    if not total and recorded:
        total = recorded
        new_tasks = saved_starts + sum(not a["meta"].get("retry_of") for a in attempts)
    data.update(new_tasks=new_tasks, attempts=total, retries=total - new_tasks,
                tokens_in=tokens_in, tokens_out=tokens_out, usd=usd if priced else None,
                usage_complete=complete and recorded == total, priced_partially=0 < priced < total,
                max_tasks=st["max_tasks"], budget_tokens=st["budget_tokens"], deadline=st["deadline"])
    return data


def stats_attempts(runs):
    def text(path):
        try:
            return read_text(path)
        except OSError:
            return ""

    attempts = {}
    for run in sorted(os.listdir(runs)) if os.path.isdir(runs) else []:
        d = os.path.join(runs, run)
        if run.startswith(".") or not os.path.isdir(d):
            continue
        for tid in sorted(os.listdir(d)):
            t = os.path.join(d, tid)
            if not os.path.isdir(t):
                continue
            meta = read_meta(t)
            status = text(os.path.join(t, "status")).strip()
            usage = load_json(os.path.join(t, "usage"), None)
            key = f"{run}/{tid}"
            attempts[key] = {
                "key": key, "id": tid, "run": run, "meta": meta, "status": status,
                "usage": usage if isinstance(usage, dict) else None,
                "review": text(os.path.join(t, "review.md")),
                "started": stats_when(meta.get("started")), "finished": stats_when(meta.get("finished")),
                "worker_exited": stats_when(meta.get("worker_exited")),
                # A canceled attempt or one that never started is not part of the record.
                "counted": not status.startswith("canceled") and bool(meta.get("started")),
            }
    return attempts


def stats_records(cfg, days=None, since=None, until=None, *, resolve_repos=True, ledger_errors=None, goals=None, advisor=None):
    """Read one record per piece of work and count pieces that predate reviews.
    Attempts of one piece of work are joined as the pane joins them (`retry_of`, then `x`/`x-r2` naming)."""
    runs = expand(cfg.get("runsDir", "~/.muster/runs"))
    today = datetime.date.today()
    states = _stats_auto_states(runs)

    def in_window(run, started):
        return (run_in_days(run, days, today)
                and (not since or started is not None and started >= since)
                and (not until or started is not None and started < until))

    def number(value):
        try:
            return float(value or 0)
        except (TypeError, ValueError):
            return 0.0

    attempts = stats_attempts(runs)
    if advisor is not None:
        for row in advisor_records(runs, attempts):
            if in_window(row["started"].strftime("%Y%m%d"), row["started"]):
                advisor.append(row)

    path = cfg.get("ledger", DEFAULT_LEDGER)

    def ledger_fail(err):
        msg = f"muster: ledger {path}: {err}"
        if ledger_errors is not None:
            ledger_errors.append(msg)
        print(msg, file=sys.stderr)

    conn = None
    ledger_rows = []
    ledger_attempts = {}
    owner = {}
    goal_rows = {}
    try:
        try:
            path = ledger_path(cfg)
            create = resolve_repos or bool(states)
            if create or os.path.exists(path):
                conn = open_ledger(path, create=create)
                rows = conn.execute("SELECT key, run, started, schema, data FROM pieces ORDER BY key").fetchall()
                parsed_attempts = {}
                parsed_owner = {}
                for key, _, _, _, row_data in rows:
                    obj = json.loads(row_data)
                    if not isinstance(obj, dict):
                        raise ValueError("ledger row is not a JSON object")
                    att = obj.get("_attempts")
                    att = [k for k in att if isinstance(k, str) and k] if isinstance(att, list) else []
                    parsed_attempts[key] = att
                    for ak in att:
                        parsed_owner[ak] = key
                ledger_rows = rows
                ledger_attempts = parsed_attempts
                owner = parsed_owner
                if create or conn.execute("SELECT 1 FROM sqlite_master WHERE name='auto_goals'").fetchone():
                    goal_rows = _read_auto_goals(conn, ledger_fail)
        except (sqlite3.Error, OSError, ValueError, TypeError) as e:
            if conn is not None:
                conn.close()
                conn = None
            ledger_fail(e)

        def trace(a, seen):
            retry_of = a["meta"].get("retry_of", "")
            parent = attempts.get(retry_of)
            if parent and parent["key"] not in seen:  # `seen` stops a hand-edited retry_of loop
                work, rnd = trace(parent, seen | {parent["key"]})
                return work, rnd + 1
            if not parent and retry_of in owner:
                return owner[retry_of], 2
            hit = re.match(r"^(.*)-r(\d+)$", a["id"])
            if not hit:
                return a["key"], 1
            base, rnd = f"{a['run']}/{hit[1]}", int(hit[2])
            # The preceding attempt can itself be a retry from another run.
            previous = f"{base}-r{rnd - 1}"
            if rnd > 2 and previous in attempts and previous not in seen:
                work, prev_round = trace(attempts[previous], seen | {previous})
                return work, prev_round + 1
            if base in attempts and base not in seen:
                work, first_round = trace(attempts[base], seen | {base})
                return work, first_round + rnd - 1
            return owner.get(base, base), rnd

        works = {}
        for a in attempts.values():
            work, a["round"] = trace(a, {a["key"]})
            works.setdefault(work, []).append(a)

        # A live piece whose ledger row records attempts no longer on disk is incomplete; use the ledger row.
        works = {work: items for work, items in works.items()
                 if all(k in attempts for k in ledger_attempts.get(work, ()))}

        # Unfiltered live keys: a piece whose folder exists in runsDir is never pulled back from the ledger.
        live_keys = set(works)
        # Collect complete goals before applying the independent piece date window.
        goal_pieces = {gid: [] for gid, (st, _) in states.items()
                       if st["status"] != AUTO_ACTIVE and not goal_rows.get(gid, {}).get("ended")}
        saved_pieces = {gid: [] for gid in goal_pieces}

        def last_verdict(a):
            verdicts = VERDICT.findall(a["review"])
            return (verdicts[-1] if verdicts else "").lower()

        def accepted(a):
            # The pane's rules: the last Verdict line counts, and only when review.md names the current diff.
            if a["status"] != "done" or "changes" not in a["meta"]:
                return False
            verdict = last_verdict(a)
            m = a["meta"]
            covers = not m.get("changes_sha256") or m["changes_sha256"] in a["review"]
            fixes = verdict == "needs fixes" and covers
            return (verdict in ("approved", "user override") and covers) or \
                (fixes and (m.get("changes") or "").startswith("0 files"))

        if resolve_repos:
            resolve_stats_repos([a for work, items in works.items()
                                 if run_in_days(work.split("/", 1)[0], days, today) for a in items])
        records = []
        legacy = 0
        to_write = []
        for work, items in works.items():
            counted = [a for a in items if a["counted"]]
            if not counted:
                continue
            first = min(counted, key=lambda a: (a["started"] or datetime.datetime.min, a["round"]))
            started = first["started"]
            run_name = work.split("/", 1)[0]
            selected = in_window(run_name, started)
            if not selected and first["meta"].get("goal_id") not in goal_pieces:
                continue
            started_str = started.strftime("%Y-%m-%d %H:%M:%S") if started else None
            attempt_keys = sorted(a["key"] for a in items)
            newest = max(counted, key=lambda a: (a["round"], a["started"] or datetime.datetime.min))
            if newest["status"] == "done" and "changes" not in newest["meta"]:
                if not selected:
                    continue
                legacy += 1
                if resolve_repos:
                    data = json.dumps({"legacy": True, "_attempts": attempt_keys}, ensure_ascii=False)
                    to_write.append((work, run_name, started_str, LEDGER_SCHEMA, data))
                continue
            meta = first["meta"]
            fields = {field: meta.get(field) for field in ("tier", "worker", "type", "model")}
            fields["repo"] = first.get("repo_name")
            if not fields["model"]:
                fields["model"] = (first["usage"] or {}).get("model")
            if not fields["type"]:
                workers = cfg.get("workers")
                worker = workers.get(meta.get("worker")) if isinstance(workers, dict) else None
                fields["type"] = worker.get("type") if isinstance(worker, dict) else None
            record = {k: v if isinstance(v, str) and v else "-" for k, v in fields.items()}
            rounds = sum(a["meta"].get("failure") not in NOT_TASK for a in counted)
            ok = accepted(newest)
            # An outside failure leaves the work open until its rerun.
            settled = ok or (newest["status"].startswith("failed:") and newest["meta"].get("failure") not in NOT_TASK)
            claude_fixed = settled and any(re.search(r"^Fixed by:[^\S\n]*Claude", a["review"], re.I | re.M)
                                           for a in counted)
            sent_back = settled and (bool(re.search(r"^Fixed in:", newest["review"], re.M)) or any(
                re.match(r"[1-9]\d* files?\b", a["meta"].get("changes", "")) and last_verdict(a) == "needs fixes"
                for a in counted))

            costs, minutes, worker_secs, api_secs, billing = [], [], [], [], set()
            tokens_in = tokens_out = lines_added = lines_removed = 0
            api_complete = True
            for a in counted:
                u = a["usage"] or {}
                tokens_in += number(u.get("input"))
                out_tok = number(u.get("output"))
                tokens_out += out_tok
                if isinstance(u.get("usd"), (int, float)) and not isinstance(u.get("usd"), bool):
                    costs.append(u["usd"])
                if u.get("billing") in ("metered", "subscription"):
                    billing.add(u["billing"])
                if a["started"] and a["finished"]:
                    minutes.append((a["finished"] - a["started"]).total_seconds() / 60)
                worker_end = a["worker_exited"] or a["finished"]
                if a["started"] and worker_end and worker_end > a["started"]:
                    worker_secs.append((worker_end - a["started"]).total_seconds())
                if out_tok > 0:
                    api_val = u.get("api_s")
                    if isinstance(api_val, (int, float)) and not isinstance(api_val, bool) and api_val > 0:
                        api_secs.append(float(api_val))
                    else:
                        api_complete = False
                changes = re.match(r"\d+ files? \+(\d+) -(\d+)\b", a["meta"].get("changes", ""))
                if changes:
                    lines_added += int(changes[1])
                    lines_removed += int(changes[2])

            record.update(
                goal_id=meta.get("goal_id") or None,
                started=started, settled=settled, accepted=ok, open=not settled,
                first_pass=ok and rounds == 1 and not claude_fixed and "Fixed in:" not in newest["review"],
                attempts=rounds, outside_failures=len(counted) - rounds, needs_fixes=sent_back, claude_fixed=claude_fixed,
                blocked=settled and any(a["meta"].get("failure") == "blocked" for a in counted),
                check_failed=settled and any(
                    a["status"].startswith("failed: done check failed")
                    or a["meta"].get("check_before", "").startswith("fail")
                    for a in counted),
                tokens_in=tokens_in, tokens_out=tokens_out, lines_added=lines_added, lines_removed=lines_removed,
                usd=sum(costs) if costs else None, attempt_costs=costs, priced_partially=0 < len(costs) < len(counted),
                minutes=sum(minutes) if minutes else None,
                api_s=round(sum(api_secs), 1) if api_complete and api_secs else None,
                worker_s=round(sum(worker_secs), 1) if worker_secs else None,
                billing=stats_billing(billing),
            )
            if record["goal_id"] in goal_pieces:
                goal_pieces[record["goal_id"]].append(record)
            if not selected:
                continue
            records.append(record)
            if resolve_repos and settled:
                data = json.dumps({**record, "started": started_str, "_attempts": attempt_keys}, ensure_ascii=False)
                to_write.append((work, run_name, started_str, LEDGER_SCHEMA, data))

        if conn is not None and resolve_repos and to_write:
            try:
                ts = now()
                with conn:
                    conn.executemany(
                        "INSERT INTO pieces (key, run, started, schema, data, updated) "
                        "VALUES (?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET "
                        "run=excluded.run, started=excluded.started, schema=excluded.schema, "
                        "data=excluded.data, updated=excluded.updated",
                        [(k, r, s, sc, d, ts) for k, r, s, sc, d in to_write],
                    )
            except (sqlite3.Error, OSError, ValueError, TypeError) as e:
                ledger_fail(e)

        extra_records, extra_legacy = [], 0
        try:
            for key, row_run, row_started, row_schema, row_data in ledger_rows:
                if key in live_keys:
                    continue
                selected = in_window(row_run, stats_when(row_started))
                if not selected and not goal_pieces:
                    continue
                rec = decode_ledger_row(row_data, row_schema)
                if rec and rec.get("goal_id") in goal_pieces:
                    goal_pieces[rec["goal_id"]].append(rec)
                    surviving = [attempts[k] for k in ledger_attempts[key] if k in attempts and attempts[k]["counted"]]
                    saved_pieces[rec["goal_id"]].append((rec, surviving))
                if not selected:
                    continue
                if rec is None:
                    extra_legacy += 1
                else:
                    extra_records.append(rec)
            records.extend(extra_records)
            legacy += extra_legacy
        except (ValueError, TypeError) as e:
            ledger_fail(e)

        launches = {gid: [] for gid in goal_pieces}
        if launches:
            for a in attempts.values():
                gid = a["meta"].get("goal_id")
                if gid in launches and a["meta"].get("started"):
                    launches[gid].append(a)
        for gid, (st, directory) in states.items():
            stored = goal_rows.get(gid, {})
            if stored.get("ended") and st["status"] == AUTO_ACTIVE:
                continue
            data = stored.get("data", {})
            if gid in goal_pieces:
                data = _auto_snapshot(st, directory, goal_pieces[gid], launches[gid], saved_pieces[gid])
                # The terminal state is visible before stop/deadline cancellation finishes.
                canceling = st["status"] not in ("task_limited", "budget_limited") and any(
                    not a["finished"] and a["status"].startswith(("queued", "running")) for a in launches[gid])
                if conn is not None and not canceling:
                    try:
                        with conn:
                            _write_auto_goal(conn, st, data)
                    except (sqlite3.Error, OSError, ValueError, TypeError) as e:
                        ledger_fail(e)
            goal_rows[gid] = dict(started=stats_when(st["started"]), ended=stats_when(st["ended"]),
                                  status=st["status"], data=data)
        if goals is not None:
            for goal in goal_rows.values():
                started = goal["started"]
                if started and in_window(started.strftime("%Y%m%d"), started):
                    goals.append(goal)
    finally:
        if conn is not None:
            conn.close()
    return records, legacy


def stats_summary(records):
    """Rates and usage describe settled work; activity and outside failures include open work."""
    settled = [r for r in records if r["settled"]]
    totals = {field: sum(r[field] for r in records) for field in (
        "settled", "accepted", "open", "first_pass", "blocked", "check_failed", "needs_fixes",
        "claude_fixed", "outside_failures", "lines_added", "lines_removed")}
    for field in ("attempts", "tokens_in", "tokens_out"):
        totals[field] = sum(r[field] for r in settled)
    priced = [r for r in settled if r["usd"] is not None]
    # Preserve the table's attempt-by-attempt rounding at half-cent boundaries.
    usd = 0.0
    for r in priced:
        for cost in r.get("attempt_costs", (r["usd"],)):
            usd += cost
    minutes = [r["minutes"] for r in settled if r["minutes"] is not None]
    totals.update(
        usd=usd if priced else None,
        # Cost per accepted piece divides by every accepted piece, so it only means something when most are priced.
        per_accepted_priced=2 * len(priced) >= len(settled),
        priced_partially=bool(priced) and (len(priced) < len(settled) or any(r["priced_partially"] for r in priced)),
        median_minutes=statistics.median(minutes) if minutes else None,
        billing=stats_billing({r["billing"] for r in settled if r["billing"] != "-"}),
    )
    return totals


def stats_groups(records, by):
    groups = {}
    for r in records:
        key = tuple(r[field] for field in by)
        groups.setdefault(key, []).append(r)
    order = {"low": 0, "standard": 1, "high": 2, "-": 3}

    def sort_key(key):
        if "tier" in by:
            i = by.index("tier")
            return (order.get(key[i], 4), *key[:i], *key[i + 1:])
        return key

    for key in sorted(groups, key=sort_key):
        yield key, groups[key]


def auto_summary(goals):
    """Only terminal snapshots contribute to outcomes, time, work and usage."""
    ended = [g for g in goals if g["ended"] and g["status"] != AUTO_ACTIVE]
    snapshots = [g["data"] for g in ended]
    totals = {field: sum(s.get(field, 0) for s in snapshots) for field in AUTO_GOAL_COUNTS}
    outcomes = {status: sum(g["status"] == status for g in ended)
                for status in (*AUTO_MODEL_END_STATUSES, *AUTO_LIMIT_STATUSES)}
    seconds = [(g["ended"] - g["started"]).total_seconds() for g in ended]
    wall = "-"
    if seconds:
        wall = f"{_fmt_auto_duration(sum(seconds))} total, {_fmt_auto_duration(statistics.median(seconds))} median"
    complete = all(s.get("usage_complete", True) for s in snapshots)
    costs = [s["usd"] for s in snapshots if s.get("usd") is not None]
    partial = not complete or any(s.get("priced_partially") or (s.get("attempts") and s.get("usd") is None)
                                  for s in snapshots)

    def rate(count, total):
        return f"{100 * count / total:.0f}%" if total else "-"

    totals.update(
        goals=f"{len(goals)} ({len(ended)} ended, {len(goals) - len(ended)} active)",
        goal_success=rate(outcomes["complete"], len(ended)), outcomes=outcomes, wall=wall,
        task_success=rate(totals["accepted"], totals["settled"]),
        first_pass_rate=rate(totals["first_pass"], totals["accepted"]),
        tokens=("" if complete else "≥") + str(round(totals["tokens_in"] + totals["tokens_out"])),
        cost=(("≥" if partial else "") + f"${sum(costs):.2f}") if costs else "-",
    )
    return totals


def stats(cfg, days=None, since=None, until=None, by=DEFAULT_STATS_FIELDS):
    goals = []
    advisor = []
    records, legacy = stats_records(cfg, days, since, until, resolve_repos="repo" in by, goals=goals, advisor=advisor)
    header = (*by, "settled", "accepted", "open", "first_pass", "attempts_per_work",
              "blocked", "check_failed", "needs_fixes", "claude_fixed", "outside_failures",
              "median_minutes", "tokens_per_accepted", "usd_per_accepted", "billing")
    lines = ["\t".join(header)]
    small_sample = False
    for key, group in stats_groups(records, by):
        g = stats_summary(group)
        small_sample |= g["settled"] < 30
        ok = g["accepted"]
        usd = "-"
        if ok and g["usd"] is not None and g["per_accepted_priced"]:
            usd = ("≥" if g["priced_partially"] else "") + f"{g['usd'] / ok:.2f}"
        lines.append("\t".join([
            *key, str(g["settled"]), str(ok), str(g["open"]),
            f"{100 * g['first_pass'] / ok:.0f}%" if ok else "-",
            f"{g['attempts'] / g['settled']:.1f}" if g["settled"] else "-",
            str(g["blocked"]), str(g["check_failed"]), str(g["needs_fixes"]), str(g["claude_fixed"]),
            str(g["outside_failures"]), f"{g['median_minutes']:.1f}" if g["median_minutes"] is not None else "-",
            str(round((g["tokens_in"] + g["tokens_out"]) / ok)) if ok else "-",
            usd, g["billing"],
        ]))
    lines.append("Subscription dollars are API-equivalent, not money paid.")
    if legacy:
        lines.append(f"{legacy} pieces of work from before reviews were recorded are left out.")
    if small_sample:
        lines.append("Rows with fewer than 30 settled pieces of work are small samples: only large differences are meaningful.")
    if goals:
        g = auto_summary(goals)
        lines.extend([
            "", "Auto",
            f"Goals started: {g['goals']}",
            f"Goal success rate: {g['goal_success']}",
            "Outcomes: " + ", ".join(f"{status} {n}" for status, n in g["outcomes"].items()),
            f"Wall duration: {g['wall']}",
            f"New tasks: {g['new_tasks']}, retries: {g['retries']}, attempts: {g['attempts']}",
            f"Settled: {g['settled']}, accepted: {g['accepted']}, open: {g['open']}",
            f"Task success rate: {g['task_success']}, first pass: {g['first_pass_rate']}",
            f"Blocked: {g['blocked']}, check failed: {g['check_failed']}",
            f"Decisions: {g['decisions']}",
            f"Worker tokens recorded: {g['tokens']}, cost: {g['cost']}",
        ])
    if advisor:
        from stats_view import advisor_metrics
        lines.append("")
        lines.extend(f"{label}: {value}" for label, value in advisor_metrics(advisor))
    return "\n".join(lines)


# ---------- auto ----------

AUTO_STATE_VERSION = 1
AUTO_DEFAULT_HOURS = 8.0
AUTO_DEFAULT_MAX_TASKS = 60
AUTO_ACTIVE = "active"
AUTO_MODEL_END_STATUSES = ("complete", "blocked", "stopped")
AUTO_LIMIT_STATUSES = ("time_limited", "task_limited", "budget_limited")
AUTO_STATUSES = (AUTO_ACTIVE, *AUTO_MODEL_END_STATUSES, *AUTO_LIMIT_STATUSES)
AUTO_CYCLE_KINDS = ("progress", "verified_wait", "no_progress")
AUTO_GOAL_FILES = ("goal.md", "state.json", "decisions.jsonl", "summary.md")


@contextlib.contextmanager
def _runs_lock(runs):
    os.makedirs(runs, exist_ok=True)
    with open(os.path.join(runs, ".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _valid_session_id(session):
    if not isinstance(session, str) or not session or session.strip() != session:
        return False
    if session in (".", "..") or ".." in session or "/" in session or "\\" in session:
        return False
    if any(c in session for c in ("\x00", "\n", "\r")):
        return False
    return os.path.basename(session) == session


def auto_dir(runs, session):
    if not _valid_session_id(session):
        raise ValueError(f"invalid session id {session!r}")
    return os.path.join(runs, f".auto-{session}")


def auto_state_path(runs, session):
    return os.path.join(auto_dir(runs, session), "state.json")


def auto_goal_path(runs, session):
    return os.path.join(auto_dir(runs, session), "goal.md")


def auto_decisions_path(runs, session):
    return os.path.join(auto_dir(runs, session), "decisions.jsonl")


def auto_summary_path(runs, session):
    return os.path.join(auto_dir(runs, session), "summary.md")


def auto_history_dir(runs, session):
    return os.path.join(auto_dir(runs, session), "history")


def auto_off_path(runs, session):
    if not _valid_session_id(session):
        raise ValueError(f"invalid session id {session!r}")
    return os.path.join(runs, f".off-{session}")


def _atomic_write_bytes(path, data):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _atomic_write_json(path, obj):
    data = (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    _atomic_write_bytes(path, data)


def _append_jsonl_line(path, obj):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    line = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o666)
    try:
        view = memoryview(line)
        written = 0
        while written < len(line):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise OSError("short write")
            written += n
        os.fsync(fd)
    finally:
        os.close(fd)


def _validate_auto_state_dict(st, session=None):
    if not isinstance(st, dict):
        return "state is not a JSON object"
    if type(st.get("version")) is not int or st["version"] != AUTO_STATE_VERSION:
        return f"unknown version {st.get('version')!r}"
    if not _valid_session_id(st.get("id")):
        return "missing or invalid id"
    if not _valid_session_id(st.get("session_id")):
        return "missing or invalid session_id"
    if session is not None and st["session_id"] != session:
        return f"session_id mismatch ({st['session_id']!r} != {session!r})"
    if st.get("status") not in AUTO_STATUSES:
        return f"unknown status {st.get('status')!r}"
    for key in ("started_at", "deadline_at", "max_tasks"):
        v = st.get(key)
        if type(v) is not int or v <= 0:
            return f"invalid {key}"
    bt = st.get("budget_tokens")
    if bt is not None and (type(bt) is not int or bt <= 0):
        return "invalid budget_tokens"
    for key in ("tasks_started", "attempts_started", "cycle_at", "acceptance_done",
                "acceptance_total", "blocker_streak", "no_progress", "ended_at"):
        v = st.get(key)
        if type(v) is not int or v < 0:
            return f"invalid {key}"
    for key in ("started", "deadline", "last_cycle_kind", "blocker_key", "ended", "end_reason"):
        if not isinstance(st.get(key), str):
            return f"invalid {key}"
    if st["last_cycle_kind"] and st["last_cycle_kind"] not in AUTO_CYCLE_KINDS:
        return f"unknown last_cycle_kind {st['last_cycle_kind']!r}"
    if "title" in st and not isinstance(st["title"], str):
        return "invalid title"
    return None


def load_auto_state(runs, session):
    """Return (state_dict, None) if valid, (None, None) if no auto dir exists, or (None, error) if broken."""
    if not _valid_session_id(session):
        return None, f"invalid session id {session!r}"
    d = auto_dir(runs, session)
    if not os.path.exists(d):
        return None, None
    sp = os.path.join(d, "state.json")
    gp = os.path.join(d, "goal.md")
    if not os.path.isfile(sp):
        return None, f"missing {sp}"
    try:
        with open(sp, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError) as e:
        return None, f"unparseable {sp}: {e}"
    why = _validate_auto_state_dict(st, session=session)
    if why:
        return None, f"invalid {sp}: {why}"
    if not os.path.isfile(gp):
        return None, f"missing {gp}"
    try:
        if not read_text(gp).strip():
            return None, f"empty {gp}"
    except OSError as e:
        return None, f"unreadable {gp}: {e}"
    return st, None


def load_auto_history_state(runs, session, goal_id):
    """Return archived state dict for `goal_id` under `.auto-<session>/history/<goal_id>/state.json`, or None."""
    if not _valid_session_id(session) or not _valid_session_id(goal_id):
        return None
    sp = os.path.join(auto_history_dir(runs, session), goal_id, "state.json")
    if not os.path.isfile(sp):
        return None
    try:
        with open(sp, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        return None
    if _validate_auto_state_dict(st, session=session):
        return None
    return st if st.get("id") == goal_id else None


def _goal_title(goal_path):
    try:
        for line in read_text(goal_path).splitlines():
            s = line.strip()
            if s:
                return s.lstrip("#").strip()
    except OSError:
        pass
    return ""


def _parse_auto_until(value, now_ts):
    """Parse an absolute deadline string into (epoch_int, local_str). Raises ValueError on bad or non-future time."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("empty --until value")
    raw = value.strip()
    dt = None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.datetime.strptime(raw, fmt)
            break
        except ValueError:
            pass
    if dt is None:
        if ":" not in raw or ("T" not in raw and " " not in raw):
            raise ValueError(f"expected absolute datetime YYYY-MM-DD HH:MM[:SS] or ISO-8601, got {value!r}")
        try:
            dt = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError as e:
            raise ValueError(f"invalid --until datetime {value!r}: {e}") from e
    ts = int(dt.timestamp())
    if ts <= now_ts:
        raise ValueError(f"deadline {value!r} is not in the future")
    return ts, datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def _new_goal_id(started_ts, runs, session):
    prefix = datetime.datetime.fromtimestamp(started_ts).strftime("%Y%m%d-%H%M%S")
    hist = auto_history_dir(runs, session)
    st, _ = load_auto_state(runs, session)
    cur = st.get("id") if st else None
    for _ in range(32):
        gid = f"{prefix}-{os.urandom(2).hex()}"
        if gid != cur and not os.path.exists(os.path.join(hist, gid)):
            return gid
    raise RuntimeError("could not allocate unique goal_id")


def _archive_auto_dir_locked(runs, session, now_ts):
    d = auto_dir(runs, session)
    if not os.path.isdir(d):
        return None
    present = [name for name in AUTO_GOAL_FILES if os.path.isfile(os.path.join(d, name))]
    if not present:
        return None
    old_id = None
    sp = os.path.join(d, "state.json")
    if os.path.isfile(sp):
        try:
            with open(sp, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict) and _valid_session_id(raw.get("id")):
                old_id = raw["id"]
        except (OSError, ValueError):
            pass
    if not old_id:
        old_id = "corrupt-" + datetime.datetime.fromtimestamp(now_ts).strftime("%Y%m%d-%H%M%S")
    hist = auto_history_dir(runs, session)
    dest = os.path.join(hist, old_id)
    suffix = 1
    while os.path.exists(dest):
        dest = os.path.join(hist, f"{old_id}-{suffix}")
        suffix += 1
    os.makedirs(dest, exist_ok=True)
    for name in present:
        src = os.path.join(d, name)
        shutil.copy2(src, os.path.join(dest, name))
    for name in ("decisions.jsonl", "summary.md"):
        p = os.path.join(d, name)
        if os.path.isfile(p):
            os.unlink(p)
    return dest


def _valid_usage_tokens(u):
    """Return (input, output) ints for non-negative integer token counts, else None."""
    if not isinstance(u, dict):
        return None
    inp, out = u.get("input"), u.get("output")
    if (isinstance(inp, bool) or not isinstance(inp, int) or inp < 0 or
            isinstance(out, bool) or not isinstance(out, int) or out < 0):
        return None
    return inp, out


def _goal_task_dirs(runs, goal_id):
    """All task dirs under `runs` whose meta binds them to `goal_id`, skipping hidden top-level dirs."""
    found = []
    if not goal_id or not os.path.isdir(runs):
        return found
    for name in sorted(os.listdir(runs)):
        if name.startswith("."):
            continue
        run_dir = os.path.join(runs, name)
        if not os.path.isdir(run_dir):
            continue
        for tid in sorted(os.listdir(run_dir)):
            task = os.path.join(run_dir, tid)
            if not os.path.isdir(task):
                continue
            m = read_meta(task)
            if m.get("goal_id") == goal_id:
                found.append((task, m))
    return found


def auto_goal_usage(runs, goal_id):
    """Recorded worker usage across all attempts of `goal_id` (pre-launch gate, not an absolute ceiling).
    `input + output` already includes cached/reasoning tokens; `usd: null` still counts. Any finished attempt
    that started a worker without a valid `usage` file sets `usage_complete` to False."""
    tokens_in, tokens_out, in_flight = 0, 0, 0
    missing = []
    for task, m in _goal_task_dirs(runs, goal_id):
        try:
            status = read_text(os.path.join(task, "status")).strip()
        except OSError:
            status = ""
        if "finished" not in m and (live(m, status) or status.startswith(("queued", "running"))):
            in_flight += 1
        tok = _valid_usage_tokens(load_json(os.path.join(task, "usage"), None))
        if tok is not None:
            tokens_in += tok[0]
            tokens_out += tok[1]
        elif "started" in m and "finished" in m:
            missing.append(task_ref(task))
    return {
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tokens_used": tokens_in + tokens_out,
        "usage_complete": not missing,
        "missing_usage": missing,
        "in_flight": in_flight,
    }


def read_auto_decisions(runs, session):
    """Read `decisions.jsonl`, preserving valid entries and marking malformed lines as corrupt."""
    try:
        path = auto_decisions_path(runs, session)
    except ValueError:
        return []
    return _read_decisions_file(path)


def _read_decisions_file(path):
    entries = []
    if not os.path.isfile(path):
        return entries
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return entries
    for lineno, raw in enumerate(lines, 1):
        s = raw.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            entries.append({"kind": "corrupt", "line": lineno, "raw": short(s, 200)})
            continue
        if not isinstance(obj, dict):
            entries.append({"kind": "corrupt", "line": lineno, "raw": short(s, 200)})
            continue
        entries.append(obj)
    return entries


def _flip_auto_terminal_locked(runs, session, st, new_status, reason, now_ts=None):
    """Flip an active goal state to a terminal status atomically under `_runs_lock`. Never overwrites terminal."""
    if st.get("status") != AUTO_ACTIVE:
        return False
    ts = int(time.time() if now_ts is None else now_ts)
    st["status"] = new_status
    st["ended"] = datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    st["ended_at"] = ts
    st["end_reason"] = reason
    _atomic_write_json(auto_state_path(runs, session), st)
    return True


def _auto_flip_time_limited(runs, session, goal_id, now_ts=None):
    """Flip `goal_id` to `time_limited` if it is still the active goal for `session`."""
    if not _valid_session_id(session) or not _valid_session_id(goal_id):
        return False
    with _runs_lock(runs):
        st, _ = load_auto_state(runs, session)
        if st and st["id"] == goal_id and st["status"] == AUTO_ACTIVE:
            return _flip_auto_terminal_locked(runs, session, st, "time_limited", "deadline reached", now_ts=now_ts)
    return False


def _finish_auto_deadline(task, runs, session, goal_id, cfg, *, check_note=False):
    _auto_flip_time_limited(runs, session, goal_id)
    _cancel_goal_tasks(runs, goal_id, "auto deadline", cfg=cfg, exclude_task=task)
    extra = {"check": "canceled: auto deadline"} if check_note else {}
    append_meta(task, canceled="auto deadline", **extra)
    log_event(task, "canceled", cfg=cfg, reason="auto deadline")
    finish(task, 128 + signal.SIGTERM, "canceled: auto deadline", cfg=cfg)
    _record_auto_ledger(cfg)
    return 128 + signal.SIGTERM


def _cancel_goal_tasks(runs, goal_id, reason, cfg=None, exclude_task=None):
    """Cancel every queued or running task bound to `goal_id` and confirm it left queued/running."""
    excl = os.path.realpath(exclude_task) if exclude_task else None
    canceled = []
    for task, m in _goal_task_dirs(runs, goal_id):
        if excl and os.path.realpath(task) == excl:
            continue
        m = read_meta(task)
        if "finished" in m:
            continue
        try:
            status = read_text(os.path.join(task, "status")).strip()
        except OSError:
            status = ""
        if status and not status.startswith(("queued", "running")):
            continue
        cancel(task, reason, cfg=cfg)
        m2 = read_meta(task)
        try:
            st2 = read_text(os.path.join(task, "status")).strip()
        except OSError:
            st2 = ""
        if "finished" not in m2 or st2.startswith(("queued", "running")):
            finish(task, 0, f"canceled: {reason}" if reason else "canceled", cfg=cfg)
        canceled.append(task)
    return canceled


def _format_auto_refused(auto_status, state=None, *, goal_id=None, missing_id=False):
    if missing_id and goal_id:
        return f"MUSTER_AUTO_REFUSED status=active goal_id={goal_id}. Pass --goal-id {goal_id} for the active auto goal."
    if isinstance(state, dict) and "tasks_started" in state and "max_tasks" in state:
        tasks_part = f"{state['tasks_started']}/{state['max_tasks']}"
    else:
        tasks_part = "0/0"
    return (f"MUSTER_AUTO_REFUSED status={auto_status} tasks={tasks_part}. "
            "Do not retry; run auto status, write the summary and report.")


def refuse_auto(task, cfg, goal_id, auto_status, state=None, *, missing_id=False,
                names=None, cwd=None, session="", after=(), priority=0, retried="", tier=None,
                in_detached=False):
    """Refuse a launch under auto mode using exit code 3 and `finish()` so status and meta agree."""
    line = _format_auto_refused(auto_status, state, goal_id=goal_id, missing_id=missing_id)
    meta_path = os.path.join(task, "meta")
    if not in_detached and not os.path.exists(meta_path):
        with open(meta_path, "w") as f:
            f.write(
                f"workers={','.join(names or ())}\ncwd={cwd or ''}\nsession={session}\n"
                f"pid={os.getpid()}\nafter={','.join(after)}\npriority={priority}\n"
                f"retry_of={retried}\ntier={tier or ''}\n"
            )
    extra = {"failure": "auto_limit", "auto_status": auto_status, "last_error": line}
    if goal_id and read_meta(task).get("goal_id") != goal_id:
        extra["goal_id"] = goal_id
    append_meta(task, **extra)
    finish(task, 3, f"failed: refused, auto {auto_status}", cfg=cfg)
    print(line, file=sys.stderr)
    sys.stderr.flush()
    if not in_detached:
        try:
            with open(os.path.join(task, "runner.log"), "w") as f:
                f.write(line + "\n")
        except OSError:
            pass
    return 3


def _fmt_auto_duration(seconds):
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m{sec:02d}s"
    return f"{sec}s"


def auto_start(cfg, session, goal_file, *, title=None, hours=None, until=None,
               max_tasks=AUTO_DEFAULT_MAX_TASKS, budget_tokens=None, acceptance_total=0, now_ts=None):
    if not _valid_session_id(session):
        print(f"muster: invalid session id {session!r}", file=sys.stderr)
        return 1
    if not goal_file or not os.path.isfile(goal_file):
        print(f"muster: --goal-file {goal_file!r} does not exist", file=sys.stderr)
        return 1
    try:
        with open(goal_file, "rb") as f:
            goal_bytes = f.read()
        goal_text = goal_bytes.decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        print(f"muster: cannot read --goal-file {goal_file}: {e}", file=sys.stderr)
        return 1
    if not goal_text.strip():
        print(f"muster: --goal-file {goal_file} is empty", file=sys.stderr)
        return 1
    clean_title = None
    if title is not None:
        clean_title = re.sub(r"\s+", " ", str(title)).strip()
        if not clean_title:
            print("muster: --title must not be empty", file=sys.stderr)
            return 1
    if hours is not None and until is not None:
        print("muster: pass either --hours or --until, not both", file=sys.stderr)
        return 1
    if type(max_tasks) is not int or max_tasks <= 0:
        print(f"muster: --max-tasks must be a positive integer, got {max_tasks!r}", file=sys.stderr)
        return 1
    if budget_tokens is not None and (type(budget_tokens) is not int or budget_tokens <= 0):
        print(f"muster: --budget-tokens must be a positive integer, got {budget_tokens!r}", file=sys.stderr)
        return 1
    if type(acceptance_total) is not int or acceptance_total < 0:
        print(f"muster: --acceptance-total must be a non-negative integer, got {acceptance_total!r}", file=sys.stderr)
        return 1
    ts = time.time() if now_ts is None else float(now_ts)
    started_ts = int(ts)
    if until is not None:
        try:
            deadline_ts, deadline_str = _parse_auto_until(until, ts)
        except ValueError as e:
            print(f"muster: {e}", file=sys.stderr)
            return 1
    else:
        h = AUTO_DEFAULT_HOURS if hours is None else hours
        if isinstance(h, bool) or not isinstance(h, (int, float)) or not math.isfinite(h) or h <= 0:
            print(f"muster: --hours must be a positive number, got {hours!r}", file=sys.stderr)
            return 1
        deadline_ts = int(math.ceil(ts + h * 3600))
        if deadline_ts <= started_ts:
            print("muster: deadline must be in the future", file=sys.stderr)
            return 1
        deadline_str = datetime.datetime.fromtimestamp(deadline_ts).strftime("%Y-%m-%d %H:%M:%S")

    runs = expand(cfg.get("runsDir", "~/.muster/runs"))
    expired_old_id = None
    with _runs_lock(runs):
        st, _ = load_auto_state(runs, session)
        if st is not None and st["status"] == AUTO_ACTIVE:
            if ts < st["deadline_at"]:
                print(f"muster: auto goal {st['id']} is already active for session {session}; "
                      f"run `muster.py auto end {session} stopped --reason ...` or `/muster-auto off` first",
                      file=sys.stderr)
                return 1
            _flip_auto_terminal_locked(runs, session, st, "time_limited", "deadline reached", now_ts=ts)
            expired_old_id = st["id"]
        _archive_auto_dir_locked(runs, session, ts)
        goal_id = _new_goal_id(started_ts, runs, session)
        started_str = datetime.datetime.fromtimestamp(started_ts).strftime("%Y-%m-%d %H:%M:%S")
        state = {
            "version": AUTO_STATE_VERSION,
            "id": goal_id,
            "session_id": session,
            "status": AUTO_ACTIVE,
            "started": started_str,
            "started_at": started_ts,
            "deadline": deadline_str,
            "deadline_at": deadline_ts,
            "max_tasks": max_tasks,
            "budget_tokens": budget_tokens,
            "tasks_started": 0,
            "attempts_started": 0,
            "last_cycle_kind": "",
            "cycle_at": 0,
            "acceptance_done": 0,
            "acceptance_total": acceptance_total,
            "blocker_key": "",
            "blocker_streak": 0,
            "no_progress": 0,
            "ended": "",
            "ended_at": 0,
            "end_reason": "",
        }
        if clean_title is not None:
            state["title"] = clean_title
        _atomic_write_bytes(auto_goal_path(runs, session), goal_bytes)
        _atomic_write_json(auto_state_path(runs, session), state)
        try:
            os.unlink(auto_off_path(runs, session))
        except FileNotFoundError:
            pass
    if expired_old_id:
        _cancel_goal_tasks(runs, expired_old_id, "auto deadline", cfg=cfg)
        _record_auto_ledger(cfg)
    _record_auto_ledger(cfg, start=state)
    tz = datetime.datetime.fromtimestamp(deadline_ts).astimezone().strftime("%z")
    tz_fmt = f"{tz[:3]}:{tz[3:]}" if len(tz) == 5 else tz
    print(f"goal_id={goal_id}")
    print(f"deadline={deadline_str} ({tz_fmt})")
    return 0


def auto_cycle(cfg, session, kind, *, blocker=None, acceptance=None, now_ts=None):
    if not _valid_session_id(session):
        print(f"muster: invalid session id {session!r}", file=sys.stderr)
        return 1
    if kind not in AUTO_CYCLE_KINDS:
        print(f"muster: invalid cycle kind {kind!r} (expected: {', '.join(AUTO_CYCLE_KINDS)})", file=sys.stderr)
        return 1
    clean_blocker = None
    if blocker is not None:
        clean_blocker = blocker.strip()
        if not clean_blocker:
            print("muster: --blocker must not be empty", file=sys.stderr)
            return 1
    if acceptance is not None and (type(acceptance) is not int or acceptance < 0):
        print(f"muster: --acceptance must be a non-negative integer, got {acceptance!r}", file=sys.stderr)
        return 1
    ts = time.time() if now_ts is None else float(now_ts)
    runs = expand(cfg.get("runsDir", "~/.muster/runs"))
    cancel_id, cancel_reason = None, ""
    with _runs_lock(runs):
        st, err = load_auto_state(runs, session)
        if st is None:
            print(f"muster: {err or f'no auto goal for session {session}'}", file=sys.stderr)
            return 1
        if st["status"] == AUTO_ACTIVE and os.path.exists(auto_off_path(runs, session)):
            _flip_auto_terminal_locked(runs, session, st, "stopped", "muster turned off", now_ts=ts)
            cancel_id, cancel_reason = st["id"], "auto stopped: muster turned off"
        elif st["status"] == AUTO_ACTIVE and ts >= st["deadline_at"]:
            _flip_auto_terminal_locked(runs, session, st, "time_limited", "deadline reached", now_ts=ts)
            cancel_id, cancel_reason = st["id"], "auto deadline"
        if st["status"] != AUTO_ACTIVE:
            end_st = st["status"]
            gid = st["id"]
        else:
            if acceptance is not None and acceptance > st["acceptance_total"]:
                print(f"muster: --acceptance {acceptance} out of range 0..{st['acceptance_total']}", file=sys.stderr)
                return 1
            st["last_cycle_kind"] = kind
            st["cycle_at"] = int(ts)
            if acceptance is not None:
                st["acceptance_done"] = acceptance
            if kind == "progress":
                st["no_progress"] = 0
                if clean_blocker is None or clean_blocker == st["blocker_key"]:
                    st["blocker_key"] = ""
                    st["blocker_streak"] = 0
                else:
                    st["blocker_key"] = clean_blocker
                    st["blocker_streak"] = 1
            elif kind == "verified_wait":
                pass
            elif kind == "no_progress":
                st["no_progress"] += 1
                if clean_blocker is None:
                    st["blocker_key"] = ""
                    st["blocker_streak"] = 0
                elif clean_blocker == st["blocker_key"]:
                    st["blocker_streak"] += 1
                else:
                    st["blocker_key"] = clean_blocker
                    st["blocker_streak"] = 1
            _atomic_write_json(auto_state_path(runs, session), st)
            end_st = None
            gid = st["id"]
    if cancel_id:
        _cancel_goal_tasks(runs, cancel_id, cancel_reason, cfg=cfg)
        _record_auto_ledger(cfg)
    if end_st is not None:
        print(f"muster: auto goal {gid} is {end_st}, not active", file=sys.stderr)
        return 1
    print(f"cycle={kind} no_progress={st['no_progress']} blocker={st['blocker_key'] or '-'}:{st['blocker_streak']} "
          f"acceptance={st['acceptance_done']}/{st['acceptance_total']}")
    return 0


def auto_decide(cfg, session, *, why, question="", choice="", alternatives="", risk="", task="", now_ts=None):
    if not _valid_session_id(session):
        print(f"muster: invalid session id {session!r}", file=sys.stderr)
        return 1
    if not isinstance(why, str) or not why.strip():
        print("muster: --why is required and must not be empty", file=sys.stderr)
        return 1
    ts = time.time() if now_ts is None else float(now_ts)
    runs = expand(cfg.get("runsDir", "~/.muster/runs"))
    cancel_id, cancel_reason = None, ""
    with _runs_lock(runs):
        st, err = load_auto_state(runs, session)
        if st is None:
            print(f"muster: {err or f'no auto goal for session {session}'}", file=sys.stderr)
            return 1
        if st["status"] == AUTO_ACTIVE and os.path.exists(auto_off_path(runs, session)):
            _flip_auto_terminal_locked(runs, session, st, "stopped", "muster turned off", now_ts=ts)
            cancel_id, cancel_reason = st["id"], "auto stopped: muster turned off"
        elif st["status"] == AUTO_ACTIVE and ts >= st["deadline_at"]:
            _flip_auto_terminal_locked(runs, session, st, "time_limited", "deadline reached", now_ts=ts)
            cancel_id, cancel_reason = st["id"], "auto deadline"
        if st["status"] != AUTO_ACTIVE:
            end_st = st["status"]
            gid = st["id"]
        else:
            at_str = datetime.datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")
            entry = {
                "kind": "decision",
                "goal_id": st["id"],
                "at": at_str,
                "task": task or "",
                "question": question or "",
                "choice": choice or "",
                "why": why.strip(),
                "alternatives": alternatives or "",
                "risk": risk or "",
            }
            _append_jsonl_line(auto_decisions_path(runs, session), entry)
            end_st = None
            gid = st["id"]
    if cancel_id:
        _cancel_goal_tasks(runs, cancel_id, cancel_reason, cfg=cfg)
        _record_auto_ledger(cfg)
    if end_st is not None:
        print(f"muster: auto goal {gid} is {end_st}, not active", file=sys.stderr)
        return 1
    print(f"decision recorded for {gid}")
    return 0


def auto_status(cfg, session, *, as_json=False, now_ts=None):
    """Read-only live view of the session's auto goal; computes live values without modifying state."""
    if not _valid_session_id(session):
        print(f"muster: invalid session id {session!r}", file=sys.stderr)
        return 1
    runs = expand(cfg.get("runsDir", "~/.muster/runs"))
    st, err = load_auto_state(runs, session)
    if st is None:
        print(f"muster: {err or f'no auto goal for session {session}'}", file=sys.stderr)
        return 1
    ts = time.time() if now_ts is None else float(now_ts)
    off_present = os.path.exists(auto_off_path(runs, session))
    expired = st["status"] == AUTO_ACTIVE and ts >= st["deadline_at"]
    if expired:
        effective_status = "time_limited"
    elif st["status"] == AUTO_ACTIVE and off_present:
        effective_status = "stopped"
    else:
        effective_status = st["status"]
    remaining_s = max(0, int(st["deadline_at"] - ts)) if effective_status == AUTO_ACTIVE else 0
    elapsed_end = ts if st["status"] == AUTO_ACTIVE else st["ended_at"]
    elapsed_s = max(0, int(elapsed_end - st["started_at"]))
    max_tasks = st["max_tasks"]
    tasks_started = st["tasks_started"]
    tasks_remaining = max(0, max_tasks - tasks_started)
    max_attempts = 3 * max_tasks
    attempts_started = st["attempts_started"]
    attempts_remaining = max(0, max_attempts - attempts_started)
    usage = auto_goal_usage(runs, st["id"])
    budget_tokens = st["budget_tokens"]
    budget_remaining = max(0, budget_tokens - usage["tokens_used"]) if budget_tokens is not None else None
    raw_decisions = read_auto_decisions(runs, session)
    decisions_valid = [e for e in raw_decisions if e.get("kind") != "corrupt"
                       and (not e.get("goal_id") or e.get("goal_id") == st["id"])]
    decisions_corrupt = [e for e in raw_decisions if e.get("kind") == "corrupt"]
    title = st.get("title") or _goal_title(auto_goal_path(runs, session))
    payload = {
        "version": st["version"],
        "id": st["id"],
        "session_id": st["session_id"],
        "title": title,
        "status": effective_status,
        "stored_status": st["status"],
        "expired": expired,
        "started": st["started"],
        "started_at": st["started_at"],
        "deadline": st["deadline"],
        "deadline_at": st["deadline_at"],
        "elapsed_seconds": elapsed_s,
        "remaining_seconds": remaining_s,
        "max_tasks": max_tasks,
        "tasks_started": tasks_started,
        "tasks_remaining": tasks_remaining,
        "max_attempts": max_attempts,
        "attempts_started": attempts_started,
        "attempts_remaining": attempts_remaining,
        "budget_tokens": budget_tokens,
        "tokens_in": usage["tokens_in"],
        "tokens_out": usage["tokens_out"],
        "tokens_used": usage["tokens_used"],
        "budget_remaining": budget_remaining,
        "usage_complete": usage["usage_complete"],
        "usage_note": "worker tokens recorded (pre-launch gate, not an absolute ceiling)",
        "in_flight": usage["in_flight"],
        "acceptance_done": st["acceptance_done"],
        "acceptance_total": st["acceptance_total"],
        "last_cycle_kind": st["last_cycle_kind"],
        "cycle_at": st["cycle_at"],
        "blocker_key": st["blocker_key"],
        "blocker_streak": st["blocker_streak"],
        "no_progress": st["no_progress"],
        "decisions": len(decisions_valid),
        "decisions_corrupt": len(decisions_corrupt),
        "ended": st["ended"],
        "ended_at": st["ended_at"],
        "end_reason": st["end_reason"],
        "goal_file": os.path.abspath(auto_goal_path(runs, session)),
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False))
        return 0
    lines = [f"goal: {st['id']} ({effective_status})" + (f" — {title}" if title else "")]
    if effective_status == AUTO_ACTIVE:
        lines.append(f"deadline: {st['deadline']} ({_fmt_auto_duration(remaining_s)} left, elapsed {_fmt_auto_duration(elapsed_s)})")
    else:
        reason_part = f" — {st['end_reason']}" if st["end_reason"] else (" — deadline reached" if expired else "")
        lines.append(f"ended: {st['ended'] or st['deadline']} (elapsed {_fmt_auto_duration(elapsed_s)}){reason_part}")
    lines.append(f"tasks: {tasks_started}/{max_tasks} ({tasks_remaining} remaining) · "
                 f"attempts: {attempts_started}/{max_attempts} ({attempts_remaining} remaining)")
    tok_prefix = "≥" if (not usage["usage_complete"] or usage["in_flight"] > 0) else ""
    tok_str = f"worker tokens recorded: {tok_prefix}{usage['tokens_used']}"
    if budget_tokens is not None:
        tok_str += f"/{budget_tokens} ({budget_remaining} remaining; pre-launch gate, not an absolute ceiling)"
    if not usage["usage_complete"]:
        tok_str += " [usage incomplete]"
    lines.append(tok_str)
    if st["acceptance_total"] > 0:
        lines.append(f"acceptance: {st['acceptance_done']}/{st['acceptance_total']}")
    cycle_part = st["last_cycle_kind"] or "-"
    blocker_part = f"{st['blocker_key']} ({st['blocker_streak']}/3)" if st["blocker_key"] else "none"
    dec_part = f"{len(decisions_valid)}" + (f" ({len(decisions_corrupt)} corrupt)" if decisions_corrupt else "")
    lines.append(f"cycle: {cycle_part} · no-progress: {st['no_progress']}/3 · blocker: {blocker_part} · decisions: {dec_part}")
    print("\n".join(lines))
    return 0


def auto_end(cfg, session, target_status, *, reason, summary_file=None, now_ts=None):
    if not _valid_session_id(session):
        print(f"muster: invalid session id {session!r}", file=sys.stderr)
        return 1
    if target_status in AUTO_LIMIT_STATUSES:
        print(f"muster: {target_status} is runner-owned and cannot be set by auto end "
              f"(expected: {', '.join(AUTO_MODEL_END_STATUSES)})", file=sys.stderr)
        return 1
    if target_status not in AUTO_MODEL_END_STATUSES:
        print(f"muster: invalid auto end status {target_status!r} "
              f"(expected: {', '.join(AUTO_MODEL_END_STATUSES)})", file=sys.stderr)
        return 1
    clean_reason = re.sub(r"\s+", " ", reason or "").strip()
    if not clean_reason:
        print("muster: --reason is required and must not be empty", file=sys.stderr)
        return 1
    summary_bytes = None
    if summary_file is not None:
        if not os.path.isfile(summary_file):
            print(f"muster: --summary-file {summary_file!r} does not exist", file=sys.stderr)
            return 1
        try:
            with open(summary_file, "rb") as f:
                summary_bytes = f.read()
        except OSError as e:
            print(f"muster: cannot read --summary-file {summary_file}: {e}", file=sys.stderr)
            return 1
    ts = time.time() if now_ts is None else float(now_ts)
    runs = expand(cfg.get("runsDir", "~/.muster/runs"))
    expired_id = None
    ended_id = None
    with _runs_lock(runs):
        st, err = load_auto_state(runs, session)
        if st is None:
            print(f"muster: {err or f'no auto goal for session {session}'}", file=sys.stderr)
            return 1
        if st["status"] in AUTO_LIMIT_STATUSES:
            print(f"muster: auto goal {st['id']} already ended as {st['status']} "
                  "(runner-owned limit status cannot be overwritten)", file=sys.stderr)
            return 1
        if st["status"] == AUTO_ACTIVE and ts >= st["deadline_at"]:
            _flip_auto_terminal_locked(runs, session, st, "time_limited", "deadline reached", now_ts=ts)
            expired_id = st["id"]
        elif st["status"] != AUTO_ACTIVE:
            print(f"muster: auto goal {st['id']} already ended as {st['status']}", file=sys.stderr)
            return 1
        else:
            if target_status == "complete" and st["acceptance_total"] > 0 and st["acceptance_done"] < st["acceptance_total"]:
                print(f"muster: cannot end complete while acceptance is incomplete "
                      f"({st['acceptance_done']}/{st['acceptance_total']}); verify and update via auto cycle --acceptance, or end blocked",
                      file=sys.stderr)
                return 1
            if summary_bytes is not None:
                _atomic_write_bytes(auto_summary_path(runs, session), summary_bytes)
            _flip_auto_terminal_locked(runs, session, st, target_status, clean_reason, now_ts=ts)
            ended_id = st["id"]
    if expired_id:
        _cancel_goal_tasks(runs, expired_id, "auto deadline", cfg=cfg)
        _record_auto_ledger(cfg)
        print(f"muster: auto goal {expired_id} reached its deadline (time_limited cannot be overwritten)", file=sys.stderr)
        return 1
    _cancel_goal_tasks(runs, ended_id, short(f"auto {target_status}: {clean_reason}", 120), cfg=cfg)
    _record_auto_ledger(cfg)
    print(f"auto ended: {ended_id} ({target_status})")
    return 0


def _parse_cli_opts(args, value_opts, flag_opts=()):
    opts = {}
    it = iter(args)
    for opt in it:
        if opt in opts:
            return None, f"duplicate option {opt}"
        if opt in flag_opts:
            opts[opt] = True
        elif opt in value_opts:
            val = next(it, None)
            if val is None:
                return None, f"missing value for {opt}"
            opts[opt] = val
        else:
            return None, f"unknown option {opt}"
    return opts, None


def _parse_int_opt(opts, key, default=None):
    if key not in opts:
        return default, None
    raw = opts[key]
    try:
        return int(raw), None
    except ValueError:
        return None, f"{key} must be an integer, got {raw!r}"


def _parse_float_opt(opts, key, default=None):
    if key not in opts:
        return default, None
    raw = opts[key]
    try:
        return float(raw), None
    except ValueError:
        return None, f"{key} must be a number, got {raw!r}"


def _auto_cli(cfg, args):
    if len(args) < 2:
        sys.exit(__doc__)
    sub, session, rest = args[0], args[1], args[2:]
    if sub == "start":
        opts, err = _parse_cli_opts(rest, ("--goal-file", "--title", "--hours", "--until",
                                           "--max-tasks", "--budget-tokens", "--acceptance-total"))
        if err:
            print(f"muster: auto start: {err}", file=sys.stderr)
            return 1
        if "--goal-file" not in opts:
            print("muster: auto start: --goal-file is required", file=sys.stderr)
            return 1
        hours, err = _parse_float_opt(opts, "--hours", None)
        if err:
            print(f"muster: auto start: {err}", file=sys.stderr)
            return 1
        max_tasks, err = _parse_int_opt(opts, "--max-tasks", AUTO_DEFAULT_MAX_TASKS)
        if err:
            print(f"muster: auto start: {err}", file=sys.stderr)
            return 1
        budget_tokens, err = _parse_int_opt(opts, "--budget-tokens", None)
        if err:
            print(f"muster: auto start: {err}", file=sys.stderr)
            return 1
        acceptance_total, err = _parse_int_opt(opts, "--acceptance-total", 0)
        if err:
            print(f"muster: auto start: {err}", file=sys.stderr)
            return 1
        return auto_start(cfg, session, opts["--goal-file"], title=opts.get("--title"),
                          hours=hours, until=opts.get("--until"), max_tasks=max_tasks,
                          budget_tokens=budget_tokens, acceptance_total=acceptance_total)
    if sub == "cycle":
        if len(rest) < 1:
            print("muster: auto cycle: missing cycle kind (progress|verified_wait|no_progress)", file=sys.stderr)
            return 1
        kind = rest[0]
        opts, err = _parse_cli_opts(rest[1:], ("--blocker", "--acceptance"))
        if err:
            print(f"muster: auto cycle: {err}", file=sys.stderr)
            return 1
        acceptance, err = _parse_int_opt(opts, "--acceptance", None)
        if err:
            print(f"muster: auto cycle: {err}", file=sys.stderr)
            return 1
        return auto_cycle(cfg, session, kind, blocker=opts.get("--blocker"), acceptance=acceptance)
    if sub == "decide":
        opts, err = _parse_cli_opts(rest, ("--task", "--question", "--choice", "--why", "--alternatives", "--risk"))
        if err:
            print(f"muster: auto decide: {err}", file=sys.stderr)
            return 1
        return auto_decide(cfg, session, why=opts.get("--why", ""), question=opts.get("--question", ""),
                           choice=opts.get("--choice", ""), alternatives=opts.get("--alternatives", ""),
                           risk=opts.get("--risk", ""), task=opts.get("--task", ""))
    if sub == "status":
        opts, err = _parse_cli_opts(rest, (), ("--json",))
        if err:
            print(f"muster: auto status: {err}", file=sys.stderr)
            return 1
        return auto_status(cfg, session, as_json="--json" in opts)
    if sub == "end":
        if len(rest) < 1:
            print("muster: auto end: missing status (complete|blocked|stopped)", file=sys.stderr)
            return 1
        target_status = rest[0]
        opts, err = _parse_cli_opts(rest[1:], ("--reason", "--summary-file"))
        if err:
            print(f"muster: auto end: {err}", file=sys.stderr)
            return 1
        return auto_end(cfg, session, target_status, reason=opts.get("--reason", ""),
                        summary_file=opts.get("--summary-file"))
    sys.exit(__doc__)


def _auto_has_retry_child(runs, pred_ref, *, exclude_task=None, started_only=False):
    """True when another task in `runs` already retries `pred_ref` (started, or live when not `started_only`)."""
    excl = os.path.realpath(exclude_task) if exclude_task else None
    if not os.path.isdir(runs):
        return False
    for name in sorted(os.listdir(runs)):
        if name.startswith("."):
            continue
        run_dir = os.path.join(runs, name)
        if not os.path.isdir(run_dir):
            continue
        for tid in sorted(os.listdir(run_dir)):
            t = os.path.join(run_dir, tid)
            if not os.path.isdir(t):
                continue
            if excl and os.path.realpath(t) == excl:
                continue
            m = read_meta(t)
            if m.get("retry_of") != pred_ref:
                continue
            if m.get("started"):
                return True
            if not started_only:
                try:
                    st = read_text(os.path.join(t, "status")).strip()
                except OSError:
                    st = ""
                if live(m, st):
                    return True
    return False


def _auto_eval_locked(runs, session, goal_id, *, is_retry=False, check_limits=True, now_ts=None):
    """Evaluate auto goal binding and limits while holding `_runs_lock(runs)`.
    Flips active goals to `time_limited`/`task_limited`/`budget_limited`/`stopped` when a gate trips."""
    ts = time.time() if now_ts is None else float(now_ts)
    if not _valid_session_id(session) or not _valid_session_id(goal_id):
        return {"ok": False, "status": "invalid", "state": None, "cancel_goal": None, "cancel_reason": ""}
    st, err = load_auto_state(runs, session)
    if err is not None:
        return {"ok": False, "status": "invalid", "state": None, "cancel_goal": None, "cancel_reason": ""}
    if st is None:
        return {"ok": False, "status": "unknown", "state": None, "cancel_goal": None, "cancel_reason": ""}
    if st["id"] != goal_id:
        old = load_auto_history_state(runs, session, goal_id)
        old_status = old["status"] if old and old["status"] != AUTO_ACTIVE else "replaced"
        return {"ok": False, "status": old_status, "state": old, "cancel_goal": None, "cancel_reason": ""}
    if st["status"] == AUTO_ACTIVE and os.path.exists(auto_off_path(runs, session)):
        _flip_auto_terminal_locked(runs, session, st, "stopped", "muster turned off", now_ts=ts)
        return {"ok": False, "status": "stopped", "state": st, "cancel_goal": goal_id,
                "cancel_reason": "auto stopped: muster turned off"}
    if st["status"] != AUTO_ACTIVE:
        return {"ok": False, "status": st["status"], "state": st, "cancel_goal": None, "cancel_reason": ""}
    if ts >= st["deadline_at"]:
        _flip_auto_terminal_locked(runs, session, st, "time_limited", "deadline reached", now_ts=ts)
        return {"ok": False, "status": "time_limited", "state": st, "cancel_goal": goal_id,
                "cancel_reason": "auto deadline"}
    if check_limits:
        max_attempts = 3 * st["max_tasks"]
        if st["attempts_started"] >= max_attempts:
            _flip_auto_terminal_locked(runs, session, st, "task_limited",
                                       f"attempt limit reached ({st['attempts_started']}/{max_attempts})", now_ts=ts)
            return {"ok": False, "status": "task_limited", "state": st, "cancel_goal": None, "freeze": True}
        if not is_retry and st["tasks_started"] >= st["max_tasks"]:
            _flip_auto_terminal_locked(runs, session, st, "task_limited",
                                       f"new-task limit reached ({st['tasks_started']}/{st['max_tasks']})", now_ts=ts)
            return {"ok": False, "status": "task_limited", "state": st, "cancel_goal": None, "freeze": True}
        if st["budget_tokens"] is not None:
            usage = auto_goal_usage(runs, goal_id)
            if not usage["usage_complete"]:
                _flip_auto_terminal_locked(
                    runs, session, st, "budget_limited",
                    f"usage incomplete on finished attempt ({', '.join(usage['missing_usage'][:3])})", now_ts=ts)
                return {"ok": False, "status": "budget_limited", "state": st, "cancel_goal": None, "freeze": True}
            if usage["tokens_used"] >= st["budget_tokens"]:
                _flip_auto_terminal_locked(
                    runs, session, st, "budget_limited",
                    f"token budget reached ({usage['tokens_used']}/{st['budget_tokens']} worker tokens recorded)",
                    now_ts=ts)
                return {"ok": False, "status": "budget_limited", "state": st, "cancel_goal": None, "freeze": True}
    return {"ok": True, "state": st}


def _finish_auto_refusal(runs, ev, cfg=None, exclude_task=None):
    if ev["cancel_goal"]:
        _cancel_goal_tasks(runs, ev["cancel_goal"], ev["cancel_reason"], cfg=cfg, exclude_task=exclude_task)
    if ev["cancel_goal"] or ev.get("freeze"):
        if cfg is None:  # wait also works without a config file.
            cfg = {**_optional_config(), "runsDir": runs}
        _record_auto_ledger(cfg)


# ---------- running ----------

QUEUE_POLL_S = 2.0
WATCH_GRACE_S = 30.0  # how long `watch` waits for a launched task's runner to write its first status
CTX_POLL_S = 30.0  # how often the runner refreshes `<task>/ctx` while a worker runs
_child = None  # the worker process, once started; one task per runner process


CHANGES_MAX = 5 * 1024 * 1024  # changes.diff is cut here; meta says so and how to see the rest


def git(cwd, *args, ok=(0,), env=None, timeout=120, input=None):
    """stdout of a git command in cwd, or None when cwd is not a repo or git fails. No optional locks, so it never
    races a worker's own git commands for index.lock."""
    try:
        r = subprocess.run(["git", "-C", cwd, "-c", "color.ui=never", *args], capture_output=True, text=True,
                           errors="replace", timeout=timeout, input=input,
                           env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", **(env or {})})
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode in ok else None


def snapshot(top):
    """Tree id of the whole working tree as it is now: tracked and untracked files, minus ignored ones. Built in a
    throwaway copy of the index, so the real index and anything the worker staged stay as they are. It writes blob
    objects, which git's gc drops once nothing refers to them."""
    real = git(top, "rev-parse", "--path-format=absolute", "--git-path", "index")
    if real is None:
        return None
    fd, tmp = tempfile.mkstemp(prefix="muster-index-")
    os.close(fd)
    try:
        if os.path.isfile(real.strip()):
            shutil.copy2(real.strip(), tmp)  # keeps the stat cache and its timestamp, so only changed files are hashed
        else:
            os.unlink(tmp)  # a repo with no index yet: git starts an empty one
        env = {"GIT_INDEX_FILE": tmp}
        # assume-unchanged entries would hide real edits from `add -A`; clear the flag in the copy only.
        # skip-worktree stays: sparse checkout uses it for files that are not on disk at all.
        hidden = [e[2:] for e in (git(top, "ls-files", "-v", "-z", env=env) or "").split("\0") if e[:1].islower()]
        if hidden and git(top, "update-index", "--no-assume-unchanged", "-z", "--stdin", env=env,
                          input="\0".join(hidden)) is None:
            return None
        if git(top, "add", "-A", env=env, timeout=600) is None:
            return None
        tree = git(top, "write-tree", env=env)
        return tree.strip() if tree else None
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def mark_start(task, cwd):
    """Before the worker starts: snapshot the working tree, so changes.diff later holds only what this worker did,
    not edits that were already uncommitted (the user's, a dependency's, an earlier round's)."""
    top = git(cwd, "rev-parse", "--show-toplevel")
    if top is None:
        append_meta(task, changes="unavailable: cwd is not in a git repo")
        return
    top = top.strip()
    base = snapshot(top)
    if base is None:
        append_meta(task, changes="unavailable: git could not snapshot the working tree")
        return
    head = (git(top, "rev-parse", "--verify", "-q", "HEAD") or "").strip()
    branch = (git(top, "symbolic-ref", "-q", "--short", "HEAD") or "").strip()
    append_meta(task, base=base, base_head=head, branch=branch, repo=top)
    main = main_checkout(top)
    if main:
        append_meta(task, main_repo=main)


def overlapping(task, top):
    """Other tasks that worked in the same repo while this one ran: their edits land in this task's changes.diff too,
    because the snapshot covers the whole repo."""
    me, runs = read_meta(task), os.path.dirname(os.path.dirname(os.path.abspath(task)))
    start, end = me.get("started", ""), now()
    out = []
    for other in sorted(glob.glob(os.path.join(runs, "*", "*", "meta"))):
        d = os.path.dirname(other)
        if os.path.samefile(d, task):
            continue
        m = read_meta(d)
        where = m.get("repo") or os.path.realpath(m.get("cwd", "/nonexistent"))
        same = where == top or where.startswith(top.rstrip("/") + "/")
        if same and m.get("started") and m["started"] <= end and m.get("finished", end) >= start:
            out.append(f"{os.path.basename(os.path.dirname(d))}/{os.path.basename(d)}")
    return out


# Paths that hold tests: a change to one can make the done check pass without the work being right.
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|specs?|Tests)/|[._-](test|spec)s?\.[^/]+$|(^|/)test_[^/]+$")
# A check run through a tool also depends on that tool's recipe file.
CHECK_FILES = {"make": "Makefile", "npm": "package.json", "pnpm": "package.json", "yarn": "package.json",
               "bun": "package.json", "cargo": "Cargo.toml", "swift": "Package.swift"}


def tests_touched(names, check, top=""):
    """Changed files that are tests, or that the --check command names or runs through."""
    try:
        words = shlex.split(check or "")
    except ValueError:
        words = (check or "").split()
    named = {os.path.relpath(w, top) if top and os.path.isabs(w) else w.removeprefix("./")
             for w in words if "/" in w or "." in w} | {CHECK_FILES[w] for w in words if w in CHECK_FILES}
    return [n for n in names if TEST_PATH.search(n) or any(n == w or n.endswith("/" + w) for w in named)]


def write_changes(task, check=None):
    """After the worker exits: changes.diff, everything it changed since the start snapshot (commits, uncommitted
    edits and new files, paths from the repo root), so the reviewer reads the real code, not the worker's account."""
    m = read_meta(task)
    base, top = m.get("base"), m.get("repo")
    if not base or not top:
        return
    end = snapshot(top)
    numstat = end and git(top, "diff", "--no-color", "--numstat", base, end)
    if numstat is None:
        append_meta(task, changes="unavailable: git could not diff the working tree")
        return
    # Streamed to the file and stopped at the cap, so a huge diff never sits in memory whole.
    path, cut = os.path.join(task, "changes.diff"), False
    sha = hashlib.sha256()
    proc = subprocess.Popen(["git", "-C", top, "diff", "--no-color", "--no-ext-diff", "--no-textconv", base, end],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
    with open(path, "wb") as out:
        size = 0
        for chunk in iter(lambda: proc.stdout.read(65536), b""):
            if size + len(chunk) > CHANGES_MAX:
                chunk, cut = chunk[:CHANGES_MAX - size], True
            out.write(chunk)
            sha.update(chunk)
            size += len(chunk)
            if cut:
                proc.kill()
                break
        proc.stdout.close()
        failed = proc.wait() != 0 and not cut
    if failed:
        os.unlink(path)
        append_meta(task, changes="unavailable: git diff failed")
        return
    with open(path, "ab") as out:
        if cut:
            note = (f"\n… cut at {CHANGES_MAX // 1048576} MB. Full diff: "
                    f"git -C {shlex.quote(top)} diff {base} {end}\n").encode()
            out.write(note)
            sha.update(note)
    rows = [line.split("\t") for line in numstat.splitlines() if line]
    plus = sum(int(r[0]) for r in rows if r[0].isdigit())
    minus = sum(int(r[1]) for r in rows if len(r) > 1 and r[1].isdigit())
    head = (git(top, "rev-parse", "--verify", "-q", "HEAD") or "").strip()
    branch = (git(top, "symbolic-ref", "-q", "--short", "HEAD") or "").strip()
    # After a rebase this range also holds the upstream commits the worker rebased onto.
    commits = (git(top, "rev-list", "--max-count=100", f"{m['base_head']}..{head}") or "").split() \
        if m.get("base_head") and head else []
    extra = {"branch": branch, "branch_start": m.get("branch", "")} if branch != m.get("branch", "") else {}
    # The snapshot holds a submodule as its commit; edits not committed inside it are not in the diff.
    gitlinks = [line.split("\t", 1)[1] for line in (git(top, "ls-files", "-s") or "").splitlines() if line.startswith("160000 ")]
    dirty = [p for p in gitlinks if (git(os.path.join(top, p), "status", "--porcelain") or "").strip()]
    if dirty:
        extra["changes_missing"] = "uncommitted edits inside submodules " + ",".join(dirty[:10])
    names = (git(top, "diff", "--name-only", "--no-renames", "-z", base, end) or "").split("\0")
    touched = tests_touched([n for n in names if n], check, top)
    if touched:
        extra["tests_touched"] = ",".join(touched[:20]) + (f",+{len(touched) - 20} more" if len(touched) > 20 else "")
    shared = overlapping(task, top)
    if shared:
        extra["shared_with"] = ",".join(shared[:10]) + (f",+{len(shared) - 10} more" if len(shared) > 10 else "")
    append_meta(task, changes=f"{len(rows)} files +{plus} -{minus}" + (" (cut)" if cut else ""),
                changes_sha256=sha.hexdigest(), head=head, commits=" ".join(commits), **extra)


def run_check(task, cwd, check, env, runs, cfg=None, *, emit=True, deadline_at=None, deadline_hit=None):
    """The done check, run by the runner itself after the worker: its exit code is recorded, not claimed. One check
    at a time on this machine (a lock in runsDir), so tasks that finish together do not pile their test runs up."""
    os.makedirs(runs, exist_ok=True)
    with open(os.path.join(task, "check.txt"), "w") as out, open(os.path.join(runs, ".check.lock"), "a") as lock:
        out.write(f"$ {check}\n")
        out.flush()
        append_meta(task, check_waiting=now())
        if deadline_at is None:
            fcntl.flock(lock, fcntl.LOCK_EX)  # released when the file closes, also if the runner dies
        else:
            while True:
                if time.time() >= deadline_at:
                    if deadline_hit is not None:
                        deadline_hit.set()
                    append_meta(task, check="canceled: auto deadline")
                    return -signal.SIGTERM
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    rem = deadline_at - time.time()
                    if rem <= 0:
                        if deadline_hit is not None:
                            deadline_hit.set()
                        append_meta(task, check="canceled: auto deadline")
                        return -signal.SIGTERM
                    time.sleep(min(0.1, rem))
        append_meta(task, check_started=now())
        t0 = time.monotonic()
        rc = supervise(task, ["/bin/sh", "-c", check], stdout=out, stderr=subprocess.STDOUT, cwd=cwd, env=env,
                       deadline_at=deadline_at, deadline_hit=deadline_hit)
    if deadline_hit is not None and deadline_hit.is_set():
        append_meta(task, check="canceled: auto deadline")
        return rc
    append_meta(task, check="pass" if rc == 0 else f"fail (signal {-rc})" if rc < 0 else f"fail (exit {rc})")
    if emit:
        log_event(task, "check", cfg=cfg, result="pass" if rc == 0 else "fail", exit=rc,
                  minutes=round((time.monotonic() - t0) / 60, 1))
    return rc


def record_check_failure(task, crc):
    line, _ = last_error([os.path.join(task, "check.txt")])
    reason = f"done check failed (exit {crc})" + (f": {short(line, 100)}" if line else "")
    append_meta(task, last_error=reason, log_path=os.path.abspath(os.path.join(task, "check.txt")), failure="task")
    return reason


# The report's first line, decorated or not, as the pane reads a review's `Verdict:` line.
REPORT_STOP = re.compile(r"\W*Status\W*:\W*(BLOCKED|NEEDS_CONTEXT)\W*", re.I)


def reported_stop(task):
    """BLOCKED or NEEDS_CONTEXT when the first non-empty line of result.md says the worker could not finish, else None.
    Only that line counts, so a prompt quoted further down cannot trigger it."""
    try:
        lines = read_text(os.path.join(task, "result.md")).splitlines()
    except OSError:
        return None
    hit = REPORT_STOP.fullmatch(next((line for line in lines if line.strip()), ""))
    return hit[1].upper() if hit else None


def finish(task, rc, status, cfg=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except OSError:
            pass
    with open(os.path.join(task, "status"), "w") as f:
        f.write(status + "\n")
    append_meta(task, finished=now(), exit=rc)
    m = read_meta(task)
    err = m.get("last_error") or None
    log_event(task, "finished", cfg=cfg, status=status, failure=m.get("failure") or None, error=err[:300] if err else None)


def write_status(task, status):
    with open(os.path.join(task, "status"), "w") as f:
        f.write(status + "\n")


def descendants(pid):
    """Every process below pid, children first, from `pgrep -P`; empty when pgrep is missing."""
    found, todo = [], [pid]
    while todo:
        try:
            out = subprocess.run(["pgrep", "-P", str(todo.pop())], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            break
        kids = [int(k) for k in out.split()]
        found += kids
        todo += kids
    return found


def _reap(child, timeout):
    """Wait up to `timeout` s for `child` to exit, from a signal handler. Not `child.wait()`: the handler interrupts
    supervise()'s own wait, and since Python 3.15 Popen.wait blocks on the lock that interrupted wait still holds."""
    end = time.monotonic() + timeout
    while True:
        try:
            pid, status = os.waitpid(child.pid, os.WNOHANG)
        except ChildProcessError:  # already reaped
            return True
        if pid:
            child.returncode = os.waitstatus_to_exitcode(status)
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.05)


def on_stop(task, cfg=None):
    """If the runner is told to stop, queued or running, stop the worker and still record a final status:
    `canceled: …` when `muster.py cancel` asked for it, `failed: interrupted` otherwise."""
    def stop(signum, _frame):
        if _child is not None:
            # Stop the whole tree the worker or check started (a test runner, a `sleep &`), not just the shell on top.
            tree = [_child.pid] + descendants(_child.pid)
            for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, 5)):
                for pid in tree:
                    try:
                        os.kill(pid, sig)
                    except OSError:
                        pass
                if _reap(_child, wait):
                    break
        reason = read_meta(task).get("canceled")
        if reason is None:
            append_meta(task, failure="interrupted")
            finish(task, 128 + signum, f"failed: interrupted ({signal.Signals(signum).name})", cfg=cfg)
        else:
            finish(task, 128 + signum, f"canceled: {reason}" if reason else "canceled", cfg=cfg)
        sys.exit(128 + signum)

    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, stop)


def supervise(task, cmd, *, ctx_watch=None, deadline_at=None, deadline_hit=None, **popen):
    global _child
    _child = subprocess.Popen(cmd, **popen)
    if ctx_watch is None and deadline_at is None:
        try:
            return _child.wait()
        finally:
            _child = None
    stop = threading.Event()
    threads = []
    refresh = None
    if ctx_watch is not None:
        kind, worker = ctx_watch
        lock = threading.Lock()
        state = {}

        def refresh(final=False):
            with lock:
                try:
                    now_tok, peak_tok, win = task_ctx(task, kind, worker, state=state, final=final)
                    if peak_tok > 0:
                        write_ctx(task, now_tok, peak_tok, win)
                except Exception:
                    pass

        def poll():
            while not stop.wait(CTX_POLL_S):
                refresh(final=False)

        t_ctx = threading.Thread(target=poll, daemon=True)
        t_ctx.start()
        threads.append(t_ctx)
    if deadline_at is not None:
        def watch_deadline():
            while not stop.is_set():
                rem = deadline_at - time.time()
                if rem <= 0:
                    child = _child
                    if stop.is_set() or child is None or child.returncode is not None:
                        return
                    if deadline_hit is not None:
                        deadline_hit.set()
                    tree = [child.pid] + descendants(child.pid)
                    for pid in tree:
                        try:
                            os.kill(pid, signal.SIGTERM)
                        except OSError:
                            pass
                    if not stop.wait(10):
                        tree = [child.pid] + descendants(child.pid)
                        for pid in tree:
                            try:
                                os.kill(pid, signal.SIGKILL)
                            except OSError:
                                pass
                    return
                stop.wait(min(rem, 0.25))

        t_dl = threading.Thread(target=watch_deadline, daemon=True)
        t_dl.start()
        threads.append(t_dl)
    try:
        return _child.wait()
    finally:
        stop.set()
        for th in threads:
            th.join(timeout=2)
        _child = None
        if refresh is not None:
            refresh(final=True)


def cancel(task, reason="", cfg=None):
    """Cancel a task that has not finished: signal its runner, or mark it when no runner is there."""
    m = read_meta(task)
    if "finished" in m:
        print(f"muster: {task} already finished", file=sys.stderr)
        return 1
    try:
        status = read_text(os.path.join(task, "status")).strip()
    except OSError:
        status = ""
    append_meta(task, canceled=reason)
    log_event(task, "canceled", cfg=cfg, reason=reason)
    if live(m, status):
        os.kill(int(m["pid"]), signal.SIGTERM)
        for _ in range(150):  # the runner gives the worker 10s to stop before it kills it
            if "finished" in read_meta(task):
                return 0
            time.sleep(0.1)
    finish(task, 0, f"canceled: {reason}" if reason else "canceled", cfg=cfg)
    return 0


def recheck(cfg, task, check=None):
    """Rerun the done check of a check-failed task; flip status to done only when the rerun passes."""
    m = read_meta(task)
    runs = expand(cfg.get("runsDir", "~/.muster/runs"))
    goal_id = m.get("goal_id") or None
    session = m.get("session") or os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    goal_deadline_at = None
    if goal_id:
        with _runs_lock(runs):
            ev = _auto_eval_locked(runs, session, goal_id, check_limits=False)
        if not ev["ok"]:
            _finish_auto_refusal(runs, ev, cfg, task)
            print(_format_auto_refused(ev["status"], ev["state"]), file=sys.stderr)
            return 3
        goal_deadline_at = ev["state"]["deadline_at"]
    try:
        status = read_text(os.path.join(task, "status")).strip()
    except OSError:
        status = ""
    if not status.startswith("failed: done check failed"):
        print(f"muster: {task} status is {status or 'missing'!r}; recheck requires 'failed: done check failed'",
              file=sys.stderr)
        return 2
    cwd = m.get("cwd", "")
    if not cwd or not os.path.isdir(cwd):
        print(f"muster: {task} cwd {cwd or '<missing>'!r} does not exist", file=sys.stderr)
        return 2
    stored_cmd = m.get("check_cmd") or None
    cmd = check or stored_cmd
    if not cmd:
        print(f"muster: {task} has no check_cmd in meta; pass --check CMD", file=sys.stderr)
        return 64
    env = dict(os.environ)
    worker = (cfg.get("workers") or {}).get(m.get("worker", ""), {})
    if m.get("type") == "codex" or (isinstance(worker, dict) and worker.get("type") == "codex"):
        env["CODEX_HOME"] = expand(worker.get("codexHome", "~/.codex") if isinstance(worker, dict) else "~/.codex")
    old_check = m.get("check") or "fail"
    dl_hit = threading.Event() if goal_deadline_at is not None else None
    crc = run_check(task, cwd, cmd, env, runs, cfg=cfg, emit=False,
                    deadline_at=goal_deadline_at, deadline_hit=dl_hit)
    if dl_hit is not None and dl_hit.is_set():
        _auto_flip_time_limited(runs, session, goal_id)
        _cancel_goal_tasks(runs, goal_id, "auto deadline", cfg=cfg, exclude_task=task)
        append_meta(task, canceled="auto deadline", exit=128 + signal.SIGTERM)
        write_status(task, "canceled: auto deadline")
        log_event(task, "canceled", cfg=cfg, reason="auto deadline")
        _record_auto_ledger(cfg)
        return 128 + signal.SIGTERM
    log_event(task, "recheck", cfg=cfg, result="pass" if crc == 0 else "fail", exit=crc)
    if crc == 0:
        extra = {"check_cmd": cmd} if not stored_cmd else {}
        append_meta(task, check_before=old_check, check="pass (exit 0)", rechecked=now(),
                    last_error="", log_path="", failure="", exit=0, **extra)
        write_status(task, "done")
        print("recheck: pass")
        return 0
    reason = record_check_failure(task, crc)
    append_meta(task, exit=crc)
    write_status(task, f"failed: {reason}")
    print(f"recheck: fail (exit {crc})")
    return 1


def stalled_log(task, m, stall_min):
    """(log path, mtime) when this running task's worker has been silent for stall_min minutes and that silence has
    not been reported yet. After the worker exits (saving results, done check) the log is meant to be quiet."""
    if "worker_exited" in m or "started" not in m:
        return None
    log = os.path.join(task, "stream.jsonl" if m.get("type") in STREAM_TYPES else "log.txt")
    try:
        mtime = os.path.getmtime(log)
    except OSError:
        return None  # the worker has not started yet
    started = datetime.datetime.strptime(m["started"], "%Y-%m-%d %H:%M:%S").timestamp()
    if mtime < started or time.time() - mtime < stall_min * 60 or m.get("stall_reported") == str(mtime):
        return None  # an older round's log counts as not started
    return log, mtime


def open_call(task, m):
    """Short one-line description of the worker's last tool call that started and has not finished, or None."""
    kind = m.get("type")
    log = os.path.join(task, "stream.jsonl" if kind in STREAM_TYPES else "log.txt")
    lines = tail_lines(log, 262144)
    if not lines:
        return None
    desc = None
    if kind == "codex":
        cmd, want_cmd = None, False
        for line in lines:
            if line == "exec":
                cmd, want_cmd = None, True
            elif line.startswith((" succeeded in ", " exited ")):
                cmd, want_cmd = None, False
            elif want_cmd and line.strip():
                cmd, want_cmd = line.strip(), False
        if cmd:
            cmd = re.sub(r"^(.*) in (?:/|~/)[^\"']+$", r"\1", cmd).strip()
            sh_m = re.match(r"^(?:(?:/usr)?/bin/)?(?:z|ba)?sh\s+-l?c\s+(.+)$", cmd)
            if sh_m:
                inner = sh_m.group(1).strip()
                if len(inner) >= 2 and inner[0] == inner[-1] and inner[0] in ("'", '"'):
                    inner = inner[1:-1]
                cmd = inner
            desc = cmd
    elif kind == "claude":
        open_calls = {}
        for line in lines:
            s = line.strip()
            if not s.startswith("{"):
                continue
            try:
                o = json.loads(s)
            except ValueError:
                continue
            if not isinstance(o, dict):
                continue
            msg = o.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            if not isinstance(content, list):
                continue
            t = o.get("type")
            if t == "assistant":
                for block in content:
                    if not isinstance(block, dict) or block.get("type") != "tool_use":
                        continue
                    cid, name = block.get("id"), block.get("name")
                    if not isinstance(cid, str) or not cid or not isinstance(name, str) or not name:
                        continue
                    inp = block.get("input")
                    cmd = inp.get("command") if isinstance(inp, dict) else None
                    open_calls.pop(cid, None)
                    open_calls[cid] = f"{name}: {cmd}" if isinstance(cmd, str) and cmd.strip() else name
            elif t == "user":
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        tid = block.get("tool_use_id")
                        if isinstance(tid, str):
                            open_calls.pop(tid, None)
        if open_calls:
            desc = list(open_calls.values())[-1]
    elif kind == "agy":
        open_steps = {}
        for line in lines:
            s = line.strip()
            if not s.startswith("{"):
                continue
            try:
                o = json.loads(s)
            except ValueError:
                continue
            if not isinstance(o, dict) or o.get("event") != "step_update":
                continue
            su = o.get("step_update")
            if not isinstance(su, dict):
                continue
            idx = su.get("step_index")
            if not isinstance(idx, int) or isinstance(idx, bool):
                continue
            if su.get("state") != "ACTIVE":  # DONE, or ERROR when the tool call failed
                open_steps.pop(idx, None)
                continue
            if su.get("step_type") != "tool":
                continue
            ti = su.get("tool_info")
            name = su.get("tool_name") or (ti.get("name") if isinstance(ti, dict) else None)
            if not isinstance(name, str) or not name:
                continue
            params = ti.get("parameters") if isinstance(ti, dict) else None
            cmd = None
            if isinstance(params, dict):
                for key in ("CommandLine", "command"):
                    val = params.get(key)
                    if isinstance(val, str) and val.strip():
                        cmd = val
                        break
            step_desc = f"{name}: {cmd}" if cmd else name
            if idx not in open_steps or cmd:
                open_steps[idx] = step_desc
        if open_steps:
            desc = list(open_steps.values())[-1]
    return short(desc) or None if desc else None


ADVISOR_URL = "https://opencode.ai/inference/go/systemone/v1/systemone"
ADVISOR_MODEL = "gemini-decision-2"
ADVISOR_KEY = "~/.muster/decision.key"
ADVISOR_TIMEOUT_S = 2
ADVISOR_FILE = ".decision-advisor.json"


def advisor_target(task, decision):
    meta = read_meta(task)
    repo, kind = meta.get("repo"), meta.get("type")
    if kind not in STREAM_TYPES or "worker_exited" in meta:
        return None
    try:
        status = read_text(os.path.join(task, "status")).strip()
    except OSError:
        return None
    if status != "running":
        return None

    main = advisor_repo(decision, task, repo, meta.get("main_repo"))
    return (main, kind) if main else None


def advisor_repo(decision, task, repo, main=None):
    """Match an exact approved main checkout or a verified linked worktree."""
    if not repo or not os.path.isabs(repo) or not os.path.isdir(repo):
        return None
    allowed = set()
    for entry in decision["repositories"]:
        path = expand(entry)
        if not os.path.isabs(path) or glob.has_magic(path) or not os.path.isdir(path):
            return None
        path = os.path.realpath(path)
        checkout = main_checkout(path)
        if path in allowed or not checkout or os.path.realpath(checkout) != path:
            return None
        allowed.add(path)
    if main is None:
        main = main_checkout(repo)
    if not main or not os.path.isabs(main) or os.path.realpath(main) not in allowed:
        return None
    main, repo = os.path.realpath(main), os.path.realpath(repo)
    if repo != main:
        checkout = main_checkout(repo)
        if not checkout or os.path.realpath(checkout) != main:
            return None
        # A .git file pointing at another checkout is not a registered worktree.
        roots = [os.path.realpath(b["worktree"]) for b in worktree_blocks(main) if "worktree" in b]
        if not any(root != main and os.path.commonpath([root, repo]) == root for root in roots):
            return None
        allowed.update(roots)
    for path in (task, expand(os.environ.get("MUSTER_CONFIG", "~/.muster/config.json")), expand(ADVISOR_KEY)):
        path = os.path.realpath(path)
        if any(os.path.commonpath([root, path]) == root for root in allowed):
            return None
    return main


def advisor_kind(kind, name):
    if kind == "claude":
        if name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            return "edit"
        if name == "Bash":
            return "check"
    elif kind == "agy":
        if "edit" in name or "write" in name or name in ("replace_file_content", "create_file"):
            return "edit"
        if "command" in name or name in ("shell", "bash"):
            return "check"
    return "other"


def advisor_events(task, kind):
    """Compare inputs locally. Only completed calls in the final window get numbers."""
    if kind not in STREAM_TYPES:
        return None
    pending = {}
    window = collections.deque(maxlen=8)
    for line in tail_lines(os.path.join(task, "stream.jsonl"), 262144):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if kind == "claude":
            message = event.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                if event.get("type") == "assistant" and block.get("type") == "tool_use":
                    cid, name = block.get("id"), block.get("name")
                    if isinstance(cid, str) and cid and isinstance(name, str) and name and "input" in block:
                        pending[cid] = (name, block["input"])
                elif event.get("type") == "user" and block.get("type") == "tool_result":
                    cid = block.get("tool_use_id")
                    if not isinstance(cid, str) or cid not in pending:
                        return None
                    window.append((*pending.pop(cid), block.get("is_error") is True))
        elif event.get("event") == "step_update":
            step = event.get("step_update")
            if not isinstance(step, dict) or step.get("step_type") != "tool":
                continue
            idx, state = step.get("step_index"), step.get("state")
            info = step.get("tool_info")
            if not isinstance(info, dict):
                info = {}
            name = step.get("tool_name") or info.get("name")
            if type(idx) is not int or not isinstance(name, str) or not name:
                continue
            if state == "ACTIVE":
                pending[idx] = (name, info.get("parameters"))
            elif state in ("DONE", "ERROR"):
                if idx not in pending:
                    return None
                window.append((*pending.pop(idx), state == "ERROR"))

    numbers, failures, events = {}, collections.Counter(), []
    for name, inputs, failed in window:
        identity = (name, json.dumps(inputs, sort_keys=True))
        number = numbers.setdefault(identity, len(numbers) + 1)
        if failed:
            failures[number] += 1
        events.append({"operation": number, "kind": advisor_kind(kind, name),
                       "outcome": "failed" if failed else "succeeded"})
    return events if max(failures.values(), default=0) >= 3 else None


def advisor_payload(events):
    if not isinstance(events, list) or not 1 <= len(events) <= 8:
        return None
    for e in events:
        if not isinstance(e, dict) or set(e) != {"operation", "kind", "outcome"}:
            return None
        if type(e["operation"]) is not int or not 1 <= e["operation"] <= 8:
            return None
        if e["kind"] not in ("edit", "check", "other") or e["outcome"] not in ("failed", "succeeded"):
            return None
    return json.dumps(events, separators=(",", ":"))


ADVISOR_PHASES = {
    "watch": ("watch",),
    "plan": ("routing", "split", "parallel"),
    "monitor": ("stall", "context"),
    "result": ("completion", "review", "failure", "retry", "escalation"),
    "progress": ("progress",),
}
ADVISOR_QUESTIONS = {
    "loop": "Does this sequence show repeated failure without progress?",
    "routing": "Is the proposed worker tier too low for the scope and complexity?",
    "split": "Would splitting this work into smaller tasks materially reduce execution risk?",
    "parallel": "Would running this task concurrently with its siblings risk conflicts or missing dependencies?",
    "stall": "Does the silence suggest a stuck worker rather than a legitimate long operation?",
    "context": "Is the worker likely to run out of context before finishing?",
    "failure": "Is the failure more likely external (provider or infrastructure) than a task or capability problem?",
    "retry": "Would repeating this attempt at the same tier without changing the approach likely fail again?",
    "completion": "Is the evidence insufficient to support a claim that the task is complete?",
    "review": "Does this change warrant a fresh independent reviewer in addition to normal verification?",
    "escalation": "Is this blocker likely to need user input rather than another engineering attempt?",
    "progress": "Does this cycle indicate convergence toward acceptance rather than repeated unproductive attempts?",
}


def advisor_plan_evidence(checks, tier, scope, complexity, overlap):
    if (tier not in TIERS or scope not in ("single", "module", "cross_module")
            or complexity not in ("routine", "complex", "uncertain")
            or overlap not in ("none", "read_only", "shared_write", "depends", "unknown")):
        return {}
    plan = {"routing": {"tier": tier, "scope": scope, "complexity": complexity},
            "split": {"scope": scope, "complexity": complexity},
            "parallel": {"scope": scope, "overlap": overlap}}
    return {name: plan[name] for name in checks}


def advisor_progress(runs, session, decision):
    st, _ = load_auto_state(runs, session)
    if (not st or st["status"] != AUTO_ACTIVE or time.time() >= st["deadline_at"]
            or os.path.exists(auto_off_path(runs, session))
            or st["last_cycle_kind"] not in ("progress", "no_progress")):
        return None
    directory = os.path.join(auto_dir(runs, session), ".advisor-" + st["id"])
    if os.path.realpath(directory) != directory:
        return None
    # A goal has no repository of its own. Never aggregate across checkouts or infer consent from cwd.
    checkouts = set()
    started = 0
    for task, meta in _goal_task_dirs(runs, st["id"]):
        if os.path.realpath(task) != task or meta.get("session") != session:
            return None
        if meta.get("started"):
            started += 1
        checkouts.add((meta.get("repo"), meta.get("main_repo")))
    if not started or started != st["attempts_started"]:
        return None  # Missing attempts could belong to another repository.
    roots = {advisor_repo(decision, directory, repo, main) for repo, main in checkouts}
    if len(roots) != 1 or None in roots:
        return None
    main = roots.pop()
    done, total = st["acceptance_done"], st["acceptance_total"]
    if done > total:
        return None
    if not total:
        acceptance = "unknown"
    elif done == total:
        acceptance = "complete"
    else:
        acceptance = "partial" if done else "none"
    evidence = {"cycle": st["last_cycle_kind"], "acceptance": acceptance,
                "no_progress": min(st["no_progress"], 3), "repeated_blocker": min(st["blocker_streak"], 3),
                "attempts": min(st["attempts_started"], 3)}
    return directory, main, {"progress": evidence}, st["cycle_at"]


def advisor_input(runs, phase, subject, args):
    """Rebuild the entire authorized input before sending and when accepting a reply."""
    cfg = _optional_config()
    decision = cfg.get("decision")
    if decision_problems(decision) or not decision["enabled"]:
        return None
    checks = [name for name in ADVISOR_PHASES[phase] if name in decision["checks"]]
    if not checks:
        return None
    if phase == "watch":
        target = advisor_target(subject, decision)
        if not target:
            return None
        payload = advisor_payload(advisor_events(subject, target[1]))
        if payload:
            return subject, target, ("loop",), payload, None
        return None

    configured = cfg.get("runsDir", "~/.muster/runs")
    if not isinstance(configured, str) or not configured.strip() or os.path.realpath(expand(configured)) != runs:
        return None
    if phase == "progress":
        progress = advisor_progress(runs, subject, decision)
        if not progress:
            return None
        directory, main, evidence, revision = progress
    else:
        directory = os.path.realpath(subject)
        parent = os.path.dirname(directory)
        if (os.path.dirname(parent) != runs or os.path.basename(parent).startswith(".")
                or not os.path.isdir(directory)):
            return None
        if phase == "plan":
            main = advisor_repo(decision, directory, args[0])
            prompt = os.path.join(directory, "prompt.md")
            if (not main or not os.path.isfile(prompt) or os.path.exists(os.path.join(directory, "meta"))
                    or os.path.exists(os.path.join(directory, "status"))):
                return None
            revision = os.stat(prompt).st_mtime_ns
            evidence = advisor_plan_evidence(checks, *args[1:])
        else:
            meta = read_meta(directory)
            repo = meta.get("repo")
            if (phase == "result" and repo is None and "started" not in meta
                    and meta.get("failure") == "provider" and os.path.isabs(meta.get("cwd", ""))):
                # Exhausted providers can fail in the queue, before mark_start records the checkout.
                repo = (git(meta["cwd"], "rev-parse", "--show-toplevel") or "").strip()
            main = advisor_repo(decision, directory, repo, meta.get("main_repo"))
            if not main:
                return None
            revision = (meta.get("started"), meta.get("finished"), meta.get("changes_sha256"))
            evidence = advisor_task_evidence(directory, phase, checks, meta)
    if not evidence:
        return None
    payload = json.dumps(evidence, sort_keys=True, separators=(",", ":"))
    return directory, main, tuple(sorted(evidence)), payload, revision


def advisor_task_evidence(task, phase, checks, m=None):
    """Reduce current watcher reports and runner outcomes to fixed categories only."""
    try:
        status = read_text(os.path.join(task, "status")).strip()
    except OSError:
        return {}
    if m is None:
        m = read_meta(task)
    evidence = {}
    if phase == "monitor":
        if status != "running" or "worker_exited" in m:
            return {}
        kind = m.get("type")
        if "stall" in checks and m.get("stall_reported"):
            log = "stream.jsonl" if kind in STREAM_TYPES else "log.txt"
            try:
                mtime = os.path.getmtime(os.path.join(task, log))
            except OSError:
                mtime = None
            if mtime is not None and str(mtime) == m["stall_reported"]:
                silence = time.time() - mtime
                bucket = "40m_plus" if silence >= 2400 else "20_to_40m" if silence >= 1200 else "under_20m"
                evidence["stall"] = {"silence": bucket}
        if "context" in checks and m.get("ctx_reported") == "1":
            pressure = high_ctx(task, {})  # Recheck the threshold despite the one-shot report marker.
            if pressure:
                used, window = pressure
                bucket = "full" if used >= window else "90_to_100" if used * 10 >= window * 9 else "80_to_90"
                evidence["context"] = {"pressure": bucket}
        if evidence:
            call = open_call(task, m)
            tool = "none" if not call else advisor_kind(kind, call.partition(":")[0])
            for item in evidence.values():
                item["open_tool"] = tool
        return evidence

    if phase != "result" or not (status == "done" or status.startswith("failed:")):
        return {}
    check = m.get("check", "").split(" ", 1)[0]
    if check not in ("pass", "fail"):
        check = "unknown"
    completed = {"completion", "review"}.intersection(checks)
    if status == "done" and completed:
        changes = re.fullmatch(r"(\d{1,10}) files? \+(\d{1,10}) -(\d{1,10})( \(cut\))?", m.get("changes", ""))
        size = "unavailable"
        if changes and os.path.isfile(os.path.join(task, "changes.diff")):
            files, added, removed = map(int, changes.group(1, 2, 3))
            if changes[4] or m.get("changes_missing"):
                size = "incomplete"
            elif files > 8 or added + removed > 300:
                size = "large"
            else:
                size = "small" if files else "empty"
        try:
            report = bool(read_text(os.path.join(task, "result.md"), 4096).strip())
        except OSError:
            report = False
        for name in sorted(completed):
            evidence[name] = {"check": check, "diff": size, "tests_touched": bool(m.get("tests_touched")),
                              "shared": bool(m.get("shared_with")), "report_present": report}

    failures = {"failure", "retry", "escalation"}.intersection(checks)
    if not failures:
        return evidence
    if status == "done":
        try:
            review = read_text(os.path.join(task, "review.md"))
        except OSError:
            return evidence
        if _advisor_review(review, m) != "needs fixes":
            return evidence
        # The coordinator already evaluated completion on exit.
        evidence.clear()
        failure = "review"
    else:
        failure = m.get("failure")
        if failure not in ("task", "provider", "infra", "blocked", "interrupted"):
            failure = "unknown"
    tier = m.get("tier")
    high = bool(high_ctx(task, {}))
    for name in sorted(failures):
        evidence[name] = {"failure": failure, "check": check, "retry": bool(m.get("retry_of")),
                          "tier": tier if tier in TIERS else "unknown", "high_context": high}
    return evidence


def _advisor_windows(snapshot):
    windows = snapshot.get("windows") if isinstance(snapshot, dict) else None
    if not isinstance(windows, list) or len(windows) != 3:
        return None
    left = {}
    for window in windows:
        if not isinstance(window, dict) or window.get("label") not in ("5h", "7d", "month"):
            return None
        value = window.get("left_percent")
        if type(value) is not int or not 0 <= value <= 100:
            return None
        left[window["label"]] = value
    return min(left.values()) if len(left) == 3 else None


def _advisor_quota(runs, path, opener):
    """Only a current, complete snapshot for the dedicated key can authorize scoring."""
    entry = quota_cache(runs)["opencode-go"].get(path)
    if not isinstance(entry, dict):
        entry = {}
    now_ts = time.time()
    until = entry.get("hard_wait_until")
    if type(until) in (int, float) and until > now_ts:
        return "rate limited"
    snapshot = entry.get("snapshot")
    left = _advisor_windows(snapshot)
    fetched = entry.get("fetched_at")
    if left is not None and "error" not in entry and all(
            type(ts) in (int, float) and 0 <= now_ts - ts <= QUOTA_CACHE_TTL
            for ts in (fetched, entry.get("observed", fetched), snapshot.get("observed", fetched))):
        return "quota reserve" if left <= 20 else None
    try:
        snapshot = fetch_opencode_go_usage(path, timeout=ADVISOR_TIMEOUT_S, opener=opener)
    except (OSError, ValueError, http.client.HTTPException, RecursionError):
        return "quota unavailable"
    left = _advisor_windows(snapshot)
    if left is None:
        return "quota unavailable"
    with _runs_lock(runs):
        cache = quota_cache(runs)
        cache["opencode-go"][path] = {"fetched_at": now_ts, "observed": now_ts, "snapshot": snapshot}
        _atomic_write_json(os.path.join(runs, ".quota-cache.json"), cache)
    return "quota reserve" if left <= 20 else None


def _advisor_request(path, checked, payload, questions):
    with open(path) as f:
        # A quota refresh can take seconds. Never use a replacement or newly exposed key.
        current = os.fstat(f.fileno())
        if (not os.path.samestat(checked, current) or current.st_mtime_ns != checked.st_mtime_ns
                or current.st_mode != checked.st_mode):
            return None
        key = next((line.strip() for line in f if line.strip()), "")
    if not key:
        return None
    body = {"model": ADVISOR_MODEL, "state": payload, "questions": {
        name: {"type": "noul", "instructions": ADVISOR_QUESTIONS[name]} for name in questions}}
    req = urllib.request.Request(ADVISOR_URL, data=json.dumps(body, separators=(",", ":")).encode(),
                                 headers={"Content-Type": "application/json", "Accept": "application/json",
                                          "User-Agent": "Muster/1.0"})
    req.add_unredirected_header("Authorization", f"Bearer {key}")
    return req


def advisor_score(reply, question="loop"):
    if not isinstance(reply, dict) or reply.get("model") != ADVISOR_MODEL:
        return None
    answers = reply.get("answers")
    answer = answers.get(question) if isinstance(answers, dict) else None
    if not isinstance(answer, dict) or answer.get("type") != "noul":
        return None
    score = answer.get("noul")
    if type(score) in (int, float) and 0 <= score <= 1 and math.isfinite(score):
        return float(score)


@contextlib.contextmanager
def _advisor_state(task):
    with open(os.path.join(task, ".decision-advisor.lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = os.path.join(task, ADVISOR_FILE)
        try:
            with open(path) as f:
                state = json.load(f)
        except FileNotFoundError:
            state = {"version": 1, "attempts": 0, "candidates": {}, "eval": []}
        # Never reset the cap if another version or a damaged file owns the reservations.
        if (not isinstance(state, dict) or state.get("version") != 1
                or not isinstance(state.get("candidates"), dict) or not isinstance(state.get("eval"), list)
                or any(not isinstance(e, dict) or "candidate" not in e for e in state["eval"])
                or type(state.get("attempts")) is not int or state["attempts"] != len(state["candidates"])):
            raise ValueError("invalid advisor state")
        yield state


def _advisor_reply(runs, reply, request, questions):
    usage = reply.get("usage") if isinstance(reply, dict) else None
    provider = usage.get("opencode") if isinstance(usage, dict) else None
    if isinstance(provider, dict) and provider.get("billing_source", "go") != "go":
        source = provider["billing_source"]
        key = request.get_header("Authorization").removeprefix("Bearer ")
        if not isinstance(source, str) or key in source or not re.fullmatch(r"[a-zA-Z0-9_.-]+", source):
            source = "unknown"
        with _runs_lock(runs):
            path = os.path.join(runs, ADVISOR_FILE)
            if not os.path.exists(path):
                _atomic_write_json(path, {"version": 1, "suspended": True, "at": time.time(),
                                          "reason": "billing_source=" + short(source, 40)})
        return None
    if questions == ("loop",):
        return advisor_score(reply)
    scores = {name: advisor_score(reply, name) for name in questions}
    return scores if all(value is not None for value in scores.values()) else None


def _advisor_check(subject, runs, opener, phase="watch", args=()):
    suspension = os.path.join(runs, ADVISOR_FILE)
    if os.path.exists(suspension):
        return
    snapshot = advisor_input(runs, phase, subject, args)
    if not snapshot:
        return
    task, _, questions, payload, revision = snapshot
    if phase == "progress":
        os.makedirs(task, mode=0o700, exist_ok=True)
    candidate = hashlib.sha256(payload.encode()).hexdigest()
    sidecar = os.path.join(task, ADVISOR_FILE)
    path = expand(ADVISOR_KEY)

    def current():
        try:
            return not os.path.exists(suspension) and advisor_input(runs, phase, subject, args) == snapshot
        except (OSError, ValueError, RecursionError):
            return False

    def send(req, *, timeout):
        if not current():
            raise ValueError("advisor disabled")
        try:
            return opener(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            exc.close()
            raise

    def prepare():
        if not current():
            return None, "disabled"
        checked = os.stat(path)
        mode = checked.st_mode
        if (not stat.S_ISREG(mode) or stat.S_IMODE(mode) & 0o077
                or not mode & stat.S_IRUSR or not os.access(path, os.R_OK)):
            return None, "key unavailable"
        reason = _advisor_quota(runs, path, send)
        if reason or not current():
            return None, reason or "no longer eligible"
        return _advisor_request(path, checked, payload, questions), "key unavailable"

    with _advisor_state(task) as state:
        if candidate in state["candidates"] or any(e["candidate"] == candidate for e in state["eval"]):
            return
        evaluation = {"candidate": candidate, "score": None, "latency_ms": None}
        if phase != "watch":
            evaluation["checks"] = list(questions)
        if "completion" in questions and re.fullmatch(r"[0-9a-f]{64}", revision[2] or ""):
            evaluation["diff"] = revision[2]
        if state["attempts"] >= 3:
            request, reason = None, "attempt limit"
        else:
            try:
                request, reason = prepare()
            except (OSError, ValueError):
                request, reason = None, "key unavailable"
        if request is None:
            state["eval"].append(dict(evaluation, at=time.time(), outcome="skipped", reason=reason))
            _atomic_write_json(sidecar, state)
            return
        state["attempts"] += 1
        state["candidates"][candidate] = {"reserved_at": time.time(), "state": "pending", "score": None,
                                          "checks": evaluation.get("checks", ["watch"])}
        _atomic_write_json(sidecar, state)

    start = time.monotonic()
    score = None
    try:
        with send(request, timeout=ADVISOR_TIMEOUT_S) as response:
            reply = json.load(response)
        score = _advisor_reply(runs, reply, request, questions)
    except (OSError, ValueError, http.client.HTTPException, RecursionError):
        pass  # Record only an invalid result, never provider or credential details.
    elapsed = int((time.monotonic() - start) * 1000)
    with _advisor_state(task) as state:
        eligible = current()
        with _runs_lock(runs):
            outcome = "invalid" if score is None else "scored"
            if not eligible or os.path.exists(suspension):
                score, outcome = None, "discarded"
            state["candidates"][candidate].update(state="unknown" if score is None else "scored", score=score)
            state["eval"].append(dict(evaluation, at=time.time(), outcome=outcome, score=score, latency_ms=elapsed))
            _atomic_write_json(sidecar, state)


def _advisor_review(review, meta):
    """A later verdict cannot inherit a digest from an earlier review."""
    verdicts = list(VERDICT.finditer(review))
    if not verdicts:
        return None
    latest = verdicts[-1]
    hashes = re.findall(r"^changes-sha256:[ \t]*(\S+)[ \t]*$", review[latest.end():], re.I | re.M)
    if not hashes or hashes[-1] != meta.get("changes_sha256"):
        return None
    verdict = latest[1].lower()
    if verdict == "needs fixes" and meta.get("changes", "").startswith("0 files"):
        return None  # A read-only review may find defects in someone else's work.
    return verdict


def advisor_prediction(score):
    if score is None or 0.3 < score < 0.7:
        return None
    return score >= 0.7


def _review_rejected(review, meta):
    verdict = _advisor_review(review, meta)
    if verdict == "needs fixes":
        return True
    if verdict == "approved" and not re.search(r"^\W*Fixed (in|by)\b", review, re.I | re.M):
        return False


def _advisor_actual(runs, attempt, retries, entry, check):
    """Use observable outcomes only. An alternative strategy cannot grade a retry."""
    if not attempt:
        return None
    meta = attempt["meta"]
    task = os.path.join(runs, attempt["key"])
    if check == "completion" and attempt["status"] == "done":
        digest = entry.get("diff")
        review = attempt["review"]
        if (not digest or digest != meta.get("changes_sha256")
                or os.path.getmtime(os.path.join(task, "review.md")) <= entry["at"]):
            return None
        return _review_rejected(review, meta)
    if (check == "context" and attempt["started"] and attempt["finished"]
            and attempt["started"].timestamp() <= entry["at"] < attempt["finished"].timestamp()):
        if (attempt["status"].startswith("failed:") and meta.get("failure") in ("infra", "provider")
                and re.search(r"\b(context_length_exceeded|context (window|length|limit) exceeded)\b",
                              meta.get("last_error", ""), re.I)):
            return True
        ctx = load_json(os.path.join(task, "ctx"), {})
        if attempt["status"] == "done" and isinstance(ctx, dict):
            peak, window = _pos_int(ctx.get("peak")), _pos_int(ctx.get("window"))
            if peak and window and peak < window:
                return False
    if check != "retry" or len(retries) != 1:
        return None
    child = retries[0]
    if (not child["started"] or not child["finished"] or child["started"].timestamp() <= entry["at"]
            or child["finished"] < child["started"]):
        return None
    other = child["meta"]
    if not all(meta.get(k) for k in ("worker", "base", "repo", "cwd", "check_cmd")):
        return None
    if any(meta.get(k) != other.get(k) for k in
           ("worker", "type", "tier", "effort", "base", "repo", "cwd", "check_cmd", "session", "goal_id")):
        return None
    model = (attempt["usage"] or {}).get("model")
    if not isinstance(model, str) or not model or model == "?" or model != (child["usage"] or {}).get("model"):
        return None
    # Compare the briefs locally without retaining their contents or hashes.
    prompts = [os.path.join(runs, a["key"], "prompt.md") for a in (attempt, child)]
    if any(os.path.realpath(p) != p or not os.path.isfile(p) or not os.path.getsize(p) for p in prompts):
        return None
    if not filecmp.cmp(*prompts, shallow=False):
        return None
    if child["status"].startswith("failed:") and other.get("check", "").startswith("fail "):
        return True
    if child["status"] == "done" and other.get("check") == "pass":
        return _review_rejected(child["review"], other)


def _advisor_questions(entry):
    """Old watch rows store a scalar, grouped evaluations store one score per question."""
    if not isinstance(entry.get("candidate"), str) or not re.fullmatch(r"[0-9a-f]{64}", entry["candidate"]):
        return
    checks = entry.get("checks", ["watch"])
    if not isinstance(checks, list) or not all(isinstance(c, str) for c in checks) or len(set(checks)) != len(checks):
        return
    if not any(set(checks).issubset(names) for names in ADVISOR_PHASES.values()):
        return
    outcome = entry.get("outcome")
    if outcome not in ("scored", "skipped", "discarded", "invalid"):
        return
    scores = entry.get("score")
    for name in checks:
        score = scores if name == "watch" else None
        if isinstance(scores, dict):
            score = scores.get(name)
        if outcome != "scored":
            yield name, outcome, None
        elif type(score) in (int, float) and 0 <= score <= 1:
            yield name, "scored", score
        else:
            yield name, "invalid", None


def _advisor_evaluations(state):
    yield from state["eval"]
    # A watcher can exit with a scoring thread still in flight. Count abandoned reservations only after a grace period.
    candidates = state.get("candidates")
    if not isinstance(candidates, dict):
        return
    for key, item in candidates.items():
        if not isinstance(item, dict) or item.get("state") != "pending" or "checks" not in item:
            continue
        reserved = item.get("reserved_at")
        if type(reserved) in (int, float) and reserved < time.time() - 60:
            yield {"candidate": key, "checks": item["checks"], "at": reserved, "outcome": "invalid"}


def advisor_records(runs, attempts):
    """Read local evaluation files, including earlier auto goals. Never write labels from a stats query."""
    runs = os.path.realpath(runs)
    children = collections.defaultdict(list)
    for attempt in attempts.values():
        if attempt["meta"].get("retry_of"):
            children[attempt["meta"]["retry_of"]].append(attempt)
    directories = [os.path.join(runs, key) for key in attempts]
    directories.extend(glob.glob(os.path.join(glob.escape(runs), ".auto-*", ".advisor-*")))
    for directory in directories:
        path = os.path.join(directory, ADVISOR_FILE)
        if not os.path.isfile(path) or os.path.realpath(path) != path:
            continue
        try:
            state = load_json(path, None)
        except RecursionError:
            continue
        if not isinstance(state, dict) or state.get("version") != 1 or not isinstance(state.get("eval"), list):
            continue
        ref = task_ref(directory)
        attempt = attempts.get(ref)
        seen = set()
        for entry in _advisor_evaluations(state):
            if not isinstance(entry, dict) or type(entry.get("at")) not in (int, float):
                continue
            try:
                started = datetime.datetime.fromtimestamp(entry["at"])
            except (OSError, ValueError, OverflowError):
                continue
            for check, outcome, score in _advisor_questions(entry):
                key = (entry["candidate"], check)
                if key in seen or (check == "progress") != (attempt is None):
                    continue
                seen.add(key)
                actual = source = None
                if advisor_prediction(score) is not None:
                    labels = entry.get("labels")
                    if isinstance(labels, dict) and type(labels.get(check)) is bool:
                        actual, source = labels[check], "manual"
                    else:
                        try:
                            actual = _advisor_actual(runs, attempt, children.get(ref, ()), entry, check)
                        except (OSError, ValueError, OverflowError, RecursionError):
                            actual = None
                        if actual is not None:
                            source = "auto"
                yield {"started": started, "check": check, "outcome": outcome, "score": score, "actual": actual,
                       "source": source, "ref": ref, "candidate": entry["candidate"]}


def advisor_labels(args):
    raw = _optional_config().get("runsDir", "~/.muster/runs")
    if not isinstance(raw, str) or not raw.strip():
        sys.exit("muster: invalid runsDir")
    runs = os.path.realpath(expand(raw))
    if args == ["pending"]:
        for row in advisor_records(runs, stats_attempts(runs)):
            score = row["score"]
            if advisor_prediction(score) is not None and row["actual"] is None:
                name = row["check"]
                question = ADVISOR_QUESTIONS["loop" if name == "watch" else name]
                print(row["ref"], row["candidate"], name, row["started"].isoformat(), question, sep="\t")
        return
    if len(args) != 5 or args[0] != "label" or args[-1] not in ("yes", "no", "clear"):
        sys.exit(__doc__)
    _, ref, candidate, check, value = args
    parts = ref.split("/")
    if (len(parts) != 2 or not all(_valid_session_id(p) for p in parts)
            or (parts[0].startswith(".") and not (parts[0].startswith(".auto-") and parts[1].startswith(".advisor-")))):
        sys.exit("muster: expected a run/task or auto goal reference from advise pending")
    directory = os.path.join(runs, ref)
    path = os.path.join(directory, ADVISOR_FILE)
    if (os.path.realpath(path) != path or not os.path.isfile(path)
            or os.path.islink(os.path.join(directory, ".decision-advisor.lock"))):
        sys.exit("muster: no local advisor record")
    try:
        with _advisor_state(directory) as state:
            matches = [e for e in state["eval"] if e["candidate"] == candidate]
            if len(matches) != 1 or not any(name == check and advisor_prediction(score) is not None
                                            for name, _, score in _advisor_questions(matches[0])):
                sys.exit("muster: expected a decisive candidate and check from advise pending")
            labels = matches[0].setdefault("labels", {})
            if not isinstance(labels, dict):
                raise ValueError("invalid labels")
            if value == "clear":
                labels.pop(check, None)
            else:
                labels[check] = value == "yes"
            _atomic_write_json(path, state)
    except (OSError, ValueError, RecursionError):
        sys.exit("muster: could not update advisor labels")


def advise(args):
    if args and args[0] in ("pending", "label"):
        return advisor_labels(args)
    if (not args or args[0] not in ("plan", "monitor", "result", "progress")
            or len(args) != (7 if args[0] == "plan" else 2)):
        sys.exit(__doc__)
    phase, subject, *labels = args
    try:
        configured = _optional_config().get("runsDir", "~/.muster/runs")
        if isinstance(configured, str) and configured.strip():
            runs = os.path.realpath(expand(configured))
            _advisor_check(subject, runs, urllib.request.urlopen, phase, labels)
    except (OSError, ValueError, RecursionError, OverflowError):
        pass  # Optional evaluation must not block dispatch, verification or goal handling.


def dispatch_advisor(task, runs):
    def check():
        try:
            _advisor_check(task, runs, urllib.request.urlopen)
        except (OSError, ValueError, RecursionError, OverflowError):
            pass  # Unavailable local state cannot change watcher behavior.

    thread = threading.Thread(target=check, daemon=True)
    thread.start()
    return thread


def high_ctx(task, m):
    """(now, window) when this running task's context reaches 80% of its known window and has not been reported yet."""
    if "worker_exited" in m or m.get("ctx_reported"):
        return None
    data = load_json(os.path.join(task, "ctx"), None)
    if not isinstance(data, dict):
        return None
    win = _pos_int(data.get("window"))
    now_tok = _pos_int(data.get("now"))
    if win is None or now_tok is None or now_tok * 5 < win * 4:
        return None
    return now_tok, win


def watch(run_dir, stall_min=10):
    """Wait for something the main agent must act on: a silent worker (one block per stall, each reported once through
    meta's `stall_reported`), a running worker near its context window (`ctx_reported`), or the end of the run.
    Reports only: it never stops a live task."""
    if not os.path.isdir(run_dir):
        sys.exit(f"muster: no run folder {run_dir}")
    grace = time.time() + WATCH_GRACE_S
    runs = os.path.dirname(os.path.abspath(run_dir))
    advisors = {}
    while True:
        tasks, waiting, stalls, ctx_warns = [], False, [], []
        decision = _optional_config().get("decision")
        watch_enabled = not decision_problems(decision) and decision["enabled"] and "watch" in decision["checks"]
        for task in sorted(d for d in glob.glob(os.path.join(run_dir, "*")) if os.path.isdir(d)):
            reap_lost(task)
            m = read_meta(task)
            try:
                status = read_text(os.path.join(task, "status")).strip()
            except OSError:
                status = ""
            if live(m, status):
                waiting = True
                if status == "running":
                    hit = stalled_log(task, m, stall_min)
                    if hit:
                        stalls.append((task, m, *hit))
                    ctx_hit = high_ctx(task, m)
                    if ctx_hit:
                        ctx_warns.append((task, m, *ctx_hit))
                    if (watch_enabled and m.get("type") in STREAM_TYPES and "worker_exited" not in m
                            and (task not in advisors or not advisors[task].is_alive())):
                        try:
                            advisors[task] = dispatch_advisor(task, runs)
                        except RuntimeError:
                            pass  # Thread exhaustion must not prevent a wake-up.
            elif status.startswith(("queued", "running")) and "finished" not in m:
                if reap_lost(task):
                    try:
                        status = read_text(os.path.join(task, "status")).strip()
                    except OSError:
                        status = ""
                else:
                    waiting = True
            elif not status and (time.time() < grace or pid_alive(meta_pid(m))):
                waiting = True  # launched a moment ago, or caught while the runner rewrites `status`
            tasks.append((task, status))
        for task, m, log, mtime in stalls:
            silent = int(time.time() - mtime)
            print(f"stalled: {os.path.basename(task)} on {m.get('worker', '?')}, silent for {silent // 60}m{silent % 60:02d}s")
            call = open_call(task, m)
            print(f"running: {call}" if call else "running: no open tool call (the worker itself is silent)")
            print(f"log: {os.path.abspath(log)}")
            for line in [ln for ln in tail_lines(log) if ln.strip()][-5:]:
                print(f"  {short(line)}")
            sys.stdout.flush()
            append_meta(task, stall_reported=mtime)
        for task, m, now_tok, win in ctx_warns:
            pct = round(now_tok * 100 / win)
            print(f"context: {os.path.basename(task)} on {m.get('worker', '?')}, ctx {fmt_tokens(now_tok)} / {fmt_tokens(win)} ({pct}%)")
            print("  split the task or cancel it if it is still reading broadly")
            sys.stdout.flush()
            append_meta(task, ctx_reported=1)
        if stalls or ctx_warns:
            return 0
        if not waiting:
            print("all tasks finished")
            for task, status in tasks:
                print(f"{os.path.basename(task)}: {short(status) or 'not started'}")
            return 0
        time.sleep(QUEUE_POLL_S)


def retry_ref(task, target, *, runs=None, session=None, goal_id=None):
    """`<run>/<task>` of the attempt this task reruns, for the pane to count both as one piece of work."""
    old, new = os.path.realpath(target), os.path.realpath(task)
    if old == new or not os.path.isfile(os.path.join(old, "prompt.md")):
        sys.exit(f"muster: --retry-of {target}: not another task")
    if os.path.dirname(os.path.dirname(old)) != os.path.dirname(os.path.dirname(new)):
        sys.exit(f"muster: --retry-of {target}: not in the same runs folder as {task}")
    pred_ref = f"{os.path.basename(os.path.dirname(old))}/{os.path.basename(old)}"
    old_meta = read_meta(old)
    try:
        old_status = read_text(os.path.join(old, "status")).strip()
    except OSError:
        old_status = ""
    if goal_id is not None:
        if not old_meta:
            sys.exit(f"muster: --retry-of {target}: predecessor has no meta")
        if old_meta.get("session") != session:
            sys.exit(f"muster: --retry-of {target}: predecessor belongs to another session")
        if old_meta.get("goal_id") != goal_id:
            sys.exit(f"muster: --retry-of {target}: predecessor does not belong to auto goal {goal_id}")
        if not old_meta.get("started"):
            sys.exit(f"muster: --retry-of {target}: predecessor never started")
        if not old_meta.get("finished") or live(old_meta, old_status) or old_status.startswith(("queued", "running")):
            sys.exit(f"muster: --retry-of {target}: predecessor has not ended")
        runs_dir = runs or os.path.dirname(os.path.dirname(new))
        if _auto_has_retry_child(runs_dir, pred_ref, exclude_task=task, started_only=False):
            sys.exit(f"muster: --retry-of {target}: predecessor already has a retry (parallel branching refused)")
    elif old_meta:
        if session and old_meta.get("session") and old_meta["session"] != session:
            sys.exit(f"muster: --retry-of {target}: predecessor belongs to another session")
        if live(old_meta, old_status) or old_status.startswith(("queued", "running")):
            sys.exit(f"muster: --retry-of {target}: predecessor has not ended")
    elif old_status.startswith(("queued", "running")):
        sys.exit(f"muster: --retry-of {target}: predecessor has not ended")
    return pred_ref


def _print_runner_log(task, stream=None):
    try:
        text = read_text(os.path.join(task, "runner.log"))
    except OSError:
        return False
    if text:
        out = sys.stdout if stream is None else stream
        out.write(text)
        out.flush()
        return True
    return False


def _meta_exit(m, default=0):
    try:
        return int(m.get("exit", str(default)) or default)
    except ValueError:
        return 1


def _print_task_finish(task, m):
    if m.get("failure") == "auto_limit":
        if not _print_runner_log(task, stream=sys.stderr):
            err = m.get("last_error")
            if err:
                print(err, file=sys.stderr)
                sys.stderr.flush()
    else:
        _print_runner_log(task)


def wait_task(task, grace=0, *, _from_run=False):
    """Wait for a detached task to finish (or mark it lost), print its runner.log, and return its exit code."""
    meta_path = os.path.join(task, "meta")
    status_path = os.path.join(task, "status")
    if grace <= 0 and not os.path.isfile(meta_path) and not os.path.isfile(status_path):
        print(f"muster: {task}: no meta or status", file=sys.stderr)
        return 2
    if not _from_run:
        m0 = read_meta(task)
        gid = m0.get("goal_id") or None
        if gid:
            runs = os.path.dirname(os.path.dirname(os.path.realpath(task)))
            session = m0.get("session") or os.environ.get("CLAUDE_CODE_SESSION_ID", "")
            with _runs_lock(runs):
                ev = _auto_eval_locked(runs, session, gid, check_limits=False)
            if not ev["ok"]:
                _finish_auto_refusal(runs, ev)
                print(_format_auto_refused(ev["status"], ev["state"]), file=sys.stderr)
                return 3
    deadline = time.time() + grace
    poll = min(QUEUE_POLL_S, 1.0)
    delay = min(0.05, poll)
    while True:
        m = read_meta(task)
        if "finished" in m:
            _print_task_finish(task, m)
            return _meta_exit(m)
        if reap_lost(task):
            m = read_meta(task)
            _print_task_finish(task, m)
            return _meta_exit(m, 1)
        try:
            status = read_text(status_path).strip()
        except OSError:
            status = ""
        if live(m, status) or pid_alive(meta_pid(m)):
            pass
        elif (not m or not status) and time.time() < deadline:
            pass  # still starting after fork
        elif status and not status.startswith(("queued", "running")):
            m = read_meta(task)
            _print_task_finish(task, m)
            return _meta_exit(m) if "finished" in m else (0 if status == "done" else 1)
        elif status.startswith(("queued", "running")):
            pass  # runner may have exited between reap_lost and live; recheck on next poll
        else:
            print(f"muster: {task}: no meta or status", file=sys.stderr)
            return 2
        time.sleep(delay)
        delay = min(delay * 2, poll)


def run(cfg, names, task, cwd, after=(), priority=0, check=None, retry_of=None, tier=None, goal_id=None):
    # `names`: one worker or several ("a,b"); the task waits for whichever frees a slot first.
    names = [n for n in (names.split(",") if isinstance(names, str) else names) if n]
    for name in names:
        if name not in cfg["workers"]:
            sys.exit(f"muster: unknown worker {name!r} (known: {', '.join(cfg['workers'])})")
        kind = cfg["workers"][name].get("type")
        if kind not in TYPES:
            sys.exit(f"muster: worker {name!r} has unknown type {kind!r} ({', '.join(TYPES)})")
    t = tier_config(cfg, tier) if tier else None  # before anything is written
    prompt = os.path.join(task, "prompt.md")
    if not os.path.isfile(prompt) or not os.path.isdir(cwd):
        sys.exit(f"muster: need {prompt} and an existing cwd {cwd}")
    runs = expand(cfg.get("runsDir", "~/.muster/runs"))
    task_real, runs_real = os.path.realpath(task), os.path.realpath(runs)
    run_dir = os.path.dirname(task_real)
    if task_real == run_dir or run_dir == runs_real or os.path.dirname(run_dir) != runs_real:
        sys.exit(f"muster: task dir {task} is not under runsDir {runs} (from {CONFIG}); "
                 f"create it as {runs}/<YYYYMMDD-HHMM>-<slug>/<task-id>/")
    tid = os.path.basename(os.path.abspath(task))
    if not TASK_ID.match(tid) or len(tid) > 63:
        # Warn, not exit: only the naming convention is wrong, and callers outside the skill may pass old-style ids.
        print(f"muster: task id {tid!r} should be a kebab-case slug "
              f"(^[a-z][a-z0-9]*(-[a-z0-9]+)*$, max 63 chars); see SKILL.md", file=sys.stderr)
    for dep in after:
        if not os.path.isdir(os.path.join(os.path.dirname(task), dep)):
            sys.exit(f"muster: --after {dep}: no task {dep} next to {task}")
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    # Auto binding check: an active goal requires --goal-id; any launch naming a terminal/invalid goal is refused forever.
    if goal_id is not None:
        with _runs_lock(runs):
            ev = _auto_eval_locked(runs, session, goal_id, check_limits=False)
        if not ev["ok"]:
            _finish_auto_refusal(runs, ev, cfg, task)
            return refuse_auto(task, cfg, goal_id, ev["status"], ev["state"], names=names, cwd=cwd,
                               session=session, after=after, priority=priority, retried="", tier=tier)
    elif _valid_session_id(session):
        cancel_gid, cancel_why, active_st = None, "", None
        with _runs_lock(runs):
            st, _ = load_auto_state(runs, session)
            if st is not None and st["status"] == AUTO_ACTIVE:
                if os.path.exists(auto_off_path(runs, session)):
                    _flip_auto_terminal_locked(runs, session, st, "stopped", "muster turned off")
                    cancel_gid, cancel_why = st["id"], "auto stopped: muster turned off"
                elif time.time() >= st["deadline_at"]:
                    _flip_auto_terminal_locked(runs, session, st, "time_limited", "deadline reached")
                    cancel_gid, cancel_why = st["id"], "auto deadline"
                else:
                    active_st = st
        if cancel_gid:
            _cancel_goal_tasks(runs, cancel_gid, cancel_why, cfg=cfg, exclude_task=task)
            _record_auto_ledger(cfg)
        if active_st is not None:
            return refuse_auto(task, cfg, active_st["id"], "active", active_st, missing_id=True,
                               names=names, cwd=cwd, session=session, after=after, priority=priority,
                               retried="", tier=tier)
    retried = retry_ref(task, retry_of, runs=runs, session=session, goal_id=goal_id) if retry_of else ""
    # Refuse, not filter: a silently dropped worker hides the caller's routing mistake.
    fenced = [n for n in names if not allowed_here(cfg, n, cwd)]
    if fenced:
        limits = "; ".join(f"{n} to {cfg['only'][n]}" for n in fenced)
        return refuse(task, f"`only` limits {limits}; {cwd} is outside", 3, cfg=cfg)
    route = route_workers(cfg, cwd)
    off = [n for n in names if route is not None and n not in route]
    if off:
        return refuse(task, f"{', '.join(off)} not in `routing` for {cwd}; pick from {', '.join(route)}", 3, cfg=cfg)
    if goal_id is not None:
        with _runs_lock(runs):
            ev = _auto_eval_locked(runs, session, goal_id, is_retry=bool(retried), check_limits=True)
        if not ev["ok"]:
            _finish_auto_refusal(runs, ev, cfg, task)
            return refuse_auto(task, cfg, goal_id, ev["status"], ev["state"], names=names, cwd=cwd,
                               session=session, after=after, priority=priority, retried=retried, tier=tier)
    if t:
        # `prefer` moves listed workers to the front, after the fence; a stable sort adds nothing and keeps order.
        prefer = t.get("prefer") or []
        names = sorted(names, key=lambda n: n not in prefer)
    try:
        if read_text(os.path.join(task, "status")).startswith("canceled"):
            return 0  # canceled before its runner started
    except OSError:
        pass
    os.makedirs(runs, exist_ok=True)
    # Double-fork into a new session so killing the launching process or its process group does not stop the task.
    sys.stdout.flush()
    sys.stderr.flush()
    ready_r, ready_w = os.pipe()
    pid = os.fork()
    if pid > 0:
        os.close(ready_w)
        try:
            os.waitpid(pid, 0)
            while os.read(ready_r, 64):
                pass  # wait until the detached runner writes the new meta/status
        finally:
            os.close(ready_r)
        return wait_task(task, grace=WATCH_GRACE_S, _from_run=True)
    os.close(ready_r)
    try:
        os.setsid()
        pid2 = os.fork()
    except BaseException:
        os.close(ready_w)
        os._exit(1)
    if pid2 > 0:
        os._exit(0)

    def close_ready():
        nonlocal ready_w
        if ready_w is not None:
            os.close(ready_w)
            ready_w = None

    rc = 1
    try:
        devnull = os.open(os.devnull, os.O_RDONLY)
        log_fd = os.open(os.path.join(task, "runner.log"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666)
        os.dup2(devnull, 0)
        os.dup2(log_fd, 1)
        os.dup2(log_fd, 2)
        if devnull > 2:
            os.close(devnull)
        if log_fd > 2:
            os.close(log_fd)
        sys.stdin = open(0, "r", closefd=False)
        sys.stdout = open(1, "w", closefd=False)
        sys.stderr = open(2, "w", closefd=False)
        rc = _run_detached(cfg, names, task, cwd, runs, prompt, after, priority, check, retried, tier, t,
                           close_ready, goal_id=goal_id)
    except SystemExit as e:
        rc = e.code if isinstance(e.code, int) else 1
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
    except BaseException:
        import traceback
        traceback.print_exc()
        rc = 1
    finally:
        close_ready()
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except OSError:
                pass
        os._exit(rc)


def _run_detached(cfg, names, task, cwd, runs, prompt, after, priority, check, retried, tier, t, close_ready,
                  goal_id=None):
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    # `worker` and `type` are written when the task starts; until then `workers` lists where it may go.
    with open(os.path.join(task, "meta"), "w") as f:
        f.write(f"workers={','.join(names)}\ncwd={cwd}\nsession={session}\n"
                f"pid={os.getpid()}\nqueued={now()}\nafter={','.join(after)}\npriority={priority}\nretry_of={retried}\n"
                f"tier={tier or ''}\n" + (f"goal_id={goal_id}\n" if goal_id else ""))
    if check and "\n" not in check:  # meta is one line per key; a multi-line check needs recheck --check
        append_meta(task, check_cmd=check)
    write_status(task, "queued")
    log_event(task, "queued", cfg=cfg, workers=list(names), after=list(after), priority=priority,
              tier=tier or None, retry_of=retried or None, cwd=cwd,
              **({"goal_id": goal_id} if goal_id else {}))
    on_stop(task, cfg=cfg)
    close_ready()
    shown, name, last_wait, skipped_seen = "queued", None, None, set()
    goal_deadline_at = None
    cache = refresh_quota_cache(cfg, runs, names)
    cache_refreshed = time.monotonic()
    min_free = cfg.get("minFreeGB", DEFAULT_MIN_FREE_GB)
    while name is None:
        if time.monotonic() - cache_refreshed >= QUOTA_CACHE_TTL:
            cache = refresh_quota_cache(cfg, runs, names)
            cache_refreshed = time.monotonic()
        # A worker started on a nearly full disk fails with ENOSPC midway and can break the others; hold it queued.
        try:
            free = free_gb(cwd)
        except OSError:
            free = min_free
        if free < min_free:
            sleep_s = QUEUE_POLL_S
            if goal_id:
                with _runs_lock(runs):
                    ev = _auto_eval_locked(runs, session, goal_id, is_retry=bool(retried), check_limits=True)
                if not ev["ok"]:
                    _finish_auto_refusal(runs, ev, cfg, task)
                    return refuse_auto(task, cfg, goal_id, ev["status"], ev["state"], in_detached=True)
                sleep_s = min(QUEUE_POLL_S, max(0.05, ev["state"]["deadline_at"] - time.time()))
            status = f"queued, waiting for disk: {free:.1f}G free on {mount_of(cwd)}, needs {min_free:g}G (minFreeGB)"
            if last_wait != "disk":
                log_event(task, "waiting", cfg=cfg, reason="disk", workers=list(names))
                last_wait = "disk"
            if status != shown:
                write_status(task, status)
                shown = status
            time.sleep(sleep_s)
            continue
        # The lock makes count-then-claim atomic, so queued tasks cannot all slip under a cap at once.
        auto_refusal = None
        poll_deadline = None
        with open(os.path.join(runs, ".lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            auto_state = None
            if goal_id:
                ev = _auto_eval_locked(runs, session, goal_id, is_retry=bool(retried), check_limits=True)
                if not ev["ok"]:
                    auto_refusal = ev
                elif retried and _auto_has_retry_child(runs, retried, exclude_task=task, started_only=True):
                    auto_refusal = {"status": "retry_branch", "state": ev["state"],
                                    "cancel_goal": None, "cancel_reason": ""}
                else:
                    auto_state = ev["state"]
                    poll_deadline = auto_state["deadline_at"]
            if auto_refusal is None:
                deps = dep_state(task, after, cfg=cfg)
                if deps.startswith("broken"):
                    log_event(task, "canceled", cfg=cfg, reason=deps[8:])
                    finish(task, 5, f"canceled: {deps[8:]}", cfg=cfg)
                    return 5
                waiting, resets = [], []
                records = quota_records(runs)
                healed = []
                for n in names:
                    rec = records.get(n, {})
                    snap, until = worker_quota(cfg["workers"][n], rec, cache=cache)
                    if rec and not until and _record_healed(rec, snap):
                        healed.append(n)
                    if until:
                        resets.append(until)
                        waiting.append(f"{n} out of quota until {datetime.datetime.fromtimestamp(until):%H:%M}")
                        if deps == "ready" and (n, "quota") not in skipped_seen:
                            skipped_seen.add((n, "quota"))
                            log_event(task, "skipped", cfg=cfg, worker=n, reason="quota")
                        continue
                    if deps != "ready":
                        break
                    busy, cap = running_on(cfg, n), cap_of(cfg, n)
                    if busy < cap and os.path.realpath(task) in queue_head(cfg, n)[:cap - busy]:
                        name = n
                        break
                    waiting.append(f"{n} runs {busy} of {cap}")
                    if (n, "cap") not in skipped_seen:
                        skipped_seen.add((n, "cap"))
                        log_event(task, "skipped", cfg=cfg, worker=n, reason="cap")
                if healed:
                    for n in healed:
                        records.pop(n, None)
                    _write_quota_records(runs, records)
                if name is not None:
                    if auto_state is not None:
                        auto_state["attempts_started"] += 1
                        if not retried:
                            auto_state["tasks_started"] += 1
                        _atomic_write_json(auto_state_path(runs, session), auto_state)
                        goal_deadline_at = auto_state["deadline_at"]
                    append_meta(task, worker=name, type=cfg["workers"][name]["type"], started=now())
                    write_status(task, "running")
                    break
                if deps == "ready" and len(resets) == len(names):
                    earliest = datetime.datetime.fromtimestamp(min(resets))
                    status = f"failed: every worker is out of quota (earliest back {earliest:%Y-%m-%d %H:%M})"
                    append_meta(task, failure="provider", last_error=status)
                    finish(task, 1, status, cfg=cfg)
                    return 1
                wait_reason = "slot" if deps == "ready" else "after"
                if wait_reason != last_wait:
                    log_event(task, "waiting", cfg=cfg, reason=wait_reason, workers=list(names))
                    last_wait = wait_reason
                status = f"queued, {', '.join(waiting)}" if deps == "ready" else f"queued, waiting for {deps[6:]}"
                if status != shown:
                    write_status(task, status)
                    shown = status
        if auto_refusal is not None:
            _finish_auto_refusal(runs, auto_refusal, cfg, task)
            return refuse_auto(task, cfg, goal_id, auto_refusal["status"], auto_refusal["state"], in_detached=True)
        sleep_s = min(QUEUE_POLL_S, max(0.05, poll_deadline - time.time())) if poll_deadline is not None else QUEUE_POLL_S
        time.sleep(sleep_s)

    worker = cfg["workers"][name]
    kind = worker["type"]
    provider = balance_provider(worker)
    if provider:
        append_meta(task, balance_provider=provider, billing=_worker_billing(worker))
    extra = [expand(a) for a in worker.get("args", [])] + [expand(a) for a in tier_args(t, name, kind)]
    started_model = next((b for a, b in reversed(list(zip(extra, extra[1:])))
                          if a == "--model" or (kind == "codex" and a == "-m")), None)
    started_effort = next((a.split("=", 1)[1] if "=" in a else extra[i + 1]
                           for i, a in reversed(list(enumerate(extra)))
                           if a.startswith("--effort=") or (a == "--effort" and i + 1 < len(extra))), None)
    if started_effort:  # claude streams never print their effort; the launch flag is the source
        append_meta(task, effort=started_effort)
    log_event(task, "started", cfg=cfg, worker=name, type=kind, model=started_model, pid=os.getpid())
    try:
        mark_start(task, cwd)
    except Exception as e:  # a missing diff must not cost the task; meta says why
        append_meta(task, changes=f"unavailable: {short(str(e), 80)}")
    env = dict(os.environ)
    worker_t0 = time.monotonic()
    worker_dl_hit = threading.Event() if goal_deadline_at is not None else None
    with open(prompt) as stdin, open(os.path.join(task, "log.txt"), "w") as log:
        if kind == "codex":
            env["CODEX_HOME"] = expand(worker.get("codexHome", "~/.codex"))
            cmd = [expand(worker.get("command", "codex")), "exec", "--dangerously-bypass-approvals-and-sandbox",
                   "--skip-git-repo-check", "-C", cwd, "-o", os.path.join(task, "result.md"), *extra, "-"]
            rc = supervise(task, cmd, ctx_watch=(kind, worker), deadline_at=goal_deadline_at,
                           deadline_hit=worker_dl_hit, stdin=stdin, stdout=log, stderr=subprocess.STDOUT, cwd=cwd, env=env)
        elif kind == "claude":
            cmd = [expand(worker.get("command", "claude")), "-p", "--output-format", "stream-json", "--verbose", *extra]
            stream_path = os.path.join(task, "stream.jsonl")
            with open(stream_path, "w") as out:
                rc = supervise(task, cmd, ctx_watch=(kind, worker), deadline_at=goal_deadline_at,
                               deadline_hit=worker_dl_hit, stdin=stdin, stdout=out, stderr=log, cwd=cwd, env=env)
            compact_stream(stream_path)
        elif kind == "agy":
            # agy reads no prompt from stdin: `-p -` is taken as the prompt itself. It names no model in its stream.
            model = next((b for a, b in reversed(list(zip(extra, extra[1:]))) if a == "--model"), "")  # the last one wins
            if model:
                append_meta(task, model=model)
            cmd = [expand(worker.get("command", "agy")), "--output-format", "stream-json",
                   "--dangerously-skip-permissions", *extra, "--print=" + read_text(prompt)]
            with open(os.path.join(task, "stream.jsonl"), "w") as out:
                rc = supervise(task, cmd, ctx_watch=(kind, worker), deadline_at=goal_deadline_at,
                               deadline_hit=worker_dl_hit, stdin=subprocess.DEVNULL, stdout=out, stderr=log, cwd=cwd, env=env)
        else:
            sys.exit(f"muster: worker {name!r} has unknown type {kind!r} ({', '.join(TYPES)})")
    append_meta(task, worker_exited=now())
    log_event(task, "worker_exited", cfg=cfg, exit=rc, minutes=round((time.monotonic() - worker_t0) / 60, 1))
    if worker_dl_hit is not None and worker_dl_hit.is_set():
        record_model(task, kind)
        try:
            write_usage(task, cfg)
        except Exception:
            pass
        return _finish_auto_deadline(task, runs, session, goal_id, cfg)
    try:
        write_changes(task, check)
    except Exception as e:  # best effort, like usage; meta says why there is no diff
        append_meta(task, changes=f"unavailable: {short(str(e), 80)}")
    record_model(task, kind)
    try:  # before the check, so a check that is interrupted cannot cost the worker's usage and result
        write_usage(task, cfg)
    except Exception as e:  # usage is best effort; the task result matters more
        with open(os.path.join(task, "log.txt"), "a") as log:
            log.write(f"\nmuster: usage not recorded: {e}\n")
    stopped = reported_stop(task) if rc == 0 else None
    if rc != 0 and check:
        append_meta(task, check="skipped: the worker failed")
        log_event(task, "check", cfg=cfg, result="skipped", exit=None, minutes=0.0)
    if stopped:
        reason = f"worker reported {stopped}"
        if check:
            append_meta(task, check=f"skipped: the worker reported {stopped}")
            log_event(task, "check", cfg=cfg, result="skipped", exit=None, minutes=0.0)
        append_meta(task, last_error=reason, log_path=os.path.abspath(os.path.join(task, "result.md")),
                    failure="blocked")
        finish(task, 1, f"failed: {reason}", cfg=cfg)
        return 1
    if rc == 0 and check:
        if goal_deadline_at is not None and time.time() >= goal_deadline_at:
            return _finish_auto_deadline(task, runs, session, goal_id, cfg, check_note=True)
        check_dl_hit = threading.Event() if goal_deadline_at is not None else None
        crc = run_check(task, cwd, check, env, runs, cfg=cfg,
                        deadline_at=goal_deadline_at, deadline_hit=check_dl_hit)
        if check_dl_hit is not None and check_dl_hit.is_set():
            return _finish_auto_deadline(task, runs, session, goal_id, cfg)
        if crc != 0:
            reason = record_check_failure(task, crc)
            finish(task, crc, f"failed: {reason}", cfg=cfg)
            return crc
    if rc == 0:
        finish(task, 0, "done", cfg=cfg)
        return 0
    main_log = os.path.join(task, "stream.jsonl" if kind in STREAM_TYPES else "log.txt")
    logs = [main_log] + ([os.path.join(task, "log.txt")] if kind in STREAM_TYPES else [])
    line, where = last_error(logs, read_text(prompt).splitlines())
    reason = short(line) if line else f"exit {rc}"
    status = f"failed: {reason}"
    if line and ENOSPC.search(line):
        status = f"failed: disk full (ENOSPC), {free_gb(cwd):.1f}G free on {mount_of(cwd)}"
        rerun = ["python3", os.path.abspath(__file__), "run", ",".join(names), os.path.abspath(task), cwd]
        with open(os.path.join(task, "result.md"), "a") as f:
            f.write(f"\n\nDisk full (ENOSPC). To resume: free space, then rerun this task dir; the worker starts over "
                    f"from prompt.md in the same cwd, so add what is already done to prompt.md first:\n\n"
                    "    " + shlex.join(rerun + (["--tier", tier] if tier else [])) + "\n")
    # A worker that exits non-zero failed itself (disk, network, server error, crash), not the task: a task
    # failure shows as a failed check, a BLOCKED report or a review.
    failure = "provider" if line and PROVIDER.search(line) else "infra"
    if failure == "provider" and QUOTA.search(line):
        try:
            record_quota(runs, name, worker, line)
        except OSError as e:
            print(f"muster: could not record quota for {name}: {e}", file=sys.stderr)
    append_meta(task, last_error=reason, log_path=os.path.abspath(where or main_log), failure=failure)
    finish(task, rc, status, cfg=cfg)
    return rc


def disk_warning(path, *, disk_usage=shutil.disk_usage):
    """Warn when the volume holding `path` has under 10% or under 20 GiB free."""
    probe = os.path.abspath(path)
    while not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            return None
        probe = parent
    try:
        usage = disk_usage(probe)
    except OSError:
        return None
    if usage.total <= 0:
        return None
    free_gib = usage.free / (1024 ** 3)
    free_pct = 100 * usage.free / usage.total
    if free_pct < 10 or free_gib < 20:
        return f"disk: {free_gib:.1f} GiB free ({free_pct:.0f}%) — run `muster.py clean`"
    return None


def _worker_billing(w):
    if w.get("billing"):
        return w["billing"]
    if w.get("type") == "codex":
        return codex_billing(expand(w.get("codexHome", "~/.codex")))
    if w.get("type") == "agy" or balance_provider(w) == "opencode-go":
        return "subscription"
    return "metered"


def _balance_entry(worker, cache):
    if balance_provider(worker) != "deepseek":
        return None, None
    entry = (cache or {}).get("balance", {}).get(expand(worker["balanceKeyFile"]))
    snap = entry.get("snapshot") if isinstance(entry, dict) else None
    if not isinstance(snap, dict):
        return None, None
    available = snap.get("available")
    currency = snap.get("currency")
    total = snap.get("total")
    if not isinstance(available, bool) or not isinstance(currency, str) or not currency:
        return None, None
    if isinstance(total, bool) or not isinstance(total, (int, float)) or not math.isfinite(total):
        return None, None
    observed = entry.get("observed") or entry.get("fetched_at") or 0
    return {"available": available, "currency": currency, "total": float(total)}, observed


def format_balance_amount(balance):
    cur = balance["currency"]
    prefix = "¥" if cur == "CNY" else "$" if cur == "USD" else f"{cur} "
    total = balance["total"]
    amount = f"{abs(total):.2f}"
    sign = "-" if total < 0 and amount != "0.00" else ""
    return f"{sign}{prefix}{amount}"


def format_worker_quota(snapshot, until, balance=None):
    if until:
        return f"OUT until {datetime.datetime.fromtimestamp(until):%m-%d %H:%M}"
    if not snapshot:
        if balance:
            part = f"balance {format_balance_amount(balance)}"
            if not balance["available"]:
                part += " (unavailable)"
            return part
        return "-"
    left = snapshot["left_percent"]
    part = f"{left:g}% left"
    windows = snapshot.get("windows") or []
    if len(windows) > 1:
        bottleneck = _pick_bottleneck(windows)
        if snapshot.get("plan") == "OpenCode Go":
            part = f"{bottleneck['label']} {part}"
        others = [w for w in windows if w is not bottleneck and w.get("label")]
        if others:
            part += " (" + ", ".join(f"{w['label']} {w['left_percent']:g}%" for w in others) + ")"
    if left <= 0 and snapshot.get("credits"):
        part += " (credits)"
    if snapshot.get("resets_at"):
        reset = datetime.datetime.fromtimestamp(snapshot["resets_at"])
        part += f" · resets {reset:%m-%d %H:%M}"
    if snapshot.get("plan") and snapshot["plan"] != "OpenCode Go":
        part += f" · {snapshot['plan']}"
    return part


def _quota_cache_error(worker, cache):
    kind = worker.get("type")
    if kind == "codex":
        entry = (cache or {}).get("codex", {}).get(expand(worker.get("codexHome", "~/.codex")))
    elif kind == "agy":
        cmd = expand(worker.get("command", "agy")) if worker.get("command") else shutil.which("agy")
        entry = (cache or {}).get("agy", {}).get(cmd) if cmd else None
    elif provider := balance_provider(worker):
        bucket = BALANCE_BUCKETS[provider]
        entry = (cache or {}).get(bucket, {}).get(expand(worker["balanceKeyFile"]))
    else:
        return None
    err = entry.get("error") if isinstance(entry, dict) else None
    return err if isinstance(err, str) and err else None


def workers_view(cfg, *, refresh=False, now_ts=None,
                 codex_fetcher=fetch_codex_live_quota, agy_fetcher=fetch_agy_live_usage,
                 balance_fetcher=fetch_deepseek_balance):
    current = time.time() if now_ts is None else now_ts
    runs = expand(cfg.get("runsDir", "~/.muster/runs"))
    cache = refresh_quota_cache(cfg, runs, force=refresh, now_ts=current,
                                codex_fetcher=codex_fetcher, agy_fetcher=agy_fetcher,
                                balance_fetcher=balance_fetcher)
    records = quota_records(runs)
    healed = []
    items = []
    live_stamps = []
    for name, w in cfg["workers"].items():
        rec = records.get(name, {})
        snapshot, until = worker_quota(w, rec, cache=cache, now_ts=current)
        balance, bal_observed = _balance_entry(w, cache)
        if snapshot and snapshot.get("source") == "live" and snapshot.get("observed"):
            live_stamps.append(snapshot["observed"])
        if balance and bal_observed:
            live_stamps.append(bal_observed)
        if rec and not until and _record_healed(rec, snapshot):
            healed.append(name)
        items.append({
            "name": name,
            "type": w["type"],
            "billing": _worker_billing(w),
            "left_percent": snapshot["left_percent"] if snapshot else None,
            "resets_at": snapshot["resets_at"] if snapshot else 0,
            "out_until": until,
            "plan": snapshot["plan"] if snapshot else None,
            "source": snapshot["source"] if snapshot else None,
            "credits": bool(snapshot.get("credits")) if snapshot else False,
            "observed": snapshot["observed"] if snapshot else 0,
            "windows": snapshot.get("windows") or [] if snapshot else [],
            "balance": balance,
            "balance_provider": balance_provider(w),
            "error": None if snapshot or balance else _quota_cache_error(w, cache),
            "_snapshot": snapshot,
            "_worker": w,
        })
    if healed:
        clear_quota_records(runs, healed)
    return (max(live_stamps) if live_stamps else current), items


def workers(cfg, *, refresh=False, as_json=False, now_ts=None, disk_usage=shutil.disk_usage,
            codex_fetcher=fetch_codex_live_quota, agy_fetcher=fetch_agy_live_usage,
            balance_fetcher=fetch_deepseek_balance):
    runs = expand(cfg.get("runsDir", "~/.muster/runs"))
    checked_at, items = workers_view(cfg, refresh=refresh, now_ts=now_ts,
                                     codex_fetcher=codex_fetcher, agy_fetcher=agy_fetcher,
                                     balance_fetcher=balance_fetcher)
    if as_json:
        public = [{k: v for k, v in item.items() if not k.startswith("_")} for item in items]
        return json.dumps({"version": 1, "checked_at": checked_at, "workers": public})
    lines = []
    for item in items:
        w = item["_worker"]
        quota = format_worker_quota(item["_snapshot"], item["out_until"], item["balance"])
        if item["balance_provider"] and quota == "-" and item["error"]:
            quota = f"no quota data · {item['error']}"
        if item["balance_provider"] == "opencode-go":
            quota = f"OpenCode Go · {quota}"
        elif w.get("balanceProvider") == "deepseek":
            quota = f"DeepSeek · {quota}"
        lines.append(f"{item['name']}\t{w['type']}\t{w.get('codexHome') or w.get('command', '')}\t{quota}")
    warn = disk_warning(runs, disk_usage=disk_usage)
    if warn:
        lines.append(warn)
    return "\n".join(lines)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "detect":  # works before any config exists
        print(json.dumps(detect(), indent=2))
        return
    if cmd == "advise":
        return advise(args)
    if cmd == "watch" and (len(args) == 1 or (len(args) == 3 and args[1] == "--stall-min")):  # reads only the run folder
        sys.exit(watch(args[0], float(args[2]) if len(args) == 3 else 10))
    if cmd == "wait" and len(args) == 1:  # reads only the task folder
        sys.exit(wait_task(args[0]))
    if cmd == "stats":
        opts = {}
        args = iter(args)
        for opt in args:
            if opt in opts or opt not in ("--json", "--days", "--since", "--until", "--by"):
                sys.exit(__doc__)
            opts[opt] = True if opt == "--json" else next(args, None)
            if opts[opt] is None:
                sys.exit(__doc__)
        by = opts["--by"].split(",") if "--by" in opts else DEFAULT_STATS_FIELDS
        if set(by) - {"repo", "type", *DEFAULT_STATS_FIELDS} or ("--json" in opts and "--by" in opts):
            sys.exit(__doc__)
        try:
            days = int(opts["--days"]) if "--days" in opts else None
            since = stats_bound(opts.get("--since"))
            until = stats_bound(opts.get("--until"), until=True)
        except ValueError:
            sys.exit(__doc__)
        if "--json" in opts:
            import stats_view
            goals = []
            advisor = []
            records, legacy = stats_records(load_config(), days, since, until, goals=goals, advisor=advisor)
            print(json.dumps(stats_view.view(records, legacy, datetime.date.today(), goals, advisor), ensure_ascii=False))
        else:
            print(stats(load_config(), days, since, until, by))
        return
    cfg = load_config()
    if cmd == "doctor":
        probs = doctor(cfg)
        print("\n".join(probs) if probs else f"ok: {len(cfg['workers'])} workers, config {CONFIG}")
        sys.exit(1 if probs else 0)
    if cmd == "run" and len(args) >= 3:
        opts = dict(zip(args[3::2], args[4::2]))
        if len(args) % 2 == 0 or set(opts) - {"--after", "--priority", "--check", "--retry-of", "--tier", "--goal-id"}:
            sys.exit(__doc__)
        after = [a for a in opts.get("--after", "").split(",") if a]
        sys.exit(run(cfg, *args[:3], after=after, priority=int(opts.get("--priority", "0")),
                     check=opts.get("--check") or None, retry_of=opts.get("--retry-of") or None,
                     tier=opts.get("--tier") or None,
                     goal_id=opts["--goal-id"] if "--goal-id" in opts else None))
    if cmd == "auto":
        sys.exit(_auto_cli(cfg, args))
    if cmd == "cancel" and len(args) in (1, 2):
        sys.exit(cancel(args[0], args[1] if len(args) == 2 else "", cfg=cfg))
    if cmd == "recheck" and (len(args) == 1 or (len(args) == 3 and args[1] == "--check")):
        sys.exit(recheck(cfg, args[0], args[2] if len(args) == 3 else None))
    if cmd == "usage" and len(args) == 1:
        print(json.dumps(write_usage(args[0], cfg)))
        return
    if cmd == "worktree" and (len(args) == 2 or (len(args) == 4 and args[2] == "--base")):
        code, msg = worktree(cfg, args[0], args[1], base=args[3] if len(args) == 4 else None)
        print(msg, file=sys.stdout if code == 0 else sys.stderr)
        sys.exit(code)
    if cmd == "clean":
        opts = {}
        it = iter(args)
        for opt in it:
            if opt in opts or opt not in ("--days", "--apply", "--only"):
                sys.exit(__doc__)
            opts[opt] = True if opt == "--apply" else next(it, None)
            if opts[opt] is None:
                sys.exit(__doc__)
        if "--only" in opts and "--apply" not in opts:
            sys.exit(__doc__)
        try:
            days = int(opts["--days"]) if "--days" in opts else 14
        except ValueError:
            sys.exit(__doc__)
        print(clean(cfg, days, apply="--apply" in opts, only=opts.get("--only")))
        return
    if cmd == "worktrees" and len(args) == 1:
        items = session_worktrees(cfg, args[0])
        print(json.dumps({"version": 1, "worktrees": items, "disk": session_disk(cfg, items)}))
        return
    if cmd == "workers":
        if "--worker" in args:
            index = args.index("--worker")
            if index + 1 >= len(args) or args[index + 1] not in cfg["workers"]:
                sys.exit("muster: --worker requires a configured worker name")
            name = args[index + 1]
            cfg["workers"] = {name: cfg["workers"][name]}
            del args[index:index + 2]
        if any(a not in ("--json", "--refresh") for a in args) or len(args) != len(set(args)):
            sys.exit(__doc__)
        out = workers(cfg, refresh="--refresh" in args, as_json="--json" in args)
        if out:
            print(out)
        return
    sys.exit(__doc__)


if __name__ == "__main__":
    main()
