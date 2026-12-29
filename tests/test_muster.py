"""Self-check for skills/muster/muster.py: usage math and a full run with a fake claude worker.
Run: python3 -m unittest discover -s tests"""
import contextlib, datetime, fcntl, io, shutil, sqlite3, threading, time, unittest.mock, json, os, pathlib, re, stat, sys, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills/muster"))
import muster as M
import stats_view
PRICES = json.loads((ROOT / "prices.json").read_text())

REAL_DEFAULT_LEDGER = os.path.realpath(os.path.expanduser(M.DEFAULT_LEDGER))
_real_ledger_path = M.ledger_path


def _guarded_ledger_path(cfg):
    path = _real_ledger_path(cfg)
    if os.path.realpath(path) == REAL_DEFAULT_LEDGER:
        raise AssertionError(f"test attempted to open the real default ledger {path}")
    return path


M.ledger_path = _guarded_ledger_path

REAL_DEFAULT_EVENTS = os.path.realpath(os.path.expanduser(M.DEFAULT_EVENTS))
_real_events_path = M.events_path


def _guarded_events_path(cfg=None):
    path = _real_events_path(cfg)
    if os.path.realpath(path) == REAL_DEFAULT_EVENTS:
        raise AssertionError(f"test attempted to open the real default events log {path}")
    return path


M.events_path = _guarded_events_path

_test_home = None
_home_patch = None


def setUpModule():
    global _test_home, _home_patch
    _test_home = tempfile.TemporaryDirectory()
    _home_patch = unittest.mock.patch.dict(os.environ, {"HOME": _test_home.name})
    _home_patch.start()


def tearDownModule():
    global _test_home, _home_patch
    if _home_patch is not None:
        _home_patch.stop()
        _home_patch = None
    if _test_home is not None:
        _test_home.cleanup()
        _test_home = None


class TaskId(unittest.TestCase):
    def test_slug_rule(self):
        for ok in ("f191", "fix-pr-assoc-wait", "f44-r2", "a1-b2-c3"):
            self.assertTrue(M.TASK_ID.match(ok), ok)
        for bad in ("FIX-A", "f191_workflow", "-lead", "trail-", "double--dash", "9lives", ""):
            self.assertFalse(M.TASK_ID.match(bad), bad)


class Usage(unittest.TestCase):
    def test_codex_rollout_dedupes_and_prices(self):
        with tempfile.TemporaryDirectory() as d:
            home, task = pathlib.Path(d, "home"), pathlib.Path(d, "task")
            (home / "sessions/2026/11/05").mkdir(parents=True)
            task.mkdir()
            (task / "log.txt").write_text("session id: abc-123\n")
            ev = lambda tot, inp, cached, out: json.dumps({"payload": {"type": "token_count", "info": {
                "total_token_usage": {"total_tokens": tot},
                "last_token_usage": {"input_tokens": inp, "cached_input_tokens": cached, "output_tokens": out}}}})
            lines = [json.dumps({"payload": {"model": "gpt-6-astra"}}),
                     ev(1100, 1000, 500, 100), ev(1100, 1000, 500, 100),  # duplicate emission
                     ev(2200, 1000, 0, 100)]
            (home / "sessions/2026/11/05/rollout-x-abc-123.jsonl").write_text("\n".join(lines))
            u = M.usage_codex(str(task), str(home), PRICES, "subscription")
            self.assertEqual((u["input"], u["cached"], u["output"]), (2000, 500, 200))
            # 1500 uncached * $10 + 500 cached * $1 + 200 out * $50, per 1M
            self.assertAlmostEqual(u["usd"], (1500 * 10 + 500 * 1 + 200 * 50) / 1e6, places=6)

    def test_peak_doubles_deepseek(self):
        p = PRICES["deepseek-flash"]
        thu_peak = datetime.datetime(2026, 11, 5, 7, 0, tzinfo=datetime.timezone.utc)
        thu_off = datetime.datetime(2026, 11, 5, 12, 0, tzinfo=datetime.timezone.utc)
        sat = datetime.datetime(2026, 11, 7, 7, 0, tzinfo=datetime.timezone.utc)
        self.assertTrue(M.is_peak(p, thu_peak))
        self.assertFalse(M.is_peak(p, thu_off))
        self.assertFalse(M.is_peak(p, sat))

    def test_usage_records_api_seconds_excluding_tool_time(self):
        with tempfile.TemporaryDirectory() as d:
            # Codex: 100s span with two overlapping tool calls covering [10, 80] => 30s API time.
            home, codex_task = pathlib.Path(d, "home"), pathlib.Path(d, "codex-task")
            (home / "sessions/2026/11/05").mkdir(parents=True)
            codex_task.mkdir()
            (codex_task / "log.txt").write_text("session id: t-1\n")
            rollout_lines = [
                json.dumps({"timestamp": "2026-11-05T10:00:00Z", "type": "session_meta", "payload": {"model": "gpt-6-astra"}}),
                json.dumps({"timestamp": "2026-11-05T10:00:10Z", "type": "response_item", "payload": {"type": "function_call", "call_id": "c1"}}),
                json.dumps({"timestamp": "2026-11-05T10:00:20Z", "type": "response_item", "payload": {"type": "custom_tool_call", "call_id": "c2"}}),
                json.dumps({"timestamp": "2026-11-05T10:01:00Z", "type": "response_item", "payload": {"type": "function_call_output", "call_id": "c1"}}),
                json.dumps({"timestamp": "2026-11-05T10:01:20Z", "type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "c2"}}),
                json.dumps({"timestamp": "2026-11-05T10:01:40Z", "type": "event_msg", "payload": {"type": "token_count", "info": {
                    "total_token_usage": {"total_tokens": 500},
                    "last_token_usage": {"input_tokens": 100, "cached_input_tokens": 0, "output_tokens": 400}}}}),
            ]
            (home / "sessions/2026/11/05/rollout-x-t-1.jsonl").write_text("\n".join(rollout_lines))
            self.assertEqual(M.usage_codex(str(codex_task), str(home), PRICES, "subscription")["api_s"], 30.0)

            # Claude: duration_api_ms -> api_s.
            claude_task = pathlib.Path(d, "claude-task")
            claude_task.mkdir()
            (claude_task / "stream.jsonl").write_text(json.dumps({
                "type": "result", "result": "OK", "duration_ms": 600000, "duration_api_ms": 45200,
                "modelUsage": {"deepseek-flash": {"inputTokens": 100, "outputTokens": 4000, "cacheReadInputTokens": 0}},
            }) + "\n")
            self.assertEqual(M.usage_claude(str(claude_task), PRICES, "metered", datetime.datetime(2026, 11, 5, 12, tzinfo=datetime.timezone.utc))["api_s"], 45.2)

            # agy: sums DONE agent_response duration_seconds, ignoring tool steps.
            agy_task = pathlib.Path(d, "agy-task")
            agy_task.mkdir()
            (agy_task / "stream.jsonl").write_text("\n".join([
                json.dumps({"event": "step_update", "step_update": {"state": "DONE", "step_type": "agent_response", "duration_seconds": 12.4}}),
                json.dumps({"event": "step_update", "step_update": {"state": "DONE", "step_type": "tool", "duration_seconds": 300.0}}),
                json.dumps({"event": "step_update", "step_update": {"state": "DONE", "step_type": "agent_response", "duration_seconds": 7.6}}),
                json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "OK", "usage": {"input_tokens": 100, "output_tokens": 1600, "cache_read_tokens": 0}}}),
            ]) + "\n")
            self.assertEqual(M.usage_agy(str(agy_task), PRICES, "subscription", "gemini-x")["api_s"], 20.0)

    def test_ctx_parsers_and_usage_fields(self):
        with tempfile.TemporaryDirectory() as d:
            # Codex: rollout with two token_count events (peak > final now) + model_context_window.
            home, codex_task = pathlib.Path(d, "home"), pathlib.Path(d, "codex-task")
            (home / "sessions/2026/11/05").mkdir(parents=True)
            codex_task.mkdir()
            (codex_task / "log.txt").write_text("session id: ctx-1\n")
            rollout = home / "sessions/2026/11/05/rollout-x-ctx-1.jsonl"
            ev = lambda tot, inp, win: json.dumps({"payload": {"type": "token_count", "info": {
                "model_context_window": win,
                "total_token_usage": {"total_tokens": tot},
                "last_token_usage": {"input_tokens": inp, "cached_input_tokens": 0, "output_tokens": 100}}}})
            rollout.write_text("\n".join([
                json.dumps({"payload": {"model": "gpt-6-astra"}}),
                ev(300_100, 300_000, 828_000),
            ]) + "\n")
            state = {}
            self.assertEqual(M.ctx_codex(str(codex_task), str(home), state=state, final=False), (300_000, 300_000, 828_000))
            offset_after_first = state["offset"]
            self.assertGreater(offset_after_first, 0)
            # Append a second event (smaller now than peak) plus an incomplete trailing line.
            with open(rollout, "a") as f:
                f.write(ev(520_200, 220_000, 828_000) + "\n{\"payload\":")
            self.assertEqual(M.ctx_codex(str(codex_task), str(home), state=state, final=False), (220_000, 300_000, 828_000))
            self.assertGreater(state["offset"], offset_after_first)
            self.assertEqual(M.ctx_codex(str(codex_task), str(home)), (220_000, 300_000, 828_000))
            u_codex = M.usage_codex(str(codex_task), str(home), PRICES, "subscription")
            self.assertEqual((u_codex["ctx_peak"], u_codex["ctx_window"]), (300_000, 828_000))

            # Claude: assistant lines (input + cache_read + cache_creation) plus result with contextWindow.
            claude_task = pathlib.Path(d, "claude-task")
            claude_task.mkdir()
            (claude_task / "stream.jsonl").write_text("\n".join([
                json.dumps({"type": "system", "subtype": "init", "model": "claude-sonnet-4-6[1m]"}),
                json.dumps({"type": "assistant", "message": {"model": "claude-sonnet-4-6[1m]", "usage": {
                    "input_tokens": 10_000, "cache_read_input_tokens": 200_000, "cache_creation_input_tokens": 50_000}}}),
                json.dumps({"type": "assistant", "message": {"usage": {
                    "input_tokens": 5_000, "cache_read_input_tokens": 150_000, "cache_creation_input_tokens": 0}}}),
            ]) + "\n")
            # Before result line arrives, [1m] model suffix gives 1_000_000 window.
            self.assertEqual(M.ctx_claude(str(claude_task)), (155_000, 260_000, 1_000_000))
            with open(claude_task / "stream.jsonl", "a") as f:
                f.write(json.dumps({
                    "type": "result", "result": "OK",
                    "modelUsage": {"claude-sonnet-4-6[1m]": {
                        "inputTokens": 15_000, "outputTokens": 500, "cacheReadInputTokens": 350_000,
                        "cacheCreationInputTokens": 50_000, "contextWindow": 1_048_576,
                    }},
                }) + "\n")
            self.assertEqual(M.ctx_claude(str(claude_task)), (155_000, 260_000, 1_048_576))
            u_claude = M.usage_claude(str(claude_task), PRICES, "metered", datetime.datetime(2026, 11, 5, 12, tzinfo=datetime.timezone.utc))
            self.assertEqual((u_claude["ctx_peak"], u_claude["ctx_window"]), (260_000, 1_048_576))

            # agy: step_updates carrying usage (input_tokens + cache_read_tokens), window unknown.
            agy_task = pathlib.Path(d, "agy-task")
            agy_task.mkdir()
            (agy_task / "stream.jsonl").write_text("\n".join([
                json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "usage": {"input_tokens": 40_000, "cache_read_tokens": 250_000}}}),
                json.dumps({"event": "step_update", "step_update": {"step_type": "tool"}}),
                json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "usage": {"input_tokens": 20_000, "cache_read_tokens": 180_000}}}),
                json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "OK", "usage": {"input_tokens": 60_000, "output_tokens": 1_000, "cache_read_tokens": 430_000}}}),
            ]) + "\n")
            self.assertEqual(M.ctx_agy(str(agy_task)), (200_000, 290_000, None))
            u_agy = M.usage_agy(str(agy_task), PRICES, "subscription", "gemini-x")
            self.assertEqual(u_agy["ctx_peak"], 290_000)
            self.assertNotIn("ctx_window", u_agy)
            # Worker contextWindow overrides window for any type.
            self.assertEqual(M.task_ctx(str(agy_task), "agy", {"contextWindow": 500_000}), (200_000, 290_000, 500_000))
            self.assertIn("ctx", M.RUN_KEEP)

    def test_live_ctx_file_and_context_window_override_in_run(self):
        with tempfile.TemporaryDirectory() as d:
            gate = pathlib.Path(d, "go")
            fake = pathlib.Path(d, "fake-claude")
            fake.write_text(
                "#!/bin/sh\ncat >/dev/null\n"
                "echo '{\"type\":\"assistant\",\"message\":{\"usage\":{\"input_tokens\":50000,\"cache_read_input_tokens\":240000,\"cache_creation_input_tokens\":0}}}'\n"
                f"i=0; while [ ! -f '{gate}' ] && [ $i -lt 100 ]; do sleep 0.05; i=$((i+1)); done\n"
                "echo '{\"type\":\"assistant\",\"message\":{\"usage\":{\"input_tokens\":10000,\"cache_read_input_tokens\":140000,\"cache_creation_input_tokens\":0}}}'\n"
                "echo '{\"type\":\"result\",\"result\":\"DONE\",\"modelUsage\":{\"deepseek-flash\":"
                "{\"inputTokens\":60000,\"outputTokens\":1000,\"cacheReadInputTokens\":380000}}}'\n"
            )
            fake.chmod(0o755)
            task = pathlib.Path(d, "run/a")
            task.mkdir(parents=True)
            (task / "prompt.md").write_text("# t\n")
            cfg = {"runsDir": d, "workers": {"ds": {"type": "claude", "command": str(fake), "billing": "metered", "contextWindow": 1_000_000}}}
            rc = []
            with unittest.mock.patch.object(M, "CTX_POLL_S", 0.05):
                t = threading.Thread(target=lambda: rc.append(M.run(cfg, "ds", str(task), d)))
                t.start()
                live_ctx = None
                for _ in range(100):
                    if (task / "ctx").exists():
                        live_ctx = json.loads((task / "ctx").read_text())
                        break
                    time.sleep(0.05)
                gate.write_text("go\n")
                t.join(timeout=20)
            self.assertEqual(rc, [0])
            self.assertEqual(live_ctx, {"now": 290_000, "peak": 290_000, "window": 1_000_000})
            ctx = json.loads((task / "ctx").read_text())
            self.assertEqual(ctx, {"now": 150_000, "peak": 290_000, "window": 1_000_000})
            u = json.loads((task / "usage").read_text())
            self.assertEqual((u["ctx_peak"], u["ctx_window"]), (290_000, 1_000_000))


class Run(unittest.TestCase):
    def test_recomputing_usage_keeps_provider_and_billing_from_launch(self):
        with tempfile.TemporaryDirectory() as d:
            task = make_task(pathlib.Path(d))
            fake = fake_cli(pathlib.Path(d), "fake-claude", 'echo \'{"type":"result","result":"DONE"}\'\n')
            worker = {"type": "claude", "command": fake, "balanceProvider": "opencode-go",
                      "balanceKeyFile": str(pathlib.Path(d, "go.key"))}
            cfg = {"runsDir": d, "workers": {"go": worker}}
            with unittest.mock.patch.object(M, "fetch_opencode_go_usage", return_value=None):
                self.assertEqual(M.run(cfg, "go", str(task), d), 0)
            worker.update(balanceProvider="deepseek", billing="metered")
            usage = M.write_usage(str(task), cfg)
            self.assertEqual((usage["balance_provider"], usage["billing"]), ("opencode-go", "subscription"))

    def test_claude_worker_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            fake = pathlib.Path(d, "fake-claude")
            fake.write_text("#!/bin/sh\ncat >/dev/null\n"
                            "echo '{\"type\":\"assistant\",\"message\":{\"content\":[{\"type\":\"text\",\"text\":\"working\"}]}}'\n"
                            "echo '{\"type\":\"result\",\"result\":\"DONE\",\"modelUsage\":{\"deepseek-flash\":"
                            "{\"inputTokens\":1000000,\"outputTokens\":1000000,\"cacheReadInputTokens\":0}}}'\n")
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            task = pathlib.Path(d, "run/A")
            task.mkdir(parents=True)
            (task / "prompt.md").write_text("# t\nsay DONE\n")
            cfg = {"runsDir": d, "workers": {"ds": {"type": "claude", "command": str(fake), "billing": "metered"}}}
            self.assertEqual(M.run(cfg, "ds", str(task), d), 0)
            self.assertEqual((task / "status").read_text().strip(), "done")
            self.assertEqual((task / "result.md").read_text(), "DONE")
            meta = M.read_meta(str(task))
            self.assertEqual((meta["worker"], meta["type"], meta["exit"]), ("ds", "claude", "0"))
            u = json.loads((task / "usage").read_text())
            self.assertEqual((u["input"], u["output"], u["billing"]), (1000000, 1000000, "metered"))
            self.assertIn(u["usd"], (0.75, 1.5))  # off-peak or peak, by when the test runs

    def test_compact_stream_drops_thinking_ticks_and_preserves_other_lines(self):
        with tempfile.TemporaryDirectory() as d:
            stream = pathlib.Path(d, "stream.jsonl")
            init_line = b'{"type":"system","subtype":"init","model":"claude-sonnet-4-6"}\n'
            tick1 = b'{"type":"system","subtype":"thinking_tokens","thinking_tokens":10}\n'
            assistant_line = b'{"type":"assistant","message":{"content":[{"type":"text","text":"thinking_tokens note"}]}}\n'
            tick2 = b'{"type":"system","subtype":"thinking_tokens","thinking_tokens":42}\r\n'
            user_line = b'{"type":"user","message":{"content":[{"type":"tool_result","content":"ok"}]}}\n'
            bad_line = b'not json thinking_tokens \xff\xfe\n'
            result_line = b'{"type":"result","result":"DONE","thinking_tokens":42}\n'
            original = init_line + tick1 + assistant_line + tick2 + user_line + bad_line + result_line
            expected = init_line + assistant_line + user_line + bad_line + result_line
            stream.write_bytes(original)
            os.utime(stream, ns=(1_000_000_000_000, 2_000_000_000_000))

            saved = M.compact_stream(str(stream))
            # Dropping progress lines is not a new write: the quota reader orders streams by mtime.
            self.assertEqual(stream.stat().st_mtime_ns, 2_000_000_000_000)
            self.assertEqual(saved, len(original) - len(expected))
            self.assertEqual(saved, len(original) - stream.stat().st_size)
            self.assertEqual(stream.read_bytes(), expected)
            self.assertEqual(list(pathlib.Path(d).iterdir()), [stream])
            # Re-running on an already clean file is a no-op.
            self.assertEqual(M.compact_stream(str(stream)), 0)
            self.assertEqual(M.compact_stream(os.path.join(d, "missing.jsonl")), 0)

            # An OSError while writing leaves the original intact and removes no temp files behind.
            ro_dir = pathlib.Path(d, "ro")
            ro_dir.mkdir()
            ro_stream = ro_dir / "stream.jsonl"
            ro_stream.write_bytes(original)
            if os.geteuid() != 0:
                ro_dir.chmod(0o555)
                try:
                    self.assertEqual(M.compact_stream(str(ro_stream)), 0)
                    self.assertEqual(ro_stream.read_bytes(), original)
                    self.assertEqual(list(ro_dir.iterdir()), [ro_stream])
                finally:
                    ro_dir.chmod(0o755)

    def test_claude_worker_compacts_thinking_tokens_after_exit(self):
        with tempfile.TemporaryDirectory() as d:
            fake = pathlib.Path(d, "fake-claude")
            fake.write_text(
                "#!/bin/sh\ncat >/dev/null\n"
                "echo '{\"type\":\"system\",\"subtype\":\"init\",\"model\":\"deepseek-flash\"}'\n"
                "echo '{\"type\":\"system\",\"subtype\":\"thinking_tokens\",\"thinking_tokens\":10}'\n"
                "echo '{\"type\":\"system\",\"subtype\":\"thinking_tokens\",\"thinking_tokens\":25}'\n"
                "echo '{\"type\":\"assistant\",\"message\":{\"content\":[{\"type\":\"text\",\"text\":\"working\"}]}}'\n"
                "echo '{\"type\":\"system\",\"subtype\":\"thinking_tokens\",\"thinking_tokens\":99}'\n"
                "echo '{\"type\":\"result\",\"result\":\"DONE\",\"modelUsage\":{\"deepseek-flash\":"
                "{\"inputTokens\":1000000,\"outputTokens\":1000000,\"cacheReadInputTokens\":0}}}'\n"
            )
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            task = pathlib.Path(d, "run/A")
            task.mkdir(parents=True)
            (task / "prompt.md").write_text("# t\nsay DONE\n")
            cfg = {"runsDir": d, "workers": {"ds": {"type": "claude", "command": str(fake), "billing": "metered"}}}
            self.assertEqual(M.run(cfg, "ds", str(task), d), 0)
            self.assertEqual((task / "status").read_text().strip(), "done")
            self.assertEqual((task / "result.md").read_text(), "DONE")
            u = json.loads((task / "usage").read_text())
            self.assertEqual((u["input"], u["output"], u["billing"]), (1000000, 1000000, "metered"))
            self.assertIn(u["usd"], (0.75, 1.5))
            lines = (task / "stream.jsonl").read_text().splitlines()
            parsed = [json.loads(line) for line in lines]
            self.assertFalse(any(o.get("type") == "system" and o.get("subtype") == "thinking_tokens" for o in parsed))
            self.assertEqual([o.get("type") for o in parsed], ["system", "assistant", "result"])
            self.assertEqual(parsed[0].get("subtype"), "init")


    def test_agy_worker_gets_the_prompt_as_an_argument_and_its_usage_is_read(self):
        with tempfile.TemporaryDirectory() as d:
            fake = pathlib.Path(d, "fake-agy")
            # agy reads no stdin; it echoes back its last argument, which must be the prompt.
            fake.write_text("#!/bin/sh\nfor a; do last=$a; done\nprintf '%s' \"$*\" > " + d + "/argv\n"
                            "echo '{\"event\":\"step_update\",\"step_update\":{\"step_index\":1,\"step_type\":\"agent_response\",\"text_delta\":\"working\"}}'\n"
                            "echo '{\"event\":\"result\",\"result\":{\"status\":\"SUCCESS\",\"response\":\"DONE\",\"usage\":"
                            "{\"input_tokens\":100,\"output_tokens\":20,\"thinking_tokens\":5,\"cache_read_tokens\":900}}}'\n")
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            task = pathlib.Path(d, "run/A")
            task.mkdir(parents=True)
            (task / "prompt.md").write_text("# t\n-say DONE\n")
            cfg = {"runsDir": d, "workers": {"g": {"type": "agy", "command": str(fake), "args": ["--model", "gemini-old", "--model", "gemini-x"]}}}
            self.assertEqual(M.run(cfg, "g", str(task), d), 0)
            argv = pathlib.Path(d, "argv").read_text()
            self.assertIn("--dangerously-skip-permissions --model gemini-old --model gemini-x --print=# t\n-say DONE", argv)
            self.assertEqual((task / "result.md").read_text(), "DONE")
            meta = M.read_meta(str(task))
            self.assertEqual((meta["type"], meta["model"], (task / "status").read_text().strip()), ("agy", "gemini-x", "done"))
            u = json.loads((task / "usage").read_text())
            self.assertEqual((u["model"], u["input"], u["cached"], u["output"], u["reasoning"], u["usd"], u["billing"]),
                             ("gemini-x", 1000, 900, 20, 5, None, "subscription"))

    def test_changes_diff_holds_commits_edits_and_new_files(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            repo = pathlib.Path(d, "repo")
            repo.mkdir()
            g = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                                          check=True, capture_output=True)
            g("init", "-q")
            (repo / "kept.txt").write_text("one\n")
            (repo / "edited.txt").write_text("old\n")
            g("add", ".")
            g("commit", "-qm", "base")
            fake = pathlib.Path(d, "fake-claude")
            fake.write_text("#!/bin/sh\ncat >/dev/null\n"
                            "echo two >> kept.txt && git -c user.name=t -c user.email=t@t commit -qam work\n"
                            "echo new > edited.txt\necho hi > added.txt\n"
                            "echo '{\"type\":\"result\",\"result\":\"Status: DONE\"}'\n")
            fake.chmod(0o755)
            task = pathlib.Path(d, "run/A")
            task.mkdir(parents=True)
            (task / "prompt.md").write_text("# t\n")
            cfg = {"runsDir": d, "workers": {"w": {"type": "claude", "command": str(fake)}}}
            self.assertEqual(M.run(cfg, "w", str(task), str(repo)), 0)
            diff = (task / "changes.diff").read_text()
            for needle in ("+two", "-old", "+new", "+hi", "added.txt"):
                self.assertIn(needle, diff)
            meta = M.read_meta(str(task))
            self.assertEqual(len(meta["base"]), 40)
            self.assertEqual(meta["changes"], "3 files +3 -1")
            self.assertEqual(len(meta["commits"].split()), 1)  # the worker's own commit
            self.assertEqual(meta["changes_sha256"], __import__("hashlib").sha256((task / "changes.diff").read_bytes()).hexdigest())
            self.assertEqual(subprocess.run(["git", "-C", str(repo), "diff", "--cached", "--name-only"],
                                            capture_output=True, text=True).stdout, "")  # index untouched

    @staticmethod
    def git_repo(d, files):
        import subprocess
        repo = pathlib.Path(d, "repo")
        repo.mkdir()
        g = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                                      check=True, capture_output=True)
        g("init", "-q")
        for name, text in files.items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(text)
        g("add", ".")
        g("commit", "-qm", "base")
        return repo

    def run_script(self, d, repo, script, cwd=None, check=None):
        fake = pathlib.Path(d, "fake-claude")
        fake.write_text("#!/bin/sh\ncat >/dev/null\n" + script + "\necho '{\"type\":\"result\",\"result\":\"Status: DONE\"}'\n")
        fake.chmod(0o755)
        task = pathlib.Path(d, "run/a")
        task.mkdir(parents=True)
        (task / "prompt.md").write_text("# t\n")
        cfg = {"runsDir": d, "workers": {"w": {"type": "claude", "command": str(fake)}}}
        rc = M.run(cfg, "w", str(task), str(cwd or repo), check=check)
        return rc, task

    def test_changes_diff_leaves_out_what_was_already_uncommitted(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.git_repo(d, {"a.txt": "a\n", "b.txt": "b\n"})
            (repo / "a.txt").write_text("users own edit\n")
            (repo / "old-untracked.txt").write_text("was here\n")
            rc, task = self.run_script(d, repo, "echo worker >> b.txt")
            self.assertEqual(rc, 0)
            diff = (task / "changes.diff").read_text()
            self.assertIn("+worker", diff)
            self.assertNotIn("users own edit", diff)
            self.assertNotIn("old-untracked", diff)
            self.assertEqual(M.read_meta(str(task))["changes"], "1 files +1 -0")

    def test_changes_diff_from_a_subdirectory_covers_the_whole_repo(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            repo = self.git_repo(d, {"sub/q.sql": "-- old comment\nselect 1;\n"})
            tree = pathlib.Path(d, "tree")
            subprocess.run(["git", "-C", repo, "worktree", "add", "--detach", tree], check=True, capture_output=True)
            rc, task = self.run_script(d, repo, "printf 'select 1;\\n' > q.sql\necho top > ../top.txt\n"
                                       "echo s > 'sp ace.txt'\necho '++ x' > -dash", cwd=tree / "sub")
            self.assertEqual(rc, 0)
            diff = (task / "changes.diff").read_text()
            for path in ("a/sub/q.sql", "b/top.txt", "b/sub/sp ace.txt", "b/sub/-dash"):
                self.assertIn(path, diff)
            meta = M.read_meta(str(task))
            self.assertEqual(meta["main_repo"], str(repo.resolve()))
            self.assertEqual(meta["changes"], "4 files +3 -1")  # `-- old` and `++ x` are lines too

    def test_check_runs_after_the_worker_and_its_exit_code_decides(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.git_repo(d, {"a.txt": "a\n"})
            rc, task = self.run_script(d, repo, "echo made > marker.txt", check="echo checking; test -f marker.txt")
            self.assertEqual((rc, M.read_meta(str(task))["check"]), (0, "pass"))
            self.assertIsNotNone(M.parse_check_timing(M.read_meta(task)["check_timing"]))
            self.assertEqual(M.read_meta(str(task))["check_cmd"], "echo checking; test -f marker.txt")
            self.assertIn("checking", (task / "check.txt").read_text())
        with tempfile.TemporaryDirectory() as d:
            repo = self.git_repo(d, {"a.txt": "a\n"})
            rc, task = self.run_script(d, repo, "true", check="echo 'Error: 2 tests failed'; exit 3")
            self.assertEqual(rc, 3)
            self.assertEqual(M.read_meta(str(task))["check"], "fail (exit 3)")
            self.assertEqual(M.read_meta(str(task))["check_cmd"], "echo 'Error: 2 tests failed'; exit 3")
            status = (task / "status").read_text()
            self.assertTrue(status.startswith("failed: done check failed (exit 3)"), status)
            self.assertIn("2 tests failed", status)
        with tempfile.TemporaryDirectory() as d:
            repo = self.git_repo(d, {"a.txt": "a\n"})
            rc, task = self.run_script(d, repo, "true")
            self.assertEqual(rc, 0)
            self.assertNotIn("check_cmd", M.read_meta(str(task)))

    def test_check_timing_requires_two_finite_nonnegative_numbers(self):
        for value in (None, "", "bad", "null", "[]", "{}", '{"run_ms":1}', '{"wait_ms":0}'):
            with self.subTest(value=value):
                self.assertIsNone(M.parse_check_timing(value))
        for key in ("wait_ms", "run_ms"):
            for value in (-1, True, "1", [], None, float("inf"), float("nan")):
                with self.subTest(key=key, value=value):
                    pair = {"wait_ms": 0, "run_ms": 1.5}
                    pair[key] = value
                    self.assertIsNone(M.parse_check_timing(json.dumps(pair)))
        self.assertEqual(M.parse_check_timing('{"wait_ms":0,"run_ms":1.5}'), (0, 1.5))

    def test_failed_check_separates_lock_contention_from_execution(self):
        with tempfile.TemporaryDirectory() as d, open(pathlib.Path(d, ".check.lock"), "a") as held, \
                unittest.mock.patch.object(M, "time", wraps=time) as clock:
            M.fcntl.flock(held, M.fcntl.LOCK_EX)
            M.append_meta(d, check_timing='{"wait_ms":1,"run_ms":2}')

            def release_lock(delay):
                self.assertEqual(M.read_meta(d)["check_timing"], "")
                M.fcntl.flock(held, M.fcntl.LOCK_UN)
                clock.monotonic.side_effect = [12, 15]

            clock.monotonic.return_value = 0
            clock.sleep.side_effect = release_lock
            rc = M.run_check(d, d, "exit 3", os.environ, d, emit=False, deadline_at=time.time() + 60)
            self.assertEqual(rc, 3)
            meta = M.read_meta(d)
            self.assertEqual(meta["check"], "fail (exit 3)")
            self.assertEqual(meta["check_timing"], '{"wait_ms":12000,"run_ms":3000}')

    def test_interrupted_check_invalidates_previous_timing(self):
        with tempfile.TemporaryDirectory() as d:
            M.append_meta(d, check_timing='{"wait_ms":1,"run_ms":2}')
            rc = M.run_check(d, d, "kill -TERM $$", os.environ, d, emit=False)
            self.assertEqual(rc, -M.signal.SIGTERM)
            self.assertEqual(M.read_meta(d)["check_timing"], "")

    def test_tests_touched_names_test_files_and_what_the_check_runs(self):
        names = ["src/app.ts", "tests/runtime/a.test.mjs", "pkg/x_test.go", "Makefile", "scripts/check.sh",
                 "Package/Tests/FooTests/FooTests.swift", "docs/testing.md", "src/latest.ts"]
        self.assertEqual(M.tests_touched(names, "make verify && ./scripts/check.sh"),
                         ["tests/runtime/a.test.mjs", "pkg/x_test.go", "Makefile", "scripts/check.sh",
                          "Package/Tests/FooTests/FooTests.swift"])
        with tempfile.TemporaryDirectory() as d:
            repo = self.git_repo(d, {"src/a.py": "x = 1\n", "tests/test_a.py": "assert True\n"})
            rc, task = self.run_script(d, repo, "echo 'x = 2' > src/a.py\necho '' > tests/test_a.py", check="true")
            self.assertEqual(M.read_meta(str(task))["tests_touched"], "tests/test_a.py")

    def test_edits_hidden_by_assume_unchanged_still_count(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            repo = self.git_repo(d, {"a.txt": "a\n"})
            subprocess.run(["git", "-C", str(repo), "update-index", "--assume-unchanged", "a.txt"], check=True)
            rc, task = self.run_script(d, repo, "echo changed > a.txt")
            self.assertIn("+changed", (task / "changes.diff").read_text())

    def test_dirty_submodule_is_named_as_missing(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            child = self.git_repo(d, {"c.txt": "c\n"})
            child = child.rename(pathlib.Path(d, "child-src"))
            repo = self.git_repo(d, {"a.txt": "a\n"})
            g = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "protocol.file.allow=always", "-c", "user.name=t",
                                           "-c", "user.email=t@t", *a], check=True, capture_output=True)
            g("submodule", "add", "-q", str(child), "child")
            g("commit", "-qm", "add child")
            rc, task = self.run_script(d, repo, "echo edit >> child/c.txt")
            meta = M.read_meta(str(task))
            self.assertEqual(meta["changes_missing"], "uncommitted edits inside submodules child")

    def test_a_failing_git_diff_marks_changes_unavailable(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.git_repo(d, {"a.txt": "a\n"})
            real = subprocess_popen = __import__("subprocess").Popen
            def popen(cmd, *a, **k):  # the streamed diff fails; everything else runs
                if cmd[:1] == ["git"] and "--no-textconv" in cmd:
                    cmd = ["sh", "-c", "echo partial; exit 2"]
                return real(cmd, *a, **k)
            with unittest.mock.patch.object(M.subprocess, "Popen", side_effect=popen):
                rc, task = self.run_script(d, repo, "echo x >> a.txt")
            self.assertEqual(M.read_meta(str(task))["changes"], "unavailable: git diff failed")
            self.assertFalse((task / "changes.diff").exists())

    def test_tests_touched_keeps_hidden_names_and_reads_absolute_paths(self):
        self.assertEqual(M.tests_touched([".check.sh", "x/run.sh"], "./.check.sh && /r/x/run.sh", "/r"), [".check.sh", "x/run.sh"])

    def test_sigterm_during_the_check_stops_its_children_and_keeps_usage(self):
        import fcntl, signal, subprocess, time as t
        with tempfile.TemporaryDirectory() as d:
            repo = self.git_repo(d, {"a.txt": "a\n"})
            fake = pathlib.Path(d, "fake-claude")
            fake.write_text("#!/bin/sh\ncat >/dev/null\necho '{\"type\":\"result\",\"result\":\"worker done\",\"modelUsage\":{}}'\n")
            fake.chmod(0o755)
            cfg = pathlib.Path(d, "config.json")
            cfg.write_text(json.dumps({"runsDir": d, "workers": {"w": {"type": "claude", "command": str(fake)}}}))
            task = pathlib.Path(d, "run/a")
            task.mkdir(parents=True)
            (task / "prompt.md").write_text("# t\n")
            pidfile = pathlib.Path(d, "child.pid")
            p = subprocess.Popen([sys.executable, str(ROOT / "skills/muster/muster.py"), "run", "w", str(task), str(repo),
                                  "--check", f"sleep 60 & echo $! > {pidfile}; wait"], env=dict(os.environ, MUSTER_CONFIG=str(cfg)),
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(100):
                if pidfile.exists() and pidfile.read_text().strip():
                    break
                t.sleep(0.1)
            self.assertTrue((task / "result.md").exists() and (task / "usage").exists())  # written before the check
            os.kill(int(M.read_meta(str(task))["pid"]), signal.SIGTERM)
            self.assertEqual(p.wait(timeout=30), 128 + signal.SIGTERM)
            self.assertEqual(M.read_meta(task)["check_timing"], "")
            child = int(pidfile.read_text())
            t.sleep(0.3)
            with self.assertRaises(ProcessLookupError):
                os.kill(child, 0)

    def test_meta_names_tasks_that_shared_the_repo(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.git_repo(d, {"a.txt": "a\n"})
            other_repo = pathlib.Path(d, "elsewhere")
            other_repo.mkdir()
            for name, meta in (("writer", f"repo={os.path.realpath(repo)}\nstarted=2000-01-01 00:00:00\n"),  # still running
                               ("old", f"repo={os.path.realpath(repo)}\nstarted=2000-01-01 00:00:00\nfinished=2000-01-01 01:00:00\n"),
                               ("apart", f"cwd={other_repo}\nstarted=2000-01-01 00:00:00\n"),
                               ("legacy", f"cwd={os.path.realpath(repo)}/sub\nstarted=2000-01-01 00:00:00\n")):
                t = pathlib.Path(d, "run", name)
                t.mkdir(parents=True)
                (t / "meta").write_text(meta)
            rc, task = self.run_script(d, repo, "true")
            self.assertEqual(rc, 0)
            self.assertEqual(M.read_meta(str(task))["shared_with"], "run/legacy,run/writer")

    def test_checks_run_one_at_a_time(self):
        import fcntl, subprocess
        with tempfile.TemporaryDirectory() as d:
            repo = self.git_repo(d, {"a.txt": "a\n"})
            fake = pathlib.Path(d, "fake-claude")
            fake.write_text("#!/bin/sh\ncat >/dev/null\necho '{\"type\":\"result\",\"result\":\"ok\"}'\n")
            fake.chmod(0o755)
            cfg = pathlib.Path(d, "config.json")
            cfg.write_text(json.dumps({"runsDir": d, "workers": {"w": {"type": "claude", "command": str(fake)}}}))
            task = pathlib.Path(d, "run/a")
            task.mkdir(parents=True)
            (task / "prompt.md").write_text("# t\n")
            with open(pathlib.Path(d, ".check.lock"), "a") as held:
                fcntl.flock(held, fcntl.LOCK_EX)  # another task's check is running
                p = subprocess.Popen([sys.executable, str(ROOT / "skills/muster/muster.py"), "run", "w", str(task), str(repo),
                                      "--check", "true"], env=dict(os.environ, MUSTER_CONFIG=str(cfg)),
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                with self.assertRaises(subprocess.TimeoutExpired):
                    p.wait(timeout=3)  # waits for the lock
            self.assertEqual(p.wait(timeout=30), 0)
            self.assertEqual(M.read_meta(str(task))["check"], "pass")

    def test_changes_diff_is_cut_at_the_cap(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.git_repo(d, {"a.txt": "a\n"})
            with unittest.mock.patch.object(M, "CHANGES_MAX", 2000):
                rc, task = self.run_script(d, repo, "seq 1 2000 > big.txt")
            self.assertEqual(rc, 0)
            diff = (task / "changes.diff").read_text()
            self.assertLess(len(diff), 2300)
            self.assertIn("cut at", diff)
            meta = M.read_meta(str(task))
            self.assertTrue(meta["changes"].endswith("(cut)"), meta["changes"])
            self.assertEqual(meta["changes_sha256"], __import__("hashlib").sha256((task / "changes.diff").read_bytes()).hexdigest())

    def test_a_failing_snapshot_does_not_stop_the_task(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.git_repo(d, {"a.txt": "a\n"})
            with unittest.mock.patch.object(M, "snapshot", side_effect=FileNotFoundError("index vanished")):
                rc, task = self.run_script(d, repo, "true")
            self.assertEqual(rc, 0)
            self.assertEqual((task / "status").read_text().strip(), "done")
            self.assertIn("unavailable: index vanished", M.read_meta(str(task))["changes"])

    def test_no_changes_diff_outside_a_repo(self):
        with tempfile.TemporaryDirectory() as d:
            fake = pathlib.Path(d, "fake-claude")
            fake.write_text("#!/bin/sh\ncat >/dev/null\necho '{\"type\":\"result\",\"result\":\"ok\"}'\n")
            fake.chmod(0o755)
            task = pathlib.Path(d, "run/A")
            task.mkdir(parents=True)
            (task / "prompt.md").write_text("# t\n")
            plain = pathlib.Path(d, "plain")
            plain.mkdir()
            cfg = {"runsDir": d, "workers": {"w": {"type": "claude", "command": str(fake)}}}
            with unittest.mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": d}):
                self.assertEqual(M.run(cfg, "w", str(task), str(plain)), 0)
            self.assertFalse((task / "changes.diff").exists())
            meta = M.read_meta(str(task))
            self.assertNotIn("base", meta)
            self.assertEqual(meta["changes"], "unavailable: cwd is not in a git repo")

    def test_model_and_effort_come_from_the_worker_log(self):
        with tempfile.TemporaryDirectory() as d:
            task = pathlib.Path(d, "a")
            task.mkdir()
            (task / "log.txt").write_text("OpenAI Codex v0.169.0\n--------\nmodel: gpt-6-astra\nreasoning effort: high\n--------\n")
            M.record_model(str(task), "codex")
            meta = M.read_meta(str(task))
            self.assertEqual((meta["model"], meta["effort"]), ("gpt-6-astra", "high"))
            other = pathlib.Path(d, "b")
            other.mkdir()
            (other / "stream.jsonl").write_text('{"type":"system","subtype":"hook_started"}\n'
                                                '{"type":"system","subtype":"init","model":"deepseek-flash[1m]"}\n')
            M.record_model(str(other), "claude")
            self.assertEqual(M.read_meta(str(other))["model"], "deepseek-flash[1m]")

    def test_record_model_skips_noise_before_the_banner_and_ignores_headerless_logs(self):
        with tempfile.TemporaryDirectory() as d:
            noisy = pathlib.Path(d, "a")
            noisy.mkdir()
            (noisy / "log.txt").write_text("ERROR rmcp transport failed\n" * 400
                                           + "OpenAI Codex v0.169.0\n--------\nmodel: gpt-6-astra\nreasoning effort: high\n--------\n")
            M.record_model(str(noisy), "codex")
            meta = M.read_meta(str(noisy))
            self.assertEqual((meta["model"], meta["effort"]), ("gpt-6-astra", "high"))
            bare = pathlib.Path(d, "b")
            bare.mkdir()
            (bare / "log.txt").write_text("user prompt\nmodel: foo\nreasoning effort: low\n")
            M.record_model(str(bare), "codex")
            self.assertNotIn("model", M.read_meta(str(bare)))

    def test_sigterm_still_records_a_final_status(self):
        import signal, subprocess, time
        with tempfile.TemporaryDirectory() as d:
            slow = pathlib.Path(d, "slow")
            slow.write_text("#!/bin/sh\nsleep 30\n")
            slow.chmod(0o755)
            cfg_path = pathlib.Path(d, "config.json")
            cfg_path.write_text(json.dumps({"runsDir": d, "workers": {"s": {"type": "claude", "command": str(slow)}}}))
            task = pathlib.Path(d, "run/A")
            task.mkdir(parents=True)
            (task / "prompt.md").write_text("# t\n")
            env = dict(os.environ, MUSTER_CONFIG=str(cfg_path))
            p = subprocess.Popen([sys.executable, str(ROOT / "skills/muster/muster.py"), "run", "s", str(task), d], env=env)
            for _ in range(50):
                if (task / "status").exists() and (task / "status").read_text().strip() == "running":
                    break
                time.sleep(0.1)
            time.sleep(0.3)
            os.kill(int(M.read_meta(str(task))["pid"]), signal.SIGTERM)
            self.assertEqual(p.wait(timeout=20), 128 + signal.SIGTERM)
            self.assertEqual((task / "status").read_text().strip(), "failed: interrupted (SIGTERM)")
            self.assertIn("finished=", (task / "meta").read_text())
            self.assertEqual(M.read_meta(str(task))["failure"], "interrupted")


class Guards(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.task = pathlib.Path(self.d, "run/A")
        self.task.mkdir(parents=True)
        (self.task / "prompt.md").write_text("# t\n")
        self.repo = pathlib.Path(self.d, "work-repo")
        self.other = pathlib.Path(self.d, "other")
        self.repo.mkdir()
        self.other.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def cfg(self, **extra):
        return {"runsDir": self.d, "workers": {"w": {"type": "claude", "command": sys.executable}}, **extra}

    def test_only_refuses_outside_its_repos(self):
        cfg = self.cfg(only={"w": [str(pathlib.Path(self.d, "work-*"))]})
        self.assertEqual(M.run(cfg, "w", str(self.task), str(self.other)), 3)
        self.assertTrue((self.task / "status").read_text().startswith("failed: refused"))
        self.assertTrue(M.allowed_here(cfg, "w", str(self.repo)))
        self.assertTrue(M.allowed_here(cfg, "w", str(self.repo / "sub")))

    def test_run_refuses_task_outside_runs_dir(self):
        import subprocess
        cfg = self.cfg()
        with tempfile.TemporaryDirectory() as elsewhere:
            outside = pathlib.Path(elsewhere, "20260101-1200-slug", "task-a")
            direct = pathlib.Path(self.d, "task-direct")
            deep = pathlib.Path(self.d, "20260101-1200-slug", "extra", "task-deep")
            for bad in (outside, direct, deep):
                bad.mkdir(parents=True)
                (bad / "prompt.md").write_text("# t\n")
                expected = (f"muster: task dir {bad} is not under runsDir {self.d} (from {M.CONFIG}); "
                            f"create it as {self.d}/<YYYYMMDD-HHMM>-<slug>/<task-id>/")
                with self.assertRaises(SystemExit) as cm:
                    M.run(cfg, "w", str(bad), str(self.repo))
                self.assertEqual(str(cm.exception), expected)
                self.assertEqual([p.name for p in bad.iterdir()], ["prompt.md"])
            cfg_path = pathlib.Path(self.d, "custom-config.json")
            cfg_path.write_text(json.dumps(cfg))
            proc = subprocess.run(
                [sys.executable, str(ROOT / "skills/muster/muster.py"), "run", "w", str(outside), str(self.repo)],
                env=dict(os.environ, MUSTER_CONFIG=str(cfg_path)),
                capture_output=True, text=True,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(
                proc.stderr.strip(),
                f"muster: task dir {outside} is not under runsDir {self.d} (from {cfg_path}); "
                f"create it as {self.d}/<YYYYMMDD-HHMM>-<slug>/<task-id>/",
            )
            self.assertEqual([p.name for p in outside.iterdir()], ["prompt.md"])

    def test_run_accepts_symlinked_runs_dir(self):
        ok = fake_cli(self.d, "ok", "cat >/dev/null\n")
        real_runs = pathlib.Path(self.d, "real-runs")
        real_runs.mkdir()
        link_runs = pathlib.Path(self.d, "runs-link")
        link_runs.symlink_to(real_runs)
        task_real = real_runs / "20260101-1200-slug" / "task-a"
        task_real.mkdir(parents=True)
        (task_real / "prompt.md").write_text("# t\n")
        cfg_link = {"runsDir": str(link_runs), "workers": {"w": {"type": "claude", "command": ok}}}
        self.assertEqual(M.run(cfg_link, "w", str(task_real), str(self.repo)), 0)
        self.assertEqual((task_real / "status").read_text().strip(), "done")
        task_via_link = link_runs / "20260101-1200-slug" / "task-b"
        task_via_link.mkdir(parents=True)
        (task_via_link / "prompt.md").write_text("# t\n")
        cfg_real = {"runsDir": str(real_runs), "workers": {"w": {"type": "claude", "command": ok}}}
        self.assertEqual(M.run(cfg_real, "w", str(task_via_link), str(self.repo)), 0)
        self.assertEqual((task_via_link / "status").read_text().strip(), "done")

    def test_caps_counts_live_tasks_only(self):
        busy = pathlib.Path(self.d, "run/B")
        busy.mkdir()
        (busy / "status").write_text("running\n")
        (busy / "meta").write_text(f"worker=w\npid={os.getpid()}\nstarted=2026-11-05 10:00:00\n")
        stale = pathlib.Path(self.d, "run/C")
        stale.mkdir()
        (stale / "status").write_text("running\n")
        (stale / "meta").write_text("worker=w\npid=999999\nstarted=2026-11-05 10:00:00\n")
        nopid = pathlib.Path(self.d, "run/D")
        nopid.mkdir()
        (nopid / "status").write_text("running\n")
        (nopid / "meta").write_text("worker=w\nstarted=2026-11-05 10:00:00\n")
        self.assertEqual(M.running_on(self.cfg(), "w"), 1)  # neither the dead pid nor the missing one counts


class Queue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = pathlib.Path(self.tmp.name)
        ok = self.d / "ok"
        ok.write_text("#!/bin/sh\ncat >/dev/null\n")
        ok.chmod(0o755)
        self.cfg = {"runsDir": str(self.d), "workers": {"w": {"type": "claude", "command": str(ok)}}, "caps": {"w": 1}}
        self.cfg_path = self.d / "config.json"
        self.cfg_path.write_text(json.dumps(self.cfg))

    def tearDown(self):
        self.tmp.cleanup()

    def task(self, tid, status=None, meta=None):
        t = self.d / "run" / tid
        t.mkdir(parents=True)
        (t / "prompt.md").write_text("# t\n")
        if status is not None:
            (t / "status").write_text(status + "\n")
        if meta is not None:
            (t / "meta").write_text(meta)
        return t

    def launch(self, t, *opts, worker="w"):
        import subprocess
        return subprocess.Popen([sys.executable, str(ROOT / "skills/muster/muster.py"), "run", worker, str(t), str(self.d), *opts],
                                env=dict(os.environ, MUSTER_CONFIG=str(self.cfg_path)))

    def wait_status(self, t, prefix):
        import time
        for _ in range(100):
            if (t / "status").exists() and (t / "status").read_text().startswith(prefix):
                return
            time.sleep(0.1)
        self.fail(f"{t.name} status {(t / 'status').read_text()!r}, expected {prefix!r}")

    def test_two_launches_into_one_fresh_dir_start_one_worker(self):
        slow = self.d / "slow"
        # The worker runs until the test lets it go, so the second launch always meets a live runner.
        slow.write_text("#!/bin/sh\ncat >/dev/null\necho x >> starts\necho '{\"type\":\"system\"}'\n"
                        "while [ ! -e release ]; do sleep 0.05; done\necho '{\"type\":\"result\",\"result\":\"DONE\"}'\n")
        slow.chmod(0o755)
        self.cfg_path.write_text(json.dumps(dict(self.cfg, workers={"w": {"type": "claude", "command": str(slow)}})))
        t = self.task("A")
        procs = [self.launch(t), self.launch(t)]
        deadline = time.time() + 20
        while all(p.poll() is None for p in procs) and time.time() < deadline:
            time.sleep(0.05)
        (self.d / "release").touch()
        codes = sorted(p.wait(timeout=30) for p in procs)
        self.assertEqual(codes, [0, 1])  # the loser exits on the live runner, writing nothing
        self.assertEqual((self.d / "starts").read_text(), "x\n")
        self.assertEqual((t / "status").read_text().strip(), "done")
        self.assertIn('"DONE"', (t / "stream.jsonl").read_text())
        # The winner returned only once its runner had exited: the dir is free for a rerun at once.
        free = os.open(t, os.O_RDONLY)
        try:
            fcntl.flock(free, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(free)

    def test_a_stream_that_cannot_be_removed_fails_the_rerun_as_lost_not_as_the_last_result(self):
        t = self.task("A", "done", "worker=w\ntype=claude\nfinished=2026-12-01 10:00:00\nexit=0\n")
        (t / "stream.jsonl").write_text("{}\n")
        real_remove = os.remove

        def remove(path, *a, **kw):
            if str(path).endswith("stream.jsonl"):
                raise PermissionError(path)
            return real_remove(path, *a, **kw)
        with unittest.mock.patch("os.remove", remove):
            self.assertNotEqual(M.run(self.cfg, "w", str(t), str(self.d)), 0)
        self.assertTrue((t / "status").read_text().startswith("failed: lost"))

    def test_a_runner_holding_the_claim_keeps_the_dir_whatever_its_status(self):
        # A runner between writing its final status and finished= in meta: done on disk, still running.
        t = self.task("A", "done", "worker=w\ntype=claude\nfinished=2026-12-01 10:00:00\n")
        (t / "stream.jsonl").write_text("{}\n")
        held = os.open(t, os.O_RDONLY)
        try:
            fcntl.flock(held, fcntl.LOCK_EX)
            with self.assertRaises(SystemExit):
                M.run(self.cfg, "w", str(t), str(self.d))
        finally:
            os.close(held)
        self.assertEqual(((t / "status").read_text(), (t / "stream.jsonl").exists()), ("done\n", True))
        self.assertIn("finished=", (t / "meta").read_text())

    def test_over_the_cap_waits_for_a_slot(self):
        busy = self.task("B", "running", f"worker=w\npid={os.getpid()}\nstarted=2026-11-05 10:00:00\n")
        t = self.task("A")
        p = self.launch(t)
        self.wait_status(t, "queued, w runs 1 of 1")
        self.assertNotIn("started=", (t / "meta").read_text())
        (busy / "status").write_text("done\n")
        self.assertEqual(p.wait(timeout=20), 0)
        self.assertEqual((t / "status").read_text().strip(), "done")

    def test_after_waits_for_its_dependency(self):
        dep = self.task("A", "running", f"worker=x\npid={os.getpid()}\n")
        t = self.task("B")
        p = self.launch(t, "--after", "A")
        self.wait_status(t, "queued, waiting for A")
        (dep / "status").write_text("done\n")
        self.assertEqual(p.wait(timeout=20), 0)
        self.assertEqual((t / "status").read_text().strip(), "done")

    def test_a_failed_dependency_cancels_the_task(self):
        self.task("A", "failed: exit 1")
        t = self.task("B")
        self.assertEqual(M.run(self.cfg, "w", str(t), str(self.d), after=["A"]), 5)
        self.assertEqual((t / "status").read_text().strip(), "canceled: A failed")
        self.task("L", "running", "worker=x\npid=999999\n")
        t2 = self.task("C")
        self.assertEqual(M.run(self.cfg, "w", str(t2), str(self.d), after=["L"]), 5)
        self.assertEqual((t2 / "status").read_text().strip(), "canceled: L lost")

    def test_retry_of_records_the_attempt_it_reruns(self):
        self.task("A", "failed: exit 1")
        old, t = self.task("O", "failed: exit 1"), self.task("B")
        self.assertEqual(M.run(self.cfg, "w", str(t), str(self.d), after=["A"], retry_of=str(old)), 5)
        self.assertIn(f"retry_of={old.parent.name}/O\n", (t / "meta").read_text())

    def test_retry_of_refuses_itself_a_missing_task_and_another_runs_folder(self):
        t = self.task("B")
        other = pathlib.Path(self.d, "elsewhere/deep/run/X")
        other.mkdir(parents=True)
        (other / "prompt.md").write_text("# x\n")
        for target in (t, t.parent / "nope", other):
            with self.assertRaises(SystemExit):
                M.run(self.cfg, "w", str(t), str(self.d), retry_of=str(target))
        self.assertFalse((t / "meta").exists())

    def test_unknown_dependency_exits(self):
        with self.assertRaises(SystemExit):
            M.run(self.cfg, "w", str(self.task("B")), str(self.d), after=["nope"])

    def test_higher_priority_then_first_queued_starts_first(self):
        q = lambda when, prio, after="": f"workers=w\npid={os.getpid()}\nqueued=2026-11-05 10:0{when}:00\npriority={prio}\nafter={after}\n"
        late_high = self.task("A", "queued", q(5, 9))
        early = self.task("B", "queued", q(1, 0))
        later = self.task("C", "queued", q(2, 0))
        self.task("D", "queued", q(0, 99, after="Z"))  # its dependency is not done, so it is not in line
        self.task("Z", "running", f"worker=x\npid={os.getpid()}\n")
        head = M.queue_head(self.cfg, "w")
        self.assertEqual(head, [os.path.realpath(x) for x in (late_high, early, later)])

    def test_a_task_starts_on_whichever_listed_worker_is_free(self):
        self.cfg["workers"]["v"] = dict(self.cfg["workers"]["w"])
        self.task("B", "running", f"worker=w\npid={os.getpid()}\nstarted=2026-11-05 10:00:00\n")
        t = self.task("A")
        self.assertEqual(M.run(self.cfg, "w,v", str(t), str(self.d)), 0)
        meta = M.read_meta(str(t))
        self.assertEqual((meta["workers"], meta["worker"], meta["type"]), ("w,v", "v", "claude"))
        self.assertEqual((t / "status").read_text().strip(), "done")

    def test_a_task_waits_on_every_listed_worker(self):
        self.cfg["workers"]["v"] = dict(self.cfg["workers"]["w"])
        self.cfg["caps"]["v"] = 1
        self.cfg_path.write_text(json.dumps(self.cfg))
        self.task("B", "running", f"worker=w\npid={os.getpid()}\nstarted=2026-11-05 10:00:00\n")
        busy_v = self.task("C", "running", f"worker=v\npid={os.getpid()}\nstarted=2026-11-05 10:00:00\n")
        t2 = self.task("D")
        p = self.launch(t2, worker="w,v")
        self.wait_status(t2, "queued, w runs 1 of 1, v runs 1 of 1")
        self.assertEqual(M.queue_head(self.cfg, "v"), [os.path.realpath(t2)])
        (busy_v / "status").write_text("done\n")
        self.assertEqual(p.wait(timeout=20), 0)
        self.assertEqual(M.read_meta(str(t2))["worker"], "v")

    def test_a_queued_task_fails_when_the_busy_worker_also_runs_out(self):
        worker = self.cfg["workers"]["w"]
        worker.update(type="codex", codexHome=str(self.d / "w-home"))
        self.cfg["workers"]["v"] = dict(worker, codexHome=str(self.d / "v-home"))
        self.cfg["caps"]["v"] = 1
        self.cfg_path.write_text(json.dumps(self.cfg))
        until = int(time.time()) + 7200
        records = {"w": {"until": until, "reason": "usage limit"}}
        quota = self.d / ".quota.json"
        quota.write_text(json.dumps(records))
        self.task("busy", "running", f"worker=v\npid={os.getpid()}\n")
        task = self.task("waiting")
        runner = self.launch(task, worker="w,v")
        try:
            reset = time.strftime("%H:%M", time.localtime(until))
            self.wait_status(task, f"queued, w out of quota until {reset}, v runs 1 of 1")
            records["v"] = records["w"]
            updated = quota.with_suffix(".tmp")
            updated.write_text(json.dumps(records))
            updated.replace(quota)
            self.assertEqual(runner.wait(timeout=20), 1)
            self.assertEqual(M.read_meta(str(task))["failure"], "provider")
        finally:
            if runner.poll() is None:
                runner.kill()
                runner.wait()

    def test_dependency_waits_then_rechecks_worker_quota(self):
        worker = self.cfg["workers"]["w"]
        worker.update(type="codex", codexHome=str(self.d / "home"),
                      command=fake_cli(self.d, "worker", "touch invoked"))
        self.cfg_path.write_text(json.dumps(self.cfg))
        quota = self.d / ".quota.json"
        invoked = self.d / "invoked"
        for outcome in ("still-out", "recovered"):
            with self.subTest(outcome=outcome):
                quota.write_text(json.dumps({"w": {"until": time.time() + 3600, "reason": "usage limit"}}))
                dependency = self.task("dep-" + outcome)
                task = self.task(outcome)
                runner = self.launch(task, "--after", dependency.name)
                try:
                    self.wait_status(task, f"queued, waiting for {dependency.name}")
                    self.assertFalse(invoked.exists())
                    if outcome == "recovered":
                        quota.unlink()
                    (dependency / "status").write_text("done\n")
                    if outcome == "still-out":
                        self.assertEqual(runner.wait(timeout=20), 1)
                        self.assertEqual(M.read_meta(str(task))["failure"], "provider")
                        self.assertFalse(invoked.exists())
                    else:
                        self.assertEqual(runner.wait(timeout=20), 0)
                        self.assertTrue(invoked.exists())
                finally:
                    if runner.poll() is None:
                        runner.kill()
                        runner.wait()

    def test_a_fenced_worker_in_the_list_refuses_the_task(self):
        self.cfg["workers"]["v"] = dict(self.cfg["workers"]["w"])
        self.cfg["only"] = {"w": ["/nowhere/*"]}
        t = self.task("A")
        self.assertEqual(M.run(self.cfg, "w,v", str(t), str(self.d)), 3)
        self.assertTrue((t / "status").read_text().startswith("failed: refused"))
        self.assertEqual(M.run(self.cfg, "v", str(self.task("B")), str(self.d)), 0)

    def test_a_worker_outside_the_matching_route_refuses_the_task(self):
        self.cfg["workers"]["v"] = dict(self.cfg["workers"]["w"])
        self.cfg["routing"] = [{"match": "/nowhere/*", "workers": ["w", "v"]}, {"match": "*", "workers": ["v"]}]
        t = self.task("A")
        self.assertEqual(M.run(self.cfg, "v,w", str(t), str(self.d)), 3)
        status = (t / "status").read_text()
        self.assertTrue(status.startswith("failed: refused"))
        self.assertIn("w not in `routing`", status)
        self.assertEqual(M.run(self.cfg, "v", str(self.task("B")), str(self.d)), 0)

    def test_a_low_disk_holds_the_task_queued(self):
        self.cfg["minFreeGB"] = 1e12
        self.cfg_path.write_text(json.dumps(self.cfg))
        t = self.task("A")
        p = self.launch(t)
        self.wait_status(t, "queued, waiting for disk:")
        self.assertIn("needs 1e+12G", (t / "status").read_text())
        self.assertEqual(M.cancel(str(t), "test"), 0)
        p.wait(timeout=20)
        self.assertIn("minFreeGB: -1", "\n".join(M.doctor({"workers": {}, "minFreeGB": -1})))

    def test_cancel_stops_a_queued_task(self):
        self.task("B", "running", f"worker=w\npid={os.getpid()}\nstarted=2026-11-05 10:00:00\n")
        t = self.task("A")
        p = self.launch(t)
        self.wait_status(t, "queued")
        self.assertEqual(M.cancel(str(t), "superseded by C"), 0)
        self.assertEqual(p.wait(timeout=20), 128 + 15)
        self.assertEqual((t / "status").read_text().strip(), "canceled: superseded by C")
        self.assertEqual(M.cancel(str(t)), 1)  # already finished

    def test_cancel_before_the_runner_starts(self):
        t = self.task("A")
        self.assertEqual(M.cancel(str(t)), 0)
        self.assertEqual((t / "status").read_text().strip(), "canceled")
        self.assertEqual(M.run(self.cfg, "w", str(t), str(self.d)), 0)
        self.assertEqual((t / "status").read_text().strip(), "canceled")



class Setup(unittest.TestCase):
    def test_doctor_names_each_problem(self):
        self.assertIn("only: expected", "\n".join(M.doctor({"workers": {}, "only": ["x"], "caps": [1]})))
        odd = "\n".join(M.doctor({"workers": {"x": {"type": "claude", "command": 5, "args": None, "role": ""}}}))
        self.assertIn("workers.x.role: expected a sentence", odd)
        self.assertIn("workers.x.command: expected a path string", odd)
        self.assertIn("workers.x.args: expected a list of strings", odd)
        cfg = {"workers": {"a": {"type": "codex", "codexHome": "/nonexistent", "command": sys.executable},
                           "b": {"type": "cli"}},
               "routing": [{"match": "~/x/*", "workers": ["a", "ghost"], "preamble": "one line"}],
               "only": {"nobody": ["*"]}, "caps": {"a": 0}, "preamble": [1]}
        probs = "\n".join(M.doctor(cfg))
        for needle in ("workers.a.codexHome", "workers.b.type", "unknown worker 'ghost'",
                       "no '*' fallback", "only.nobody", "caps.a",
                       "preamble: expected", "routing[0] (~/x/*).preamble: expected"):
            self.assertIn(needle, probs)

    def test_doctor_catches_typos_and_wrong_shapes(self):
        cfg = {"workers": {"c": {"type": "claude", "command": sys.executable, "arg": ["-x"], "billing": "free"}},
               "routing": [{"match": "*", "workers": "c", "preambel": ["x"]}],
               "only": {"c": "~/w/*"}, "preambel": ["x"], "_note": "kept"}
        probs = "\n".join(M.doctor(cfg))
        for needle in ("preambel: unknown key", "workers.c.arg: unknown key", "workers.c.billing",
                       "routing[0].preambel: unknown key", "routing[0] (*).workers: expected", "only.c: expected"):
            self.assertIn(needle, probs)
        self.assertNotIn("_note", probs)

    def test_doctor_passes_a_good_config(self):
        cfg = {"workers": {"c": {"type": "claude", "command": sys.executable, "role": "Reviews and fix loops."}},
               "routing": [{"match": "~/w/*", "workers": ["c"], "preamble": ["Open PRs with pr.sh."]},
                           {"match": "*", "workers": ["c"]}],
               "caps": {"claude": 2}, "preamble": ["No secrets."]}
        self.assertEqual(M.doctor(cfg), [])

    def test_doctor_validates_pane_theme(self):
        cfg = {"workers": {"c": {"type": "claude", "command": sys.executable}},
               "routing": [{"match": "*", "workers": ["c"]}]}
        for theme in ("default", "light", "dark"):
            self.assertEqual(M.doctor({**cfg, "theme": theme}), [], theme)
        for theme in ("", "Dark", "custom", None, False, 1, ["dark"], {}):
            self.assertIn("theme: expected", "\n".join(M.doctor({**cfg, "theme": theme})), repr(theme))

    def test_doctor_checks_custom_themes_independently(self):
        workers = ["merged", "suggestion", "claude", "planMode", "autoAccept", "ide", "remember", "permission"]
        cfg = {"workers": {"c": {"type": "claude", "command": sys.executable}},
               "routing": [{"match": "*", "workers": ["c"]}], "theme": "sea-1",
               "themes": {"sea-1": {"extends": "light", "tokens": {"running": "ide"}},
                          "w" * 32: {"workers": workers, "tokens": {}}}}
        self.assertEqual(M.doctor(cfg), [])
        for invalid in ([], None, "dark", False):
            self.assertIn("themes: expected", "\n".join(M.doctor({**cfg, "themes": invalid})))
        for name in ("default", "dark", "light", "constructor", "a" * 33, "A", "0a", "a_b", "a\n", ""):
            self.assertEqual(len(M.doctor({**cfg, "themes": {**cfg["themes"], name: {"workers": workers}}})), 1, name)
        for definition, reason in (
            ([], "object"), ({"extra": 1}, "unknown"), ({}, "override"), ({"tokens": {}}, "override"),
            ({"extends": "sea-1", "workers": workers}, "extends"), ({"extends": [], "workers": workers}, "extends"),
            ({"tokens": None}, "tokens"), ({"tokens": {"workers": "ide"}}, "workers"),
            ({"tokens": {"running": "#123456"}}, "running"), ({"tokens": {"done": "\x1b[31m"}}, "done"),
            ({"tokens": {"done": []}}, "done"), ({"tokens": {"done": "unknown"}}, "done"),
            ({"workers": workers[:-1]}, "workers"), ({"workers": ["green"] * 8}, "workers"),
            ({"workers": [*workers[:-1], {}]}, "workers"), ({"workers": None}, "workers"),
            ({"tokens": {"queued": "suggestion"}}, "distinct"),
            ({"extends": "dark", "tokens": {"running": "autoAccept"}}, "distinct"),
            ({"extends": "light", "tokens": {"needsReview": "inactive"}}, "distinct"),
        ):
            with self.subTest(definition=definition):
                themes = {**cfg["themes"], "bad": definition}
                problems = M.doctor({**cfg, "themes": themes})
                self.assertEqual(len(problems), 1)
                self.assertIn("themes.bad", problems[0])
                self.assertIn(reason, problems[0])
                self.assertIn("theme: expected", "\n".join(M.doctor({**cfg, "themes": themes, "theme": "bad"})))

    def test_doctor_validates_balance_key_file(self):
        secret = "sk-fake-never-printed-999"
        with tempfile.TemporaryDirectory() as d:
            key_file = pathlib.Path(d) / "ds-key"
            key_file.write_text(secret + "\n")
            home = pathlib.Path(d) / "codex-home"
            home.mkdir()
            (home / "auth.json").write_text("{}")

            good = {
                "workers": {"ds": {"type": "claude", "command": sys.executable, "balanceKeyFile": str(key_file)}},
                "routing": [{"match": "*", "workers": ["ds"]}],
            }
            self.assertEqual(M.doctor(good), [])
            good["workers"]["ds"]["balanceProvider"] = "opencode-go"
            self.assertEqual(M.doctor(good), [])

            bad = {
                "workers": {
                    "typo": {"type": "claude", "command": sys.executable, "balanceProvider": "other", "balanceKeyFile": str(key_file)},
                    "no-key": {"type": "claude", "command": sys.executable, "balanceProvider": "opencode-go"},
                    "cx": {"type": "codex", "command": sys.executable, "codexHome": str(home), "balanceKeyFile": str(key_file)},
                    "nonstr": {"type": "claude", "command": sys.executable, "balanceKeyFile": 42},
                    "blank": {"type": "claude", "command": sys.executable, "balanceKeyFile": "  "},
                    "missing": {"type": "claude", "command": sys.executable, "balanceKeyFile": str(pathlib.Path(d) / "no-such-key")},
                },
                "routing": [{"match": "*", "workers": ["cx", "nonstr", "blank", "missing"]}],
            }
            probs = "\n".join(M.doctor(bad))
            self.assertIn("workers.typo.balanceProvider:", probs)
            self.assertIn("workers.no-key.balanceProvider:", probs)
            self.assertIn("workers.cx.balanceKeyFile: only supported on claude workers", probs)
            self.assertIn("workers.nonstr.balanceKeyFile: expected a path string", probs)
            self.assertIn("workers.blank.balanceKeyFile: expected a path string", probs)
            self.assertIn("workers.missing.balanceKeyFile:", probs)
            self.assertIn("not found", probs)
            self.assertNotIn(secret, probs)

            if os.geteuid() != 0:
                unreadable = pathlib.Path(d) / "locked-key"
                unreadable.write_text(secret + "\n")
                unreadable.chmod(0o000)
                try:
                    unreadable_cfg = {
                        "workers": {"ds": {"type": "claude", "command": sys.executable, "balanceKeyFile": str(unreadable)}},
                        "routing": [{"match": "*", "workers": ["ds"]}],
                    }
                    uprobs = "\n".join(M.doctor(unreadable_cfg))
                    self.assertIn("workers.ds.balanceKeyFile:", uprobs)
                    self.assertIn("not readable", uprobs)
                    self.assertNotIn(secret, uprobs)
                finally:
                    unreadable.chmod(0o600)

    def test_detect_finds_wrappers_and_skips_backups(self):
        with tempfile.TemporaryDirectory() as d:
            bin_ = pathlib.Path(d)
            for name, body in [("ds-claude", "#!/bin/sh\nexport ANTHROPIC_BASE_URL=https://example.invalid\nexec claude \"$@\"\n"),
                               ("ds-claude.bak-1", "#!/bin/sh\nexport ANTHROPIC_BASE_URL=x\nexec claude\n"),
                               ("other", "#!/bin/sh\necho hi\n")]:
                f = bin_ / name
                f.write_text(body)
                f.chmod(0o755)
            old = os.environ["PATH"]
            os.environ["PATH"] = d
            try:
                names = [c["name"] for c in M.detect()["commands"]]
            finally:
                os.environ["PATH"] = old
            self.assertIn("ds-claude", names)
            self.assertNotIn("ds-claude.bak-1", names)
            self.assertNotIn("other", names)


if __name__ == "__main__":
    unittest.main()


def fake_cli(dirpath, name, body):
    f = pathlib.Path(dirpath, name)
    f.write_text("#!/bin/sh\n" + body)
    f.chmod(0o755)
    return str(f)


def make_task(root, title="t", run="run"):
    task = pathlib.Path(root, run, "A")
    task.mkdir(parents=True)
    (task / "prompt.md").write_text(f"# {title}\n")
    return task


CLAUDE_WORKERS = {"a", "b", "c", "d"}


class CodexQuota(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.home = self.root / "home"
        self.sessions = self.home / "sessions/2026/11"
        self.sessions.mkdir(parents=True)
        self.rollout = self.sessions / "rollout-a.jsonl"
        self.until = int(time.time()) + 7200
        self.quota = self.root / ".quota.json"
        self.task = make_task(self.root)
        worker = {"type": "codex", "codexHome": str(self.home),
                  "command": fake_cli(self.root, "fake", 'echo "$CODEX_HOME" > invoked\n')}
        self.cfg = {"runsDir": str(self.root), "workers": {
            "a": worker, "b": dict(worker, codexHome=str(self.root / "other-home"))}}

    def event(self, percent, until, secondary=None, reached=None):
        return json.dumps({"payload": {"type": "token_count", "rate_limits": {
            "primary": {"used_percent": percent, "resets_at": until}, "secondary": secondary,
            "rate_limit_reached_type": reached, "plan_type": "prolite"}}})

    def run_workers(self, names):
        return M.run(self.cfg, names, str(self.task), str(self.root))

    def test_newest_rollout_supplies_last_valid_snapshot_and_max_window(self):
        older = self.sessions / "rollout-z.jsonl"
        older.write_text(self.event(100, self.until))
        os.utime(older, (1, 1))
        secondary = {"used_percent": 87.5, "resets_at": self.until + 3600}
        self.rollout.write_text("\n".join([self.event(90, self.until), "bad json",
                                          self.event(34, self.until, secondary), "{}", "{broken"]))
        self.assertEqual(M.codex_quota(str(self.home)), {
            "left_percent": 12.5, "used_percent": 87.5, "resets_at": self.until + 3600, "reached": False,
            "plan": "prolite", "observed": self.rollout.stat().st_mtime, "source": "rollout", "credits": False,
            "windows": [{"label": "", "left_percent": 66, "resets_at": self.until},
                        {"label": "", "left_percent": 12.5, "resets_at": self.until + 3600}]})

    def test_appended_snapshot_is_visible_even_if_mtime_is_unchanged(self):
        self.rollout.write_text(self.event(34, self.until))
        stamp = self.rollout.stat().st_mtime_ns
        self.assertFalse(M.codex_quota(str(self.home))["reached"])
        with self.rollout.open("a") as f:
            f.write("\n" + self.event(100, self.until))
        os.utime(self.rollout, ns=(stamp, stamp))
        self.assertTrue(M.codex_quota(str(self.home))["reached"])

    def test_latest_snapshot_with_elapsed_reset_is_ignored(self):
        self.rollout.write_text(self.event(100, self.until) + "\n" + self.event(100, 1))
        self.assertIsNone(M.codex_quota(str(self.home)))

    def claude_stream(self, task_id, worker, five, seven, *, status="allowed", stamp=0, written="2026-12-01T10:00:00Z"):
        task = self.root / "claude-run" / task_id
        task.mkdir(parents=True, exist_ok=True)
        (task / "meta").write_text(f"worker={worker}\ntype=claude\n")
        windows = {"five_hour": {"utilization": five, "resetsAt": self.until, "status": status},
                   "seven_day": {"utilization": seven, "resetsAt": self.until + 3600, "status": "allowed"}}
        event = {"type": "rate_limit_event", "written_at": written, "rate_limit_info": {
            "status": status, "resetsAt": self.until, "overageStatus": "rejected", "unifiedWindows": windows}}
        (task / "stream.jsonl").write_text("\n".join([json.dumps({"type": "system", "subtype": "init"}),
                                                      json.dumps(event), "{broken", json.dumps({"type": "result"})]))
        if stamp:
            os.utime(task / "stream.jsonl", (stamp, stamp))
        return task

    def test_claude_worker_quota_comes_from_its_newest_task_stream(self):
        self.claude_stream("old", "c", 1.0, 1.0, status="rejected", stamp=1000)
        self.claude_stream("new", "c", 0.34, 0.875, stamp=2000)
        self.claude_stream("other", "d", 0.99, 0.99, stamp=3000)
        written = M._parse_iso_utc("2026-12-01T10:00:00Z")
        self.assertEqual(M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS).get("c"), {
            "left_percent": 12.5, "used_percent": 87.5, "resets_at": self.until + 3600, "reached": False,
            "plan": None, "observed": written, "source": "stream", "credits": False,
            "windows": [{"label": "5h", "left_percent": 66, "resets_at": self.until},
                        {"label": "7d", "left_percent": 12.5, "resets_at": self.until + 3600}]})
        self.assertNotIn("nobody", M.claude_stream_quotas(str(self.root), {"nobody"}))
        # Only the workers asked for are read.
        self.assertEqual(set(M.claude_stream_quotas(str(self.root), {"d"})), {"d"})
        self.assertEqual(M.claude_stream_quotas(str(self.root), set()), {})
        # Without runs and name a claude worker still has no snapshot, as before.
        self.assertEqual(M.worker_quota({"type": "claude"}, {}), (None, 0))

    def test_claude_stream_with_elapsed_reset_or_no_event_is_ignored(self):
        task = self.claude_stream("t", "c", 0.5, 0.5)
        self.assertIsNotNone(M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS).get("c"))
        self.assertIsNone(M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS, now_ts=self.until + 7200).get("c"))
        (task / "stream.jsonl").write_text(json.dumps({"type": "result"}))
        self.assertIsNone(M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS).get("c"))

    def test_rejected_claude_stream_marks_the_worker_out_and_dispatch_skips_it(self):
        self.cfg["workers"]["a"] = {"type": "claude", "command": fake_cli(self.root, "claude-fail", "exit 9\n")}
        self.claude_stream("t", "a", 1.0, 0.4, status="rejected")
        result = Cli.run_cli(self.cfg, "workers")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.splitlines()[0].split("\t")[-1].startswith("OUT until "))
        self.assertEqual(self.run_workers("a,b"), 0)
        self.assertEqual((self.root / "invoked").read_text().strip(), self.cfg["workers"]["b"]["codexHome"])

    def test_a_task_that_has_not_streamed_a_reading_yet_does_not_hide_the_last_one(self):
        self.claude_stream("old", "c", 0.9, 0.5, stamp=1000)
        started = self.claude_stream("new", "c", 0.1, 0.1, stamp=2000)
        (started / "stream.jsonl").write_text(json.dumps({"type": "system", "subtype": "init"}))
        os.utime(started / "stream.jsonl", (2000, 2000))
        self.assertEqual(M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS).get("c")["left_percent"], 10)

    def test_a_task_dir_rerun_on_another_worker_moves_its_reading(self):
        self.claude_stream("t", "a", 0.9, 0.5, stamp=1000)
        self.assertEqual(M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS).get("a")["left_percent"], 10)
        self.claude_stream("t", "b", 0.2, 0.25, stamp=2000)
        self.assertIsNone(M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS).get("a"))
        self.assertEqual(M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS).get("b")["left_percent"], 75)

    def test_a_rerun_removes_the_previous_runs_stream(self):
        # The previous run streamed a's spent quota; the rerun goes to b before any new stream exists.
        (self.task / "meta").write_text("worker=a\ntype=claude\n")
        (self.task / "stream.jsonl").write_text(json.dumps({"type": "rate_limit_event", "rate_limit_info": {
            "status": "rejected", "unifiedWindows": {"five_hour": {
                "utilization": 1.0, "resetsAt": self.until, "status": "rejected"}}}}))
        self.assertEqual(self.run_workers("b"), 0)
        self.assertFalse((self.task / "stream.jsonl").exists())

    def test_a_spent_claude_quota_is_recorded_until_its_streamed_reset(self):
        self.claude_stream("t", "c", 1.0, 0.4, status="rejected")
        M.record_quota(str(self.root), "c", {"type": "claude"}, "You hit your usage limit.")
        self.assertEqual(json.loads(self.quota.read_text())["c"]["until"], self.until)

    def test_a_rejected_window_sets_the_reset_even_when_another_has_less_left(self):
        task = self.claude_stream("t", "c", 0.9, 0.95)
        event = json.loads((task / "stream.jsonl").read_text().splitlines()[1])
        event["rate_limit_info"]["unifiedWindows"]["five_hour"]["status"] = "rejected"
        (task / "stream.jsonl").write_text(json.dumps(event))
        snap = M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS).get("c")
        self.assertEqual((snap["reached"], snap["resets_at"]), (True, self.until))

    def test_min_quota_tries_a_worker_below_it_last(self):
        self.rollout.write_text(self.event(90, self.until))
        self.cfg["minQuota"] = 15
        self.assertEqual(self.run_workers("a,b"), 0)
        self.assertEqual((self.root / "invoked").read_text().strip(), self.cfg["workers"]["b"]["codexHome"])
        # Not a hard limit: the workers list keeps showing what is left, not OUT.
        _, items = M.workers_view(self.cfg)
        self.assertEqual((items[0]["left_percent"], items[0]["out_until"]), (10, 0))

    def test_min_quota_still_uses_a_low_worker_when_no_other_can(self):
        self.rollout.write_text(self.event(90, self.until))
        self.cfg["minQuota"] = 15
        self.assertEqual(self.run_workers("a"), 0)
        self.assertEqual((self.root / "invoked").read_text().strip(), str(self.home))

    def test_min_quota_below_what_is_left_keeps_the_worker(self):
        self.rollout.write_text(self.event(90, self.until))
        self.cfg["minQuota"] = 5
        self.assertEqual(self.run_workers("a,b"), 0)
        self.assertEqual((self.root / "invoked").read_text().strip(), str(self.home))

    def test_doctor_checks_min_quota(self):
        for bad in (-1, 100, True, "15"):
            with self.subTest(bad=bad):
                self.assertIn("minQuota:", "\n".join(M.doctor({"workers": {}, "minQuota": bad})))
        self.assertFalse([p for p in M.doctor({"workers": {}, "minQuota": 15}) if p.startswith("minQuota")])

    def invoked(self):
        return (self.root / "invoked").read_text().strip()

    def test_min_quota_uses_a_low_worker_when_the_other_is_out(self):
        self.rollout.write_text(self.event(90, self.until))
        self.quota.write_text(json.dumps({"b": {"until": self.until, "reason": "rate limit",
                                                "recorded_at": time.time(), "brief": True}}))
        self.cfg["minQuota"] = 15
        self.assertEqual(self.run_workers("a,b"), 0)
        self.assertEqual(self.invoked(), str(self.home))

    def test_min_quota_equal_to_what_is_left_keeps_the_worker(self):
        self.rollout.write_text(self.event(85, self.until))
        self.cfg["minQuota"] = 15
        self.assertEqual(self.run_workers("a,b"), 0)
        self.assertEqual(self.invoked(), str(self.home))

    def test_min_quota_keeps_the_order_when_every_worker_is_below_it(self):
        self.rollout.write_text(self.event(90, self.until))
        other = self.root / "other-home/sessions/2026/11"
        other.mkdir(parents=True)
        (other / "rollout-b.jsonl").write_text(self.event(95, self.until))
        self.cfg["minQuota"] = 15
        self.assertEqual(self.run_workers("a,b"), 0)
        self.assertEqual(self.invoked(), str(self.home))

    def test_min_quota_applies_after_a_tiers_prefer(self):
        self.rollout.write_text(self.event(90, self.until))
        self.cfg.update(minQuota=15, tiers={"high": {"prefer": ["a"]}})
        self.assertEqual(M.run(self.cfg, "a,b", str(self.task), str(self.root), tier="high"), 0)
        self.assertEqual(self.invoked(), self.cfg["workers"]["b"]["codexHome"])

    def test_min_quota_sort_heals_a_worker_the_loop_never_reaches(self):
        self.rollout.write_text(self.event(90, self.until))
        self.quota.write_text(json.dumps({"a": {"until": self.until, "reason": "usage limit",
                                                "recorded_at": self.rollout.stat().st_mtime - 60, "brief": False}}))
        self.cfg["minQuota"] = 15
        self.assertEqual(self.run_workers("a,b"), 0)
        self.assertEqual(self.invoked(), self.cfg["workers"]["b"]["codexHome"])
        self.assertNotIn("a", json.loads(self.quota.read_text()))

    def test_run_refuses_a_bad_min_quota_before_writing_anything(self):
        self.cfg["minQuota"] = "15"
        with self.assertRaises(SystemExit):
            self.run_workers("a")
        self.assertFalse((self.task / "meta").exists())

    def test_run_refuses_a_task_dir_whose_runner_still_runs(self):
        meta = f"worker=a\ntype=claude\npid={os.getpid()}\n"
        (self.task / "meta").write_text(meta)
        (self.task / "status").write_text("running\n")
        (self.task / "stream.jsonl").write_text("{}\n")
        self.cfg["only"] = {"b": ["/nowhere/*"]}  # a refusal must not write into the live dir either
        with self.assertRaises(SystemExit):
            self.run_workers("b")
        self.assertEqual(((self.task / "meta").read_text(), (self.task / "status").read_text(),
                          (self.task / "stream.jsonl").exists()), (meta, "running\n", True))

    def rewrite_event(self, task, change):
        event = json.loads((task / "stream.jsonl").read_text().splitlines()[1])
        change(event["rate_limit_info"])
        (task / "stream.jsonl").write_text(json.dumps(event))

    def test_several_rejected_windows_block_until_the_last_of_them_resets(self):
        task = self.claude_stream("t", "c", 1.0, 0.5, status="rejected")
        self.rewrite_event(task, lambda info: info["unifiedWindows"]["seven_day"].update(status="rejected"))
        snap = M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS, now_ts=self.until + 10).get("c")
        self.assertEqual((snap["reached"], snap["resets_at"]), (True, self.until + 3600))

    def test_a_rejection_without_windows_is_read_from_the_top_level_and_beats_an_older_event(self):
        task = self.claude_stream("t", "c", 0.1, 0.1)
        newest = {"type": "rate_limit_event", "written_at": "2026-12-01T11:00:00Z", "rate_limit_info": {
            "status": "rejected", "resetsAt": self.until + 60, "rateLimitType": "five_hour"}}
        with (task / "stream.jsonl").open("a") as f:
            f.write("\n" + json.dumps(newest))
        snap = M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS).get("c")
        self.assertEqual((snap["reached"], snap["resets_at"], snap["windows"][0]["label"]), (True, self.until + 60, "5h"))
        # An unreadable newest event is unknown, not the older reading it replaced.
        with (task / "stream.jsonl").open("a") as f:
            f.write("\n" + json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed"}}))
        self.assertIsNone(M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS).get("c"))

    def test_a_nearly_spent_window_is_not_out_and_odd_windows_are_cleaned(self):
        task = self.claude_stream("t", "c", 0.9999, 0.5)
        self.rewrite_event(task, lambda info: info["unifiedWindows"].update(
            {"new\nkind": {"utilization": 0.5, "resetsAt": self.until, "status": "allowed"}}))
        snap = M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS).get("c")
        self.assertFalse(snap["reached"])
        self.assertEqual([w["label"] for w in snap["windows"]], ["5h", "7d", "newkind"])

    def test_an_oversized_utilization_reads_as_spent(self):
        self.claude_stream("t", "c", 0.5, 10 ** 307)  # x100 is past what float() takes
        snap = M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS).get("c")
        self.assertEqual((snap["reached"], snap["left_percent"], snap["resets_at"]), (True, 0, self.until + 3600))

    def test_a_top_level_rejection_of_a_limit_without_a_window_sets_the_reset(self):
        task = self.claude_stream("t", "c", 0.2, 0.2)
        self.rewrite_event(task, lambda info: info.update(status="rejected", rateLimitType="seven_day_opus",
                                                          resetsAt=self.until + 600))
        snap = M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS).get("c")
        self.assertEqual((snap["reached"], snap["resets_at"]), (True, self.until + 600))

    def test_a_malformed_rate_limit_type_keeps_the_windows_and_reads_unknown_without_them(self):
        for bad in (["five_hour"], {"a": 1}):
            with self.subTest(bad=bad):
                task = self.claude_stream("t", "c", 0.2, 0.4)
                self.rewrite_event(task, lambda info: info.update(rateLimitType=bad))
                snap = M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS)["c"]
                self.assertEqual([w["label"] for w in snap["windows"]], ["5h", "7d"])
        task = self.claude_stream("t", "c", 0.2, 0.4)
        self.rewrite_event(task, lambda info: info.update(rateLimitType=["five_hour"], unifiedWindows=None))
        self.assertNotIn("c", M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS))
        # Without a type the top level is still the one window: a refusal reads as spent, not unknown.
        task = self.claude_stream("t", "c", 0.2, 0.4)
        self.rewrite_event(task, lambda info: info.update(status="rejected", unifiedWindows=None))
        snap = M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS)["c"]
        self.assertEqual((snap["reached"], snap["resets_at"]), (True, self.until))

    def test_an_unreadable_newest_stream_is_unknown_not_an_older_rejection(self):
        self.claude_stream("old", "c", 1.0, 0.4, status="rejected", stamp=1000)
        new = self.claude_stream("new", "c", 0.1, 0.1, stamp=2000)
        real_open = open

        def opening(error):
            def fake(path, *a, **kw):
                if str(path) == str(new / "stream.jsonl"):
                    raise error(path)
                return real_open(path, *a, **kw)
            return unittest.mock.patch("builtins.open", fake)
        with opening(PermissionError):
            self.assertNotIn("c", M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS))
        # A newest stream removed since the scan still lets the older reading count.
        with opening(FileNotFoundError):
            self.assertTrue(M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS)["c"]["reached"])
        # One that cannot even be stat()ed may be the newest: unknown too.
        real_stat = os.stat

        def stat(path, *a, **kw):
            if str(path) == str(new / "stream.jsonl"):
                raise OSError(5, "Input/output error", path)
            return real_stat(path, *a, **kw)
        with unittest.mock.patch("os.stat", stat):
            self.assertNotIn("c", M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS))

    def test_agy_streams_are_not_read_for_claude_quota(self):
        task = self.claude_stream("t", "c", 0.2, 0.2)
        (task / "meta").write_text("worker=c\ntype=agy\n")
        self.assertEqual(M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS), {})

    def test_a_long_newest_stream_without_an_event_in_its_tail_hides_older_readings(self):
        self.claude_stream("old", "c", 1.0, 0.4, status="rejected", stamp=1000)
        new = self.claude_stream("new", "c", 0.1, 0.1, stamp=2000)
        (new / "stream.jsonl").write_text((new / "stream.jsonl").read_text() + "\n" + "x" * (512 * 1024))
        os.utime(new / "stream.jsonl", (2000, 2000))
        self.assertNotIn("c", M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS))
        # A short newest stream with no event is a task that made no call yet: the older reading still counts.
        (new / "stream.jsonl").write_text("{}")
        os.utime(new / "stream.jsonl", (2000, 2000))
        self.assertTrue(M.claude_stream_quotas(str(self.root), CLAUDE_WORKERS)["c"]["reached"])

    def test_a_reading_without_written_at_never_heals_a_record(self):
        self.cfg["workers"]["a"] = {"type": "claude", "command": "claude"}
        self.claude_stream("t", "a", 0.1, 0.2, written=None)
        self.quota.write_text(json.dumps({"a": {"until": self.until, "reason": "usage limit",
                                                "recorded_at": 1000, "brief": False}}))
        _, items = M.workers_view(self.cfg)
        self.assertEqual((items[0]["left_percent"], items[0]["out_until"]), (80, self.until))
        self.assertIn("a", json.loads(self.quota.read_text()))

    def test_clearing_a_healed_record_checks_the_current_record_again(self):
        healed = {"a": {"reached": False, "source": "stream", "observed": 2000}}
        for recorded, kept in ((3000, True), (1000, False)):
            self.quota.write_text(json.dumps({"a": {"until": self.until, "recorded_at": recorded, "brief": False}}))
            M.clear_quota_records(str(self.root), healed)
            self.assertEqual("a" in json.loads(self.quota.read_text()), kept)

    def test_a_given_stream_scan_is_used_instead_of_a_new_one(self):
        snap = {"reached": False, "resets_at": self.until}
        self.assertIs(M.worker_quota({"type": "claude"}, {}, runs=str(self.root / "missing"), name="c",
                                     streamed={"c": snap})[0], snap)

    def test_newer_claude_stream_heals_a_spent_quota_record(self):
        self.cfg["workers"]["a"] = {"type": "claude", "command": "claude"}
        self.claude_stream("t", "a", 0.1, 0.2, written="2026-12-01T10:00:00Z")
        recorded = M._parse_iso_utc("2026-12-01T09:00:00Z")
        self.quota.write_text(json.dumps({"a": {"until": self.until, "reason": "usage limit",
                                                "recorded_at": recorded, "brief": False}}))
        _, items = M.workers_view(self.cfg)
        self.assertEqual((items[0]["left_percent"], items[0]["out_until"], items[0]["source"]), (80, 0, "stream"))
        self.assertNotIn("a", json.loads(self.quota.read_text()))

    def test_quota_reads_only_the_tail_and_handles_missing_sessions(self):
        self.assertIsNone(M.codex_quota(str(self.root / "missing")))
        self.rollout.write_text(self.event(100, self.until) + "\n" + "x" * (512 * 1024))
        self.assertIsNone(M.codex_quota(str(self.home)))

    def test_retry_time_uses_local_today_tomorrow_or_explicit_date(self):
        now = datetime.datetime(2026, 11, 18, 16)
        for text, expected in [("5:19 PM", now.replace(hour=17, minute=19)),
                               ("2:03 PM", now.replace(day=19, hour=14, minute=3)),
                               ("November 20th, 2026 11:31 AM", now.replace(day=20, hour=11, minute=31)),
                               ("Nov 20th, 2026 11:31 AM", now.replace(day=20, hour=11, minute=31))]:
            with self.subTest(text=text):
                self.assertEqual(M.quota_retry_at(f"Try again at {text}.", now), expected.timestamp())

    def test_usage_limit_failure_records_snapshot_reset_and_drops_old_entries(self):
        self.rollout.write_text(self.event(95, self.until))
        self.quota.write_text(json.dumps({"expired": {"until": 1, "reason": "usage limit"}}))
        self.cfg["workers"]["a"]["command"] = fake_cli(self.root, "fail", "echo 'Error: usage limit' >&2\nexit 1")
        self.assertEqual(self.run_workers("a"), 1)
        self.assertEqual(M.read_meta(str(self.task))["failure"], "provider")
        recorded = json.loads(self.quota.read_text())
        self.assertEqual(list(recorded.keys()), ["a"])
        self.assertEqual((recorded["a"]["until"], recorded["a"]["reason"], recorded["a"]["brief"]),
                         (self.until, "Error: usage limit", False))
        self.assertIsInstance(recorded["a"]["recorded_at"], float)

    def test_retry_time_in_usage_limit_line_takes_precedence_over_snapshot(self):
        self.rollout.write_text(self.event(93, self.until))
        reset = datetime.datetime.now().replace(hour=11, minute=31, second=0, microsecond=0) + datetime.timedelta(days=2)
        month = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()[reset.month - 1]
        retry = f"{month} {reset.day}, {reset.year} 11:31 AM"
        self.cfg["workers"]["a"]["command"] = fake_cli(
            self.root, "fail", f'echo "You hit your usage limit. Try again at {retry}." >&2\nexit 1')
        self.assertEqual(self.run_workers("a"), 1)
        self.assertEqual(json.loads(self.quota.read_text())["a"]["until"], reset.timestamp())

    def test_usage_limit_without_reset_records_half_an_hour(self):
        self.cfg["workers"]["a"]["command"] = fake_cli(self.root, "fail", "echo 'Error: usage limit' >&2\nexit 1")
        before = int(time.time())
        self.assertEqual(self.run_workers("a"), 1)
        until = json.loads(self.quota.read_text())["a"]["until"]
        self.assertGreaterEqual(until, before + 1800)
        self.assertLessEqual(until, time.time() + 1800)

    def test_elapsed_retry_date_uses_snapshot_or_half_an_hour(self):
        worker = self.cfg["workers"]["a"]
        line = "Usage limit. Try again at Nov 20th, 2000 11:31 AM."
        before = time.time()
        M.record_quota(str(self.root), "a", worker, line)
        until = json.loads(self.quota.read_text())["a"]["until"]
        self.assertGreaterEqual(until, int(before) + 1800)
        self.assertLessEqual(until, time.time() + 1800)

        self.rollout.write_text(self.event(95, self.until))
        M.record_quota(str(self.root), "a", worker, line)
        self.assertEqual(json.loads(self.quota.read_text())["a"]["until"], self.until)

    def test_any_worker_type_out_of_quota_is_recorded_and_skipped_for_the_next(self):
        for kind, err in (("claude", "You hit your usage limit."), ("agy", "Error 429: RESOURCE_EXHAUSTED")):
            with self.subTest(kind=kind):
                if self.quota.exists():
                    self.quota.unlink()
                self.cfg["workers"]["a"].update(type=kind, command=fake_cli(self.root, "fail", f"echo '{err}' >&2\nexit 1"))
                self.assertEqual(self.run_workers("a"), 1)
                self.assertEqual(M.read_meta(str(self.task))["failure"], "provider")
                self.assertIn("a", json.loads(self.quota.read_text()))

    def test_auth_failure_does_not_record_exhaustion(self):
        self.cfg["workers"]["a"]["command"] = fake_cli(self.root, "fail", "echo 'Error: 401 Unauthorized' >&2\nexit 1")
        self.assertEqual(self.run_workers("a"), 1)
        self.assertEqual(M.read_meta(str(self.task))["failure"], "provider")
        self.assertFalse(self.quota.exists())

    def test_recorded_worker_is_skipped_and_expired_record_is_available(self):
        self.quota.write_text(json.dumps({"a": {"until": self.until, "reason": "usage limit"},
                                          "b": {"until": 1, "reason": "usage limit"}}))
        self.assertEqual(self.run_workers("a,b"), 0)
        self.assertEqual((self.root / "invoked").read_text().strip(), self.cfg["workers"]["b"]["codexHome"])

    def test_a_rate_limit_skips_a_worker_briefly_and_a_spent_quota_for_long(self):
        worker = {"type": "agy"}
        for line, skip in (("Error 429: Too Many Requests", M.RATE_SKIP_S), ("RESOURCE_EXHAUSTED", M.RATE_SKIP_S),
                           ("Quota exceeded for requests per minute", M.RATE_SKIP_S),
                           ("You hit your usage limit.", M.QUOTA_SKIP_S), ("Quota exceeded for this account", M.QUOTA_SKIP_S)):
            with self.subTest(line=line):
                before = time.time()
                M.record_quota(str(self.root), "a", worker, line)
                until = json.loads(self.quota.read_text())["a"]["until"]
                self.assertGreaterEqual(until, int(before) + skip)
                self.assertLessEqual(until, time.time() + skip)

    def test_a_claude_worker_with_an_active_quota_record_is_skipped(self):
        self.cfg["workers"]["a"]["type"] = "claude"
        self.quota.write_text(json.dumps({"a": {"until": self.until, "reason": "usage limit"}}))
        self.assertEqual(self.run_workers("a,b"), 0)
        self.assertEqual((self.root / "invoked").read_text().strip(), self.cfg["workers"]["b"]["codexHome"])

    def test_all_out_fails_with_earliest_return_without_launching(self):
        self.rollout.write_text(self.event(99, self.until, reached="usage_limit"))
        self.quota.write_text(json.dumps({"b": {"until": self.until + 3600, "reason": "usage limit"}}))
        self.assertEqual(self.run_workers("b,a"), 1)
        back = time.strftime("%Y-%m-%d %H:%M", time.localtime(self.until))
        reason = f"failed: every worker is out of quota (earliest back {back})"
        self.assertEqual((self.task / "status").read_text().strip(), reason)
        meta = M.read_meta(str(self.task))
        self.assertEqual((meta["failure"], meta["last_error"]), ("provider", reason))
        self.assertFalse((self.root / "invoked").exists())

    def test_workers_appends_quota_to_the_original_columns(self):
        self.rollout.write_text(self.event(34, self.until))
        result = Cli.run_cli(self.cfg, "workers")
        self.assertEqual(result.returncode, 0, result.stderr)
        reset = time.strftime("%m-%d %H:%M", time.localtime(self.until))
        lines = [l for l in result.stdout.splitlines() if not l.startswith("disk:")]  # the host's real disk
        self.assertEqual(lines, [
            f"a\tcodex\t{self.home}\t66% left · resets {reset} · prolite",
            f"b\tcodex\t{self.root / 'other-home'}\t-"])

    def test_workers_marks_a_fully_used_window_out(self):
        self.rollout.write_text(self.event(100, self.until))
        result = Cli.run_cli(self.cfg, "workers")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.splitlines()[0].split("\t")[-1].startswith("OUT until "))

    def test_live_codex_quota_overrides_stale_rollout_and_heals_quota_record(self):
        (self.home / "auth.json").write_text(json.dumps({
            "auth_mode": "chatgpt", "tokens": {"access_token": "tok", "account_id": "acc"}}))
        self.rollout.write_text(self.event(100, self.until))
        os.utime(self.rollout, (1000, 1000))
        self.quota.write_text(json.dumps({
            "a": {"until": self.until, "reason": "usage limit", "recorded_at": 1000, "brief": False},
            "b": {"until": self.until, "reason": "429 Too Many Requests", "recorded_at": 1000, "brief": True},
        }))
        live_body = {
            "plan_type": "prolite",
            "rate_limit": {
                "allowed": True, "limit_reached": False,
                "primary_window": {"used_percent": 0, "limit_window_seconds": 604800, "reset_at": self.until + 86400},
            },
            "credits": {"has_credits": False, "unlimited": False, "overage_limit_reached": False},
        }
        calls = []

        def fake_fetch(home):
            calls.append(home)
            return M.parse_codex_usage(live_body)

        out = M.workers(self.cfg, codex_fetcher=fake_fetch)
        self.assertEqual(calls, [str(self.home)])
        first = out.splitlines()[0].split("\t")[-1]
        self.assertTrue(first.startswith("100% left · resets "), first)
        # Stale exhaustion record for `a` was cleared; brief rate-limit record for `b` remains.
        remaining = json.loads(self.quota.read_text())
        self.assertNotIn("a", remaining)
        self.assertIn("b", remaining)
        # Second call within the 5-minute TTL hits the cache instead of fetching again.
        M.workers(self.cfg, codex_fetcher=fake_fetch)
        self.assertEqual(len(calls), 1)
        # --refresh bypasses the cache.
        M.workers(self.cfg, refresh=True, codex_fetcher=fake_fetch)
        self.assertEqual(len(calls), 2)

    def test_codex_credits_allow_running_at_zero_percent_left(self):
        snap = M.parse_codex_usage({
            "plan_type": "pro",
            "rate_limit": {
                "allowed": True, "limit_reached": False,
                "primary_window": {"used_percent": 100, "limit_window_seconds": 604800, "reset_at": self.until},
            },
            "credits": {"has_credits": True, "unlimited": False, "overage_limit_reached": False, "balance": "500"},
        })
        self.assertEqual((snap["left_percent"], snap["reached"], snap["credits"]), (0, False, True))
        self.assertIn("0% left (credits)", M.format_worker_quota(snap, 0))

    def test_rollout_prefers_codex_limit_id_over_side_limits(self):
        codex_ev = json.dumps({"payload": {"type": "token_count", "rate_limits": {
            "limit_id": "codex", "primary": {"used_percent": 20, "resets_at": self.until, "window_minutes": 10080},
            "plan_type": "prolite"}}})
        side_ev = json.dumps({"payload": {"type": "token_count", "rate_limits": {
            "limit_id": "premium", "primary": {"used_percent": 100, "resets_at": self.until},
            "plan_type": "prolite"}}})
        self.rollout.write_text(codex_ev + "\n" + side_ev)
        snap = M.codex_quota(str(self.home))
        self.assertEqual((snap["left_percent"], snap["reached"]), (80, False))

    def test_agy_live_usage_selects_model_group_skips_disabled_and_shares_cache(self):
        reset_iso = datetime.datetime.fromtimestamp(self.until, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        payload = json.dumps({
            "status": "SUCCESS",
            "command": {"name": "usage", "data": {"groups": [
                {"name": "Gemini Models", "buckets": [
                    {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.781, "reset_time": reset_iso},
                    {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.947, "reset_time": reset_iso},
                ]},
                {"name": "Claude and GPT models", "buckets": [
                    {"id": "3p-weekly", "window": "weekly", "remaining_fraction": 0, "reset_time": reset_iso},
                    {"id": "3p-5h", "window": "5h", "disabled": True, "remaining_fraction": 1},
                ]},
            ]}},
        })
        counter = self.root / "agy-calls"
        fake_agy = fake_cli(self.root, "fake-agy", f"echo x >> {counter}\ncat <<'JSON'\n{payload}\nJSON\n")
        cfg = {"runsDir": str(self.root), "workers": {
            "g": {"type": "agy", "command": fake_agy, "args": ["--model", "gemini-4-neon-high"]},
            "c": {"type": "agy", "command": fake_agy, "args": ["--model", "claude-opus-5-5"]},
        }}
        r = Cli.run_cli(cfg, "workers")
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = [l for l in r.stdout.splitlines() if not l.startswith("disk:")]
        self.assertIn("78% left (5h 95%)", rows[0])
        self.assertIn("gemini", rows[0])
        self.assertTrue(rows[1].split("\t")[-1].startswith("OUT until "), rows[1])
        # Both agy workers share one command, so `usage --json` ran only once.
        self.assertEqual(len(counter.read_text().splitlines()), 1)
        # Cached --json call reuses the 5-minute cache without invoking agy again.
        r2 = Cli.run_cli(cfg, "workers", "--json")
        self.assertEqual(r2.returncode, 0, r2.stderr)
        view = json.loads(r2.stdout)
        self.assertEqual(view["version"], 1)
        self.assertEqual([(w["name"], w["left_percent"], w["out_until"] > 0) for w in view["workers"]],
                         [("g", 78, False), ("c", 0, True)])
        self.assertEqual(len(counter.read_text().splitlines()), 1)
        # --refresh forces a fresh probe.
        r3 = Cli.run_cli(cfg, "workers", "--json", "--refresh")
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertEqual(len(counter.read_text().splitlines()), 2)

    def test_brief_rate_limit_does_not_inherit_weekly_snapshot_reset(self):
        self.rollout.write_text(self.event(50, self.until))
        before = time.time()
        M.record_quota(str(self.root), "a", self.cfg["workers"]["a"], "Error 429: Too Many Requests")
        row = json.loads(self.quota.read_text())["a"]
        self.assertTrue(row["brief"])
        self.assertLess(row["until"], before + M.RATE_SKIP_S + 10)

    def test_quota_cache_keeps_last_good_value_and_backs_off_on_errors(self):
        import urllib.error
        (self.home / "auth.json").write_text(json.dumps({
            "auth_mode": "chatgpt", "tokens": {"access_token": "tok", "account_id": "acc"}}))
        t0 = time.time()
        live_body = {
            "plan_type": "prolite",
            "rate_limit": {
                "allowed": True, "limit_reached": False,
                "primary_window": {"used_percent": 15, "limit_window_seconds": 604800, "reset_at": t0 + 86400},
            },
        }
        calls = []
        mode = ["ok"]

        def fake_fetch(home):
            calls.append(home)
            if mode[0] == "ok":
                return M.parse_codex_usage(live_body, now_ts=t0)
            if mode[0] == "429":
                raise urllib.error.HTTPError(M.CODEX_USAGE_URL, 429, "Too Many Requests", {"Retry-After": "180"}, None)
            raise OSError("network down")

        # Initial success caches 85% left.
        out = M.workers(self.cfg, now_ts=t0, codex_fetcher=fake_fetch)
        self.assertIn("85% left", out)
        self.assertEqual(len(calls), 1)
        # After 5m TTL, a transient error keeps the last good 85% left and backs off for 60s.
        mode[0] = "err"
        out2 = M.workers(self.cfg, now_ts=t0 + 301, codex_fetcher=fake_fetch)
        self.assertIn("85% left", out2)
        self.assertEqual(len(calls), 2)
        # Within the 60s backoff window, no fetch happens.
        M.workers(self.cfg, now_ts=t0 + 330, codex_fetcher=fake_fetch)
        self.assertEqual(len(calls), 2)
        # After 60s, a 2nd failure backs off for 120s (exponential).
        M.workers(self.cfg, now_ts=t0 + 362, codex_fetcher=fake_fetch)
        self.assertEqual(len(calls), 3)
        M.workers(self.cfg, now_ts=t0 + 450, codex_fetcher=fake_fetch)
        self.assertEqual(len(calls), 3)
        # HTTP 429 with Retry-After: 180 blocks even --refresh until the wait elapses.
        mode[0] = "429"
        M.workers(self.cfg, now_ts=t0 + 490, codex_fetcher=fake_fetch)
        self.assertEqual(len(calls), 4)
        M.workers(self.cfg, refresh=True, now_ts=t0 + 600, codex_fetcher=fake_fetch)
        self.assertEqual(len(calls), 4)
        mode[0] = "ok"
        M.workers(self.cfg, refresh=True, now_ts=t0 + 671, codex_fetcher=fake_fetch)
        self.assertEqual(len(calls), 5)

    def test_workers_json_surfaces_quota_error_when_no_snapshot(self):
        import urllib.error
        (self.home / "auth.json").write_text(json.dumps({
            "auth_mode": "chatgpt", "tokens": {"access_token": "tok", "account_id": "acc"}}))
        t0 = time.time()

        def failing(home):
            raise urllib.error.HTTPError(M.CODEX_USAGE_URL, 401, "Unauthorized", {}, None)

        view = json.loads(M.workers(self.cfg, as_json=True, now_ts=t0, codex_fetcher=failing))
        by_name = {w["name"]: w for w in view["workers"]}
        self.assertIsNone(by_name["a"]["left_percent"])
        self.assertEqual(by_name["a"]["error"], "HTTP Error 401: Unauthorized")
        self.assertIsNone(by_name["b"]["error"])  # no auth token: not probed, still no data

    @staticmethod
    def go_usage():
        return {"usage": {
            "rolling": {"status": "ok", "percent": 20, "resetsAt": "2030-01-01T05:00:00Z"},
            "weekly": {"status": "ok", "percent": 70, "resetsAt": "2030-01-07T00:00:00Z"},
            "monthly": {"status": "ok", "percent": 45, "resetsAt": "2030-02-01T00:00:00Z"},
        }}

    def test_opencode_go_fetch_uses_go_endpoint_and_tightest_remaining_window(self):
        key = self.root / "go.key"
        key.write_text("oc_sk_fixture\n")
        opener = unittest.mock.Mock(return_value=io.BytesIO(json.dumps(self.go_usage()).encode()))
        snapshot = M.fetch_opencode_go_usage(str(key), opener=opener)
        req = opener.call_args.args[0]
        self.assertEqual(req.full_url, "https://opencode.ai/inference/go/v1/usage")
        self.assertEqual(req.get_header("Authorization"), "Bearer oc_sk_fixture")
        self.assertNotIn("Authorization", req.headers)  # Do not forward the key on redirects.
        self.assertEqual([(w["label"], w["left_percent"]) for w in snapshot["windows"]],
                         [("5h", 80), ("7d", 30), ("month", 55)])
        self.assertEqual(snapshot["left_percent"], 30)
        self.assertEqual(snapshot["resets_at"], snapshot["windows"][1]["resets_at"])
        self.assertFalse(snapshot["reached"])

    def test_wrong_provider_key_is_rejected_before_a_request(self):
        key = self.root / "misconfigured.key"
        opener = unittest.mock.Mock()
        for fetch, value in ((M.fetch_deepseek_balance, "oc_sk_fixture"), (M.fetch_opencode_go_usage, "sk-fixture")):
            key.write_text(value)
            with self.assertRaises(ValueError):
                fetch(str(key), opener=opener)
        opener.assert_not_called()

    def test_opencode_go_uses_last_exhausted_reset(self):
        body = self.go_usage()
        for name in ("weekly", "rolling"):
            body["usage"][name].update(status="rate-limited", percent=100)
        snap = M.parse_opencode_go_usage(body)
        self.assertTrue(snap["reached"])
        self.assertEqual(snap["resets_at"], snap["windows"][1]["resets_at"])

    def test_opencode_go_rejects_malformed_meters(self):
        for change in ({"percent": True}, {"percent": -1}, {"percent": 101}, {"percent": "0"},
                       {"status": "unknown"}, {"resetsAt": "later"}):
            body = self.go_usage()
            body["usage"]["weekly"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                M.parse_opencode_go_usage(body)
        with self.assertRaises(ValueError):
            M.parse_opencode_go_usage({"usage": {}})

    def test_go_and_legacy_deepseek_cache_separately_even_at_the_same_key_path(self):
        worker = {"type": "claude", "balanceKeyFile": str(self.root / "key")}
        cfg = {"runsDir": str(self.root), "workers": {
            "native": worker, "go": dict(worker, balanceProvider="opencode-go", billing="subscription")}}
        cash = {"available": True, "currency": "CNY", "total": 1.0}
        native = unittest.mock.Mock(return_value=cash)
        now = 1893456000
        snap = M.parse_opencode_go_usage(self.go_usage(), now_ts=now)
        with unittest.mock.patch.object(M, "fetch_opencode_go_usage", return_value=snap) as go:
            for ts in (now, now + 1):
                result = json.loads(M.workers(cfg, as_json=True, now_ts=ts, balance_fetcher=native))
                by_name = {w["name"]: w for w in result["workers"]}
                self.assertEqual(by_name["native"]["balance_provider"], "deepseek")
                self.assertEqual(by_name["native"]["balance"], cash)
                self.assertIsNone(by_name["native"]["left_percent"])
                self.assertEqual(by_name["go"]["balance_provider"], "opencode-go")
                self.assertIsNone(by_name["go"]["balance"])
                self.assertEqual(by_name["go"]["left_percent"], 30)
            native.assert_called_once()
            go.assert_called_once()

    def test_fetch_deepseek_balance_parses_currencies_and_rejects_malformed(self):
        import urllib.error
        key_file = self.root / "deepseek.key"
        key_file.write_text("  sk-test-balance-000  \n")
        seen_reqs = []

        def make_opener(payload):
            raw = json.dumps(payload).encode("utf-8")

            def opener(req, timeout=None):
                seen_reqs.append((req.full_url, req.get_header("Authorization"), req.get_header("Accept"), timeout))
                return io.BytesIO(raw)

            return opener

        cny = M.fetch_deepseek_balance(str(key_file), opener=make_opener({
            "is_available": True,
            "balance_infos": [{"currency": "CNY", "total_balance": "103.20", "granted_balance": "3.20", "topped_up_balance": "100.00"}],
        }))
        self.assertEqual(cny, {"available": True, "currency": "CNY", "total": 103.2})
        self.assertEqual(seen_reqs[0], (M.DEEPSEEK_BALANCE_URL, "Bearer sk-test-balance-000", "application/json", M.QUOTA_LIVE_TIMEOUT))

        usd = M.fetch_deepseek_balance(str(key_file), opener=make_opener({
            "is_available": True,
            "balance_infos": [{"currency": "USD", "total_balance": "5.00"}],
        }))
        self.assertEqual(usd, {"available": True, "currency": "USD", "total": 5.0})

        unavail = M.fetch_deepseek_balance(str(key_file), opener=make_opener({
            "is_available": False,
            "balance_infos": [{"currency": "CNY", "total_balance": "-1.25"}],
        }))
        self.assertEqual(unavail, {"available": False, "currency": "CNY", "total": -1.25})

        for bad_body in (
            [],
            {},
            {"is_available": "true", "balance_infos": [{"currency": "CNY", "total_balance": "1.00"}]},
            {"is_available": True, "balance_infos": []},
            {"is_available": True, "balance_infos": ["bad"]},
            {"is_available": True, "balance_infos": [{"currency": "", "total_balance": "1.00"}]},
            {"is_available": True, "balance_infos": [{"currency": "CNY", "total_balance": "not-a-number"}]},
            {"is_available": True, "balance_infos": [{"currency": "CNY", "total_balance": "nan"}]},
            {"is_available": True, "balance_infos": [{"currency": "CNY", "total_balance": True}]},
        ):
            with self.assertRaises(ValueError):
                M.fetch_deepseek_balance(str(key_file), opener=make_opener(bad_body))

        err_stream = io.BytesIO(b"rate limited")

        def failing_opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {"Retry-After": "30"}, err_stream)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            M.fetch_deepseek_balance(str(key_file), opener=failing_opener)
        self.assertEqual(ctx.exception.code, 429)
        self.assertTrue(err_stream.closed)

    def test_balance_cache_keeps_last_good_snapshot_backs_off_and_formats_workers(self):
        import urllib.error
        key_file = self.root / "ds.key"
        key_file.write_text("sk-fake-key\n")
        # Old cache format without a "balance" section must still load cleanly.
        (self.root / ".quota-cache.json").write_text(json.dumps({"version": 1, "codex": {}, "agy": {}}))
        cfg = {
            "runsDir": str(self.root),
            "workers": {
                "dsd": {"type": "claude", "command": "/bin/echo", "billing": "metered", "balanceKeyFile": str(key_file)},
                "dsd-r": {"type": "claude", "command": "/bin/echo", "billing": "metered", "balanceKeyFile": str(key_file)},
                "plain": {"type": "claude", "command": "/bin/echo", "billing": "metered"},
            },
        }
        t0 = time.time()
        calls = []
        mode = ["cny"]

        def fake_balance(path):
            calls.append(path)
            if mode[0] == "cny":
                return {"available": True, "currency": "CNY", "total": 103.2}
            if mode[0] == "usd_unavail":
                return {"available": False, "currency": "USD", "total": 0.0}
            if mode[0] == "eur":
                return {"available": True, "currency": "EUR", "total": 12.5}
            if mode[0] == "neg":
                return {"available": False, "currency": "CNY", "total": -1.25}
            if mode[0] == "429":
                raise urllib.error.HTTPError(M.DEEPSEEK_BALANCE_URL, 429, "Too Many Requests", {"Retry-After": "180"}, None)
            raise OSError("network down")

        # Initial JSON fetch deduplicates shared balanceKeyFile and includes balance (null when unset).
        view = json.loads(M.workers(cfg, as_json=True, now_ts=t0, balance_fetcher=fake_balance))
        self.assertEqual(calls, [str(key_file)])
        by_name = {w["name"]: w for w in view["workers"]}
        self.assertEqual(by_name["dsd"]["balance"], {"available": True, "currency": "CNY", "total": 103.2})
        self.assertEqual(by_name["dsd-r"]["balance"], {"available": True, "currency": "CNY", "total": 103.2})
        self.assertIsNone(by_name["plain"]["balance"])

        # Plain text hits cache and prints `balance ¥103.20` in place of `-`.
        text = M.workers(cfg, now_ts=t0 + 10, balance_fetcher=fake_balance)
        self.assertEqual(len(calls), 1)
        rows = [l for l in text.splitlines() if not l.startswith("disk:")]
        self.assertEqual(rows[0].split("\t")[-1], "balance ¥103.20")
        self.assertEqual(rows[2].split("\t")[-1], "-")

        # After 5m TTL, transient error keeps the last good snapshot and backs off for 60s.
        mode[0] = "err"
        text2 = M.workers(cfg, now_ts=t0 + 301, balance_fetcher=fake_balance)
        self.assertIn("balance ¥103.20", text2)
        self.assertEqual(len(calls), 2)
        M.workers(cfg, now_ts=t0 + 330, balance_fetcher=fake_balance)
        self.assertEqual(len(calls), 2)

        # Second failure backs off for 120s.
        M.workers(cfg, now_ts=t0 + 362, balance_fetcher=fake_balance)
        self.assertEqual(len(calls), 3)
        M.workers(cfg, now_ts=t0 + 450, balance_fetcher=fake_balance)
        self.assertEqual(len(calls), 3)

        # HTTP 429 with Retry-After blocks even --refresh while preserving the last good snapshot.
        mode[0] = "429"
        M.workers(cfg, now_ts=t0 + 490, balance_fetcher=fake_balance)
        self.assertEqual(len(calls), 4)
        text3 = M.workers(cfg, refresh=True, now_ts=t0 + 600, balance_fetcher=fake_balance)
        self.assertEqual(len(calls), 4)
        self.assertIn("balance ¥103.20", text3)

        # Recovery updates snapshot: USD unavailable, other currency, and negative CNY.
        mode[0] = "usd_unavail"
        text4 = M.workers(cfg, refresh=True, now_ts=t0 + 671, balance_fetcher=fake_balance)
        self.assertEqual(len(calls), 5)
        self.assertEqual([l for l in text4.splitlines() if not l.startswith("disk:")][0].split("\t")[-1], "balance $0.00 (unavailable)")

        mode[0] = "eur"
        text5 = M.workers(cfg, refresh=True, now_ts=t0 + 672, balance_fetcher=fake_balance)
        self.assertEqual([l for l in text5.splitlines() if not l.startswith("disk:")][0].split("\t")[-1], "balance EUR 12.50")

        mode[0] = "neg"
        text6 = M.workers(cfg, refresh=True, now_ts=t0 + 673, balance_fetcher=fake_balance)
        self.assertEqual([l for l in text6.splitlines() if not l.startswith("disk:")][0].split("\t")[-1], "balance -¥1.25 (unavailable)")


class Pricing(unittest.TestCase):
    def test_price_for_ignores_context_suffix(self):
        self.assertIs(M.price_for(PRICES, "deepseek-flash[1m]"), PRICES["deepseek-flash"])
        self.assertIsNone(M.price_for(PRICES, "no-such-model"))

    def test_codex_long_context_rate_per_request(self):
        with tempfile.TemporaryDirectory() as d:
            home, task = pathlib.Path(d, "home"), pathlib.Path(d, "task")
            (home / "sessions").mkdir(parents=True)
            task.mkdir()
            (task / "log.txt").write_text("session id: s1\n")
            over = PRICES["gpt-6-astra"]["long_context_over"] + 1
            lines = [json.dumps({"payload": {"model": "gpt-6-astra"}}),
                     json.dumps({"payload": {"type": "token_count", "info": {
                         "total_token_usage": {"total_tokens": over + 10},
                         "last_token_usage": {"input_tokens": over, "cached_input_tokens": 0, "output_tokens": 10}}}})]
            (home / "sessions/rollout-x-s1.jsonl").write_text("\n".join(lines))
            u = M.usage_codex(str(task), str(home), PRICES, "metered")
            long = PRICES["gpt-6-astra"]["long"]
            self.assertAlmostEqual(u["usd"], round((over * long["input"] + 10 * long["output"]) / 1e6, 4), places=4)

    def test_codex_without_session_id_has_no_usage(self):
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "log.txt").write_text("no header here\n")
            self.assertIsNone(M.usage_codex(d, d, PRICES, "metered"))

    def test_codex_billing_follows_login(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(M.codex_billing(d), "metered")  # no auth.json: assume an API key
            pathlib.Path(d, "auth.json").write_text(json.dumps({"auth_mode": "chatgpt"}))
            self.assertEqual(M.codex_billing(d), "subscription")
            pathlib.Path(d, "auth.json").write_text(json.dumps({"auth_mode": "apikey"}))
            self.assertEqual(M.codex_billing(d), "metered")

    def _claude_usage(self, result):
        with tempfile.TemporaryDirectory() as d:
            pathlib.Path(d, "stream.jsonl").write_text(result)
            started = datetime.datetime(2026, 11, 7, 12, 0, tzinfo=datetime.timezone.utc)  # Saturday: off-peak
            return M.usage_claude(d, PRICES, "metered", started), pathlib.Path(d, "result.md").read_text()

    def test_claude_plain_json_output_is_read(self):
        u, text = self._claude_usage(json.dumps({"result": "hi", "modelUsage": {
            "deepseek-flash": {"inputTokens": 1000000, "outputTokens": 0, "cacheReadInputTokens": 0}}}))
        self.assertEqual(text, "hi")
        self.assertAlmostEqual(u["usd"], PRICES["deepseek-flash"]["input"], places=4)
        self.assertFalse(u["peak"])

    def test_claude_known_model_falls_back_to_claude_codes_cost(self):
        u, _ = self._claude_usage(json.dumps({"type": "result", "result": "", "modelUsage": {
            "some-claude-model": {"inputTokens": 10, "outputTokens": 10, "costUSD": 0.42, "costBasis": "list"}}}))
        self.assertEqual(u["usd"], 0.42)

    def test_claude_unpriced_model_has_no_cost(self):
        u, _ = self._claude_usage(json.dumps({"type": "result", "result": "", "modelUsage": {
            "mystery": {"inputTokens": 10, "outputTokens": 10, "costUSD": 9.9, "costBasis": "unknown"}}}))
        self.assertIsNone(u["usd"])
        self.assertEqual(u["input"], 10)

    def test_cached_input_counts_toward_input(self):
        u, _ = self._claude_usage(json.dumps({"type": "result", "result": "", "modelUsage": {
            "deepseek-flash": {"inputTokens": 100, "cacheReadInputTokens": 900, "cacheCreationInputTokens": 0, "outputTokens": 0}}}))
        self.assertEqual((u["input"], u["cached"]), (1000, 900))


class Runs(unittest.TestCase):
    def test_codex_worker_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            home = pathlib.Path(d, "codex-home")
            (home / "sessions/2026").mkdir(parents=True)
            (home / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt"}))
            rollout = home / "sessions/2026/rollout-x-abc.jsonl"
            # The fake codex records its CODEX_HOME, writes the -o file, and leaves a rollout with usage.
            codex = fake_cli(d, "codex", f"""cat >/dev/null
out=""; while [ $# -gt 0 ]; do [ "$1" = "-o" ] && out="$2"; shift; done
echo "session id: abc"
echo "$CODEX_HOME" > "{d}/seen-home"
printf '%s\\n' '{{"payload":{{"model":"gpt-6-astra"}}}}' '{{"payload":{{"type":"token_count","info":{{"total_token_usage":{{"total_tokens":110}},"last_token_usage":{{"input_tokens":100,"cached_input_tokens":0,"output_tokens":10}}}}}}}}' > "{rollout}"
echo "all done" > "$out"
""")
            task = make_task(d)
            cfg = {"runsDir": d, "workers": {"cx": {"type": "codex", "codexHome": str(home), "command": codex}}}
            self.assertEqual(M.run(cfg, "cx", str(task), d), 0)
            self.assertEqual((task / "status").read_text().strip(), "done")
            self.assertEqual((task / "result.md").read_text().strip(), "all done")
            self.assertEqual(pathlib.Path(d, "seen-home").read_text().strip(), str(home))
            u = json.loads((task / "usage").read_text())
            self.assertEqual((u["model"], u["input"], u["output"], u["billing"]), ("gpt-6-astra", 100, 10, "subscription"))
            self.assertIn("session id: abc", (task / "log.txt").read_text())

    def test_an_error_word_in_the_echoed_prompt_is_not_the_failure(self):
        # codex copies the prompt into its log; a brief that mentions ENOSPC must not read as a full disk
        with tempfile.TemporaryDirectory() as d:
            worker = fake_cli(d, "w", "cat >&2\necho 'ERROR: You hit your usage limit.' >&2\nexit 1\n")
            task = make_task(d)
            (task / "prompt.md").write_text("# t\n- Check the ENOSPC path and the error handling.\n")
            M.run({"runsDir": d, "workers": {"w": {"type": "claude", "command": worker}}}, "w", str(task), d)
            self.assertEqual((task / "status").read_text().strip(), "failed: ERROR: You hit your usage limit.")

    def test_worker_failure_is_recorded(self):
        with tempfile.TemporaryDirectory() as d:
            bad = fake_cli(d, "bad", "cat >/dev/null\necho boom >&2\nexit 7\n")
            task = make_task(d)
            cfg = {"runsDir": d, "workers": {"b": {"type": "claude", "command": bad}}}
            self.assertEqual(M.run(cfg, "b", str(task), d), 7)
            self.assertEqual((task / "status").read_text().strip(), "failed: exit 7")
            self.assertEqual(M.read_meta(str(task))["exit"], "7")
            self.assertIn("boom", (task / "log.txt").read_text())

    def test_args_and_cwd_reach_the_worker(self):
        with tempfile.TemporaryDirectory() as d:
            work = pathlib.Path(d, "repo")
            work.mkdir()
            spy = fake_cli(d, "spy", f'cat >/dev/null\necho "$@" > "{d}/args"\npwd -P > "{d}/cwd"\n')
            task = make_task(d)
            cfg = {"runsDir": d, "workers": {"s": {"type": "claude", "command": spy, "args": ["--model", "x"]}}}
            M.run(cfg, "s", str(task), str(work))
            self.assertEqual(pathlib.Path(d, "args").read_text().split(),
                             ["-p", "--output-format", "stream-json", "--verbose", "--model", "x"])
            self.assertEqual(pathlib.Path(d, "cwd").read_text().strip(), os.path.realpath(work))

    def test_meta_records_session_and_pid(self):
        with tempfile.TemporaryDirectory() as d:
            ok = fake_cli(d, "ok", "cat >/dev/null\n")
            task = make_task(d)
            os.environ["CLAUDE_CODE_SESSION_ID"] = "sess-1"
            try:
                M.run({"runsDir": d, "workers": {"o": {"type": "claude", "command": ok}}}, "o", str(task), d)
            finally:
                del os.environ["CLAUDE_CODE_SESSION_ID"]
            meta = M.read_meta(str(task))
            self.assertEqual(meta["session"], "sess-1")
            self.assertTrue(int(meta["pid"]) > 0)
            self.assertIn("finished", meta)

    def test_unknown_worker_and_type_exit(self):
        with tempfile.TemporaryDirectory() as d:
            task = make_task(d)
            with self.assertRaises(SystemExit):
                M.run({"runsDir": d, "workers": {}}, "ghost", str(task), d)
            with self.assertRaises(SystemExit):
                M.run({"runsDir": d, "workers": {"x": {"type": "cli"}}}, "x", str(task), d)


class Failures(unittest.TestCase):
    def test_enospc_says_disk_full_and_how_to_resume(self):
        with tempfile.TemporaryDirectory() as d:
            bad = fake_cli(d, "bad", "cat >/dev/null\necho \"Error: ENOSPC: no space left on device, write\" >&2\n"
                                     "echo 'error: later noise' >&2\nexit 1\n")
            task = make_task(d)
            cfg = {"runsDir": d, "workers": {"b": {"type": "claude", "command": bad}}}
            self.assertEqual(M.run(cfg, "b", str(task), d), 1)
            self.assertRegex((task / "status").read_text(), r"^failed: disk full \(ENOSPC\), [\d.]+G free on /")
            meta = M.read_meta(str(task))
            self.assertEqual(meta["last_error"], "Error: ENOSPC: no space left on device, write")
            self.assertEqual(meta["log_path"], os.path.abspath(task / "log.txt"))
            self.assertIn(f" run b {os.path.abspath(task)} {d}", (task / "result.md").read_text())

    def test_failed_status_names_the_last_error_without_secrets(self):
        with tempfile.TemporaryDirectory() as d:
            cx = fake_cli(d, "codex", "cat >/dev/null\necho 'Traceback (most recent call last):'\n"
                                      "echo 'ValueError: bad key sk-abc123XYZ for Bearer eyJhbGciOi'\necho done.\nexit 2\n")
            task = make_task(d)
            cfg = {"runsDir": d, "workers": {"cx": {"type": "codex", "codexHome": d, "command": cx}}}
            self.assertEqual(M.run(cfg, "cx", str(task), d), 2)
            self.assertEqual((task / "status").read_text().strip(), "failed: ValueError: bad key sk-*** for Bearer ***")
            self.assertEqual(M.read_meta(str(task))["log_path"], os.path.abspath(task / "log.txt"))

    def test_claude_error_result_is_the_reason(self):
        with tempfile.TemporaryDirectory() as d:
            bad = fake_cli(d, "bad", "cat >/dev/null\n"
                                     "echo '{\"type\":\"result\",\"is_error\":true,\"result\":\"API Error: 429 rate limit exceeded\"}'\nexit 1\n")
            task = make_task(d)
            cfg = {"runsDir": d, "workers": {"b": {"type": "claude", "command": bad}}}
            self.assertEqual(M.run(cfg, "b", str(task), d), 1)
            self.assertEqual((task / "status").read_text().strip(), "failed: API Error: 429 rate limit exceeded")
            self.assertEqual(M.read_meta(str(task))["log_path"], os.path.abspath(task / "stream.jsonl"))

    def test_reason_is_short_and_redacted(self):
        self.assertEqual(len(M.short("error " * 100)), 160)
        self.assertEqual(M.redact("token=abc ghp_XYZ123 xoxb-1-2 api_key: k"), "token=*** ghp_*** xoxb-*** api_key: ***")


class WorkerReport(unittest.TestCase):
    def launch(self, d, report, check=None, exit_code=0):
        worker = fake_cli(d, "w", f"cat >/dev/null\ncat > report.json <<'EOF'\n{json.dumps({'type': 'result', 'result': report})}\nEOF\n"
                                  f"cat report.json\nrm report.json\nexit {exit_code}\n")
        task = make_task(d)
        return M.run({"runsDir": d, "workers": {"w": {"type": "claude", "command": worker}}}, "w", str(task), d, check=check), task

    def test_a_blocked_worker_fails_without_the_check_and_cancels_dependents(self):
        for word in ("BLOCKED", "NEEDS_CONTEXT"):
            with tempfile.TemporaryDirectory() as d:
                marker = pathlib.Path(d, "check-ran")
                rc, task = self.launch(d, f"\nStatus: {word}\nNo schema was given.", check=f"touch {marker}")
                self.assertEqual(rc, 1)
                self.assertFalse(marker.exists())
                self.assertEqual((task / "status").read_text().strip(), f"failed: worker reported {word}")
                meta = M.read_meta(str(task))
                self.assertEqual(meta["check"], f"skipped: the worker reported {word}")
                self.assertEqual(meta["last_error"], f"worker reported {word}")
                self.assertEqual(meta["log_path"], os.path.abspath(task / "result.md"))
                self.assertEqual(M.dep_state(str(task.parent / "B"), ["A"]), "broken: A failed")

    def test_only_the_reports_first_line_counts(self):
        with tempfile.TemporaryDirectory() as d:
            rc, task = self.launch(d, "Status: DONE\nThe brief said to report:\nStatus: BLOCKED\n", check="true")
            self.assertEqual((rc, (task / "status").read_text().strip()), (0, "done"))
            self.assertEqual(M.read_meta(str(task))["check"], "pass")

    def test_a_decorated_status_line_counts_and_prose_does_not(self):
        with tempfile.TemporaryDirectory() as d:
            for text, want in (("**Status: BLOCKED**\n", "BLOCKED"), ("Status: BLOCKED by nothing, all fine\n", None),
                               ("Status: DONE_WITH_CONCERNS\n", None), ("", None)):
                pathlib.Path(d, "result.md").write_text(text)
                self.assertEqual(M.reported_stop(d), want, text)

    def test_the_check_records_when_it_waits_and_when_it_starts(self):
        with tempfile.TemporaryDirectory() as d:
            rc, task = self.launch(d, "Status: DONE", check="true")
            keys = [line.split("=")[0] for line in (task / "meta").read_text().splitlines()]
            self.assertLess(keys.index("worker_exited"), keys.index("check_waiting"))
            self.assertLess(keys.index("check_waiting"), keys.index("check_started"))


class Watch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.run_dir = pathlib.Path(self.tmp.name, "run")
        for name, value in (("QUEUE_POLL_S", 0.01), ("WATCH_GRACE_S", 0.05)):
            patcher = unittest.mock.patch.object(M, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def task(self, tid, status="running", kind="codex", silent=3600, pid=None, extra="", log_text=None):
        t = self.run_dir / tid
        t.mkdir(parents=True)
        (t / "status").write_text(status + "\n")
        started = datetime.datetime.fromtimestamp(time.time() - 7200).strftime("%Y-%m-%d %H:%M:%S")
        (t / "meta").write_text(f"worker=w1\ntype={kind}\npid={pid or os.getpid()}\nstarted={started}\n{extra}")
        log = t / ("stream.jsonl" if kind in M.STREAM_TYPES else "log.txt")
        log.write_text("first line\nlast line token=abc\n" if log_text is None else log_text)
        os.utime(log, (time.time() - silent,) * 2)
        return t

    def watch(self, stall_min=10):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(M.watch(str(self.run_dir), stall_min), 0)
        return out.getvalue()

    def finish_soon(self, t):
        timer = threading.Timer(0.2, lambda: (t / "status").write_text("done\n"))
        timer.start()
        self.addCleanup(timer.join)

    def test_a_silent_worker_is_reported_once_until_it_speaks_and_stops_again(self):
        t = self.task("a", kind="claude")
        out = self.watch()
        self.assertRegex(out, r"stalled: a on w1, silent for 60m\d\ds")
        self.assertIn(os.path.abspath(t / "stream.jsonl"), out)
        self.assertIn("last line token=***", out)
        self.assertEqual((t / "status").read_text().strip(), "running")  # nothing was stopped
        self.finish_soon(t)
        self.assertTrue(self.watch().startswith("all tasks finished"))  # the same silence is not news
        (t / "status").write_text("running\n")
        os.utime(t / "stream.jsonl", (time.time() - 1800,) * 2)
        self.assertIn("stalled: a", self.watch())

    def test_quiet_phases_queued_tasks_and_dead_runners_are_not_stalls(self):
        check = self.task("check", extra="worker_exited=x\ncheck_started=x\n")
        self.task("queued", status="queued, w1 runs 3 of 3")
        self.task("dead", pid=999999)
        self.task("fresh", silent=5)
        for name in ("queued", "fresh"):
            self.finish_soon(self.run_dir / name)
        self.finish_soon(check)
        out = self.watch()
        self.assertNotIn("stalled", out)
        self.assertIn("dead: failed: lost", out)

    def test_it_waits_for_a_launched_task_then_gives_up_on_one_never_started(self):
        (self.run_dir / "never").mkdir(parents=True)
        self.assertIn("never: not started", self.watch())

    def test_the_cli_needs_no_config_and_reads_the_threshold(self):
        import subprocess
        self.task("a", silent=120)
        r = subprocess.run([sys.executable, str(ROOT / "skills/muster/muster.py"), "watch", str(self.run_dir), "--stall-min", "1"],
                           env=dict(os.environ, MUSTER_CONFIG="/nonexistent/config.json"), capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("stalled: a", r.stdout)

    def test_high_context_is_reported_once_and_skipped_when_window_unknown(self):
        t = self.task("a", silent=5)
        u = self.task("b", silent=5)
        (t / "ctx").write_text(json.dumps({"now": 663_000, "peak": 663_000, "window": 828_000}))
        (u / "ctx").write_text(json.dumps({"now": 900_000, "peak": 900_000, "window": None}))
        out = self.watch()
        self.assertIn("a on w1, ctx 663k / 828k (80%)", out)
        self.assertIn("split the task or cancel it if it is still reading broadly", out)
        self.assertNotIn("b on w1", out)
        self.assertEqual(M.read_meta(str(t)).get("ctx_reported"), "1")
        self.assertIsNone(M.read_meta(str(u)).get("ctx_reported"))
        self.assertEqual((t / "status").read_text().strip(), "running")  # watch stops nothing
        # Second watch does not report the same task again.
        self.finish_soon(t)
        self.finish_soon(u)
        out2 = self.watch()
        self.assertTrue(out2.startswith("all tasks finished"))
        self.assertNotIn("ctx 663k", out2)

    def test_stall_report_names_open_call_for_codex(self):
        log = (
            "exec\n"
            '/bin/zsh -lc "make lint" in /some/dir\n'
            " succeeded in 120ms:\n"
            "ok\n"
            "exec\n"
            "bash -lc 'make check' in /some/dir\n"
            " exited 1 in 2.3s:\n"
            "err\n"
            "exec\n"
            '/bin/zsh -lc "make test token=s3cr3t" in /some/dir\n'
            "hook: PreToolUse Completed\n"
        )
        self.task("codex-open", kind="codex", log_text=log)
        lines = self.watch().splitlines()
        self.assertRegex(lines[0], r"^stalled: codex-open on w1,")
        self.assertEqual(lines[1], "running: make test token=***")
        self.assertTrue(lines[2].startswith("log: "))
        self.assertNotIn("make lint", lines[1])
        self.assertNotIn("make check", lines[1])

    def test_stall_report_names_open_call_for_claude(self):
        log = "\n".join([
            "not valid json",
            json.dumps({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "make lint"}},
            ]}}),
            json.dumps({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "ok"},
            ]}}),
            json.dumps({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "make test"}},
            ]}}),
        ]) + "\n"
        self.task("claude-open", kind="claude", log_text=log)
        lines = self.watch().splitlines()
        self.assertRegex(lines[0], r"^stalled: claude-open on w1,")
        self.assertEqual(lines[1], "running: Bash: make test")
        self.assertTrue(lines[2].startswith("log: "))
        self.assertNotIn("make lint", lines[1])

        no_cmd = self.task("claude-read", kind="claude", silent=5, log_text=json.dumps({
            "type": "assistant",
            "message": {"content": [{"type": "tool_use", "id": "t3", "name": "Read", "input": {"file_path": "/some/file"}}]},
        }) + "\n")
        self.assertEqual(M.open_call(str(no_cmd), {"type": "claude"}), "Read")

    def test_stall_report_names_open_call_for_agy(self):
        log = "\n".join([
            "{broken",
            json.dumps({"event": "step_update", "step_update": {
                "step_index": 1, "state": "ACTIVE", "step_type": "tool", "tool_name": "run_command",
                "tool_info": {"name": "run_command", "parameters": {"CommandLine": "make lint"}},
            }}),
            json.dumps({"event": "step_update", "step_update": {
                "step_index": 1, "state": "DONE", "step_type": "tool", "tool_name": "run_command",
                "tool_info": {"name": "run_command", "parameters": {"CommandLine": "make lint"}},
            }}),
            json.dumps({"event": "step_update", "step_update": {
                "step_index": 2, "state": "ACTIVE", "step_type": "tool", "tool_name": "run_command",
                "tool_info": {"name": "run_command", "parameters": {"CommandLine": "make test"}},
            }}),
        ]) + "\n"
        self.task("agy-open", kind="agy", log_text=log)
        lines = self.watch().splitlines()
        self.assertRegex(lines[0], r"^stalled: agy-open on w1,")
        self.assertEqual(lines[1], "running: run_command: make test")
        self.assertTrue(lines[2].startswith("log: "))
        self.assertNotIn("make lint", lines[1])

        lower_cmd = self.task("agy-lower", kind="agy", silent=5, log_text=json.dumps({
            "event": "step_update",
            "step_update": {
                "step_index": 0, "state": "ACTIVE", "step_type": "tool", "tool_name": "shell",
                "tool_info": {"name": "shell", "parameters": {"command": "pytest"}},
            },
        }) + "\n")
        self.assertEqual(M.open_call(str(lower_cmd), {"type": "agy"}), "shell: pytest")

        no_cmd = self.task("agy-read", kind="agy", silent=5, log_text=json.dumps({
            "event": "step_update",
            "step_update": {
                "step_index": 0, "state": "ACTIVE", "step_type": "tool", "tool_name": "read_file",
                "tool_info": {"name": "read_file", "parameters": {"Path": "/some/file"}},
            },
        }) + "\n")
        self.assertEqual(M.open_call(str(no_cmd), {"type": "agy"}), "read_file")

    def test_stall_report_when_all_calls_finished(self):
        self.task("a-codex", kind="codex", log_text=(
            "exec\n"
            '/bin/zsh -lc "make build" in /some/dir\n'
            " succeeded in 1.0s:\n"
            "done\n"
        ))
        self.task("b-claude", kind="claude", log_text="\n".join([
            json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "earlier"}]}}),
            json.dumps({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "make build"}},
            ]}}),
            json.dumps({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "ok"},
            ]}}),
        ]) + "\n")
        self.task("c-agy", kind="agy", log_text="\n".join([
            json.dumps({"event": "step_update", "step_update": {
                "step_index": 0, "state": "ACTIVE", "step_type": "tool", "tool_name": "read_file",
            }}),
            json.dumps({"event": "step_update", "step_update": {
                "step_index": 0, "state": "ERROR", "step_type": "tool", "tool_name": "read_file",
            }}),
            json.dumps({"event": "step_update", "step_update": {
                "step_index": 1, "state": "ACTIVE", "step_type": "tool", "tool_name": "run_command",
                "tool_info": {"name": "run_command", "parameters": {"CommandLine": "make build"}},
            }}),
            json.dumps({"event": "step_update", "step_update": {
                "step_index": 1, "state": "DONE", "step_type": "tool", "tool_name": "run_command",
            }}),
        ]) + "\n")
        out = self.watch()
        running_lines = [ln for ln in out.splitlines() if ln.startswith("running: ")]
        self.assertEqual(running_lines, ["running: no open tool call (the worker itself is silent)"] * 3)
        self.assertIsNone(M.open_call(str(self.run_dir / "missing"), {"type": "codex"}))


class MoreGuards(unittest.TestCase):
    def test_only_resolves_symlinks(self):
        with tempfile.TemporaryDirectory() as d:
            real = pathlib.Path(d, "work-repo")
            real.mkdir()
            link = pathlib.Path(d, "elsewhere")
            link.symlink_to(real)
            cfg = {"only": {"w": [str(pathlib.Path(os.path.realpath(d), "work-*"))]}}
            self.assertTrue(M.allowed_here(cfg, "w", str(link)))
            self.assertTrue(M.allowed_here(cfg, "free", "/anywhere"))  # not fenced

    def test_per_worker_cap_beats_type_cap(self):
        with tempfile.TemporaryDirectory() as d:
            ok = fake_cli(d, "ok", "cat >/dev/null\n")
            task = make_task(d)
            cfg = {"runsDir": d, "workers": {"w": {"type": "claude", "command": ok}}, "caps": {"claude": 0, "w": 1}}
            self.assertEqual(M.run(cfg, "w", str(task), d), 0)  # type cap 0 would refuse; the worker's own cap wins


class Clean(unittest.TestCase):
    def test_lists_old_runs_worktrees_and_branches_and_deletes_nothing(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            repo = pathlib.Path(d, "repo")
            repo.mkdir()
            g = lambda *a, cwd=repo: subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                                                    check=True, capture_output=True)
            g("init", "-q", "-b", "main")
            (repo / "a.txt").write_text("a\n")
            g("add", ".")
            g("commit", "-qm", "base")
            done_wt, open_wt = pathlib.Path(d, "repo-done"), pathlib.Path(d, "repo-open")
            g("worktree", "add", "-q", str(done_wt), "-b", "muster/done")
            (done_wt / "b.txt").write_text("b\n")
            g("add", ".", cwd=done_wt)
            g("commit", "-qm", "done work", cwd=done_wt)
            (repo / "other.txt").write_text("o\n")
            g("add", ".")
            g("commit", "-qm", "unrelated work on main")
            g("cherry-pick", "muster/done")  # merged by content, as a rebase or cherry-pick merge leaves it
            self.assertNotEqual(subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", "muster/done", "main"]).returncode, 0)
            g("worktree", "add", "-q", str(open_wt), "-b", "muster/open")
            (open_wt / "c.txt").write_text("c\n")
            g("add", ".", cwd=open_wt)
            g("commit", "-qm", "open work", cwd=open_wt)
            g("branch", "muster/old-merged", "main~1")
            g("branch", "muster/old-merged-2", "main~1")
            runs = pathlib.Path(d, "runs")
            for name, cwd, age in (("20260101-0000-old", repo, 40), ("20261117-0000-new", done_wt, 0)):
                t = runs / name / "task-a"
                t.mkdir(parents=True)
                (t / "status").write_text("done\n")
                (t / "meta").write_text(f"cwd={cwd}\n")
                (t / "stream.jsonl").write_bytes(b"x" * 2_100_000)
                for f in (*t.iterdir(), t, t.parent):
                    os.utime(f, (time.time() - age * 86400,) * 2)
            clean_cfg = {"runsDir": str(runs), "ledger": str(pathlib.Path(d, "ledger.db"))}
            out = M.clean(clean_cfg, days=14)
            self.assertRegex(out, r"20260101-0000-old  40d  2 MB to trim")
            self.assertTrue((runs / "20260101-0000-old" / "task-a" / "stream.jsonl").exists())
            self.assertNotIn("20261117-0000-new", out)
            self.assertRegex(out, r"worktree .*repo-done \[muster/done\]: merged, .*   git -C .* worktree remove")
            self.assertRegex(out, r"worktree .*repo-open \[muster/open\]: 1 commits not in main, .*# keep or check first")
            self.assertIn("all 2 merged branches without a worktree", out)
            # A branch whose own merge commit carries work main lacks is not merged, though `git cherry` shows nothing.
            g("checkout", "-q", "-b", "muster/with-merge", "main~1")
            g("checkout", "-q", "-b", "side", "main~1")
            (repo / "side.txt").write_text("s\n")
            g("add", ".")
            g("commit", "-qm", "side")
            g("checkout", "-q", "muster/with-merge")
            g("merge", "-q", "--no-ff", "-m", "merge side", "side")
            g("branch", "-D", "side")
            g("checkout", "-q", "main")
            self.assertRegex(M.clean(clean_cfg, days=14), r"branch muster/with-merge: \d+ commits not in main")
            self.assertTrue(done_wt.is_dir() and (runs / "20260101-0000-old").is_dir())  # nothing deleted
            self.assertIn("muster/old-merged", subprocess.run(["git", "-C", str(repo), "branch"], capture_output=True, text=True).stdout)

    @staticmethod
    def _init_repo(root):
        import subprocess
        repo = pathlib.Path(root, "repo")
        repo.mkdir()
        def g(*args, cwd=repo):
            return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                                  check=True, capture_output=True, text=True)
        g("init", "-q", "-b", "main")
        (repo / "a.txt").write_text("a\n")
        g("add", ".")
        g("commit", "-qm", "base")
        return repo, g

    def test_symlinks_into_main_checkout_do_not_block_slot_reuse_or_removal(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            repo, g = self._init_repo(d)
            (repo / "deps").mkdir()
            runs = pathlib.Path(d, "runs")
            cfg = {"runsDir": str(runs), "ledger": str(pathlib.Path(d, "ledger.db")), "slots": 1}
            # A merged slot with a shared node_modules link is free and gets reused.
            code, out = M.worktree(cfg, str(repo), "first", now_fn=lambda: 0)
            self.assertEqual(code, 0, out)
            slot = pathlib.Path(out)
            (slot / "node_modules").symlink_to(repo / "deps")
            code, out = M.worktree(cfg, str(repo), "second", now_fn=lambda: 3600)
            self.assertEqual((code, pathlib.Path(out)), (0, slot), out)
            # A link pointing outside the main checkout still counts as a change.
            outside = pathlib.Path(d, "outside")
            outside.mkdir()
            (slot / "elsewhere").symlink_to(outside)
            self.assertEqual(M.uncommitted(str(slot), str(repo)), 1)
            # A merged task worktree with the same link is removed by clean --apply; the target survives.
            wt = pathlib.Path(d, "repo-task")
            g("worktree", "add", "-q", str(wt), "-b", "muster/task")
            (wt / "node_modules").symlink_to(repo / "deps")
            task = runs / "20261130-0000-r" / "task"
            task.mkdir(parents=True)
            (task / "status").write_text("done\n")
            (task / "meta").write_text(f"cwd={wt}\n")
            out = M.clean(cfg, days=14, apply=True, only=str(wt))
            self.assertFalse(wt.exists(), out)
            self.assertTrue((repo / "deps").is_dir())

    def test_apply_removes_merged_and_rebased_and_keeps_unmerged_dirty_running_and_main(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            repo, g = self._init_repo(d)
            # 1. Direct merge worktree (ancestor of main)
            merged_wt = pathlib.Path(d, "repo-merged")
            g("worktree", "add", "-q", str(merged_wt), "-b", "muster/merged")
            (merged_wt / "m.txt").write_text("m\n")
            g("add", ".", cwd=merged_wt)
            g("commit", "-qm", "merged work", cwd=merged_wt)
            g("merge", "-q", "--no-ff", "muster/merged")
            # 2. Rebased/cherry-picked worktree (patch-equivalent, not ancestor)
            rebased_wt = pathlib.Path(d, "repo-rebased")
            g("worktree", "add", "-q", str(rebased_wt), "-b", "muster/rebased")
            (rebased_wt / "r.txt").write_text("r\n")
            g("add", ".", cwd=rebased_wt)
            g("commit", "-qm", "rebased work", cwd=rebased_wt)
            (repo / "main-only.txt").write_text("x\n")
            g("add", ".")
            g("commit", "-qm", "advance main")
            g("cherry-pick", "muster/rebased")
            # 3. Unmerged worktree
            unmerged_wt = pathlib.Path(d, "repo-unmerged")
            g("worktree", "add", "-q", str(unmerged_wt), "-b", "muster/unmerged")
            (unmerged_wt / "u.txt").write_text("u\n")
            g("add", ".", cwd=unmerged_wt)
            g("commit", "-qm", "unmerged work", cwd=unmerged_wt)
            # 4. Dirty (untracked file) merged worktree
            dirty_wt = pathlib.Path(d, "repo-dirty")
            g("worktree", "add", "-q", str(dirty_wt), "-b", "muster/dirty")
            (dirty_wt / "scratch.txt").write_text("untracked\n")
            # 5. Active running task worktree (merged and clean, but live pid)
            running_wt = pathlib.Path(d, "repo-running")
            g("worktree", "add", "-q", str(running_wt), "-b", "muster/running")
            # 6. Non-muster worktree and standalone branches
            other_wt = pathlib.Path(d, "repo-other")
            g("worktree", "add", "-q", str(other_wt), "-b", "feature/keep")
            g("branch", "muster/old-merged", "main~1")
            g("branch", "muster/old-unmerged", "muster/unmerged")
            g("branch", "feature/also-keep", "main~1")

            runs = pathlib.Path(d, "runs")
            done_task = runs / "20260101-0000-done" / "task-a"
            done_task.mkdir(parents=True)
            (done_task / "status").write_text("done\n")
            (done_task / "meta").write_text(f"cwd={repo}\n")
            live_task = runs / "20261130-0000-live" / "task-live"
            live_task.mkdir(parents=True)
            (live_task / "status").write_text("running\n")
            (live_task / "meta").write_text(f"cwd={running_wt}\npid={os.getpid()}\n")
            other_task = runs / "20261130-0000-live" / "task-other"
            other_task.mkdir(parents=True)
            (other_task / "status").write_text("done\n")
            (other_task / "meta").write_text(f"cwd={other_wt}\n")

            cfg = {"runsDir": str(runs), "ledger": str(pathlib.Path(d, "ledger.db"))}
            out = M.clean(cfg, days=14, apply=True)

            # Merged, rebased, and standalone merged muster/* branch are removed
            self.assertFalse(merged_wt.exists())
            self.assertFalse(rebased_wt.exists())
            branches = set(g("for-each-ref", "--format=%(refname:short)", "refs/heads/").stdout.splitlines())
            self.assertNotIn("muster/merged", branches)
            self.assertNotIn("muster/rebased", branches)
            self.assertNotIn("muster/old-merged", branches)

            # Unmerged, dirty, running, non-muster, main checkout, and run folders are kept
            self.assertTrue(unmerged_wt.is_dir())
            self.assertTrue(dirty_wt.is_dir())
            self.assertTrue(running_wt.is_dir())
            self.assertTrue(other_wt.is_dir())
            self.assertTrue(repo.is_dir())
            self.assertTrue(done_task.is_dir())
            for kept_branch in ("main", "muster/unmerged", "muster/dirty", "muster/running",
                                "muster/old-unmerged", "feature/keep", "feature/also-keep"):
                self.assertIn(kept_branch, branches)

            # Output reports removals and kept reasons
            self.assertRegex(out, r"removed worktree .*repo-merged \[muster/merged\]")
            self.assertRegex(out, r"removed branch muster/merged")
            self.assertRegex(out, r"removed worktree .*repo-rebased \[muster/rebased\]")
            self.assertRegex(out, r"removed branch muster/rebased")
            self.assertRegex(out, r"removed branch muster/old-merged")
            self.assertRegex(out, r"kept worktree .*repo-unmerged \[muster/unmerged\]: 1 commits not in main")
            self.assertRegex(out, r"kept worktree .*repo-dirty \[muster/dirty\]: 1 uncommitted changes")
            self.assertRegex(out, r"kept worktree .*repo-running \[muster/running\]: in use by a queued or running task")
            self.assertRegex(out, r"kept worktree .*repo-other \[feature/keep\]: branch feature/keep is not muster/\*")
            self.assertRegex(out, r"kept branch muster/old-unmerged: 1 commits not in main")

    def test_ignored_build_output_is_reported_and_does_not_block_removal(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            repo, g = self._init_repo(d)
            (repo / ".gitignore").write_text("target/\n")
            g("add", ".gitignore")
            g("commit", "-qm", "ignore target")
            wt = pathlib.Path(d, "repo-rust")
            g("worktree", "add", "-q", str(wt), "-b", "muster/rust")
            (wt / "lib.rs").write_text("fn main() {}\n")
            g("add", "lib.rs", cwd=wt)
            g("commit", "-qm", "add lib", cwd=wt)
            g("merge", "-q", "--no-ff", "muster/rust")
            # Write 2 MB of ignored build output under target/
            target = wt / "target"
            target.mkdir()
            (target / "artifact.bin").write_bytes(b"x" * (2 * 1024 * 1024))

            runs = pathlib.Path(d, "runs")
            t = runs / "20261130-0000-r" / "rust"
            t.mkdir(parents=True)
            (t / "status").write_text("done\n")
            (t / "meta").write_text(f"cwd={wt}\n")
            cfg = {"runsDir": str(runs), "ledger": str(pathlib.Path(d, "ledger.db"))}

            listing = M.clean(cfg, days=14)
            self.assertRegex(listing, r"worktree .*repo-rust \[muster/rust\]: merged, \d+ MB \(\d+ MB build\)")
            self.assertTrue(wt.is_dir())  # dry-run deletes nothing

            applied = M.clean(cfg, days=14, apply=True)
            self.assertFalse(wt.exists())
            branches = set(g("for-each-ref", "--format=%(refname:short)", "refs/heads/").stdout.splitlines())
            self.assertNotIn("muster/rust", branches)
            self.assertRegex(applied, r"removed worktree .*repo-rust \[muster/rust\]")
            self.assertRegex(applied, r"removed branch muster/rust")

    def test_apply_only_touches_only_named_worktree_and_protects_main(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            repo, g = self._init_repo(d)
            wt1, wt2 = pathlib.Path(d, "repo-one"), pathlib.Path(d, "repo-two")
            g("worktree", "add", "-q", str(wt1), "-b", "muster/one")
            g("worktree", "add", "-q", str(wt2), "-b", "muster/two")
            g("branch", "muster/standalone", "main")
            runs = pathlib.Path(d, "runs")
            runs.mkdir()
            cfg = {"runsDir": str(runs), "ledger": str(pathlib.Path(d, "ledger.db"))}

            out = M.clean(cfg, days=14, apply=True, only=str(wt1))
            self.assertFalse(wt1.exists())
            self.assertTrue(wt2.is_dir())
            branches = set(g("for-each-ref", "--format=%(refname:short)", "refs/heads/").stdout.splitlines())
            self.assertNotIn("muster/one", branches)
            self.assertIn("muster/two", branches)
            self.assertIn("muster/standalone", branches)
            self.assertRegex(out, r"removed worktree .*repo-one \[muster/one\]")
            self.assertNotIn("repo-two", out)
            self.assertNotIn("muster/standalone", out)

            # --only pointing at the main checkout never deletes it
            main_out = M.clean(cfg, days=14, apply=True, only=str(repo))
            self.assertTrue(repo.is_dir())
            self.assertRegex(main_out, r"kept worktree .*: main checkout")

            # CLI supports --apply --only and rejects --only without --apply
            r_bad = Cli.run_cli(cfg, "clean", "--only", str(wt2))
            self.assertNotEqual(r_bad.returncode, 0)
            self.assertTrue(wt2.is_dir())
            r_ok = Cli.run_cli(cfg, "clean", "--apply", "--only", str(wt2))
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
            self.assertFalse(wt2.exists())
            self.assertIn("removed branch muster/two", r_ok.stdout)

    def test_workers_prints_disk_warning_below_threshold(self):
        from collections import namedtuple
        Usage = namedtuple("usage", "total used free")
        gib = 1024 ** 3
        with tempfile.TemporaryDirectory() as d:
            cfg = {"runsDir": d, "workers": {"alpha": {"type": "claude", "command": "x"}}}

            # Plenty of space (>= 10% and >= 20 GiB): no disk line
            ok = M.workers(cfg, disk_usage=lambda _: Usage(500 * gib, 400 * gib, 100 * gib))
            self.assertNotIn("disk:", ok)

            # Boundary (exactly 10% and 20 GiB): not under either threshold
            edge = M.workers(cfg, disk_usage=lambda _: Usage(200 * gib, 180 * gib, 20 * gib))
            self.assertNotIn("disk:", edge)

            # Under 20 GiB free (even with >= 10% free)
            low_gib = M.workers(cfg, disk_usage=lambda _: Usage(100 * gib, 85 * gib, 15 * gib))
            self.assertIn("disk: 15.0 GiB free (15%) — run `muster.py clean`", low_gib)

            # Under 10% free (even with >= 20 GiB free)
            low_pct = M.workers(cfg, disk_usage=lambda _: Usage(1000 * gib, 950 * gib, 50 * gib))
            self.assertIn("disk: 50.0 GiB free (5%) — run `muster.py clean`", low_pct)

    def test_apply_accepts_local_branch_ahead_of_origin(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            origin = pathlib.Path(d, "origin.git")
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True, capture_output=True)
            repo, g = self._init_repo(d)
            g("remote", "add", "origin", str(origin))
            g("push", "-q", "-u", "origin", "main")
            g("remote", "set-head", "origin", "main")
            self.assertEqual(M.trunk_of(str(repo)), "origin/main")

            # Merged into local main (not pushed to origin/main)
            merged_wt = pathlib.Path(d, "repo-x")
            g("worktree", "add", "-q", str(merged_wt), "-b", "muster/x")
            (merged_wt / "x.txt").write_text("x\n")
            g("add", ".", cwd=merged_wt)
            g("commit", "-qm", "work x", cwd=merged_wt)
            g("merge", "-q", "--no-ff", "muster/x")

            # Unmerged worktree and standalone branches (one merged into local main, one unmerged)
            open_wt = pathlib.Path(d, "repo-open")
            g("worktree", "add", "-q", str(open_wt), "-b", "muster/open")
            (open_wt / "o.txt").write_text("o\n")
            g("add", ".", cwd=open_wt)
            g("commit", "-qm", "work open", cwd=open_wt)
            g("branch", "muster/local-merged", "main")
            g("branch", "muster/local-open", "muster/open")

            runs = pathlib.Path(d, "runs")
            t = runs / "20261130-0000-r" / "task-x"
            t.mkdir(parents=True)
            (t / "status").write_text("done\n")
            (t / "meta").write_text(f"cwd={merged_wt}\nmain_repo={repo}\n")
            cfg = {"runsDir": str(runs), "ledger": str(pathlib.Path(d, "ledger.db"))}

            # Listing without --apply matches --apply: locally merged items are merged, nothing is deleted
            listing = M.clean(cfg, days=14)
            self.assertRegex(listing, r"worktree .*repo-x \[muster/x\]: merged, .*   git -C .* worktree remove .* && git -C .* branch -D muster/x")
            self.assertRegex(listing, r"branch muster/local-merged: merged, .*   git -C .* branch -D muster/local-merged")
            self.assertRegex(listing, r"worktree .*repo-open \[muster/open\]: 1 commits not in main, .*# keep or check first")
            self.assertRegex(listing, r"branch muster/local-open: 1 commits not in main, .*# keep or check first")
            self.assertTrue(merged_wt.is_dir())

            # --apply --only removes the locally merged worktree and its branch
            out_only = M.clean(cfg, days=14, apply=True, only=str(merged_wt))
            self.assertFalse(merged_wt.exists())
            branches = set(g("for-each-ref", "--format=%(refname:short)", "refs/heads/").stdout.splitlines())
            self.assertNotIn("muster/x", branches)
            self.assertRegex(out_only, r"removed worktree .*repo-x \[muster/x\]")
            self.assertRegex(out_only, r"removed branch muster/x")
            self.assertTrue(open_wt.is_dir())
            self.assertIn("muster/local-merged", branches)

            # --apply without --only removes locally merged standalone branch and keeps unmerged items (naming main)
            out_all = M.clean(cfg, days=14, apply=True)
            branches = set(g("for-each-ref", "--format=%(refname:short)", "refs/heads/").stdout.splitlines())
            self.assertNotIn("muster/local-merged", branches)
            self.assertIn("muster/open", branches)
            self.assertIn("muster/local-open", branches)
            self.assertTrue(open_wt.is_dir())
            self.assertRegex(out_all, r"removed branch muster/local-merged")
            self.assertRegex(out_all, r"kept worktree .*repo-open \[muster/open\]: 1 commits not in main")
            self.assertRegex(out_all, r"kept branch muster/local-open: 1 commits not in main")

            # Detached main checkout skips the local-branch check and checks origin/main only
            local_only_wt = pathlib.Path(d, "repo-local")
            g("worktree", "add", "-q", str(local_only_wt), "-b", "muster/local", "main")
            g("checkout", "-q", "--detach", "main")
            out_detached = M.clean(cfg, days=14, apply=True, only=str(local_only_wt))
            self.assertTrue(local_only_wt.is_dir())
            self.assertRegex(out_detached, r"kept worktree .*repo-local \[muster/local\]: \d+ commits not in origin/main")

    def test_apply_keeps_failed_claude_stream_jsonl(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            runs = pathlib.Path(d, "runs")
            big = b"x" * 2_100_000
            failed = runs / "20260101-0000-old" / "claude-failed"
            done = runs / "20260101-0000-old" / "claude-done"
            for t, status in ((failed, "failed: worker exited 1\n"), (done, "done\n")):
                t.mkdir(parents=True)
                (t / "status").write_text(status)
                (t / "meta").write_text("worker=claude-main\ntype=claude\n")
                (t / "stream.jsonl").write_bytes(big)
                (t / "copy").mkdir()
                (t / "copy" / "blob").write_bytes(big)
            old_time = time.time() - 40 * 86400
            for p in (*failed.iterdir(), *done.iterdir(), failed / "copy" / "blob", done / "copy" / "blob",
                      failed, done, failed.parent):
                os.utime(p, (old_time, old_time))

            cfg = {"runsDir": str(runs), "ledger": str(pathlib.Path(d, "ledger.db"))}
            out = M.clean(cfg, days=14, apply=True)
            self.assertIn("trimmed run 20260101-0000-old: 6 MB", out)
            self.assertTrue((failed / "stream.jsonl").exists())
            self.assertFalse((failed / "copy").exists())
            self.assertFalse((done / "stream.jsonl").exists())
            self.assertFalse((done / "copy").exists())
            self.assertNotIn("20260101-0000-old", M.clean(cfg, days=14))

    def test_listing_marks_branch_merged_into_local_branch_as_merged(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            repo, g = self._init_repo(d)
            g("checkout", "-q", "-b", "feature/work")

            # Merged only into feature/work (current local branch), not into trunk (main)
            wt = pathlib.Path(d, "repo-local-wt")
            g("worktree", "add", "-q", str(wt), "-b", "muster/only-local-wt")
            (wt / "w.txt").write_text("w\n")
            g("add", ".", cwd=wt)
            g("commit", "-qm", "wt work", cwd=wt)
            g("merge", "-q", "--no-ff", "muster/only-local-wt")

            g("checkout", "-q", "-b", "muster/only-local")
            (repo / "b.txt").write_text("b\n")
            g("add", ".")
            g("commit", "-qm", "branch work")
            g("checkout", "-q", "feature/work")
            g("merge", "-q", "--no-ff", "muster/only-local")

            # Unmerged relative to both main and feature/work
            g("checkout", "-q", "-b", "muster/still-open")
            (repo / "o.txt").write_text("o\n")
            g("add", ".")
            g("commit", "-qm", "open work")
            g("checkout", "-q", "feature/work")

            runs = pathlib.Path(d, "runs")
            t = runs / "20261130-0000-r" / "task-a"
            t.mkdir(parents=True)
            (t / "status").write_text("done\n")
            (t / "meta").write_text(f"cwd={wt}\nmain_repo={repo}\n")
            cfg = {"runsDir": str(runs), "ledger": str(pathlib.Path(d, "ledger.db"))}

            listing = M.clean(cfg, days=14)
            self.assertRegex(listing, r"worktree .*repo-local-wt \[muster/only-local-wt\]: merged, .*   git -C .* worktree remove .* && git -C .* branch -D muster/only-local-wt")
            self.assertRegex(listing, r"branch muster/only-local: merged, last commit \d+d ago   git -C .* branch -D muster/only-local")
            self.assertRegex(listing, r"branch muster/still-open: 1 commits not in feature/work, .*# keep or check first")
            # Listing deletes nothing
            self.assertTrue(wt.is_dir())
            branches = set(g("for-each-ref", "--format=%(refname:short)", "refs/heads/").stdout.splitlines())
            self.assertIn("muster/only-local", branches)


class Cli(unittest.TestCase):
    @staticmethod
    def run_cli(cfg, *args):
        import subprocess
        if args and args[0] in ("stats", "clean"):
            if isinstance(cfg, dict) and not cfg.get("ledger"):
                if os.path.realpath(os.path.expanduser(M.DEFAULT_LEDGER)) == REAL_DEFAULT_LEDGER:
                    raise AssertionError(f"CLI test for {args[0]!r} would open the real default ledger")
        if args and args[0] in ("run", "cancel", "recheck", "wait", "watch"):
            if isinstance(cfg, dict) and not cfg.get("events"):
                if os.path.realpath(os.path.expanduser(M.DEFAULT_EVENTS)) == REAL_DEFAULT_EVENTS:
                    raise AssertionError(f"CLI test for {args[0]!r} would open the real default events log")
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d, "config.json")
            p.write_text(cfg if isinstance(cfg, str) else json.dumps(cfg))
            return subprocess.run([sys.executable, str(ROOT / "skills/muster/muster.py"), *args],
                                  env=dict(os.environ, MUSTER_CONFIG=str(p)), capture_output=True, text=True)

    def test_doctor_exit_codes(self):
        good = {"workers": {"c": {"type": "claude", "command": sys.executable}}, "routing": [{"match": "*", "workers": ["c"]}]}
        r = self.run_cli(good, "doctor")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(r.stdout.startswith("ok:"))
        r = self.run_cli({"workers": {}}, "doctor")
        self.assertEqual(r.returncode, 1)
        self.assertIn("workers: none configured", r.stdout)

    def test_config_allows_comments(self):
        text = ('{ // workers\n  "workers": {"c": {"type": "claude", "command": "%s"}}, // trailing\n'
                '  "routing": [{"match": "*", "workers": ["c"], "preamble": ["see https://x.test/a//b"]}]\n}' % sys.executable)
        r = self.run_cli(text, "doctor")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_readme_example_config_parses(self):
        readme = (ROOT / "README.md").read_text()
        block = re.search(r'```jsonc?\n(\{\n  "runsDir".*?\n\})\n```', readme, re.S)
        self.assertIsNotNone(block, "README config example not found")
        r = self.run_cli(block[1], "workers")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("codex-work", r.stdout)

    def test_broken_json_names_the_line(self):
        r = self.run_cli('{\n  "workers": {},\n  "caps": {"codex": 3,}\n}', "doctor")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not valid JSON", r.stderr)
        self.assertIn("line 3", r.stderr)

    def test_workers_lists_names(self):
        r = self.run_cli({"workers": {"alpha": {"type": "claude", "command": "x"}}}, "workers")
        self.assertEqual(r.returncode, 0)
        self.assertTrue(r.stdout.startswith("alpha\tclaude"))

    def test_workers_filter_only_probes_selected_worker(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = {"runsDir": d, "workers": {
                "alpha": {"type": "claude"},
                "other": {"type": "claude", "balanceKeyFile": str(pathlib.Path(d, "missing"))}}}
            r = self.run_cli(cfg, "workers", "--worker", "alpha", "--json", "--refresh")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual([w["name"] for w in json.loads(r.stdout)["workers"]], ["alpha"])
            self.assertFalse(pathlib.Path(d, ".quota-cache.json").exists())
            self.assertNotEqual(self.run_cli(cfg, "workers", "--worker", "unknown").returncode, 0)

    def test_missing_config_explains_itself(self):
        import subprocess
        r = subprocess.run([sys.executable, str(ROOT / "skills/muster/muster.py"), "doctor"],
                           env=dict(os.environ, MUSTER_CONFIG="/nonexistent/config.json"), capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no config", r.stderr)

    def test_detect_runs_without_config(self):
        import subprocess
        r = subprocess.run([sys.executable, str(ROOT / "skills/muster/muster.py"), "detect"],
                           env=dict(os.environ, MUSTER_CONFIG="/nonexistent/config.json"), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(json.loads(r.stdout)["config_exists"])


class TaskTier(unittest.TestCase):
    def test_tier_args_follow_the_workers_own_and_a_name_key_beats_the_type(self):
        with tempfile.TemporaryDirectory() as d:
            spy = fake_cli(d, "spy", f'cat >/dev/null\necho "$@" > "{d}/args"\n')
            cfg = {"runsDir": d, "workers": {"w": {"type": "claude", "command": spy, "args": ["--model", "x"]}},
                   "tiers": {"standard": {"args": {"claude": ["--effort", "low"], "w": ["--effort", "high"]}}}}
            task = make_task(d)
            self.assertEqual(M.run(cfg, "w", str(task), d, tier="standard"), 0)
            self.assertEqual(pathlib.Path(d, "args").read_text().split(),
                             ["-p", "--output-format", "stream-json", "--verbose", "--model", "x",
                              "--effort", "high"])
            self.assertEqual(M.read_meta(str(task))["effort"], "high")

            cx = fake_cli(d, "cx", f'cat >/dev/null\necho "$@" > "{d}/cx-args"\n')
            home = pathlib.Path(d, "codex-home")
            home.mkdir()
            (home / "auth.json").write_text("{}")
            cfg = {"runsDir": d, "workers": {"c": {"type": "codex", "codexHome": str(home), "command": cx,
                                                   "args": ["-m", "gpt-6-astra"]}},
                   "tiers": {"high": {"args": {"codex": ["-c", 'model_reasoning_effort="xhigh"']}}}}
            task = make_task(d, run="second")
            self.assertEqual(M.run(cfg, "c", str(task), d, tier="high"), 0)
            self.assertEqual(pathlib.Path(d, "cx-args").read_text().split()[-5:],
                             ["-m", "gpt-6-astra", "-c", 'model_reasoning_effort="xhigh"', "-"])

    def test_prefer_reorders_without_adding_workers_or_bypassing_only(self):
        with tempfile.TemporaryDirectory() as d:
            ok = fake_cli(d, "ok", "cat >/dev/null\n")
            cfg = {"runsDir": d, "tiers": {"low": {"prefer": ["b", "c"]}},
                   "workers": {n: {"type": "claude", "command": ok} for n in ("a", "b", "c")}}
            task = make_task(d)
            self.assertEqual(M.run(cfg, "a,b", str(task), d, tier="low"), 0)
            self.assertEqual(M.read_meta(str(task))["workers"], "b,a")  # c is not added

            ordered = make_task(d, run="second")
            self.assertEqual(M.run(cfg, "a,c,b", str(ordered), d, tier="low"), 0)
            self.assertEqual(M.read_meta(str(ordered))["workers"], "c,b,a")  # preferred keep their order

            cfg["only"] = {"b": ["/nowhere/*"]}
            fenced = make_task(d, run="third")
            self.assertEqual(M.run(cfg, "a,b", str(fenced), d, tier="low"), 3)  # prefer cannot un-fence b

    def test_a_bad_or_unconfigured_tier_exits_before_writing_meta(self):
        with tempfile.TemporaryDirectory() as d:
            ok = fake_cli(d, "ok", "cat >/dev/null\n")
            cfg = {"runsDir": d, "workers": {"w": {"type": "claude", "command": ok}},
                   "tiers": {"low": {}}}
            task = make_task(d)
            for name, want in (("huge", "--tier huge: expected one of low, standard, high"),
                               ("high", "--tier high: no tiers.high")):
                with self.assertRaises(SystemExit) as raised:
                    M.run(cfg, "w", str(task), d, tier=name)
                self.assertIn(want, str(raised.exception))
            self.assertFalse((task / "meta").exists())

    def test_meta_records_the_tier_or_an_empty_one_and_no_tier_changes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            spy = fake_cli(d, "spy", f'cat >/dev/null\necho "$@" > "{d}/args"\n')
            cfg = {"runsDir": d, "workers": {"w": {"type": "claude", "command": spy, "args": ["--model", "x"]}},
                   "tiers": {"low": {"args": {"claude": ["--effort", "low"]}}}}
            task = make_task(d)
            self.assertEqual(M.run(cfg, "w", str(task), d), 0)
            self.assertEqual(M.read_meta(str(task))["tier"], "")
            self.assertEqual(pathlib.Path(d, "args").read_text().split(),
                             ["-p", "--output-format", "stream-json", "--verbose", "--model", "x"])
            task = make_task(d, run="second")
            self.assertEqual(M.run(cfg, "w", str(task), d, tier="low"), 0)
            self.assertEqual(M.read_meta(str(task))["tier"], "low")


class TierDoctor(unittest.TestCase):
    def test_doctor_reports_each_bad_tier_shape(self):
        worker = {"type": "claude", "command": sys.executable}
        probs = "\n".join(M.doctor({"workers": {"w": worker},
                                    "tiers": {"huge": {}, "low": {"preferred": [], "prefer": ["ghost"],
                                                                  "args": {"nope": [], "w": "x"}}}}))
        for needle in ("tiers.huge: unknown tier", "tiers.low.preferred: unknown key",
                       "tiers.low.prefer: expected a list of known worker names",
                       "tiers.low.args.nope: not a worker name or type",
                       "tiers.low.args.w: expected a list of strings"):
            self.assertIn(needle, probs)
        for cfg, needle in (({"tiers": [1]}, "tiers: expected an object"),
                            ({"tiers": {"low": "x"}}, "tiers.low: expected an object"),
                            ({"tiers": {"low": {"args": ["x"]}}}, "tiers.low.args: expected an object"),
                            ({"tiers": {"low": {"prefer": "w"}}}, "tiers.low.prefer: expected"),
                            ({"tiers": {"low": {"when": ["x"]}}}, "tiers.low.when: expected a string"),
                            ({"routing": [{"match": "*", "workers": ["w"], "tiers": []}]}, "*).tiers: expected an object"),
                            ({"routing": [{"match": "*", "workers": ["w"], "tiers": {"huge": {}}}]},
                             "*).tiers.huge: unknown tier"),
                            ({"routing": [{"match": "*", "workers": ["w"], "tiers": {"low": {"args": {}}}}]},
                             "*).tiers.low: expected { when }"),
                            ({"routing": [{"match": "*", "workers": ["w"], "tiers": {"low": {"when": 1}}}]},
                             "*).tiers.low.when: expected a string")):
            self.assertIn(needle, "\n".join(M.doctor({"workers": {"w": worker}, **cfg})))

    def test_doctor_flags_a_tier_model_flag_on_a_codex_worker_that_pins_one(self):
        workers = {"pinned": {"type": "codex", "args": ["-m", "a"]}, "free": {"type": "codex"},
                   "c": {"type": "claude", "command": sys.executable, "args": ["--model", "a"]}}
        probs = M.doctor({"workers": workers, "tiers": {"high": {"args": {"codex": ["-m", "b"],
                                                                          "claude": ["--model", "b"]}}}})
        self.assertEqual([p for p in probs if "-m" in p],
                         ["tiers.high.args: adds -m to worker pinned, which already sets it; "
                          "Codex refuses it twice (use -c model=\"...\" or drop one)"])
        probs = M.doctor({"workers": workers, "tiers": {"high": {"args": {"codex": ["-c", "model=\"b\""],
                                                                          "pinned": []}}}})
        self.assertFalse([p for p in probs if "-m" in p])

    def test_doctor_accepts_tiers_and_note_keys(self):
        cfg = {"workers": {"w": {"type": "claude", "command": sys.executable}},
               "tiers": {"_note": "tiers are optional", "low": {"_why": "small", "when": "docs and typos only",
                                                                "prefer": ["w"], "args": {"w": ["-x"]}}},
               "routing": [{"match": "*", "workers": ["w"],
                            "tiers": {"_note": "x", "high": {"when": "any change", "_why": "payments"}}}]}
        self.assertEqual(M.doctor(cfg), [])


class FailureKind(unittest.TestCase):
    def run_fake(self, d, body, check=None):
        worker = fake_cli(d, "w", body)
        task = make_task(d)
        rc = M.run({"runsDir": d, "workers": {"w": {"type": "claude", "command": worker}}},
                   "w", str(task), d, check=check)
        return rc, task

    def test_a_claude_usage_limit_result_without_the_word_error_is_a_provider_failure(self):
        with tempfile.TemporaryDirectory() as d:
            rc, task = self.run_fake(d, "cat >/dev/null\n"
                                        "echo '{\"type\":\"result\",\"is_error\":true,"
                                        "\"result\":\"Claude AI usage limit reached|1731699999\"}'\nexit 1\n")
            self.assertEqual(rc, 1)
            meta = M.read_meta(str(task))
            self.assertEqual((meta["failure"], meta["last_error"]), ("provider", "Claude AI usage limit reached|1731699999"))

    def test_a_tier_that_is_not_an_object_fails_cleanly(self):
        with tempfile.TemporaryDirectory() as d:
            task = make_task(d)
            with self.assertRaises(SystemExit) as e:
                M.run({"runsDir": d, "workers": {"w": {"type": "claude", "command": "x"}}, "tiers": {"low": "x"}},
                      "w", str(task), d, tier="low")
            self.assertIn("not an object", str(e.exception))
            self.assertFalse((task / "meta").exists())

    def test_a_usage_limit_error_is_a_provider_failure(self):
        with tempfile.TemporaryDirectory() as d:
            rc, task = self.run_fake(d, "cat >/dev/null\necho 'Error: usage limit reached' >&2\nexit 1\n")
            self.assertEqual(rc, 1)
            self.assertEqual(M.read_meta(str(task))["failure"], "provider")

    def test_any_other_worker_exit_is_an_infra_failure_not_a_task_failure(self):
        for body in ("echo 'ValueError: bad input' >&2\nexit 2", "echo 'ENOSPC: no space left on device' >&2\nexit 1",
                     "echo 'error: stream disconnected before completion' >&2\nexit 1",
                     "echo 'Error: 502 Bad Gateway' >&2\nexit 1", "exit 137"):
            with self.subTest(body=body), tempfile.TemporaryDirectory() as d:
                rc, task = self.run_fake(d, "cat >/dev/null\n" + body + "\n")
                self.assertNotEqual(rc, 0)
                self.assertEqual(M.read_meta(str(task))["failure"], "infra")

    def test_a_failed_check_is_a_task_failure_and_a_blocked_report_is_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            rc, task = self.run_fake(d, "cat >/dev/null\n", check="exit 3")
            self.assertEqual(rc, 3)
            self.assertEqual(M.read_meta(str(task))["failure"], "task")
        for status in ("BLOCKED", "NEEDS_CONTEXT"):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as d:
                rc, task = self.run_fake(d, "cat >/dev/null\n"
                                            f"echo '{{\"type\":\"result\",\"result\":\"Status: {status}\"}}'\n")
                self.assertEqual(rc, 1)
                self.assertEqual(M.read_meta(str(task))["failure"], "blocked")

    def test_canceled_tasks_have_no_failure_key(self):
        with tempfile.TemporaryDirectory() as d:
            ok = fake_cli(d, "ok", "cat >/dev/null\n")
            dep = pathlib.Path(d, "run", "A")
            dep.mkdir(parents=True)
            (dep / "status").write_text("failed: exit 1\n")
            task = pathlib.Path(d, "run", "B")
            task.mkdir()
            (task / "prompt.md").write_text("# t\n")
            self.assertEqual(M.run({"runsDir": d, "workers": {"w": {"type": "claude", "command": ok}}},
                                   "w", str(task), d, after=["A"]), 5)
            self.assertNotIn("failure", M.read_meta(str(task)))

    def test_the_provider_pattern_covers_provider_errors_only(self):
        for text in ("usage limit reached", "Quota exceeded", "rate limit", "too many requests", "HTTP 429",
                     "401 Unauthorized", "status 403", "529 overloaded", "billing problem", "no credits left",
                     "access token expired", "unauthorized", "authentication failed", "codex_login",
                     "error code: 429", "STATUS =403", "HTTP401", "403 Forbidden", "401 Unauthorised", "429 too many"):
            self.assertTrue(M.PROVIDER.search(text), text)
        for text in ("ValueError: bad input", "2 tests failed", "ENOSPC: no space left on device",
                     "AssertionError: expected 401, got 200", "line 403 of file", "took 529 ms", "status....429"):
            self.assertFalse(M.PROVIDER.search(text), text)


class Stats(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        patch = unittest.mock.patch.dict(os.environ, {"HOME": home.name})
        patch.start()
        self.addCleanup(patch.stop)

    def add(self, root, run, tid, *, tier="low", worker="w", model="m", status="done",
            started="2026-11-18 10:00:00", finished="2026-11-18 10:10:00", changes="1 files +1 -0",
            sha="sha", review=None, usage=None, retry_of="", failure="", worker_type="claude", **meta):
        t = pathlib.Path(root, run, tid)
        t.mkdir(parents=True)
        lines = [f"workers={worker or 'w'}", f"tier={tier}", f"model={model}",
                 f"retry_of={retry_of}"]
        if changes is not None:
            lines.append(f"changes={changes}")
        if worker:
            lines.append(f"worker={worker}")
            if worker_type:
                lines.append(f"type={worker_type}")
        lines.extend(f"{k}={v}" for k, v in meta.items())
        if sha:
            lines.append(f"changes_sha256={sha}")
        if started:
            lines += [f"started={started}", f"finished={finished}"]
        if failure:
            lines.append(f"failure={failure}")
        (t / "meta").write_text("\n".join(lines) + "\n")
        (t / "status").write_text(status + "\n")
        review = f"Verdict: Approved\nchanges-sha256: {sha}\n" if review is None and sha else review
        if review is not None:
            (t / "review.md").write_text(review)
        if usage is not None:
            (t / "usage").write_text(json.dumps(usage))
        return t

    @staticmethod
    def usage(inp, out, usd, billing="metered", model="m"):
        return {"model": model, "input": inp, "output": out, "usd": usd, "billing": billing}

    @staticmethod
    def table(out):
        lines = out.splitlines()
        head = lines[0].split("\t")
        return [dict(zip(head, line.split("\t"))) for line in lines[1:] if "\t" in line]

    def rows(self, out):
        return {row["worker"]: row for row in self.table(out)}

    def cli_rows(self, cfg, *args):
        result = Cli.run_cli(cfg, "stats", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.table(result.stdout)

    def test_repo_and_type_group_live_and_deleted_worktrees(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            repo = Run.git_repo(d, {"file": "base"})
            runs = pathlib.Path(d, "runs")
            for name in ("left", "right", "repo-gone"):
                tree = pathlib.Path(d, name)
                subprocess.run(["git", "-C", repo, "worktree", "add", "--detach", tree], check=True, capture_output=True)
                if name == "repo-gone":
                    subprocess.run(["git", "-C", repo, "worktree", "remove", tree], check=True, capture_output=True)
                self.add(runs, "run", "gone" if name == "repo-gone" else name, cwd=tree, worker_type=None)
            self.add(runs, "run", "typed", repo=repo)
            cfg = {"runsDir": str(runs), "workers": {"w": {"type": "codex"}}}
            rows = self.cli_rows(cfg, "--by", "repo,type")
            self.assertEqual(list(rows[0])[:3], ["repo", "type", "settled"])
            self.assertEqual([(r["repo"], r["type"], r["accepted"]) for r in rows],
                             [("repo", "claude", "1"), ("repo", "codex", "3")])

    def test_saved_main_repo_wins_and_longest_name_matches_a_deleted_tree(self):
        with tempfile.TemporaryDirectory() as d:
            runs = pathlib.Path(d, "runs")
            repo = Run.git_repo(d, {"file": "base"})
            self.add(runs, "run", "a", repo=repo, main_repo=pathlib.Path(d, "project"))
            self.add(runs, "run", "b", repo=pathlib.Path(d, "other"), main_repo=pathlib.Path(d, "project-api"))
            self.add(runs, "run", "c", repo=pathlib.Path(d, "project-api-gone"))
            self.add(runs, "run", "d", repo=pathlib.Path(d, "unrelated"))
            self.add(runs, "run", "e")
            rows = self.cli_rows({"runsDir": str(runs)}, "--by", "repo")
            self.assertEqual([(r["repo"], r["accepted"]) for r in rows],
                             [("-", "1"), ("project", "1"), ("project-api", "2"), ("unrelated", "1")])

    def test_sort_uses_tier_rank_before_other_requested_fields(self):
        with tempfile.TemporaryDirectory() as d:
            for tier, worker in (("high", "a"), ("low", "z"), ("standard", "a"), ("low", "b"), ("-", "c")):
                self.add(d, "run", tier + worker, tier=tier, worker=worker)
            rows = self.cli_rows({"runsDir": d}, "--by", "worker,tier")
            self.assertEqual([(r["worker"], r["tier"]) for r in rows],
                             [("b", "low"), ("z", "low"), ("a", "standard"), ("a", "high"), ("c", "-")])

    def test_window_uses_first_counted_start_and_includes_the_whole_until_day(self):
        with tempfile.TemporaryDirectory() as d:
            run = datetime.date.today().strftime("%Y%m%d") + "-0000-run"
            for name, started in (("before", "2026-01-01 23:59:59"), ("early", "2026-01-02 00:00:00"),
                                  ("exact", "2026-01-02 12:34:00"), ("last", "2026-01-02 23:59:59"),
                                  ("next", "2026-01-03 00:00:00"), ("missing", "")):
                self.add(d, run, name, started=started, worker=name)
            self.add(d, run, "before-r2", worker="retry", started="2026-01-02 12:35:00")
            self.add(d, "20000101-0000-old", "old", worker="old", started="2026-01-02 12:35:00")
            cfg = {"runsDir": d}
            day = self.cli_rows(cfg, "--until", "2026-01-02", "--days", "1", "--by", "worker", "--since", "2026-01-02")
            self.assertEqual([r["worker"] for r in day], ["early", "exact", "last"])
            minute = self.cli_rows(cfg, "--since", "2026-01-02 12:34", "--until", "2026-01-03 00:00", "--days", "1")
            self.assertEqual([r["worker"] for r in minute], ["exact", "last"])

    def test_bad_stats_arguments_print_usage(self):
        with tempfile.TemporaryDirectory() as d:
            for args in (("--by", "worker,unknown"), ("--since", "2026-02-30"), ("--until", "2026-1-2"),
                         ("--since", "2026-01-02 24:00"), ("--days", "1", "--days", "2"),
                         ("--tui",), ("--json", "--by", "repo")):
                with self.subTest(args=args):
                    result = Cli.run_cli({"runsDir": d}, "stats", *args)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("stats [--days", result.stderr + result.stdout)

    def test_blocked_and_check_failures_count_settled_pieces_once_per_reason(self):
        with tempfile.TemporaryDirectory() as d:
            for name, reason, failure in (("a", "worker reported BLOCKED", "blocked"),
                                          ("a-r2", "worker reported NEEDS_CONTEXT", "blocked"),
                                          ("a-r3", "done check failed (exit 1)", "task"),
                                          ("b", "done check failed", "task"),
                                          ("c", "worker reported BLOCKED", "blocked")):
                self.add(d, "run", name, status="failed: " + reason, failure=failure)
            for name in ("a-r4", "b-r2"):
                self.add(d, "run", name)
            self.add(d, "run", "c-r2", status="running")
            row = self.table(M.stats({"runsDir": d}))[0]
            self.assertEqual((row["accepted"], row["open"], row["blocked"], row["check_failed"]), ("2", "1", "1", "2"))

    def test_needs_fixes_counts_a_settled_sendback_or_a_fixed_in_line(self):
        with tempfile.TemporaryDirectory() as d:
            self.add(d, "run", "a", review="Verdict: Needs fixes\nchanges-sha256: sha\n")
            self.add(d, "run", "a-r2")
            self.add(d, "run", "b", review="Verdict: Approved\nchanges-sha256: sha\nFixed in: abc\n")
            self.add(d, "run", "c", changes="0 files +0 -0", review="Verdict: Needs fixes\nchanges-sha256: sha\n")
            self.add(d, "run", "d", review="Verdict: Approved\nchanges-sha256: sha\nSummary: Fixed in: abc\n")
            self.add(d, "run", "e", review="Verdict: Needs fixes\nVerdict: Approved\nchanges-sha256: sha\n")
            self.add(d, "run", "f", review="Verdict: Needs fixes\nchanges-sha256: sha\n")
            row = self.table(M.stats({"runsDir": d}))[0]
            self.assertEqual((row["accepted"], row["open"], row["needs_fixes"]), ("5", "1", "2"))

    def test_outside_failures_counts_attempts_on_open_and_settled_work(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("a", "a-r2", "b"):
                self.add(d, "run", name, failure="provider", status="failed: usage limit")
            self.add(d, "run", "a-r3")
            row = self.table(M.stats({"runsDir": d}))[0]
            self.assertEqual((row["accepted"], row["open"], row["outside_failures"]), ("1", "1", "3"))

    def test_first_pass_fix_round_and_cross_run_retry(self):
        with tempfile.TemporaryDirectory() as d:
            r1, r2 = "20261117-1200-one", "20261118-0900-two"
            self.add(d, r1, "first", worker="w1", usage=self.usage(100, 20, 1.0))
            self.add(d, r1, "fixed", worker="w2", sha="fx1",
                     review="Verdict: Needs fixes\nchanges-sha256: fx1\n")
            self.add(d, r1, "fixed-r2", worker="w2", sha="fx2", retry_of=f"{r1}/fixed",
                     started="2026-11-18 10:20:00", finished="2026-11-18 10:30:00",
                     review="Verdict: Approved\nchanges-sha256: fx2\n")
            self.add(d, r1, "cross", worker="w3", tier="standard", sha="cx1",
                     review="Verdict: Needs fixes\nchanges-sha256: cx1\n")
            self.add(d, r2, "cross", worker="w4", tier="standard", sha="cx2", retry_of=f"{r1}/cross",
                     started="2026-11-18 11:20:00", finished="2026-11-18 11:30:00",
                     review="Verdict: Approved\nchanges-sha256: cx2\n")
            out = M.stats({"runsDir": d})
            rows = self.rows(out)
            self.assertEqual(sorted(rows), ["w1", "w2", "w3"])  # the run-2 attempt joins w3's work
            self.assertEqual((rows["w1"]["settled"], rows["w1"]["accepted"], rows["w1"]["first_pass"],
                              rows["w1"]["attempts_per_work"]), ("1", "1", "100%", "1.0"))
            self.assertEqual((rows["w2"]["settled"], rows["w2"]["accepted"], rows["w2"]["first_pass"],
                              rows["w2"]["attempts_per_work"], rows["w2"]["median_minutes"]),
                             ("1", "1", "0%", "2.0", "20.0"))
            self.assertEqual((rows["w3"]["settled"], rows["w3"]["accepted"], rows["w3"]["attempts_per_work"]),
                             ("1", "1", "2.0"))
            self.assertIn("API-equivalent", out)
            self.assertIn("small samples", out)

    def test_provider_failure_or_interruption_then_success_is_first_pass_and_cost_counts(self):
        for failure, reason in (("provider", "usage limit"), ("interrupted", "interrupted (SIGTERM)"),
                                ("infra", "stream disconnected")):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as d:
                run = "20261118-1000-run"
                self.add(d, run, "A", status=f"failed: {reason}", failure=failure, sha="", review="",
                         usage=self.usage(10, 5, 2.0))
                self.add(d, run, "A-r2", sha="s2", retry_of=f"{run}/A", started="2026-11-18 10:20:00",
                         finished="2026-11-18 10:30:00", usage=self.usage(20, 5, 1.0),
                         review="Verdict: Approved\nchanges-sha256: s2\n")
                row = self.table(M.stats({"runsDir": d}))[0]
                self.assertEqual((row["settled"], row["accepted"], row["first_pass"], row["attempts_per_work"]),
                                 ("1", "1", "100%", "1.0"))
                self.assertEqual((row["tokens_per_accepted"], row["usd_per_accepted"]), ("40", "3.00"))

    def test_a_canceled_attempt_or_one_that_never_started_does_not_change_the_result(self):
        with tempfile.TemporaryDirectory() as d:
            run = "20261118-1100-run"
            self.add(d, run, "A", sha="a1", usage=self.usage(10, 0, 1.0))
            self.add(d, run, "A-r2", status="canceled: not needed", sha="", review="", retry_of=f"{run}/A",
                     started="2026-11-18 11:20:00", usage=self.usage(50, 0, 9.0))
            self.add(d, run, "A-r3", status="queued", worker="", sha="", review="", retry_of=f"{run}/A",
                     started="")
            row = self.table(M.stats({"runsDir": d}))[0]
            self.assertEqual((row["settled"], row["accepted"], row["first_pass"], row["attempts_per_work"]),
                             ("1", "1", "100%", "1.0"))
            self.assertEqual((row["tokens_per_accepted"], row["usd_per_accepted"]), ("10", "1.00"))

    def test_a_stale_review_is_not_accepted_and_a_read_only_needs_fixes_is(self):
        with tempfile.TemporaryDirectory() as d:
            run = "20261118-1200-run"
            self.add(d, run, "stale", worker="stale", sha="current",
                     review="Verdict: Approved\nchanges-sha256: earlier\n")
            self.add(d, run, "read-only", worker="read-only", tier="standard", changes="0 files +0 -0",
                     sha="ro", review="Verdict: Needs fixes\nchanges-sha256: ro\n")
            rows = self.rows(M.stats({"runsDir": d}))
            self.assertEqual((rows["stale"]["accepted"], rows["stale"]["first_pass"],
                              rows["stale"]["tokens_per_accepted"], rows["stale"]["usd_per_accepted"]),
                             ("0", "-", "-", "-"))
            self.assertEqual((rows["stale"]["settled"], rows["stale"]["open"]), ("0", "1"))
            self.assertEqual((rows["read-only"]["accepted"], rows["read-only"]["first_pass"]), ("1", "100%"))

    def test_usd_per_accepted_divides_all_attempts_cost_by_accepted_work(self):
        with tempfile.TemporaryDirectory() as d:
            run = "20261118-1300-run"
            self.add(d, run, "good", sha="g", usage=self.usage(10, 5, 3.0))
            self.add(d, run, "bad", status="failed: ValueError", failure="task", changes=None, sha="", review="",
                     usage=self.usage(20, 5, 1.0))
            row = self.table(M.stats({"runsDir": d}))[0]
            self.assertEqual((row["settled"], row["accepted"], row["attempts_per_work"],
                              row["tokens_per_accepted"], row["usd_per_accepted"]),
                             ("2", "1", "1.0", "40", "4.00"))

    def test_legacy_work_is_excluded_from_rows_and_counted_once_in_footer(self):
        with tempfile.TemporaryDirectory() as d:
            self.add(d, "run", "accepted", usage=self.usage(10, 5, 1.0))
            before = M.stats({"runsDir": d})
            self.assertNotIn("before reviews were recorded", before)
            self.add(d, "run", "old", changes=None, sha="", usage=self.usage(90, 10, 8.0))
            self.add(d, "run", "retry", worker="other")
            self.add(d, "run", "retry-r2", worker="other", changes=None, sha="")
            after = M.stats({"runsDir": d})
            self.assertEqual(self.table(after), self.table(before))
            self.assertIn("2 pieces of work from before reviews were recorded are left out.", after.splitlines())

    def test_unreviewed_retry_changes_only_the_open_count(self):
        with tempfile.TemporaryDirectory() as d:
            self.add(d, "run", "accepted", usage=self.usage(10, 5, 1.0))
            before = self.table(M.stats({"runsDir": d}))
            self.add(d, "run", "pending", usage=self.usage(90, 10, 8.0, "subscription"))
            self.add(d, "run", "pending-r2", sha="", finished="2026-11-18 12:00:00")
            self.assertEqual(self.table(M.stats({"runsDir": d})), [dict(before[0], open="1")])

    def test_only_open_work_has_no_rates_or_billing(self):
        with tempfile.TemporaryDirectory() as d:
            for status in ("queued", "running"):
                self.add(d, "run", status, status=status, changes=None, sha="")
            self.add(d, "run", "needs-fixes", review="Verdict: Needs fixes\nchanges-sha256: sha\n",
                     usage=self.usage(10, 5, 1.0))
            row = self.table(M.stats({"runsDir": d}))[0]
            self.assertEqual((row["settled"], row["accepted"], row["open"]), ("0", "0", "3"))
            for column in ("first_pass", "attempts_per_work", "median_minutes", "tokens_per_accepted",
                           "usd_per_accepted", "billing"):
                self.assertEqual(row[column], "-", column)

    def test_work_waiting_for_a_rerun_after_a_failure_outside_the_task_is_open(self):
        for failure in M.NOT_TASK:
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as d:
                self.add(d, "run", "task", status="failed: x", failure=failure, sha="", review="")
                row = self.table(M.stats({"runsDir": d}))[0]
                self.assertEqual((row["settled"], row["open"]), ("0", "1"))
        with tempfile.TemporaryDirectory() as d:
            self.add(d, "run", "task", status="failed: done check failed", failure="task", sha="", review="")
            row = self.table(M.stats({"runsDir": d}))[0]
            self.assertEqual((row["settled"], row["accepted"], row["open"]), ("1", "0", "0"))

    def test_partially_priced_settled_attempts_show_a_lower_bound(self):
        with tempfile.TemporaryDirectory() as d:
            self.add(d, "run", "task", status="failed: usage limit", failure="provider")
            self.add(d, "run", "task-r2", usage=self.usage(10, 5, 3.0))
            self.assertEqual(self.table(M.stats({"runsDir": d}))[0]["usd_per_accepted"], "≥3.00")

    def test_cost_per_accepted_is_hidden_when_most_work_is_unpriced(self):
        with tempfile.TemporaryDirectory() as d:
            self.add(d, "run", "priced", usage=self.usage(10, 5, 3.0))
            for i in range(2):
                self.add(d, "run", f"unpriced-{i}")
            self.assertEqual(self.table(M.stats({"runsDir": d}))[0]["usd_per_accepted"], "-")
            data = stats_view.view(*M.stats_records({"runsDir": d}), datetime.date(2026, 11, 23))
            for table in data["ranges"][0]["tables"].values():
                self.assertEqual(table["rows"][0]["cells"][-1], "-")
            self.add(d, "run", "priced-2", usage=self.usage(10, 5, 3.0))
            self.assertEqual(self.table(M.stats({"runsDir": d}))[0]["usd_per_accepted"], "≥1.50")

    def test_days_filters_runs_by_folder_date(self):
        with tempfile.TemporaryDirectory() as d:
            today = datetime.date.today()
            old = (today - datetime.timedelta(days=10)).strftime("%Y%m%d") + "-0000-old"
            new = today.strftime("%Y%m%d") + "-0000-new"
            self.add(d, old, "A", worker="old")
            self.add(d, new, "B", worker="new")
            self.assertEqual(sorted(self.rows(M.stats({"runsDir": d}, days=5))), ["new"])
            self.assertEqual(sorted(self.rows(M.stats({"runsDir": d}, days=1))), ["new"])
            self.assertEqual(sorted(self.rows(M.stats({"runsDir": d}))), ["new", "old"])

    def test_a_retry_of_loop_and_malformed_files_do_not_crash(self):
        with tempfile.TemporaryDirectory() as d:
            run = "20261118-1400-run"
            self.add(d, run, "a", sha="a", retry_of=f"{run}/b")
            self.add(d, run, "b", sha="b", retry_of=f"{run}/a")
            junk = pathlib.Path(d, run, "junk")
            junk.mkdir()
            (junk / "meta").write_text("not meta\nretry_of=missing/task\nstarted=not a time\n")
            (junk / "status").write_text("done\n")
            (junk / "usage").write_text("{not json")
            (junk / "review.md").write_text("Verdict: Approved\n")
            odd = pathlib.Path(d, run, "odd")
            odd.mkdir()
            (odd / "meta").write_text("worker=w\ntier=low\nstarted=2026-11-18 10:00:00\nchanges=1 files +1 -0\n")
            (odd / "status").write_text("done\n")
            (odd / "review.md").write_text("Verdict: Approved\n")
            (odd / "usage").write_text(json.dumps({"model": [], "input": [], "output": {}, "usd": "x",
                                                   "billing": []}))
            pathlib.Path(d, run, "empty").mkdir()
            out = M.stats({"runsDir": d})
            self.assertEqual(out.splitlines()[0], "tier\tworker\tmodel\tsettled\taccepted\topen\tfirst_pass\t"
                                                  "attempts_per_work\tblocked\tcheck_failed\tneeds_fixes\t"
                                                  "claude_fixed\toutside_failures\tmedian_minutes\ttokens_per_accepted\t"
                                                  "usd_per_accepted\tbilling")
            # a and b share a row, odd has malformed usage, and junk predates recorded changes.
            self.assertEqual(len(self.table(out)), 2)
            self.assertEqual(self.table(out)[0]["usd_per_accepted"], "-")
            self.assertEqual(self.table(out)[1]["settled"], "2")

    def test_claude_fix_counts_once_and_prevents_first_pass(self):
        with tempfile.TemporaryDirectory() as d:
            approved = "Verdict: Approved\nchanges-sha256: sha\n"
            self.add(d, "run", "clean", worker="clean", review=approved + "Summary: Fixed by: Claude yesterday")
            self.add(d, "run", "fixed", review=approved + "Fixed by: Claude: corrected the output")
            self.add(d, "run", "retry", review=approved + "fixed BY: claude: adjusted the check")
            self.add(d, "run", "retry-r2")
            self.add(d, "run", "pending", review="Fixed by: Claude: still checking")
            rows = self.rows(M.stats({"runsDir": d}))
            self.assertEqual((rows["clean"]["first_pass"], rows["clean"]["claude_fixed"]), ("100%", "0"))
            self.assertEqual((rows["w"]["first_pass"], rows["w"]["claude_fixed"]), ("0%", "2"))

    def test_records_join_counted_attempts_with_their_costs_and_line_counts(self):
        with tempfile.TemporaryDirectory() as d:
            repo = pathlib.Path(d, "sample")
            self.add(d, "run", "task", worker_type=None, model="", repo=repo, main_repo=repo,
                     failure="provider", status="failed: usage limit", changes="2 files +5 -3 (cut)",
                     usage=self.usage(7, 3, None, model="small"))
            self.add(d, "run", "task-r2", model="large", changes="1 files +4 -2",
                     usage=self.usage(10, 6, 1.25), started="2026-11-18 10:20:00", finished="2026-11-18 10:25:00")
            self.add(d, "run", "task-r3", status="canceled: dropped", changes="1 files +100 -100")
            self.add(d, "run", "unpriced", worker="other", changes="unavailable: no repo")
            self.add(d, "run", "legacy", changes=None)
            records, legacy = M.stats_records({"runsDir": d, "workers": {"w": {"type": "codex"}}})
            self.assertEqual((len(records), legacy), (2, 1))
            by_worker = {r["worker"]: r for r in records}
            expected = dict(repo="sample", type="codex", tier="low", worker="w", model="small",
                            started=datetime.datetime(2026, 11, 18, 10), settled=True, accepted=True,
                            open=False, first_pass=True, attempts=1, blocked=False, check_failed=False,
                            needs_fixes=False, claude_fixed=False, outside_failures=1, tokens_in=17,
                            tokens_out=9, usd=1.25, priced_partially=True, minutes=15, billing="metered",
                            lines_added=9, lines_removed=5)
            self.assertEqual({key: by_worker["w"][key] for key in expected}, expected)
            other = by_worker["other"]
            self.assertEqual((other["usd"], other["lines_added"], other["lines_removed"]), (None, 0, 0))

    def test_table_rounds_cost_after_adding_each_attempt_in_order(self):
        with tempfile.TemporaryDirectory() as d:
            self.add(d, "run", "one", usage=self.usage(1, 1, 0.01))
            self.add(d, "run", "two", usage=self.usage(1, 1, 0.01))
            self.add(d, "run", "two-r2", usage=self.usage(1, 1, 0.07))
            self.assertEqual(self.table(M.stats({"runsDir": d}))[0]["usd_per_accepted"], "0.05")

    def overview_fixture(self, root):
        for day, count in ((16, 1), (18, 2), (21, 3), (22, 4)):
            repo = pathlib.Path(root, "older" if day == 16 else "recent")
            for i in range(count):
                self.add(root, "run", f"day-{day}-{i}", started=f"2026-11-{day} 10:00:00",
                         finished=f"2026-11-{day} 10:10:00", repo=repo, main_repo=repo,
                         review="Verdict: Approved\nchanges-sha256: sha\nFixed by: Claude: repaired" if day == 16 else None)
        return stats_view.view(*M.stats_records({"runsDir": root}), datetime.date(2026, 11, 23))

    def test_heatmap_weeks_name_the_month_where_it_starts(self):
        june = stats_view.view([], 0, datetime.date(2027, 6, 1))["weeks"]
        self.assertEqual(len(june), 53)
        self.assertEqual((june[-1]["month"], june[-1]["starts_month"], june[-1]["first_label"]), ("Jun", True, True))
        self.assertEqual(june[-1]["days"][0], "2027-05-31")  # weeks start on Monday
        late = stats_view.view([], 0, datetime.date(2026, 11, 30))["weeks"][-1]
        self.assertEqual((late["month"], late["starts_month"], late["first_label"]), ("Nov", False, False))

    def test_json_stats_match_the_overview_and_tables_for_filtered_work(self):
        today = datetime.date.today()
        day = today - datetime.timedelta(days=1)
        run = today.strftime("%Y%m%d") + "-1200-run"
        with tempfile.TemporaryDirectory() as d:
            repo = pathlib.Path(d, "sample")
            self.add(d, run, "kept", started=f"{day} 10:00:00", finished=f"{day} 10:10:00",
                     repo=repo, main_repo=repo, usage=self.usage(1234, 250, 0.25))
            self.add(d, run, "legacy", started=f"{day} 11:00:00", changes=None)
            self.add(d, run, "early", started=f"{day - datetime.timedelta(days=1)} 10:00:00")
            self.add(d, run, "late", started=f"{today} 10:00:00")
            self.add(d, "20000101-1200-old", "old-run", started=f"{day} 10:00:00")
            cfg = {"runsDir": d}
            result = Cli.run_cli(cfg, "stats", "--json", "--days", "5", "--since", str(day), "--until", str(day))
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
        as_of = datetime.date.fromisoformat(data["today"])
        self.assertLessEqual(today, as_of)
        self.assertLessEqual(as_of, datetime.date.today())
        self.assertEqual((data["version"], data["days"]), (3, {str(day): 1}))
        self.assertEqual(data["legacy_note"], "1 pieces from before reviews were recorded are left out.")
        self.assertEqual([r["name"] for r in data["ranges"]], ["All time", "Last 7 days", "Last 30 days"])
        for r, span in zip(data["ranges"], ((as_of - day).days + 1, 7, 30)):
            self.assertEqual(r["metrics"], [
                ["Pieces of work", "1 (1 settled/0 open)"], ["First pass", "100%"], ["Accepted", "1"],
                ["Attempts per work", "1.0"], ["Sent back", "0"], ["Claude fixed", "0"], ["Blocked", "0"],
                ["Check failed", "0"], ["Outside failures", "0"], ["Active days", f"1/{span}"],
                ["Busiest day", str(day)], ["Longest streak", "1"], ["Favorite worker type", "claude"],
                ["Current streak", "1" if (as_of - day).days == 1 else "0"], ["Median minutes", "10.0"],
                ["Tokens used", "1.5k"], ["Tokens per accepted", "1.5k"],
            ])
            self.assertEqual(r["usage"], "Input 1.2k · Output 250 · Cost ≈$0.25 · Lines +1 -0")
            self.assertEqual(r["types"], "claude 100% first pass (n=1)")
            self.assertEqual(r["fun"], "Workers added 1 of the ~9k lines in the original UNIX v6 kernel.")
            self.assertEqual(r["sample_note"], "* fewer than 30 settled: small sample")
            for tab, keys, group in (("Repos", ["Repo", "Type"], ["sample", "claude"]),
                                     ("Workers", ["Worker", "Model"], ["w", "m"])):
                table = r["tables"][tab]
                self.assertTrue(table["has_small"])
                self.assertEqual(table["keys"], len(keys))
                self.assertEqual(table["short"][len(keys)], "Set")
                self.assertEqual(table["columns"], keys + ["Settled", "First pass", "Sent back", "Claude fixed",
                                                          "Blocked", "Check failed", "Cost/accepted"])
                self.assertEqual(table["rows"], [{"cells": group + ["1", "100%*", "0", "0", "0", "0", "$0.25"],
                                                  "bar": 10, "small": True, "section": None}])
            models = r["tables"]["Models"]
            self.assertEqual(models["columns"], ["Model", "Settled", "First pass", "Check failed", "Outside failures",
                                                 "Median minutes", "Tokens/accepted", "Out tok/s", "Cost/accepted"])
            self.assertEqual(models["rows"][0]["section"], "All work")
            self.assertEqual(models["rows"][0]["cells"], ["  m", "1", "100%*", "0", "0", "10.0", "1.5k", "0", "$0.25"])

    def test_models_table_uses_api_s_for_out_tok_per_sec_and_survives_ledger(self):
        today = datetime.date(2026, 11, 23)
        with tempfile.TemporaryDirectory() as d:
            runs, ledger = pathlib.Path(d, "runs"), pathlib.Path(d, "ledger.db")
            # Task with api_s: 8000 out / 100s = 80 tok/s (wall time is 20m = 1200s => 7 tok/s).
            self.add(runs, "20261123-1000-r", "a", model="m1", started="2026-11-23 10:00:00", finished="2026-11-23 10:20:00",
                     usage={"model": "m1", "input": 50000, "output": 8000, "usd": 0.5, "billing": "subscription", "api_s": 100.0})
            # Legacy task for same model without api_s should not dilute api_s rate.
            self.add(runs, "20261123-1000-r", "b", model="m1", started="2026-11-23 10:00:00", finished="2026-11-23 10:20:00",
                     usage={"model": "m1", "input": 50000, "output": 2000, "usd": 0.5, "billing": "subscription"})
            cfg = {"runsDir": str(runs), "ledger": str(ledger)}
            data = stats_view.view(*M.stats_records(cfg), today)
            rows = {r["cells"][0].strip(): r["cells"] for r in data["ranges"][0]["tables"]["Models"]["rows"]}
            self.assertEqual(rows["m1"][7], "80")
            # After deleting runs, the ledger row still carries api_s and reports 80 tok/s.
            shutil.rmtree(runs)
            data2 = stats_view.view(*M.stats_records(cfg), today)
            rows2 = {r["cells"][0].strip(): r["cells"] for r in data2["ranges"][0]["tables"]["Models"]["rows"]}
            self.assertEqual(rows2["m1"][7], "80")

    def test_heat_levels_use_all_history_but_emit_only_the_last_371_days(self):
        today = datetime.date(2026, 11, 23)
        oldest = today - datetime.timedelta(days=370)
        with tempfile.TemporaryDirectory() as d:
            for day, count in ((oldest - datetime.timedelta(days=1), 1), (oldest, 2), (today, 3)):
                for i in range(count):
                    self.add(d, "run", f"work-{day}-{i}", started=f"{day} 10:00:00", finished=f"{day} 10:10:00")
            data = stats_view.view(*M.stats_records({"runsDir": d}), today)
        self.assertEqual(data["days"], {str(oldest): 2, str(today): 4})
        self.assertEqual(len(data["weeks"]), 53)
        self.assertEqual(data["weeks"][-1]["days"][0], str(today))

    def test_overview_shows_calendar_and_outcome_metrics(self):
        with tempfile.TemporaryDirectory() as d:
            data = self.overview_fixture(d)
        labels = data["labels"]
        self.assertEqual(labels["tabs"], ["Overview", "Repos", "Workers", "Models"])
        self.assertEqual(labels["weekdays"], ["Mon", "", "Wed", "", "Fri", "", ""])
        self.assertEqual((labels["less"], labels["shades"], labels["more"]), ("Less", "·░▒▓█", "More"))
        metrics = dict(data["ranges"][0]["metrics"])
        for label, value in (("Pieces of work", "10 (10 settled/0 open)"), ("Favorite worker type", "claude"),
                             ("Median minutes", "10.0"), ("Sent back", "0"), ("Check failed", "0"),
                             ("First pass", "90%"), ("Claude fixed", "1"), ("Accepted", "10"),
                             ("Active days", "4/8"), ("Busiest day", "2026-11-22"),
                             ("Longest streak", "2"), ("Current streak", "2")):
            self.assertEqual(metrics[label], value, label)
        self.assertEqual(data["weeks"][-2]["days"], [f"2026-11-{day}" for day in range(16, 23)])
        self.assertEqual(data["days"], {"2026-11-16": 1, "2026-11-18": 2, "2026-11-21": 3, "2026-11-22": 4})

    def test_range_filters_outcomes_but_preserves_the_calendar(self):
        with tempfile.TemporaryDirectory() as d:
            data = self.overview_fixture(d)
        last_week = next(r for r in data["ranges"] if r["name"] == "Last 7 days")
        metrics = dict(last_week["metrics"])
        self.assertEqual(metrics["First pass"], "100%")
        self.assertEqual(metrics["Active days"], "3/7")
        self.assertEqual([row["cells"][0] for row in last_week["tables"]["Repos"]["rows"]], ["recent"])
        self.assertEqual(data["days"]["2026-11-16"], 1)

    def test_overview_formats_usage_and_compares_read_only_work_to_a_book(self):
        with tempfile.TemporaryDirectory() as d:
            self.add(d, "run", "read", changes="0 files +0 -0", usage=self.usage(1_000_000, 207_400, 0.25))
            self.add(d, "run", "unknown", changes="0 files +0 -0")
            data = stats_view.view(*M.stats_records({"runsDir": d}), datetime.date(2026, 11, 23))
        overview = data["ranges"][0]
        self.assertEqual(overview["usage"], "Input 1m · Output 207.4k · Cost ≥$0.25 · Lines +0 -0")
        self.assertEqual(overview["fun"], "Workers used ~1× the tokens of War and Peace (~800k tokens)")

    def test_group_tables_mark_small_samples_and_show_first_pass_bars(self):
        with tempfile.TemporaryDirectory() as d:
            overview = self.overview_fixture(d)["ranges"][0]
        tables = overview["tables"]
        self.assertEqual(overview["sample_note"], "* fewer than 30 settled: small sample")
        for tab, group, settled, rate, bars in (("Repos", ["recent", "claude"], "9", "100%*", 10),
                                                ("Repos", ["older", "claude"], "1", "  0%*", 0),
                                                ("Workers", ["w", "m"], "10", " 90%*", 9)):
            row = next(row for row in tables[tab]["rows"] if row["cells"][0] == group[0])
            self.assertEqual(row["cells"][:len(group) + 2], group + [settled, rate])
            self.assertEqual((row["bar"], row["small"]), (bars, True))

    def test_models_tab_compares_models_only_where_each_settled_enough(self):
        with tempfile.TemporaryDirectory() as d:
            repo = pathlib.Path(d, "shared")
            for model, count in (("fast", 10), ("slow", 10), ("rare", 3)):
                for i in range(count):
                    self.add(d, "run", f"{model}-{i}", model=model, tier="high", started="2026-11-20 10:00:00",
                             finished="2026-11-20 10:10:00", repo=repo, main_repo=repo,
                             usage=self.usage(1000, 6000 if model == "fast" else 600, 0.1))
            self.add(d, "run", "old-model", worker="w", model="rare", tier="low")
            data = stats_view.view(*M.stats_records({"runsDir": d}), datetime.date(2026, 11, 23))
        tables = data["ranges"][0]["tables"]
        self.assertEqual([r["cells"][:2] for r in tables["Workers"]["rows"]], [["w", "fast"]])
        rows = [(r["section"], r["cells"][0].strip(), r["cells"][7]) for r in tables["Models"]["rows"]]
        self.assertEqual(rows, [("All work", "fast", "10"), ("All work", "rare", "1"), ("All work", "slow", "1"),
                                ("Same tier: high", "fast", "10"), ("Same tier: high", "slow", "1"),
                                ("Same repo: shared", "fast", "10"), ("Same repo: shared", "slow", "1")])
        self.assertEqual([r["hotkey"] for r in data["ranges"]], ["a", "w", "m"])
        self.assertIn("≥10", tables["Models"]["note"])

    def test_check_failed_still_counts_after_a_passing_recheck(self):
        with tempfile.TemporaryDirectory() as d:
            self.add(d, "run", "rechecked", status="done", check_before="fail (exit 1)", check="pass (exit 0)",
                     review="Verdict: Approved\nchanges-sha256: sha\nFixed by: Claude: fixed test\n")
            self.add(d, "run", "clean", status="done", check="pass")
            row = self.table(M.stats({"runsDir": d}))[0]
            self.assertEqual((row["settled"], row["accepted"], row["check_failed"], row["claude_fixed"]),
                             ("2", "2", "1", "1"))


class Ledger(unittest.TestCase):
    add = Stats.add
    usage = staticmethod(Stats.usage)
    table = staticmethod(Stats.table)
    rows = Stats.rows

    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        patch = unittest.mock.patch.dict(os.environ, {"HOME": home.name})
        patch.start()
        self.addCleanup(patch.stop)

    @staticmethod
    def env(d):
        runs = pathlib.Path(d, "runs")
        ledger = pathlib.Path(d, "ledger.db")
        return runs, ledger, {"runsDir": str(runs), "ledger": str(ledger)}

    @staticmethod
    def db_rows(ledger):
        with contextlib.closing(sqlite3.connect(ledger)) as conn:
            return conn.execute("SELECT key, run, started, schema, data FROM pieces ORDER BY key").fetchall()

    @staticmethod
    def goal_rows(ledger):
        with contextlib.closing(sqlite3.connect(ledger)) as conn:
            return {gid: (status, ended, schema, json.loads(data)) for gid, status, ended, schema, data in
                    conn.execute("SELECT id, status, ended, schema, data FROM auto_goals")}

    def test_goal_freezes_outcomes_and_charges_each_started_attempt(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            runs, ledger, cfg = self.env(d)
            card = pathlib.Path(d, "goal.md")
            card.write_text("Private objective and acceptance")
            self.assertEqual(M.auto_start(cfg, "s", card, title="Private title", budget_tokens=1234), 0)
            gid, = self.goal_rows(ledger)
            self.assertEqual(self.goal_rows(ledger)[gid], ("active", None, 1, {}))
            self.assertEqual(M.auto_decide(cfg, "s", why="Private decision"), 0)
            decision, = M.read_auto_decisions(str(runs), "s")
            self.assertEqual(M.auto_outcome(cfg, "s", decision["decision_id"], action="Private action",
                                            result="Private result"), 0)
            with (runs / ".auto-s" / "decisions.jsonl").open("a") as f:
                f.write("broken\n" + json.dumps({"kind": "summary", "goal_id": gid}) + "\n")
                f.write(json.dumps({"kind": "decision", "goal_id": "other"}) + "\n")
            self.add(runs, "run", "manual", usage=self.usage(500, 500, 50))
            self.add(runs, "run", "retake", retry_of="run/manual", goal_id=gid, usage=self.usage(1, 2, 1))
            self.add(runs, "run", "first", goal_id=gid, status="failed: blocked", failure="blocked",
                     usage=self.usage(3, 4, 2))
            self.add(runs, "run", "fix", retry_of="run/first", goal_id=gid, check_before="fail",
                     usage=self.usage(5, 6, None))
            pending = self.add(runs, "run", "pending", goal_id=gid, review="", usage=self.usage(7, 8, 3))
            self.add(runs, "run", "canceled", goal_id=gid, status="canceled: auto deadline",
                     usage=self.usage(9, 10, 4))
            self.add(runs, "run", "refused", goal_id=gid, started="", status="failed: refused, auto task_limited")
            self.assertEqual(M.auto_end(cfg, "s", "blocked", reason="Private reason"), 0)
            row = self.goal_rows(ledger)[gid]
            status, ended, schema, data = row
            self.assertEqual((status, schema), ("blocked", 1))
            self.assertTrue(ended)
            self.assertEqual((data["new_tasks"], data["retries"], data["attempts"]), (3, 2, 5))
            self.assertEqual((data["settled"], data["accepted"], data["open"], data["first_pass"]), (1, 1, 1, 0))
            self.assertEqual((data["blocked"], data["check_failed"], data["decisions"]), (1, 1, 1))
            self.assertEqual((data["tokens_in"], data["tokens_out"], data["usd"]), (25, 30, 10))
            self.assertTrue(data["usage_complete"] and data["priced_partially"])
            self.assertEqual((data["max_tasks"], data["budget_tokens"]), (60, 1234))
            self.assertTrue(M.stats_when(data["deadline"]))
            (pending / "review.md").write_text("Verdict: Approved\nchanges-sha256: sha\n")
            records, _ = M.stats_records(cfg)
            self.assertEqual(sum(r["accepted"] for r in records), 3)
            self.assertEqual(self.goal_rows(ledger)[gid], row)
            with contextlib.closing(sqlite3.connect(ledger)) as conn:
                self.assertNotIn("Private", "\n".join(conn.iterdump()))
            text = M.stats(cfg)
            self.assertIn("Worker tokens recorded: 55, cost: ≥$10.00", text)
            self.assertIn("Task success rate: 100%, first pass: 0%", text)
            self.assertIn("Blocked: 1, check failed: 1", text)

    def test_cross_goal_retry_charges_usage_without_moving_the_outcome(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            runs, ledger, cfg = self.env(d)
            card = pathlib.Path(d, "goal.md")
            card.write_text("Goal")
            start = int(time.time()) - 2
            for i, session in enumerate(("a", "b")):
                self.assertEqual(M.auto_start(cfg, session, card, now_ts=start + i), 0)
            first, second = [M.load_auto_state(str(runs), session)[0]["id"] for session in ("a", "b")]
            self.add(runs, "one", "root", goal_id=first, status="failed: unavailable", failure="provider",
                     usage=self.usage(1, 2, 0.25))
            self.add(runs, "two", "retry", goal_id=second, retry_of="one/root", usage=self.usage(3, 4, 0.5))
            self.add(runs, "two", "open", goal_id=second, status="failed: unavailable", failure="infra",
                     usage=self.usage(5, 6, 1))
            for session in ("a", "b"):
                self.assertEqual(M.auto_end(cfg, session, "stopped", reason="stop"), 0)
            rows = self.goal_rows(ledger)
            a, b = rows[first][3], rows[second][3]
            self.assertEqual((a["accepted"], a["first_pass"], a["tokens_in"], a["usd"]), (1, 1, 1, 0.25))
            self.assertEqual((b["accepted"], b["open"], b["new_tasks"], b["retries"]), (0, 1, 1, 1))
            self.assertEqual((b["tokens_in"], b["tokens_out"], b["usd"]), (8, 10, 1.5))
            M.stats_records(cfg)
            shutil.rmtree(runs / "one")
            with contextlib.closing(sqlite3.connect(ledger)) as conn, conn:
                conn.execute("DELETE FROM auto_goals")
            M.stats(cfg)
            self.assertEqual(self.goal_rows(ledger), rows)

    def test_stats_does_not_freeze_before_deadline_cancellation_finishes(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            runs, ledger, cfg = self.env(d)
            card = pathlib.Path(d, "goal.md")
            card.write_text("Goal")
            self.assertEqual(M.auto_start(cfg, "s", card), 0)
            gid, = self.goal_rows(ledger)
            task = self.add(runs, "run", "working", goal_id=gid, status="running", finished="")
            self.assertTrue(M._auto_flip_time_limited(str(runs), "s", gid))
            M.stats(cfg)
            self.assertEqual(self.goal_rows(ledger)[gid][0], "active")
            (task / "usage").write_text(json.dumps(self.usage(7, 2, None)))
            M.write_status(str(task), "canceled: auto deadline")
            M.stats(cfg)
            status, _, _, data = self.goal_rows(ledger)[gid]
            self.assertEqual((status, data["open"], data["tokens_in"]), ("time_limited", 0, 7))

    def test_goals_by_start_keep_overnight_work_and_leave_tsv_and_overview_ranges_alone(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            runs, ledger, cfg = self.env(d)
            card = pathlib.Path(d, "goal.md")
            card.write_text("Goal")
            today = datetime.date.today()
            day = today - datetime.timedelta(days=10)
            start = datetime.datetime.combine(day, datetime.time(23))
            end = start + datetime.timedelta(hours=7)
            since = M.stats_bound(f"{day} 23:00")
            until = M.stats_bound(str(day), until=True)
            no_goals = M.stats(cfg)
            self.assertEqual(M.auto_start(cfg, "s", card, now_ts=start.timestamp(), hours=12), 0)
            gid, = self.goal_rows(ledger)
            run = end.strftime("%Y%m%d-run")
            self.add(runs, run, "done", goal_id=gid, started=str(end - datetime.timedelta(hours=2)),
                     finished=str(end), usage=self.usage(12, 4, 0.5))
            self.add(runs, run, "failed", goal_id=gid, started=str(end - datetime.timedelta(hours=1)),
                     finished=str(end), status="failed: check", failure="task")
            self.assertEqual(M.auto_end(cfg, "s", "complete", reason="finished", now_ts=end.timestamp()), 0)
            # Force a date-filtered call to backfill before the piece window drops the overnight tasks.
            ledger.unlink()
            text = M.stats(cfg, since=since, until=until)
            table, auto = text.split("\n\nAuto\n")
            self.assertEqual(table, no_goals)
            self.assertNotIn("\t", auto)
            self.assertIn("Goals started: 1 (1 ended, 0 active)", auto)
            self.assertIn("Wall duration: 7h 00m total, 7h 00m median", auto)
            self.assertIn("Settled: 2, accepted: 1, open: 0", auto)
            self.assertIn("Task success rate: 50%, first pass: 100%", auto)
            self.assertIn("Worker tokens recorded: ≥16, cost: ≥$0.50", auto)
            self.assertEqual(self.goal_rows(ledger)[gid][3]["accepted"], 1)
            self.assertEqual(M.stats(cfg, until=since), no_goals)
            self.assertNotIn("\nAuto\n", M.stats(cfg, days=10))
            self.assertIn(auto, M.stats(cfg, days=11, by=("repo", "type", "worker")))
            next_day = M.stats(cfg, since=M.stats_bound(str(end.date())))
            self.assertNotIn("\nAuto\n", next_day)
            self.assertEqual(self.table(next_day)[0]["settled"], "2")
            result = Cli.run_cli(cfg, "stats", "--json", "--since", f"{day} 23:00", "--until", str(day))
            self.assertEqual(result.returncode, 0, result.stderr)
            view = json.loads(result.stdout)
            self.assertEqual((view["version"], view["labels"]["tabs"]), (3, ["Overview", "Repos", "Workers", "Models"]))
            all_time, week, month = [dict(r["metrics"]) for r in view["ranges"]]
            self.assertNotIn("Auto goals", week)
            for metrics in (all_time, month):
                self.assertEqual(metrics["Accepted"], "0")
                self.assertEqual(metrics["Auto goals"], "1 (1 ended, 0 active)")
                self.assertEqual(metrics["Goal success rate"], "100%")
                self.assertEqual(metrics["Auto wall duration"], "7h 00m total, 7h 00m median")
                self.assertEqual(metrics["Auto accepted"], "1")
                self.assertEqual(metrics["Auto task success rate"], "50%")
                self.assertEqual(metrics["Auto decisions"], "0")

    def test_live_active_and_frozen_zero_task_goals(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            runs, ledger, cfg = self.env(d)
            card = pathlib.Path(d, "goal.md")
            card.write_text("Goal")
            start = datetime.datetime(2026, 11, 18, 10)
            self.assertEqual(M.auto_start(cfg, "s", card, now_ts=start.timestamp()), 0)
            active_path = runs / ".auto-s" / "state.json"
            active = json.loads(active_path.read_text())
            with contextlib.closing(sqlite3.connect(ledger)) as conn, conn:
                conn.execute("UPDATE auto_goals SET started='2000-01-01 00:00:00'")
            live = M.stats(cfg, since=start)
            self.assertIn("Goals started: 1 (0 ended, 1 active)", live)
            self.assertIn("Goal success rate: -", live)
            self.assertIn("Wall duration: -", live)
            self.assertEqual(M.auto_end(cfg, "s", "complete", reason="met", now_ts=start.timestamp() + 60), 0)
            frozen = self.goal_rows(ledger)[active["id"]]
            self.assertEqual((frozen[0], frozen[3]["attempts"], frozen[3]["open"]), ("complete", 0, 0))
            M._record_auto_ledger(cfg, start=active)
            self.assertEqual(self.goal_rows(ledger)[active["id"]], frozen)
            with contextlib.closing(sqlite3.connect(ledger)) as conn, conn:
                conn.execute("UPDATE auto_goals SET status='blocked', started='2000-01-01 00:00:00'")
            self.assertIn("Goal success rate: 100%", M.stats(cfg, since=start))
            with contextlib.closing(sqlite3.connect(ledger)) as conn, conn:
                conn.execute("UPDATE auto_goals SET status='complete', started=?", (str(start),))
            active_path.write_text(json.dumps(active))
            for i, session in enumerate(("stopped", "active"), 1):
                self.assertEqual(M.auto_start(cfg, session, card, now_ts=start.timestamp() + i), 0)
            self.assertEqual(M.auto_end(cfg, "stopped", "stopped", reason="stop", now_ts=start.timestamp() + 181), 0)
            text = M.stats(cfg)
            self.assertIn("Goals started: 3 (2 ended, 1 active)", text)
            self.assertIn("Goal success rate: 50%", text)
            self.assertIn("complete 1, blocked 0, stopped 1", text)
            self.assertIn("Wall duration: 4m00s total, 2m00s median", text)
            self.assertIn("Task success rate: -, first pass: -", text)
            self.assertIn("Worker tokens recorded: 0, cost: -", text)
            shutil.rmtree(runs)
            self.assertEqual(M.stats(cfg), text)

    def test_backfill_current_and_archived_state_from_live_then_ledger_pieces(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            runs, ledger, cfg = self.env(d)
            card = pathlib.Path(d, "goal.md")
            card.write_text("Goal")
            folder = runs / ".auto-s"
            self.assertEqual(M.auto_start(cfg, "s", card), 0)
            first, = self.goal_rows(ledger)
            self.assertEqual(M.auto_decide(cfg, "s", why="Keep this private"), 0)
            self.add(runs, "run", "work", goal_id=first, usage=self.usage(7, 3, 0.25))
            self.assertEqual(M.auto_end(cfg, "s", "complete", reason="ok"), 0)
            self.assertEqual(M.auto_start(cfg, "s", card), 0)
            second = json.loads((folder / "state.json").read_text())["id"]
            self.assertEqual(M.auto_end(cfg, "s", "blocked", reason="blocked"), 0)
            (folder / "goal.md").unlink()
            (folder / "history" / first / "goal.md").unlink()
            for args in (("stats", "--by", "repo"), ("stats", "--json"), ("clean",)):
                with self.subTest(args=args):
                    with contextlib.closing(sqlite3.connect(ledger)) as conn, conn:
                        conn.execute("DELETE FROM auto_goals WHERE id=?", (first,))
                        conn.execute("UPDATE auto_goals SET status='active', ended=NULL, data='{}' WHERE id=?", (second,))
                    result = Cli.run_cli(cfg, *args)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    rows = self.goal_rows(ledger)
                    self.assertEqual((rows[first][0], rows[second][0]), ("complete", "blocked"))
                    data = rows[first][3]
                    self.assertEqual((data["accepted"], data["decisions"], data["tokens_in"], data["usd"]),
                                     (1, 1, 7, 0.25))
                    if (runs / "run").exists():
                        shutil.rmtree(runs / "run")
            saved = M.stats(cfg)
            shutil.rmtree(folder)
            self.assertEqual(M.stats(cfg), saved)

    def test_auto_ledger_errors_warn_and_keep_live_stats(self):
        with tempfile.TemporaryDirectory() as d:
            runs, ledger, cfg = self.env(d)
            ledger.mkdir()
            card = pathlib.Path(d, "goal.md")
            card.write_text("Goal")
            for args in (("auto", "start", "s", "--goal-file", str(card)),
                         ("auto", "end", "s", "complete", "--reason", "done"), ("stats",)):
                result = Cli.run_cli(cfg, *args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"muster: ledger {ledger}:", result.stderr)
            self.assertIn("Goals started: 1 (1 ended, 0 active)", result.stdout)
            self.assertIn("Goal success rate: 100%", result.stdout)

    def test_bad_goal_snapshot_warns_without_hiding_other_goals(self):
        with tempfile.TemporaryDirectory() as d:
            runs, ledger, cfg = self.env(d)
            with contextlib.closing(M.open_ledger(str(ledger))) as conn, conn:
                for gid, data in (("bad", '{"accepted":"bad"}'), ("good", '{"accepted":1,"settled":1}')):
                    conn.execute("INSERT INTO auto_goals VALUES (?, 's', '2026-11-18 10:00:00', "
                                 "'2026-11-18 10:01:00', 'complete', 1, ?, '2026-11-18 10:01:00')", (gid, data))
            result = Cli.run_cli(cfg, "stats", "--json")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"muster: ledger {ledger}:", result.stderr)
            metrics = dict(json.loads(result.stdout)["ranges"][0]["metrics"])
            self.assertEqual(metrics["Auto goals"], "1 (1 ended, 0 active)")

    def test_settled_piece_survives_deleting_its_run_folder(self):
        with tempfile.TemporaryDirectory() as d:
            runs, ledger, cfg = self.env(d)
            repo = pathlib.Path(d, "sample")
            run = "20261118-1000-one"
            self.add(runs, run, "task", failure="provider", status="failed: usage limit", repo=repo, main_repo=repo,
                     changes="1 files +5 -2", usage=self.usage(10, 5, 0.5))
            self.add(runs, run, "task-r2", repo=repo, main_repo=repo, changes="2 files +8 -3",
                     started="2026-11-18 10:15:00", finished="2026-11-18 10:25:00", usage=self.usage(20, 10, 0.75))
            today = datetime.date(2026, 11, 23)
            records_before, legacy_before = M.stats_records(cfg)
            text_before = M.stats(cfg, by=("repo", "tier", "worker", "model"))
            default_before = M.stats(cfg)
            view_before = stats_view.view(records_before, legacy_before, today)

            shutil.rmtree(runs / run)

            records_after, legacy_after = M.stats_records(cfg)
            self.assertEqual(records_after, records_before)
            self.assertEqual(legacy_after, legacy_before)
            self.assertEqual(M.stats(cfg, by=("repo", "tier", "worker", "model")), text_before)
            self.assertEqual(M.stats(cfg), default_before)
            self.assertEqual(stats_view.view(records_after, legacy_after, today), view_before)

    def test_open_piece_is_not_written_and_disappears_on_delete(self):
        with tempfile.TemporaryDirectory() as d:
            runs, ledger, cfg = self.env(d)
            run = "20261118-1000-one"
            self.add(runs, run, "settled", worker="settled")
            self.add(runs, run, "running", worker="open-run", status="running", sha="", review="")
            self.add(runs, run, "unreviewed", worker="open-rev", status="done", sha="s1", review="")
            self.add(runs, run, "provider", worker="open-prov", status="failed: usage limit",
                     failure="provider", sha="", review="")
            records_before, _ = M.stats_records(cfg)
            self.assertEqual(sorted(r["worker"] for r in records_before),
                             ["open-prov", "open-rev", "open-run", "settled"])
            self.assertEqual([r[0] for r in self.db_rows(ledger)], [f"{run}/settled"])

            shutil.rmtree(runs / run)

            records_after, _ = M.stats_records(cfg)
            self.assertEqual([r["worker"] for r in records_after], ["settled"])
            self.assertEqual(sorted(self.rows(M.stats(cfg))), ["settled"])

    def test_legacy_piece_still_counts_after_deleting_its_run_folder(self):
        with tempfile.TemporaryDirectory() as d:
            runs, ledger, cfg = self.env(d)
            run = "20261118-1000-legacy"
            self.add(runs, run, "good", usage=self.usage(10, 5, 1.0))
            self.add(runs, run, "old", changes=None, sha="")
            today = datetime.date(2026, 11, 23)
            records_before, legacy_before = M.stats_records(cfg)
            text_before = M.stats(cfg)
            view_before = stats_view.view(records_before, legacy_before, today)
            self.assertEqual(legacy_before, 1)
            self.assertIn("1 pieces of work from before reviews were recorded are left out.", text_before)
            stored = {k: json.loads(data) for k, _, _, _, data in self.db_rows(ledger)}
            self.assertEqual(stored[f"{run}/old"], {"legacy": True, "_attempts": [f"{run}/old"]})

            shutil.rmtree(runs / run)

            records_after, legacy_after = M.stats_records(cfg)
            self.assertEqual(legacy_after, 1)
            self.assertEqual(M.stats(cfg), text_before)
            self.assertEqual(stats_view.view(records_after, legacy_after, today)["legacy_note"],
                             view_before["legacy_note"])

    def test_live_wins_when_review_verdict_changes_and_updates_ledger(self):
        with tempfile.TemporaryDirectory() as d:
            runs, ledger, cfg = self.env(d)
            run = "20261118-1000-live"
            task = self.add(runs, run, "a", sha="s1", review="Verdict: Approved\nchanges-sha256: s1\n")
            first = self.table(M.stats(cfg, by=("repo", "worker")))[0]
            self.assertEqual((first["settled"], first["accepted"], first["first_pass"], first["claude_fixed"]),
                             ("1", "1", "100%", "0"))

            # Changing the review to Needs fixes makes the piece open: live wins over the settled ledger row.
            (task / "review.md").write_text("Verdict: Needs fixes\nchanges-sha256: s1\n")
            opened = self.table(M.stats(cfg, by=("repo", "worker")))[0]
            self.assertEqual((opened["settled"], opened["open"]), ("0", "1"))

            # Updating review.md to an approved Claude-fixed verdict updates both live stats and the ledger row.
            (task / "review.md").write_text("Verdict: Approved\nchanges-sha256: s1\nFixed by: Claude: patched\n")
            updated = self.table(M.stats(cfg, by=("repo", "worker")))[0]
            self.assertEqual((updated["settled"], updated["accepted"], updated["first_pass"], updated["claude_fixed"]),
                             ("1", "1", "0%", "1"))

            shutil.rmtree(runs / run)
            after_delete = self.table(M.stats(cfg, by=("repo", "worker")))[0]
            self.assertEqual(after_delete, updated)

    def test_filters_match_live_behavior_and_unfiltered_live_keys_block_ledger(self):
        with tempfile.TemporaryDirectory() as d:
            runs, ledger, cfg = self.env(d)
            today = datetime.date.today()
            recent_run = today.strftime("%Y%m%d") + "-1000-recent"
            old_run = (today - datetime.timedelta(days=10)).strftime("%Y%m%d") + "-1000-old"
            for name, started in (("before", "2026-01-01 23:59:59"), ("early", "2026-01-02 00:00:00"),
                                  ("exact", "2026-01-02 12:34:00"), ("last", "2026-01-02 23:59:59"),
                                  ("next", "2026-01-03 00:00:00"), ("missing", "")):
                self.add(runs, recent_run, name, worker=name, started=started)
            self.add(runs, old_run, "old-del", worker="old-del", started="2026-01-02 12:34:00")
            self.add(runs, old_run, "old-live", worker="old-live", started="2026-01-02 12:34:00")
            self.add(runs, "undated", "nodate", worker="nodate", started="2026-01-02 12:34:00")

            # Populate the ledger with all pieces, then capture live filtered results.
            M.stats_records(cfg)
            queries = (
                ("--days", "5", "--by", "worker"),
                ("--days", "5", "--since", "2026-01-02", "--until", "2026-01-02", "--by", "worker"),
                ("--days", "5", "--since", "2026-01-02 12:34", "--until", "2026-01-03 00:00", "--by", "worker"),
                ("--since", "2026-01-02", "--until", "2026-01-02", "--by", "worker"),
            )
            before = {}
            for q in queries:
                res = Cli.run_cli(cfg, "stats", *q)
                self.assertEqual(res.returncode, 0, res.stderr)
                before[q] = [r["worker"] for r in self.table(res.stdout)]

            # Delete recent_run, undated, and old-del, keeping old-live on disk outside --days 5.
            shutil.rmtree(runs / recent_run)
            shutil.rmtree(runs / "undated")
            shutil.rmtree(runs / old_run / "old-del")

            for q in queries:
                res = Cli.run_cli(cfg, "stats", *q)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual([r["worker"] for r in self.table(res.stdout)], before[q], q)

            # Even if the ledger row for a live piece has a run date inside --days, the unfiltered live key blocks it.
            with contextlib.closing(sqlite3.connect(ledger)) as conn:
                with conn:
                    conn.execute("UPDATE pieces SET run = ? WHERE key = ?", (recent_run, f"{old_run}/old-live"))
            res = Cli.run_cli(cfg, "stats", "--days", "5", "--by", "worker")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertNotIn("old-live", [r["worker"] for r in self.table(res.stdout)])

    def test_resolve_repos_false_does_not_overwrite_stored_repo(self):
        with tempfile.TemporaryDirectory() as d:
            runs, ledger, cfg = self.env(d)
            repo = pathlib.Path(d, "myrepo")
            run = "20261118-1000-repo"
            self.add(runs, run, "a", repo=repo, main_repo=repo)
            records, _ = M.stats_records(cfg, resolve_repos=True)
            self.assertEqual(records[0]["repo"], "myrepo")

            # Calls without repo resolution must not overwrite the stored repo with "-".
            M.stats_records(cfg, resolve_repos=False)
            M.stats(cfg)

            shutil.rmtree(runs / run)
            after, _ = M.stats_records(cfg, resolve_repos=True)
            self.assertEqual(after[0]["repo"], "myrepo")
            rows = self.table(M.stats(cfg, by=("repo",)))
            self.assertEqual([(r["repo"], r["accepted"]) for r in rows], [("myrepo", "1")])

    def test_unwritable_or_corrupt_ledger_still_exits_zero_with_live_records(self):
        with tempfile.TemporaryDirectory() as d:
            runs = pathlib.Path(d, "runs")
            self.add(runs, "20261118-1000-run", "a", worker="live")

            corrupt = pathlib.Path(d, "corrupt.db")
            corrupt.write_text("not a sqlite database\n")
            blocker = pathlib.Path(d, "a-file")
            blocker.write_text("blocks directory creation\n")
            unwritable = blocker / "ledger.db"

            for bad, args in ((corrupt, ("stats",)), (corrupt, ("stats", "--json")),
                              (unwritable, ("stats", "--json")), (unwritable, ("stats", "--by", "repo,worker"))):
                with self.subTest(bad=bad.name, args=args):
                    res = Cli.run_cli({"runsDir": str(runs), "ledger": str(bad)}, *args)
                    self.assertEqual(res.returncode, 0, res.stderr)
                    self.assertIn(f"muster: ledger {bad}:", res.stderr)
                    if "--json" in args:
                        data = json.loads(res.stdout)
                        self.assertEqual(dict(data["ranges"][0]["metrics"])["Accepted"], "1")
                    else:
                        self.assertEqual(self.table(res.stdout)[0]["accepted"], "1")

    def test_goal_id_follows_first_counted_attempt_across_mixed_retries(self):
        with tempfile.TemporaryDirectory() as d:
            runs, ledger, cfg = self.env(d)
            self.add(runs, ".auto-hidden", "ignored")
            self.add(runs, "one", "queued", started="", goal_id="queued")
            self.add(runs, "one", "cancel", retry_of="one/queued", goal_id="canceled",
                     status="canceled: auto deadline")
            self.add(runs, "one", "first", retry_of="one/cancel", goal_id="first",
                     status="failed: blocked", failure="blocked")
            self.add(runs, "two", "fix", retry_of="one/first", goal_id="second", status="failed: check")
            self.add(runs, "two", "fix-r2", goal_id="second")
            self.add(runs, "two", "manual")
            self.add(runs, "two", "retake", retry_of="two/manual", goal_id="second")
            records, _ = M.stats_records(cfg)
            self.assertEqual(len(records), 2)
            piece, manual = records
            self.assertEqual((piece["goal_id"], piece["accepted"], piece["blocked"], piece["attempts"]),
                             ("first", True, True, 3))
            self.assertIsNone(manual["goal_id"])
            row = self.db_rows(ledger)[0]
            self.assertEqual((row[3], json.loads(row[4])["goal_id"]), (3, "first"))
            old = json.loads(row[4])
            del old["goal_id"]
            self.assertIsNone(M.decode_ledger_row(json.dumps(old), 2)["goal_id"])

    def test_older_schema_row_fills_missing_fields_with_zero_values(self):
        with tempfile.TemporaryDirectory() as d:
            runs, ledger, cfg = self.env(d)
            conn = M.open_ledger(str(ledger))
            try:
                old_payload = {
                    "tier": "standard", "worker": "w", "type": "claude", "model": "m", "repo": "sample",
                    "started": "2026-11-18 10:00:00", "settled": True, "accepted": True, "open": False,
                    "first_pass": True, "attempts": 1, "tokens_in": 100, "tokens_out": 50,
                    "obsolete_field": "drop me",
                }
                with conn:
                    conn.execute(
                        "INSERT INTO pieces (key, run, started, schema, data, updated) VALUES (?, ?, ?, ?, ?, ?)",
                        ("20261118-1000-old/a", "20261118-1000-old", "2026-11-18 10:00:00", 0,
                         json.dumps(old_payload), "2026-11-18 10:05:00"),
                    )
            finally:
                conn.close()

            records, legacy = M.stats_records(cfg)
            self.assertEqual((len(records), legacy), (1, 0))
            r = records[0]
            self.assertNotIn("obsolete_field", r)
            self.assertEqual(r["started"], datetime.datetime(2026, 11, 18, 10, 0, 0))
            self.assertEqual((r["outside_failures"], r["lines_added"], r["lines_removed"]), (0, 0, 0))
            self.assertEqual((r["needs_fixes"], r["claude_fixed"], r["blocked"], r["check_failed"],
                              r["priced_partially"]), (False, False, False, False, False))
            self.assertEqual((r["usd"], r["minutes"]), (None, None))
            self.assertEqual(r["attempt_costs"], [])
            self.assertEqual(r["billing"], "-")
            self.assertEqual(self.table(M.stats(cfg))[0]["accepted"], "1")
            view = stats_view.view(records, legacy, datetime.date(2026, 11, 23))
            self.assertEqual(dict(view["ranges"][0]["metrics"])["Accepted"], "1")

    def test_clean_writes_ledger_before_listing_and_warns_on_ledger_failure(self):
        with tempfile.TemporaryDirectory() as d:
            runs, ledger, cfg = self.env(d)
            old_run = "20260101-0000-old"
            t = self.add(runs, old_run, "a", worker="saved", usage=self.usage(50, 25, 0.5))
            (t / "stream.jsonl").write_bytes(b"x" * 2_100_000)
            old_time = time.time() - 40 * 86400
            for p in (*t.iterdir(), t, t.parent):
                os.utime(p, (old_time, old_time))
            self.assertFalse(ledger.exists())

            out = M.clean(cfg, days=14)
            self.assertIn(old_run, out)
            self.assertTrue(ledger.exists())

            shutil.rmtree(runs / old_run)
            rows = self.rows(M.stats(cfg))
            self.assertEqual((rows["saved"]["settled"], rows["saved"]["accepted"]), ("1", "1"))

            # When the ledger write fails, clean says so on its first line and still lists runs.
            t2 = self.add(runs, "20260102-0000-old2", "b", worker="w2")
            (t2 / "stream.jsonl").write_bytes(b"x" * 2_100_000)
            for p in (*t2.iterdir(), t2, t2.parent):
                os.utime(p, (old_time, old_time))
            corrupt = pathlib.Path(d, "corrupt.db")
            corrupt.write_text("not sqlite\n")
            bad_out = M.clean({"runsDir": str(runs), "ledger": str(corrupt)}, days=14)
            self.assertIn(f"muster: ledger {corrupt}:", bad_out.splitlines()[0])
            self.assertIn("20260102-0000-old2", bad_out)

    def test_clean_apply_trims_old_runs_and_keeps_what_the_pane_reads(self):
        with tempfile.TemporaryDirectory() as d:
            runs, ledger, cfg = self.env(d)
            big = b"x" * 2_100_000
            ok = self.add(runs, "20260101-0000-old", "ok", worker="w", usage=self.usage(50, 25, 0.5))
            bad = self.add(runs, "20260101-0000-old", "bad", worker="w")
            (bad / "status").write_text("failed: worker exited 1\n")
            for t in (ok, bad):
                (t / "stream.jsonl").write_bytes(big)
                (t / "log.txt").write_bytes(big)
                (t / "changes.diff").write_bytes(big)
                (t / "report.md").write_text("small\n")
                (t / "prompt.md").write_text("# Task: x\n")
                (t / "copy").mkdir()
                (t / "copy" / "blob").write_bytes(big)
            new = self.add(runs, "20261201-0000-new", "n", worker="w")
            (new / "stream.jsonl").write_bytes(big)
            old_time = time.time() - 40 * 86400
            for p in (*ok.iterdir(), *bad.iterdir(), ok / "copy" / "blob", bad / "copy" / "blob", ok, bad, ok.parent):
                os.utime(p, (old_time, old_time))

            # --only trims nothing.
            M.clean(cfg, days=14, apply=True, only=str(pathlib.Path(d, "nowhere")))
            self.assertTrue((ok / "stream.jsonl").exists())

            out = M.clean(cfg, days=14, apply=True)
            self.assertIn("trimmed run 20260101-0000-old: 8 MB", out)
            for t in (ok, bad):
                self.assertFalse((t / "copy").exists())
                for keep in ("status", "meta", "prompt.md", "changes.diff", "report.md"):
                    self.assertTrue((t / keep).exists(), (t.name, keep))
            self.assertTrue((ok / "usage").exists())
            self.assertFalse((ok / "log.txt").exists())
            self.assertFalse((ok / "stream.jsonl").exists())
            self.assertTrue((bad / "log.txt").exists())  # a failed task keeps both logs
            self.assertTrue((bad / "stream.jsonl").exists())
            self.assertTrue((new / "stream.jsonl").exists())
            self.assertNotIn("20260101-0000-old", M.clean(cfg, days=14))

    def test_clean_apply_compacts_kept_stream_jsonl_in_old_runs(self):
        with tempfile.TemporaryDirectory() as d:
            runs, ledger, cfg = self.env(d)
            init_line = b'{"type":"system","subtype":"init","model":"claude-sonnet-4-6"}\n'
            tick = b'{"type":"system","subtype":"thinking_tokens","thinking_tokens":123456}\n'
            result_line = b'{"type":"result","result":"DONE"}\n'
            # Failed task keeps its >1 MB stream.jsonl; done task keeps its <1 MB stream.jsonl.
            failed = self.add(runs, "20260101-0000-old", "failed-task", worker="w")
            (failed / "status").write_text("failed: worker exited 1\n")
            (failed / "stream.jsonl").write_bytes(init_line + tick * 32000 + result_line)
            small = self.add(runs, "20260101-0000-old", "small-done", worker="w")
            (small / "stream.jsonl").write_bytes(init_line + tick * 20 + result_line)
            # A live task in an old run must not be touched.
            live_task = self.add(runs, "20260102-0000-live", "running-task", worker="w")
            (live_task / "status").write_text("running\n")
            (live_task / "meta").write_text(f"worker=w\ntype=claude\npid={os.getpid()}\n")
            (live_task / "stream.jsonl").write_bytes(init_line + tick * 20 + result_line)
            old_time = time.time() - 40 * 86400
            for t in (failed, small, live_task):
                for p in (*t.iterdir(), t, t.parent):
                    os.utime(p, (old_time, old_time))

            # Read-only clean leaves files alone.
            M.clean(cfg, days=14)
            self.assertIn(b"thinking_tokens", (failed / "stream.jsonl").read_bytes())

            out = M.clean(cfg, days=14, apply=True)
            self.assertIn("trimmed run 20260101-0000-old: 2 MB", out)
            self.assertEqual((failed / "stream.jsonl").read_bytes(), init_line + result_line)
            self.assertEqual((small / "stream.jsonl").read_bytes(), init_line + result_line)
            self.assertEqual((live_task / "stream.jsonl").read_bytes(), init_line + tick * 20 + result_line)
            # Second clean --apply finds nothing more to compact.
            self.assertEqual(M.clean(cfg, days=14, apply=True), "Nothing to clean.")

    def test_doctor_reports_ledger_inside_runs_dir_and_non_string_ledger(self):
        worker = {"type": "claude", "command": sys.executable}
        with tempfile.TemporaryDirectory() as d:
            runs = os.path.join(d, "runs")
            for bad in (os.path.join(runs, "ledger.db"), os.path.join(runs, "sub", "ledger.db"), runs):
                probs = "\n".join(M.doctor({"runsDir": runs, "ledger": bad, "workers": {"w": worker}}))
                self.assertIn("must not sit inside runsDir", probs, bad)
            for bad_type in (123, ["a"], None, ""):
                probs = "\n".join(M.doctor({"runsDir": runs, "ledger": bad_type, "workers": {"w": worker}}))
                self.assertIn("ledger: expected a path string", probs, repr(bad_type))
            # Sibling directories with a shared prefix or outside runsDir are valid.
            for good in (os.path.join(d, "ledger.db"), os.path.join(d, "runs-other", "ledger.db")):
                self.assertEqual(M.doctor({"runsDir": runs, "ledger": good, "workers": {"w": worker}}), [])
            # Default ledger (~/.muster/ledger.db) inside runsDir (~/.muster) is also caught.
            probs = "\n".join(M.doctor({"runsDir": "~/.muster", "workers": {"w": worker}}))
            self.assertIn("must not sit inside runsDir", probs)

    def test_cross_run_retry_does_not_double_count_after_deleting_runs(self):
        with tempfile.TemporaryDirectory() as d:
            runs, ledger, cfg = self.env(d)
            repo = pathlib.Path(d, "sample")
            run_a = "20261118-1000-run-a"
            run_b = "20261119-1100-run-b"
            self.add(runs, run_a, "task", status="done", sha="s1",
                     review="Verdict: Needs fixes\nchanges-sha256: s1\n",
                     repo=repo, main_repo=repo, changes="1 files +5 -2",
                     started="2026-11-18 10:00:00", finished="2026-11-18 10:10:00",
                     usage=self.usage(10, 5, 0.5))
            self.add(runs, run_b, "task-canceled", retry_of=f"{run_a}/task",
                     status="canceled: superseded", started="", sha="", review="",
                     repo=repo, main_repo=repo)
            self.add(runs, run_b, "task-retry", retry_of=f"{run_a}/task",
                     status="done", sha="s2", review="Verdict: Approved\nchanges-sha256: s2\n",
                     repo=repo, main_repo=repo, changes="2 files +8 -3",
                     started="2026-11-19 11:00:00", finished="2026-11-19 11:20:00",
                     usage=self.usage(20, 10, 0.75))

            records_before, legacy_before = M.stats_records(cfg)
            text_before = M.stats(cfg, by=("repo", "tier", "worker", "model"))
            default_before = M.stats(cfg)
            self.assertEqual((len(records_before), legacy_before), (1, 0))
            self.assertNotIn("_attempts", records_before[0])

            stored = {k: json.loads(data) for k, _, _, _, data in self.db_rows(ledger)}
            self.assertEqual(list(stored), [f"{run_a}/task"])
            self.assertEqual(stored[f"{run_a}/task"]["_attempts"],
                             sorted([f"{run_a}/task", f"{run_b}/task-canceled", f"{run_b}/task-retry"]))

            # Deleting run A leaves the retry in run B orphaned on disk: still one piece, no new ledger row.
            shutil.rmtree(runs / run_a)
            records_after_a, legacy_after_a = M.stats_records(cfg)
            self.assertEqual((len(records_after_a), legacy_after_a), (1, 0))
            self.assertEqual(records_after_a, records_before)
            self.assertNotIn("_attempts", records_after_a[0])
            self.assertEqual(M.stats(cfg, by=("repo", "tier", "worker", "model")), text_before)
            self.assertEqual(M.stats(cfg), default_before)
            self.assertEqual([r[0] for r in self.db_rows(ledger)], [f"{run_a}/task"])

            # Deleting run B too still leaves exactly one piece with the same record.
            shutil.rmtree(runs / run_b)
            records_after_both, legacy_after_both = M.stats_records(cfg)
            self.assertEqual((len(records_after_both), legacy_after_both), (1, 0))
            self.assertEqual(records_after_both, records_before)
            self.assertNotIn("_attempts", records_after_both[0])
            self.assertEqual(M.stats(cfg, by=("repo", "tier", "worker", "model")), text_before)
            self.assertEqual(M.stats(cfg), default_before)

        # Deleting the later run while keeping the root attempt also uses the ledger row instead of partial live data.
        with tempfile.TemporaryDirectory() as d:
            runs, ledger, cfg = self.env(d)
            run_a = "20261118-1000-run-a"
            run_b = "20261119-1100-run-b"
            self.add(runs, run_a, "task", status="done", sha="s1",
                     review="Verdict: Needs fixes\nchanges-sha256: s1\n",
                     usage=self.usage(10, 5, 0.5))
            self.add(runs, run_b, "task-retry", retry_of=f"{run_a}/task",
                     status="done", sha="s2", review="Verdict: Approved\nchanges-sha256: s2\n",
                     usage=self.usage(20, 10, 0.75))
            records_before, _ = M.stats_records(cfg)

            shutil.rmtree(runs / run_b)
            records_after_b, _ = M.stats_records(cfg)
            self.assertEqual(records_after_b, records_before)
            self.assertNotIn("_attempts", records_after_b[0])

            # A round-one ledger row without _attempts is treated as unknown attempts, so live still wins.
            with contextlib.closing(sqlite3.connect(ledger)) as conn:
                row_data = json.loads(conn.execute("SELECT data FROM pieces WHERE key = ?",
                                                   (f"{run_a}/task",)).fetchone()[0])
                row_data.pop("_attempts", None)
                with conn:
                    conn.execute("UPDATE pieces SET data = ? WHERE key = ?",
                                 (json.dumps(row_data), f"{run_a}/task"))
            live_records, _ = M.stats_records(cfg)
            self.assertEqual(len(live_records), 1)
            self.assertTrue(live_records[0]["open"])
            self.assertNotIn("_attempts", live_records[0])


class Recheck(unittest.TestCase):
    def make_failed_check_task(self, d, check="test -f fixed.txt || { echo 'Error: missing fixed.txt'; exit 3; }"):
        repo = Run.git_repo(d, {"a.txt": "a\n"})
        fake = fake_cli(d, "fake-claude", "cat >/dev/null\necho hi > work.txt\n"
                                          "echo '{\"type\":\"result\",\"result\":\"Status: DONE\"}'\n")
        task = pathlib.Path(d, "run/fix-check")
        task.mkdir(parents=True)
        (task / "prompt.md").write_text("# fix check\n")
        cfg = {"runsDir": d, "workers": {"w": {"type": "claude", "command": fake}}}
        rc = M.run(cfg, "w", str(task), str(repo), check=check)
        self.assertEqual(rc, 3)
        return cfg, repo, task

    def test_recheck_pass_flips_status_records_meta_clears_failure_and_keeps_stats_check_failed(self):
        with tempfile.TemporaryDirectory() as d:
            cfg, repo, task = self.make_failed_check_task(d)
            before = M.read_meta(str(task))
            self.assertTrue((task / "status").read_text().startswith("failed: done check failed (exit 3)"))
            self.assertEqual(before["check"], "fail (exit 3)")
            self.assertEqual(before["failure"], "task")
            # Fix the underlying problem in the task's worktree, then recheck through the CLI.
            (repo / "fixed.txt").write_text("ok\n")
            res = Cli.run_cli(cfg, "recheck", str(task))
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stdout.strip(), "recheck: pass")
            self.assertEqual((task / "status").read_text().strip(), "done")
            meta = M.read_meta(str(task))
            self.assertEqual(meta["check_before"], "fail (exit 3)")
            self.assertEqual(meta["check"], "pass (exit 0)")
            self.assertRegex(meta["rechecked"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
            self.assertEqual((meta["last_error"], meta["log_path"], meta["failure"], meta["exit"]), ("", "", "", "0"))
            self.assertEqual(meta["finished"], before["finished"])
            self.assertEqual(meta["changes_sha256"], before["changes_sha256"])
            # Once reviewed and approved, stats still remembers the initial check failure.
            (task / "review.md").write_text(
                f"Reviewer: Claude\nVerdict: Approved\nchanges-sha256: {meta['changes_sha256']}\n"
                "Fixed by: Claude: added fixed.txt\nSummary: fixed\n")
            with tempfile.TemporaryDirectory() as ld:
                row = Stats.table(M.stats({**cfg, "ledger": os.path.join(ld, "ledger.db")}))[0]
            self.assertEqual((row["settled"], row["accepted"], row["check_failed"], row["claude_fixed"]),
                             ("1", "1", "1", "1"))

    def test_recheck_fail_updates_reason_and_exits_one(self):
        with tempfile.TemporaryDirectory() as d:
            cfg, repo, task = self.make_failed_check_task(d)
            res = Cli.run_cli(cfg, "recheck", str(task), "--check", "echo 'Error: still broken'; exit 4")
            self.assertEqual(res.returncode, 1, res.stderr)
            self.assertEqual(res.stdout.strip(), "recheck: fail (exit 4)")
            status = (task / "status").read_text().strip()
            self.assertEqual(status, "failed: done check failed (exit 4): Error: still broken")
            meta = M.read_meta(str(task))
            self.assertEqual(meta["check"], "fail (exit 4)")
            self.assertEqual(meta["check_cmd"], "echo 'Error: still broken'; exit 4")
            self.assertIsNotNone(M.stats_when(meta["rechecked"]))
            self.assertIsNotNone(M.parse_check_timing(meta["check_timing"]))
            self.assertEqual(meta["last_error"], "done check failed (exit 4): Error: still broken")
            self.assertEqual(meta["log_path"], os.path.abspath(task / "check.txt"))
            self.assertEqual(meta["failure"], "task")
            self.assertEqual(meta["exit"], "4")
            self.assertNotIn("check_before", meta)
            self.assertIn("still broken", (task / "check.txt").read_text())

    def test_recheck_replaces_command_and_timing_even_with_zero_wait(self):
        with tempfile.TemporaryDirectory() as d:
            cfg, repo, task = self.make_failed_check_task(d)
            M.append_meta(task, check_timing='{"wait_ms":1,"run_ms":2}')
            with unittest.mock.patch.object(M, "time", wraps=time) as clock:
                clock.monotonic.side_effect = [5, 5, 5.125]
                self.assertEqual(M.recheck(cfg, str(task), "true"), 0)
            meta = M.read_meta(task)
            self.assertEqual(meta["check_cmd"], "true")
            self.assertEqual(M.parse_check_timing(meta["check_timing"]), (0, 125))

    def test_multiline_recheck_clears_previous_command(self):
        for code in (1, 0):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as d:
                cfg, repo, task = self.make_failed_check_task(d)
                self.assertEqual(M.recheck(cfg, str(task), f"echo ok\nexit {code}"), code)
                self.assertEqual(M.read_meta(task)["check_cmd"], "")

    def test_recheck_refused_on_non_check_failed_status_or_missing_cwd(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = {"runsDir": d, "workers": {}}
            for name, status in (("done-task", "done"), ("blocked-task", "failed: worker reported BLOCKED"),
                                 ("running-task", "running"), ("canceled-task", "canceled: dropped")):
                with self.subTest(status=status):
                    t = pathlib.Path(d, "run", name)
                    t.mkdir(parents=True)
                    (t / "status").write_text(status + "\n")
                    (t / "meta").write_text(f"cwd={d}\ncheck_cmd=true\n")
                    res = Cli.run_cli(cfg, "recheck", str(t))
                    self.assertEqual(res.returncode, 2)
                    self.assertIn(status, res.stderr)
                    self.assertEqual((t / "status").read_text().strip(), status)
            gone = pathlib.Path(d, "run", "gone-cwd")
            gone.mkdir(parents=True)
            (gone / "status").write_text("failed: done check failed (exit 1)\n")
            (gone / "meta").write_text(f"cwd={d}/no-such-dir\ncheck_cmd=true\n")
            res = Cli.run_cli(cfg, "recheck", str(gone))
            self.assertEqual(res.returncode, 2)
            self.assertIn("no-such-dir", res.stderr)

    def test_recheck_missing_check_cmd_exits_64_and_explicit_check_stores_it_on_pass(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = {"runsDir": d, "workers": {}}
            t = pathlib.Path(d, "run", "old-task")
            t.mkdir(parents=True)
            (t / "status").write_text("failed: done check failed (exit 2): Error: boom\n")
            (t / "meta").write_text(f"cwd={d}\ncheck=fail (exit 2)\nlast_error=done check failed (exit 2)\n"
                                    f"log_path={t / 'check.txt'}\nfailure=task\nexit=2\n")
            res = Cli.run_cli(cfg, "recheck", str(t))
            self.assertEqual(res.returncode, 64)
            self.assertIn("--check", res.stderr)
            res = Cli.run_cli(cfg, "recheck", str(t), "--check", "echo ok")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stdout.strip(), "recheck: pass")
            meta = M.read_meta(str(t))
            self.assertEqual(meta["check_cmd"], "echo ok")
            self.assertEqual(meta["check_before"], "fail (exit 2)")
            self.assertEqual(meta["check"], "pass (exit 0)")
            self.assertEqual((t / "status").read_text().strip(), "done")

    def test_run_does_not_store_a_multi_line_check_cmd(self):
        with tempfile.TemporaryDirectory() as d:
            fake = fake_cli(d, "fake-claude", "cat >/dev/null\n"
                                              "echo '{\"type\":\"result\",\"result\":\"Status: DONE\"}'\n")
            task = pathlib.Path(d, "run/multi")
            task.mkdir(parents=True)
            (task / "prompt.md").write_text("# multi\n")
            cfg = {"runsDir": d, "workers": {"w": {"type": "claude", "command": fake}}}
            self.assertEqual(M.run(cfg, "w", str(task), d, check="echo one\necho two"), 0)
            self.assertNotIn("check_cmd", M.read_meta(str(task)))


class DetachAndWait(unittest.TestCase):
    @staticmethod
    def wait_until(pred, timeout=20.0, step=0.05):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if pred():
                return True
            time.sleep(step)
        return False

    def gated_worker(self, d, started, release, extra_body=""):
        return fake_cli(
            d, "fake-claude",
            f'cat >/dev/null\n'
            f'touch "{started}"\n'
            f'i=0; while [ ! -f "{release}" ] && [ "$i" -lt 400 ]; do sleep 0.05; i=$((i+1)); done\n'
            f'{extra_body}\n'
            f'echo \'{{"type":"result","result":"Status: DONE","modelUsage":{{"deepseek-flash":'
            f'{{"inputTokens":100,"outputTokens":20,"cacheReadInputTokens":0}}}}}}\'\n',
        )

    def test_killing_foreground_run_or_process_group_lets_task_finish(self):
        import signal, subprocess
        for mode in ("sigkill", "killpg"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as d:
                repo = Run.git_repo(d, {"a.txt": "a\n"})
                started = pathlib.Path(d, "started")
                release = pathlib.Path(d, "release")
                fake = self.gated_worker(d, started, release, "echo edited >> a.txt")
                cfg = pathlib.Path(d, "config.json")
                cfg.write_text(json.dumps({"runsDir": d, "workers": {"w": {"type": "claude", "command": fake}}}))
                task = pathlib.Path(d, "run/detach-task")
                task.mkdir(parents=True)
                (task / "prompt.md").write_text("# detach\n")
                p = subprocess.Popen(
                    [sys.executable, str(ROOT / "skills/muster/muster.py"), "run", "w", str(task), str(repo)],
                    env=dict(os.environ, MUSTER_CONFIG=str(cfg)),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                try:
                    self.assertTrue(self.wait_until(started.exists, timeout=15), "worker did not start")
                    runner_pid = int(M.read_meta(str(task))["pid"])
                    self.assertNotEqual(runner_pid, p.pid)
                    if mode == "sigkill":
                        p.kill()
                    else:
                        os.killpg(p.pid, signal.SIGKILL)
                    self.assertEqual(p.wait(timeout=10), -signal.SIGKILL)
                    release.write_text("go\n")
                    self.assertTrue(
                        self.wait_until(lambda: "finished" in M.read_meta(str(task)), timeout=20),
                        "detached runner did not finish",
                    )
                    self.assertEqual((task / "status").read_text().strip(), "done")
                    meta = M.read_meta(str(task))
                    self.assertEqual(meta["exit"], "0")
                    self.assertIn("+edited", (task / "changes.diff").read_text())
                    usage = json.loads((task / "usage").read_text())
                    self.assertEqual((usage["input"], usage["output"]), (100, 20))
                    self.assertEqual((task / "result.md").read_text(), "Status: DONE")
                finally:
                    release.write_text("go\n")
                    if p.poll() is None:
                        p.kill()
                        p.wait()

    def test_wait_reattaches_prints_runner_log_and_exits_with_task_code(self):
        import signal, subprocess
        for label, check, want_rc, want_prefix in (
            ("done", None, 0, "done"),
            ("failed-check", "exit 3", 3, "failed: done check failed (exit 3)"),
        ):
            with self.subTest(case=label), tempfile.TemporaryDirectory() as d:
                repo = Run.git_repo(d, {"a.txt": "a\n"})
                started = pathlib.Path(d, "started")
                release = pathlib.Path(d, "release")
                fake = self.gated_worker(d, started, release)
                cfg = pathlib.Path(d, "config.json")
                cfg.write_text(json.dumps({"runsDir": d, "workers": {"w": {"type": "claude", "command": fake}}}))
                task = pathlib.Path(d, "run/wait-task")
                task.mkdir(parents=True)
                (task / "prompt.md").write_text("# wait\n")
                cmd = [sys.executable, str(ROOT / "skills/muster/muster.py"), "run", "w", str(task), str(repo)]
                if check:
                    cmd += ["--check", check]
                p = subprocess.Popen(cmd, env=dict(os.environ, MUSTER_CONFIG=str(cfg)),
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                w = None
                try:
                    self.assertTrue(self.wait_until(started.exists, timeout=15), "worker did not start")
                    p.kill()
                    self.assertEqual(p.wait(timeout=10), -signal.SIGKILL)
                    with open(task / "runner.log", "a") as f:
                        f.write(f"runner output for {label}\n")
                    w = subprocess.Popen(
                        [sys.executable, str(ROOT / "skills/muster/muster.py"), "wait", str(task)],
                        env=dict(os.environ, MUSTER_CONFIG="/nonexistent/config.json"),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    )
                    time.sleep(0.15)
                    self.assertIsNone(w.poll())
                    release.write_text("go\n")
                    out, err = w.communicate(timeout=20)
                    self.assertEqual(w.returncode, want_rc, err)
                    self.assertIn(f"runner output for {label}", out)
                    self.assertTrue((task / "status").read_text().strip().startswith(want_prefix))
                finally:
                    release.write_text("go\n")
                    for proc in (p, w):
                        if proc is not None and proc.poll() is None:
                            proc.kill()
                            proc.wait()

        with tempfile.TemporaryDirectory() as d:
            empty = pathlib.Path(d, "run/no-meta")
            empty.mkdir(parents=True)
            (empty / "prompt.md").write_text("# empty\n")
            r = subprocess.run([sys.executable, str(ROOT / "skills/muster/muster.py"), "wait", str(empty)],
                               capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 2)
            self.assertIn("no meta or status", r.stderr)

    def test_lost_task_is_reaped_by_wait_watch_and_after_dependent(self):
        import subprocess
        want_status = "failed: lost (runner exited without a final status)"
        with tempfile.TemporaryDirectory() as d:
            lost_wait = pathlib.Path(d, "run/lost-wait")
            lost_wait.mkdir(parents=True)
            (lost_wait / "status").write_text("running\n")
            (lost_wait / "meta").write_text("worker=w\npid=999999\nstarted=2026-11-05 10:00:00\n")
            r = subprocess.run([sys.executable, str(ROOT / "skills/muster/muster.py"), "wait", str(lost_wait)],
                               capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 1)
            self.assertEqual((lost_wait / "status").read_text().strip(), want_status)
            meta = M.read_meta(str(lost_wait))
            self.assertEqual((meta["failure"], meta["exit"]), ("interrupted", "1"))
            self.assertIn("finished", meta)

            watch_run = pathlib.Path(d, "watch-run")
            lost_watch = watch_run / "dead-task"
            lost_watch.mkdir(parents=True)
            (lost_watch / "status").write_text("running\n")
            (lost_watch / "meta").write_text("worker=w\npid=999999\nstarted=2026-11-05 10:00:00\n")
            rw = subprocess.run([sys.executable, str(ROOT / "skills/muster/muster.py"), "watch", str(watch_run)],
                                capture_output=True, text=True, timeout=15)
            self.assertEqual(rw.returncode, 0, rw.stderr)
            self.assertEqual((lost_watch / "status").read_text().strip(), want_status)
            self.assertEqual(M.read_meta(str(lost_watch))["failure"], "interrupted")
            self.assertIn(f"dead-task: {want_status}", rw.stdout)

            dep_run = pathlib.Path(d, "dep-run")
            lost_dep = dep_run / "lost-dep"
            lost_dep.mkdir(parents=True)
            (lost_dep / "status").write_text("running\n")
            (lost_dep / "meta").write_text("worker=w\npid=999999\nstarted=2026-11-05 10:00:00\n")
            child = dep_run / "after-child"
            child.mkdir(parents=True)
            (child / "prompt.md").write_text("# child\n")
            ok = fake_cli(d, "ok", "cat >/dev/null\n")
            cfg = pathlib.Path(d, "config.json")
            cfg.write_text(json.dumps({"runsDir": d, "workers": {"w": {"type": "claude", "command": ok}}}))
            rc = subprocess.run(
                [sys.executable, str(ROOT / "skills/muster/muster.py"), "run", "w", str(child), d, "--after", "lost-dep"],
                env=dict(os.environ, MUSTER_CONFIG=str(cfg)),
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(rc.returncode, 5, rc.stderr)
            self.assertEqual((lost_dep / "status").read_text().strip(), want_status)
            self.assertEqual(M.read_meta(str(lost_dep))["failure"], "interrupted")
            self.assertEqual((child / "status").read_text().strip(), "canceled: lost-dep lost")

            lost_cancel = pathlib.Path(d, "run/lost-cancel")
            lost_cancel.mkdir(parents=True)
            (lost_cancel / "status").write_text("running\n")
            (lost_cancel / "meta").write_text("worker=w\npid=999999\nstarted=2026-11-05 10:00:00\n")
            self.assertEqual(M.cancel(str(lost_cancel), "dropped"), 0)
            self.assertEqual((lost_cancel / "status").read_text().strip(), "canceled: dropped")


class Events(unittest.TestCase):
    TS_RE = r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$"

    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        patch = unittest.mock.patch.dict(os.environ, {"HOME": home.name})
        patch.start()
        self.addCleanup(patch.stop)

    @staticmethod
    def read_events(path, task=None):
        rows = [json.loads(line) for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines() if line]
        return [r for r in rows if task is None or r["task"] == task]

    @staticmethod
    def env(d, **extra_cfg):
        runs = pathlib.Path(d, "runs")
        events = pathlib.Path(d, "nested/events.jsonl")
        ok = fake_cli(d, "ok", 'cat >/dev/null\necho \'{"type":"result","result":"Status: DONE"}\'\n')
        cfg = {"runsDir": str(runs), "events": str(events),
               "workers": {"w": {"type": "claude", "command": ok}}, **extra_cfg}
        return runs, events, cfg, ok

    @staticmethod
    def mk_task(runs, run_name, tid, prompt="# task\n", status=None, meta=None):
        t = pathlib.Path(runs, run_name, tid)
        t.mkdir(parents=True, exist_ok=True)
        (t / "prompt.md").write_text(prompt)
        if status is not None:
            (t / "status").write_text(status + "\n")
        if meta is not None:
            (t / "meta").write_text(meta)
        return t

    def test_successful_run_with_check_writes_exact_lifecycle_events(self):
        with tempfile.TemporaryDirectory() as d:
            runs, events, cfg, _ = self.env(d)
            repo = Run.git_repo(d, {"a.txt": "a\n"})
            task = self.mk_task(runs, "20261130-run", "alpha")
            rc = M.run(cfg, "w", str(task), str(repo), priority=2, check="echo ok")
            self.assertEqual(rc, 0)
            rows = self.read_events(events, "20261130-run/alpha")
            self.assertEqual([r["event"] for r in rows], ["queued", "started", "worker_exited", "check", "finished"])
            for r in rows:
                self.assertRegex(r["ts"], self.TS_RE)
                self.assertEqual(r["task"], "20261130-run/alpha")

            q, s, we, ch, fin = rows
            self.assertEqual(set(q), {"ts", "task", "event", "workers", "after", "priority", "tier", "retry_of", "cwd"})
            self.assertEqual((q["workers"], q["after"], q["priority"], q["tier"], q["retry_of"], q["cwd"]),
                             (["w"], [], 2, None, None, str(repo)))

            self.assertEqual(set(s), {"ts", "task", "event", "worker", "type", "model", "pid"})
            self.assertEqual((s["worker"], s["type"], s["model"]), ("w", "claude", None))
            self.assertIsInstance(s["pid"], int)

            self.assertEqual(set(we), {"ts", "task", "event", "exit", "minutes"})
            self.assertEqual(we["exit"], 0)
            self.assertIsInstance(we["minutes"], float)

            self.assertEqual(set(ch), {"ts", "task", "event", "result", "exit", "minutes"})
            self.assertEqual((ch["result"], ch["exit"]), ("pass", 0))
            self.assertIsInstance(ch["minutes"], float)

            self.assertEqual(set(fin), {"ts", "task", "event", "status", "failure", "error"})
            self.assertEqual((fin["status"], fin["failure"], fin["error"]), ("done", None, None))

    def test_over_cap_logs_waiting_slot_once_then_started(self):
        with tempfile.TemporaryDirectory() as d:
            runs, events, cfg, _ = self.env(d, caps={"w": 1})
            busy = self.mk_task(runs, "run", "busy", status="running",
                                meta=f"worker=w\npid={os.getpid()}\nstarted=2026-11-30 10:00:00\n")
            task = self.mk_task(runs, "run", "queued-a")
            done = threading.Event()
            rc_box = []

            def run_task():
                with unittest.mock.patch.object(M, "QUEUE_POLL_S", 0.05):
                    rc_box.append(M.run(cfg, "w", str(task), d))
                done.set()

            th = threading.Thread(target=run_task)
            th.start()
            try:
                self.assertTrue(DetachAndWait.wait_until(
                    lambda: (task / "status").exists() and (task / "status").read_text().startswith("queued, w runs 1 of 1"),
                    timeout=10,
                ))
                # Let several poll intervals pass before freeing the slot.
                time.sleep(0.25)
                (busy / "status").write_text("done\n")
                self.assertTrue(done.wait(timeout=15))
            finally:
                (busy / "status").write_text("done\n")
                th.join(timeout=15)

            self.assertEqual(rc_box, [0])
            rows = self.read_events(events, "run/queued-a")
            waits = [r for r in rows if r["event"] == "waiting"]
            self.assertEqual(len(waits), 1)
            self.assertEqual(set(waits[0]), {"ts", "task", "event", "reason", "workers"})
            self.assertEqual((waits[0]["reason"], waits[0]["workers"]), ("slot", ["w"]))
            skips = [r for r in rows if r["event"] == "skipped"]
            self.assertEqual(len(skips), 1)
            self.assertEqual((skips[0]["worker"], skips[0]["reason"]), ("w", "cap"))
            names = [r["event"] for r in rows]
            self.assertLess(names.index("waiting"), names.index("started"))

    def test_after_sibling_logs_waiting_after_and_cancels_when_sibling_fails(self):
        with tempfile.TemporaryDirectory() as d:
            runs, events, cfg, _ = self.env(d)
            dep = self.mk_task(runs, "run", "dep-a", status="running",
                               meta=f"worker=w\npid={os.getpid()}\nstarted=2026-11-30 10:00:00\n")
            task = self.mk_task(runs, "run", "child-b")
            done = threading.Event()
            rc_box = []

            def run_task():
                with unittest.mock.patch.object(M, "QUEUE_POLL_S", 0.05):
                    rc_box.append(M.run(cfg, "w", str(task), d, after=["dep-a"]))
                done.set()

            th = threading.Thread(target=run_task)
            th.start()
            try:
                self.assertTrue(DetachAndWait.wait_until(
                    lambda: (task / "status").exists() and (task / "status").read_text().startswith("queued, waiting for dep-a"),
                    timeout=10,
                ))
                time.sleep(0.25)
                (dep / "status").write_text("failed: exit 1\n")
                self.assertTrue(done.wait(timeout=15))
            finally:
                (dep / "status").write_text("failed: exit 1\n")
                th.join(timeout=15)

            self.assertEqual(rc_box, [5])
            rows = self.read_events(events, "run/child-b")
            waits = [r for r in rows if r["event"] == "waiting"]
            self.assertEqual(len(waits), 1)
            self.assertEqual((waits[0]["reason"], waits[0]["workers"]), ("after", ["w"]))
            cancels = [r for r in rows if r["event"] == "canceled"]
            self.assertEqual(len(cancels), 1)
            self.assertEqual(set(cancels[0]), {"ts", "task", "event", "reason"})
            self.assertEqual(cancels[0]["reason"], "dep-a failed")
            fin = [r for r in rows if r["event"] == "finished"]
            self.assertEqual(len(fin), 1)
            self.assertEqual((fin[0]["status"], fin[0]["failure"], fin[0]["error"]),
                             ("canceled: dep-a failed", None, None))

    def test_cancel_refuse_lost_and_recheck_log_events(self):
        with tempfile.TemporaryDirectory() as d:
            runs, events, cfg, ok = self.env(d)
            # cancel
            c_task = self.mk_task(runs, "run", "to-cancel")
            self.assertEqual(M.cancel(str(c_task), "no longer needed", cfg=cfg), 0)
            c_rows = self.read_events(events, "run/to-cancel")
            self.assertEqual([r["event"] for r in c_rows], ["canceled", "finished"])
            self.assertEqual(set(c_rows[0]), {"ts", "task", "event", "reason"})
            self.assertEqual(c_rows[0]["reason"], "no longer needed")
            self.assertEqual(c_rows[1]["status"], "canceled: no longer needed")

            # refuse (only violation)
            cfg_only = {**cfg, "only": {"w": [os.path.join(d, "allowed")]}}
            r_task = self.mk_task(runs, "run", "fenced-out")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(M.run(cfg_only, "w", str(r_task), d), 3)
            r_rows = self.read_events(events, "run/fenced-out")
            self.assertEqual([r["event"] for r in r_rows], ["refused"])
            self.assertEqual(set(r_rows[0]), {"ts", "task", "event", "reason", "code"})
            self.assertEqual(r_rows[0]["code"], 3)
            self.assertIn("only", r_rows[0]["reason"])

            # lost
            l_task = self.mk_task(runs, "run", "gone", status="running",
                                  meta="worker=w\npid=999999\nstarted=2026-11-30 10:00:00\n")
            self.assertTrue(M.reap_lost(str(l_task), cfg=cfg))
            l_rows = self.read_events(events, "run/gone")
            self.assertEqual([r["event"] for r in l_rows], ["lost", "finished"])
            self.assertEqual(set(l_rows[0]), {"ts", "task", "event"})

            # check fail + recheck pass
            rc_task = self.mk_task(runs, "run", "recheck-me")
            self.assertEqual(M.run(cfg, "w", str(rc_task), d, check="exit 2"), 2)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(M.recheck(cfg, str(rc_task), check="true"), 0)
            rc_rows = self.read_events(events, "run/recheck-me")
            self.assertEqual([r["event"] for r in rc_rows],
                             ["queued", "started", "worker_exited", "check", "finished", "recheck"])
            self.assertEqual((rc_rows[3]["result"], rc_rows[3]["exit"]), ("fail", 2))
            self.assertEqual(set(rc_rows[5]), {"ts", "task", "event", "result", "exit"})
            self.assertEqual((rc_rows[5]["result"], rc_rows[5]["exit"]), ("pass", 0))

    def test_worker_skipped_for_quota_logs_once(self):
        with tempfile.TemporaryDirectory() as d:
            runs, events, cfg, ok = self.env(d)
            cfg["workers"]["v"] = {"type": "claude", "command": ok}
            cfg["caps"] = {"v": 1}
            runs.mkdir(parents=True, exist_ok=True)
            (runs / ".quota.json").write_text(json.dumps({"w": {"until": time.time() + 3600, "reason": "usage limit"}}))
            busy = self.mk_task(runs, "run", "busy-v", status="running",
                                meta=f"worker=v\npid={os.getpid()}\nstarted=2026-11-30 10:00:00\n")
            task = self.mk_task(runs, "run", "quota-skip")
            done = threading.Event()
            rc_box = []

            def run_task():
                with unittest.mock.patch.object(M, "QUEUE_POLL_S", 0.05):
                    rc_box.append(M.run(cfg, "w,v", str(task), d))
                done.set()

            th = threading.Thread(target=run_task)
            th.start()
            try:
                self.assertTrue(DetachAndWait.wait_until(
                    lambda: (task / "status").exists() and "out of quota" in (task / "status").read_text(),
                    timeout=10,
                ))
                time.sleep(0.25)
                (busy / "status").write_text("done\n")
                self.assertTrue(done.wait(timeout=15))
            finally:
                (busy / "status").write_text("done\n")
                th.join(timeout=15)

            self.assertEqual(rc_box, [0])
            rows = self.read_events(events, "run/quota-skip")
            quota_skips = [r for r in rows if r["event"] == "skipped" and r["reason"] == "quota"]
            self.assertEqual(len(quota_skips), 1)
            self.assertEqual(set(quota_skips[0]), {"ts", "task", "event", "worker", "reason"})
            self.assertEqual(quota_skips[0]["worker"], "w")
            started = [r for r in rows if r["event"] == "started"]
            self.assertEqual(started[0]["worker"], "v")

    def test_unwritable_events_path_does_not_fail_run_and_logs_to_stderr(self):
        with tempfile.TemporaryDirectory() as d:
            blocker = pathlib.Path(d, "not-a-dir")
            blocker.write_text("blocks directory creation\n")
            bad_events = blocker / "events.jsonl"
            runs, _, cfg, _ = self.env(d, events=str(bad_events))
            task = self.mk_task(runs, "run", "unwritable")
            with contextlib.redirect_stdout(io.StringIO()):
                rc = M.run(cfg, "w", str(task), d, check="true")
            self.assertEqual(rc, 0)
            self.assertEqual((task / "status").read_text().strip(), "done")
            # Detached runner stderr lands in runner.log.
            self.assertIn(f"muster: events {bad_events}:", (task / "runner.log").read_text())

            # Non-detached stderr prints directly.
            err = io.StringIO()
            c_task = self.mk_task(runs, "run", "unwritable-cancel")
            with contextlib.redirect_stderr(err):
                self.assertEqual(M.cancel(str(c_task), "bye", cfg=cfg), 0)
            self.assertIn(f"muster: events {bad_events}:", err.getvalue())

    def test_doctor_reports_non_string_events_and_events_inside_runs_dir(self):
        worker = {"type": "claude", "command": sys.executable}
        with tempfile.TemporaryDirectory() as d:
            runs = os.path.join(d, "runs")
            for bad in (os.path.join(runs, "events.jsonl"), os.path.join(runs, "sub", "events.jsonl"), runs):
                probs = "\n".join(M.doctor({"runsDir": runs, "events": bad, "workers": {"w": worker}}))
                self.assertIn("events:", probs, bad)
                self.assertIn("must not sit inside runsDir", probs, bad)
            for bad_type in (123, ["a"], None, "", "   "):
                probs = "\n".join(M.doctor({"runsDir": runs, "events": bad_type, "workers": {"w": worker}}))
                self.assertIn("events: expected a path string", probs, repr(bad_type))
            for good in (os.path.join(d, "events.jsonl"), os.path.join(d, "runs-other", "events.jsonl")):
                self.assertEqual(M.doctor({"runsDir": runs, "events": good, "workers": {"w": worker}}), [])
            probs = "\n".join(M.doctor({"runsDir": "~/.muster", "workers": {"w": worker}}))
            self.assertIn("events:", probs)
            self.assertIn("must not sit inside runsDir", probs)

    def test_events_never_contain_prompt_text_and_cap_error_length(self):
        sentinel = "SENTINEL-SECRET-PROMPT-TEXT-9f8e7d6c"
        with tempfile.TemporaryDirectory() as d:
            runs, events, cfg, _ = self.env(d)
            # Worker echoes the prompt back to stderr and fails, with a check configured (skipped).
            noisy = fake_cli(d, "noisy", f"cat >&2\necho 'Error: {'x' * 400}' >&2\nexit 1\n")
            cfg["workers"]["noisy"] = {"type": "claude", "command": noisy}
            task = self.mk_task(runs, "run", "private", prompt=f"# secret\n{sentinel}\nError: {sentinel}\n")
            self.assertEqual(M.run(cfg, "noisy", str(task), d, check="echo check-secret"), 1)
            raw = events.read_text(encoding="utf-8")
            self.assertNotIn(sentinel, raw)
            self.assertNotIn("check-secret", raw)
            rows = self.read_events(events, "run/private")
            checks = [r for r in rows if r["event"] == "check"]
            self.assertEqual(len(checks), 1)
            self.assertEqual((checks[0]["result"], checks[0]["exit"], checks[0]["minutes"]), ("skipped", None, 0.0))

            # Explicit >300-char last_error in meta is truncated to 300 chars in finished event.
            long_task = self.mk_task(runs, "run", "long-err", meta=f"last_error={'E' * 450}\nfailure=infra\n")
            M.finish(str(long_task), 1, "failed: long", cfg=cfg)
            fin = self.read_events(events, "run/long-err")[-1]
            self.assertEqual(fin["event"], "finished")
            self.assertEqual(len(fin["error"]), 300)


class Worktree(unittest.TestCase):
    @staticmethod
    def _init_repo(root):
        repo, g = Clean._init_repo(root)
        (repo / ".gitignore").write_text("target/\n")
        g("add", ".gitignore")
        g("commit", "-qm", "ignore target")
        return repo, g

    @staticmethod
    def _slot(repo, g, n):
        slot = pathlib.Path(M.slot_path_for(str(repo), n))
        g("worktree", "add", "-q", "--detach", str(slot))
        return slot

    @staticmethod
    def _history(runs, name, cwd, **meta):
        task = runs / "previous" / name
        task.mkdir(parents=True)
        M.append_meta(task, cwd=cwd, **meta)
        return task

    def test_check_prefers_matching_output_then_other_output_then_existing_then_new(self):
        with tempfile.TemporaryDirectory() as d:
            repo, g = self._init_repo(os.path.realpath(d))
            runs = repo.parent / "runs"
            cfg = {"runsDir": str(runs), "slots": 7}
            # Leave slot 1 missing and slot 2 leased without a worktree.
            M.write_lease(str(runs), M.slot_path_for(str(repo), 2), "reserved", 100)
            cold, linked, other, match, tied = [self._slot(repo, g, i) for i in range(3, 8)]
            (linked / "node_modules").symlink_to(repo)
            for slot in (other, match, tied):
                (slot / "target").mkdir()
            for slot in (cold, linked, match, tied):
                self._history(runs, slot.name, slot, check="pass", check_cmd="make test",
                              finished="2026-01-01 00:00:00")
            for i, expected in enumerate((match, tied, other, cold, linked, repo.parent / "repo-muster-1")):
                result = M.worktree(cfg, str(repo), f"pick-{i}", check="make test", now_fn=lambda: 100)
                self.assertEqual(result, (0, str(expected)))
            code, error = M.worktree(cfg, str(repo), "full", check="make test", now_fn=lambda: 100)
            self.assertEqual(code, 4)
            self.assertIn("leased by reserved", error)
            self.assertNotIn("make test", error)

    def test_only_the_latest_completed_check_in_the_slot_can_match(self):
        with tempfile.TemporaryDirectory() as d:
            repo, g = self._init_repo(os.path.realpath(d))
            runs = repo.parent / "runs"
            cfg = {"runsDir": str(runs), "slots": 2}
            first, second = [self._slot(repo, g, i) for i in (1, 2)]
            for slot in (first, second):
                (slot / "target").mkdir()
            old, latest = "2026-01-01 00:00:00", "2026-01-02 00:00:00"
            self._history(runs, "retry", second / "target", retry_of="original", check="pass",
                          check_cmd="test", finished=old)
            self._history(runs, "outside", f"{second}0", check="fail", finished=latest)
            self._history(runs, "skipped", second, check="skipped: worker failed", finished=latest)
            self._history(runs, "canceled", second, check="canceled: auto deadline", finished=latest)
            self._history(runs, "unfinished", second, check="fail")
            self._history(runs, "invalid", second, check="fail", finished=latest, rechecked="invalid")
            task = self._history(runs, "new", second)
            timing = '{"wait_ms":0,"run_ms":3}'
            cases = [
                ({}, "test", second),
                (dict(check="pass", check_cmd="test "), "test", first),
                (dict(check="fail (exit 1)", check_cmd="test"), "test", first),
                (dict(check="pass", check_cmd="test", rechecked=latest), "test", first),
                (dict(check="pass", check_cmd="test", rechecked=latest, check_timing="{}"), "test", first),
                (dict(check="pass", check_cmd="", rechecked=latest, check_timing=timing), "test", first),
                (dict(check="pass", check_cmd="new", rechecked=latest, check_timing=timing), "test", first),
                (dict(check="pass (exit 0)", check_cmd="new", finished=old, rechecked=latest,
                      check_timing=timing), "new", second),
                (dict(check="pass", check_cmd="test", finished=old), "test", second),
                (dict(check="pass", check_cmd="other", finished=old), "test", first),
                (dict(check="fail", check_cmd="test", finished=old), "test", first),
            ]
            for i, (meta, hint, expected) in enumerate(cases):
                with self.subTest(meta=meta, hint=hint):
                    (task / "meta").write_text(f"cwd={second}\n")
                    M.append_meta(task, **{"finished": latest, **meta})
                    result = M.worktree(cfg, str(repo), f"pick-{i}", check=hint, now_fn=lambda: i * 3600)
                    self.assertEqual(result, (0, str(expected)))

    def test_missing_or_unusable_hint_keeps_the_first_free_slot(self):
        with tempfile.TemporaryDirectory() as d:
            repo, g = self._init_repo(os.path.realpath(d))
            runs = repo.parent / "runs"
            cfg = {"runsDir": str(runs)}
            first, second = [self._slot(repo, g, i) for i in (1, 2)]
            (second / "target").mkdir()
            self._history(runs, "warm", second, check="pass", check_cmd="test", finished="2026-01-01 00:00:00")
            for i, hint in enumerate((None, "", "  \t", "test\n", "test\rmore", 1)):
                with self.subTest(hint=hint):
                    result = M.worktree(cfg, str(repo), f"pick-{i}", check=hint, now_fn=lambda: i * 3600)
                    self.assertEqual(result, (0, str(first)))

    def test_worktree_cli_check_is_only_a_hint_and_accepts_either_flag_order(self):
        with tempfile.TemporaryDirectory() as d:
            repo, g = self._init_repo(os.path.realpath(d))
            runs = repo.parent / "runs"
            cfg = {"runsDir": str(runs)}
            first, second = [self._slot(repo, g, i) for i in (1, 2)]
            (second / "target").mkdir()
            marker = repo.parent / "executed"
            hint = f"touch '{marker}'"
            base = g("rev-parse", "HEAD~1").stdout.strip()
            for task, slot, args in (("a", second, ("--base", base, "--check", hint)),
                                     ("b", first, ("--check", hint, "--base", base))):
                result = Cli.run_cli(cfg, "worktree", str(repo), task, *args)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, f"{slot}\n", ""))
                self.assertEqual(g("rev-parse", "HEAD", cwd=slot).stdout.strip(), base)
                lease = json.loads((runs / ".slots" / slot.name).read_text())
                self.assertEqual(lease, {"task": task, "time": lease["time"], "cwd": str(slot)})
                self.assertFalse(marker.exists())
            for args in (("--check",), ("--check", hint, "--check", hint),
                         ("--base", base, "--base", base), ("--extra", hint)):
                result = Cli.run_cli(cfg, "worktree", str(repo), "bad", *args)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stderr, M.__doc__ + "\n")

    def test_first_call_creates_slot_1_and_second_creates_slot_2_while_leased(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            repo, g = self._init_repo(d)
            base_sha = g("rev-parse", "HEAD").stdout.strip()
            (repo / "second.txt").write_text("2\n")
            g("add", "second.txt")
            g("commit", "-qm", "second")
            head_sha = g("rev-parse", "HEAD").stdout.strip()

            runs = pathlib.Path(d, "runs")
            cfg = {"runsDir": str(runs), "ledger": str(pathlib.Path(d, "ledger.db")),
                   "workers": {"w": {"type": "claude", "command": sys.executable}}}

            r1 = Cli.run_cli(cfg, "worktree", str(repo), "task-a")
            self.assertEqual(r1.returncode, 0, r1.stderr)
            slot1 = pathlib.Path(r1.stdout.strip())
            self.assertEqual(slot1, pathlib.Path(d, "repo-muster-1"))
            self.assertTrue(slot1.is_dir())
            self.assertEqual(g("symbolic-ref", "--short", "HEAD", cwd=slot1).stdout.strip(), "muster/task-a")
            self.assertEqual(g("rev-parse", "HEAD", cwd=slot1).stdout.strip(), head_sha)
            lease1 = json.loads((runs / ".slots" / "repo-muster-1").read_text())
            self.assertEqual(lease1["task"], "task-a")
            self.assertIsInstance(lease1["time"], (int, float))

            # Second call while slot 1 is leased creates slot 2, honoring --base REF.
            r2 = Cli.run_cli(cfg, "worktree", str(repo), "task-b", "--base", base_sha)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            slot2 = pathlib.Path(r2.stdout.strip())
            self.assertEqual(slot2, pathlib.Path(d, "repo-muster-2"))
            self.assertTrue(slot2.is_dir())
            self.assertEqual(g("symbolic-ref", "--short", "HEAD", cwd=slot2).stdout.strip(), "muster/task-b")
            self.assertEqual(g("rev-parse", "HEAD", cwd=slot2).stdout.strip(), base_sha)

    def test_reuse_slot_deletes_merged_branch_and_keeps_ignored_build_output(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            repo, g = self._init_repo(d)
            runs = pathlib.Path(d, "runs")
            cfg = {"runsDir": str(runs), "ledger": str(pathlib.Path(d, "ledger.db")), "slots": 2}
            t0 = 1_700_000_000.0

            code, out = M.worktree(cfg, str(repo), "first", now_fn=lambda: t0)
            self.assertEqual(code, 0, out)
            slot1 = pathlib.Path(out)
            self.assertEqual(slot1.name, "repo-muster-1")

            # Do work on slot 1, leave ignored build output under target/, and merge into main.
            (slot1 / "feat.txt").write_text("feat\n")
            g("add", "feat.txt", cwd=slot1)
            g("commit", "-qm", "feat", cwd=slot1)
            g("merge", "-q", "--no-ff", "muster/first")
            marker = slot1 / "target" / "marker"
            marker.parent.mkdir()
            marker.write_text("keep-me\n")

            # After the 30-minute lease expires, the next call reuses slot 1.
            code2, out2 = M.worktree(cfg, str(repo), "second", now_fn=lambda: t0 + 31 * 60)
            self.assertEqual(code2, 0, out2)
            self.assertEqual(pathlib.Path(out2), slot1)
            self.assertEqual(g("symbolic-ref", "--short", "HEAD", cwd=slot1).stdout.strip(), "muster/second")
            branches = set(g("for-each-ref", "--format=%(refname:short)", "refs/heads/").stdout.splitlines())
            self.assertNotIn("muster/first", branches)
            self.assertIn("muster/second", branches)
            self.assertTrue(marker.is_file())
            self.assertEqual(marker.read_text(), "keep-me\n")

            # Once a task dir for "second" finishes (done), its status supersedes the live lease immediately.
            task_dir = runs / "20261130-0000-r" / "second"
            task_dir.mkdir(parents=True)
            (task_dir / "meta").write_text(f"cwd={slot1}\n")
            (task_dir / "status").write_text("done\n")
            code3, out3 = M.worktree(cfg, str(repo), "third", now_fn=lambda: t0 + 31 * 60 + 5)
            self.assertEqual(code3, 0, out3)
            self.assertEqual(pathlib.Path(out3), slot1)
            self.assertEqual(g("symbolic-ref", "--short", "HEAD", cwd=slot1).stdout.strip(), "muster/third")
            branches = set(g("for-each-ref", "--format=%(refname:short)", "refs/heads/").stdout.splitlines())
            self.assertNotIn("muster/second", branches)
            self.assertTrue(marker.is_file())

            # A stale finished task dir ("second") must NOT cancel the new lease for "third".
            code4, out4 = M.worktree(cfg, str(repo), "fourth", now_fn=lambda: t0 + 31 * 60 + 10)
            self.assertEqual(code4, 0, out4)
            self.assertEqual(pathlib.Path(out4).name, "repo-muster-2")

    def test_skips_dirty_unmerged_running_and_leased_slots_and_exits_4_when_full(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            repo, g = self._init_repo(d)
            runs = pathlib.Path(d, "runs")
            cfg = {"runsDir": str(runs), "ledger": str(pathlib.Path(d, "ledger.db")),
                   "slots": 4, "workers": {"w": {"type": "claude", "command": sys.executable}}}
            t0 = 1_700_000_000.0

            # Allocate all 4 slots.
            slots = []
            for i in range(1, 5):
                code, path = M.worktree(cfg, str(repo), f"t{i}", now_fn=lambda: t0)
                self.assertEqual(code, 0, path)
                slots.append(pathlib.Path(path))

            # Slot 1: dirty (untracked non-ignored file), expired lease.
            (slots[0] / "scratch.txt").write_text("dirty\n")
            # Slot 2: unmerged commit, expired lease.
            (slots[1] / "unmerged.txt").write_text("u\n")
            g("add", "unmerged.txt", cwd=slots[1])
            g("commit", "-qm", "unmerged work", cwd=slots[1])
            # Slot 3: running task (live pid), expired lease.
            live_task = runs / "20261130-0000-r" / "t3"
            live_task.mkdir(parents=True)
            (live_task / "meta").write_text(f"cwd={slots[2]}\npid={os.getpid()}\n")
            (live_task / "status").write_text("running\n")
            # Slot 4: still holds a fresh live lease (renewed at t0 + 25m).
            (runs / ".slots" / "repo-muster-4").write_text(
                json.dumps({"task": "t4", "time": t0 + 25 * 60, "cwd": str(slots[3])}))

            # At t0 + 31m: slots 1-3 have expired leases (blocked by dirty/unmerged/running), slot 4 is leased.
            code, err = M.worktree(cfg, str(repo), "t5", now_fn=lambda: t0 + 31 * 60)
            self.assertEqual(code, 4)
            for name in ("repo-muster-1", "repo-muster-2", "repo-muster-3", "repo-muster-4"):
                self.assertIn(name, err)
            self.assertIn("dirty", err)
            self.assertIn("unmerged", err)
            self.assertIn("queued or running", err)
            self.assertIn("leased", err)

            # Matching output never makes a blocked slot eligible.
            for slot in slots:
                (slot / "target").mkdir()
                self._history(runs, slot.name, slot, check="pass", check_cmd="make test",
                              finished="2026-01-01 00:00:00")
            self.assertEqual(M.worktree(cfg, str(repo), "t5", check="make test", now_fn=lambda: t0 + 31 * 60),
                             (4, err))
            self._slot(repo, g, 5)
            other = self._slot(repo, g, 6)
            (other / "target").mkdir()
            self.assertEqual(M.worktree(dict(cfg, slots=6), str(repo), "other", check="make test",
                                        now_fn=lambda: t0 + 31 * 60), (0, str(other)))

            # Also verify exit code 4 on stderr via CLI when all slots are busy.
            (runs / ".slots" / "repo-muster-4").write_text(
                json.dumps({"task": "t4", "time": time.time(), "cwd": str(slots[3])}))
            for n in (1, 2, 3):
                (runs / ".slots" / f"repo-muster-{n}").write_text(
                    json.dumps({"task": f"t{n}", "time": time.time() - 3600, "cwd": str(slots[n - 1])}))
            r = Cli.run_cli(cfg, "worktree", str(repo), "t6")
            self.assertEqual(r.returncode, 4)
            self.assertEqual(r.stdout, "")
            for name in ("repo-muster-1", "repo-muster-2", "repo-muster-3", "repo-muster-4"):
                self.assertIn(name, r.stderr)

            # Once slot 4's lease expires, it is picked while slots 1-3 are still skipped.
            code_ok, picked = M.worktree(cfg, str(repo), "t7", now_fn=lambda: time.time() + 31 * 60)
            self.assertEqual(code_ok, 0, picked)
            self.assertEqual(pathlib.Path(picked), slots[3])

    def test_concurrent_calls_never_return_the_same_slot(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            repo, _ = self._init_repo(d)
            runs = pathlib.Path(d, "runs")
            cfg = {"runsDir": str(runs), "ledger": str(pathlib.Path(d, "ledger.db")),
                   "slots": 4, "workers": {"w": {"type": "claude", "command": sys.executable}}}

            # Concurrent threads
            barrier = threading.Barrier(2)
            results = []
            lock = threading.Lock()

            def worker(tid):
                barrier.wait()
                res = M.worktree(cfg, str(repo), tid)
                with lock:
                    results.append(res)

            threads = [threading.Thread(target=worker, args=(f"th-{i}",)) for i in range(2)]
            for th in threads:
                th.start()
            for th in threads:
                th.join(timeout=30)
            self.assertEqual(len(results), 2)
            self.assertEqual([c for c, _ in results], [0, 0], results)
            thread_paths = {p for _, p in results}
            self.assertEqual(len(thread_paths), 2, results)

            # Concurrent subprocesses
            import subprocess
            cfg_path = pathlib.Path(d, "config.json")
            cfg_path.write_text(json.dumps(cfg))
            env = dict(os.environ, MUSTER_CONFIG=str(cfg_path))
            procs = [subprocess.Popen([sys.executable, str(ROOT / "skills/muster/muster.py"),
                                       "worktree", str(repo), f"sub-{i}"],
                                      env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                     for i in range(2)]
            sub_out = [p.communicate(timeout=30) for p in procs]
            self.assertEqual([p.returncode for p in procs], [0, 0], sub_out)
            sub_paths = {out.strip() for out, _ in sub_out}
            self.assertEqual(len(sub_paths), 2, sub_out)
            self.assertTrue(thread_paths.isdisjoint(sub_paths))
            self.assertEqual({pathlib.Path(p).name for p in thread_paths | sub_paths},
                             {f"repo-muster-{i}" for i in range(1, 5)})

    def test_session_worktrees_reports_each_worktree_of_the_session_once(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            repo, g = self._init_repo(d)
            runs = pathlib.Path(d, "runs")
            cfg = {"runsDir": str(runs)}
            trees = {name: pathlib.Path(d, f"repo-{name}") for name in ("merged", "unmerged", "dirty", "gone", "other")}
            for name, path in trees.items():
                g("worktree", "add", "-q", str(path), "-b", f"muster/{name}")
            (trees["unmerged"] / "u.txt").write_text("u\n")
            g("add", "u.txt", cwd=trees["unmerged"])
            g("commit", "-qm", "unmerged", cwd=trees["unmerged"])
            (trees["dirty"] / "x.txt").write_text("x\n")
            g("worktree", "remove", "--force", str(trees["gone"]))
            (trees["merged"] / "sub").mkdir()

            def task(run, tid, cwd, session="S1", status="done"):
                t = runs / run / tid
                t.mkdir(parents=True)
                (t / "meta").write_text(f"session={session}\ncwd={cwd}\n")
                (t / "status").write_text(status + "\n")
            task("r1", "a", trees["merged"])
            task("r1", "b", trees["merged"] / "sub")  # same worktree, listed once
            task("r1", "c", trees["unmerged"])
            task("r2", "d", trees["dirty"])
            task("r2", "e", trees["gone"])
            task("r2", "f", repo)  # the main checkout is no worktree
            task("r3", "g", trees["other"], session="S2")

            got = {os.path.basename(w["path"]): w for w in M.session_worktrees(cfg, "S1")}
            self.assertEqual({k: w["state"] for k, w in got.items()},
                             {"repo-merged": "merged", "repo-unmerged": "unmerged", "repo-dirty": "dirty", "repo-gone": "removed"})
            self.assertEqual(got["repo-unmerged"]["commits"], 1)
            self.assertEqual(got["repo-merged"]["branch"], "muster/merged")
            self.assertIsInstance(got["repo-merged"]["mb"], int)
            disk = M.session_disk({**cfg, "minFreeGB": 7}, list(got.values()))
            self.assertEqual(disk["min_free_gb"], 7)
            self.assertAlmostEqual(disk["free_gb"], M.free_gb(d), delta=1)
            self.assertIsNone(M.session_disk({"runsDir": str(pathlib.Path(d, "nowhere"))}, []))
            # Nothing was changed: every worktree and branch is still there.
            self.assertTrue(trees["merged"].is_dir() and (trees["dirty"] / "x.txt").exists())

    def test_clean_keeps_slots_and_lists_states_with_build_size(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            repo, g = self._init_repo(d)
            runs = pathlib.Path(d, "runs")
            cfg = {"runsDir": str(runs), "ledger": str(pathlib.Path(d, "ledger.db")), "slots": 4}
            now_ts = time.time()

            # Create 4 slots: free (with 2 MB build output), busy (leased), dirty, unmerged.
            slots = []
            for i in range(1, 5):
                code, path = M.worktree(cfg, str(repo), f"s{i}", now_fn=lambda: now_ts)
                self.assertEqual(code, 0, path)
                slots.append(pathlib.Path(path))

            # Expire leases for slots 1, 3, 4; keep slot 2 leased (busy).
            for n in (1, 3, 4):
                (runs / ".slots" / f"repo-muster-{n}").write_text(
                    json.dumps({"task": f"s{n}", "time": now_ts - 3600, "cwd": str(slots[n - 1])}))
            # Slot 1: free, with 2 MB ignored build output.
            target = slots[0] / "target"
            target.mkdir()
            (target / "artifact.bin").write_bytes(b"x" * (2 * 1024 * 1024))
            # Slot 3: dirty.
            (slots[2] / "untracked.txt").write_text("x\n")
            # Slot 4: unmerged.
            (slots[3] / "u.txt").write_text("u\n")
            g("add", "u.txt", cwd=slots[3])
            g("commit", "-qm", "unmerged", cwd=slots[3])
            # Also add a non-slot merged worktree so we confirm clean --apply still removes non-slot ones.
            non_slot = pathlib.Path(d, "repo-oneoff")
            g("worktree", "add", "-q", str(non_slot), "-b", "muster/oneoff")

            listing = M.clean(cfg, days=14)
            self.assertNotIn(".slots", listing)
            self.assertRegex(listing, r"slot .*repo-muster-1 \[muster/s1\]: free, \d+ MB \(\d+ MB build\)")
            self.assertRegex(listing, r"slot .*repo-muster-2 \[muster/s2\]: busy \(leased by s2\)")
            self.assertRegex(listing, r"slot .*repo-muster-3 \[muster/s3\]: dirty \(1 uncommitted changes\)")
            self.assertRegex(listing, r"slot .*repo-muster-4 \[muster/s4\]: unmerged \(1 commits not in main\)")

            # clean --apply removes the non-slot worktree and keeps every slot worktree.
            applied = M.clean(cfg, days=14, apply=True)
            self.assertFalse(non_slot.exists())
            for s in slots:
                self.assertTrue(s.is_dir(), f"slot {s} must never be removed by clean --apply")
            self.assertTrue((target / "artifact.bin").is_file())
            self.assertRegex(applied, r"kept slot .*repo-muster-1 \[muster/s1\]: free, \d+ MB build")
            self.assertRegex(applied, r"kept slot .*repo-muster-2 \[muster/s2\]: busy")
            self.assertRegex(applied, r"kept slot .*repo-muster-3 \[muster/s3\]: dirty")
            self.assertRegex(applied, r"kept slot .*repo-muster-4 \[muster/s4\]: unmerged")
            self.assertRegex(applied, r"removed worktree .*repo-oneoff \[muster/oneoff\]")

            # Even clean --apply --only <slot> never removes a slot.
            only_out = M.clean(cfg, days=14, apply=True, only=str(slots[0]))
            self.assertTrue(slots[0].is_dir())
            self.assertRegex(only_out, r"kept slot .*repo-muster-1 \[muster/s1\]: free")

    def test_doctor_validates_slots(self):
        base = {"workers": {"c": {"type": "claude", "command": sys.executable}},
                "routing": [{"match": "*", "workers": ["c"]}]}
        for good in (1, 3, 10):
            self.assertEqual(M.doctor({**base, "slots": good}), [], good)
        for bad in (0, -1, -5, True, False, 1.5, "3", None, [3]):
            probs = "\n".join(M.doctor({**base, "slots": bad}))
            self.assertIn("slots:", probs, repr(bad))

    def test_doctor_validates_context_window(self):
        mk = lambda cw: {"workers": {"c": {"type": "claude", "command": sys.executable, "contextWindow": cw}},
                         "routing": [{"match": "*", "workers": ["c"]}]}
        for good in (200_000, 1_000_000):
            self.assertEqual(M.doctor(mk(good)), [], good)
        for bad in (0, -100, True, False, 1.5, "1m", None):
            probs = "\n".join(M.doctor(mk(bad)))
            self.assertIn("workers.c.contextWindow:", probs, repr(bad))

    @classmethod
    def _init_repo_with_origin(cls, root):
        import subprocess
        origin = pathlib.Path(root, "origin.git")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True, capture_output=True)
        repo, g = cls._init_repo(root)
        g("remote", "add", "origin", str(origin))
        g("push", "-q", "-u", "origin", "main")
        g("remote", "set-head", "origin", "main")
        return repo, g

    def test_reuses_slot_merged_into_local_branch_ahead_of_origin(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            repo, g = self._init_repo_with_origin(d)
            self.assertEqual(M.trunk_of(str(repo)), "origin/main")
            runs = pathlib.Path(d, "runs")
            cfg = {"runsDir": str(runs), "ledger": str(pathlib.Path(d, "ledger.db")), "slots": 1}
            t0 = 1_700_000_000.0

            code1, out1 = M.worktree(cfg, str(repo), "first", now_fn=lambda: t0)
            self.assertEqual(code1, 0, out1)
            slot1 = pathlib.Path(out1)
            self.assertEqual(slot1.name, "repo-muster-1")

            # Commit work on slot 1 and merge into local main (ahead of origin/main, not pushed).
            (slot1 / "feat.txt").write_text("feat\n")
            g("add", "feat.txt", cwd=slot1)
            g("commit", "-qm", "feat", cwd=slot1)
            g("merge", "-q", "--no-ff", "muster/first")
            self.assertGreater(M.unmerged(str(repo), "origin/main", "muster/first"), 0)

            # Next call reuses slot 1 and deletes the old merged branch.
            code2, out2 = M.worktree(cfg, str(repo), "second", now_fn=lambda: t0 + 31 * 60)
            self.assertEqual(code2, 0, out2)
            self.assertEqual(pathlib.Path(out2), slot1)
            self.assertEqual(g("symbolic-ref", "--short", "HEAD", cwd=slot1).stdout.strip(), "muster/second")
            branches = set(g("for-each-ref", "--format=%(refname:short)", "refs/heads/").stdout.splitlines())
            self.assertNotIn("muster/first", branches)
            self.assertIn("muster/second", branches)

    def test_refuses_existing_unmerged_branch_and_allows_merged_branch(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            repo, g = self._init_repo_with_origin(d)
            runs = pathlib.Path(d, "runs")
            cfg = {"runsDir": str(runs), "ledger": str(pathlib.Path(d, "ledger.db")),
                   "slots": 2, "workers": {"w": {"type": "claude", "command": sys.executable}}}
            t0 = 1_700_000_000.0

            # Create an existing unmerged muster/keep branch that is not checked out anywhere.
            g("checkout", "-q", "-b", "muster/keep")
            (repo / "keep.txt").write_text("keep\n")
            g("add", "keep.txt")
            g("commit", "-qm", "keep work")
            keep_sha = g("rev-parse", "HEAD").stdout.strip()
            g("checkout", "-q", "main")

            # New-slot path: exits 2 via CLI, does not create a slot, and keeps the branch commit.
            r = Cli.run_cli(cfg, "worktree", str(repo), "keep")
            self.assertEqual(r.returncode, 2)
            self.assertEqual(r.stdout, "")
            self.assertIn("muster: branch muster/keep exists with unmerged commits", r.stderr)
            self.assertEqual(g("rev-parse", "refs/heads/muster/keep").stdout.strip(), keep_sha)
            self.assertFalse(pathlib.Path(d, "repo-muster-1").exists())

            # Existing-slot path: also refuses and leaves both the slot and branch untouched.
            code1, out1 = M.worktree(cfg, str(repo), "prev", now_fn=lambda: t0)
            self.assertEqual(code1, 0, out1)
            slot1 = pathlib.Path(out1)
            code_bad, err_bad = M.worktree(cfg, str(repo), "keep", now_fn=lambda: t0 + 31 * 60)
            self.assertEqual(code_bad, 2)
            self.assertEqual(err_bad, "muster: branch muster/keep exists with unmerged commits")
            self.assertEqual(g("rev-parse", "refs/heads/muster/keep").stdout.strip(), keep_sha)
            self.assertEqual(g("symbolic-ref", "--short", "HEAD", cwd=slot1).stdout.strip(), "muster/prev")

            # Once merged into local main (ahead of origin/main), resetting muster/keep is allowed.
            g("merge", "-q", "--no-ff", "muster/keep")
            (repo / "after.txt").write_text("after\n")
            g("add", "after.txt")
            g("commit", "-qm", "after merge")
            new_head = g("rev-parse", "HEAD").stdout.strip()

            code_ok, out_ok = M.worktree(cfg, str(repo), "keep", now_fn=lambda: t0 + 31 * 60)
            self.assertEqual(code_ok, 0, out_ok)
            self.assertEqual(pathlib.Path(out_ok), slot1)
            self.assertEqual(g("symbolic-ref", "--short", "HEAD", cwd=slot1).stdout.strip(), "muster/keep")
            self.assertEqual(g("rev-parse", "HEAD", cwd=slot1).stdout.strip(), new_head)

    def test_detached_slot_skips_unmerged_and_reuses_merged(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            repo, g = self._init_repo_with_origin(d)
            runs = pathlib.Path(d, "runs")
            cfg = {"runsDir": str(runs), "ledger": str(pathlib.Path(d, "ledger.db")), "slots": 2}
            t0 = 1_700_000_000.0

            code1, out1 = M.worktree(cfg, str(repo), "first", now_fn=lambda: t0)
            self.assertEqual(code1, 0, out1)
            slot1 = pathlib.Path(out1)

            # Detach slot 1 and add an unmerged commit on it.
            g("checkout", "-q", "--detach", "HEAD", cwd=slot1)
            (slot1 / "orphan.txt").write_text("orphan\n")
            g("add", "orphan.txt", cwd=slot1)
            g("commit", "-qm", "detached work", cwd=slot1)
            detached_sha = g("rev-parse", "HEAD", cwd=slot1).stdout.strip()

            # After lease expires, slot 1 is skipped as unmerged so slot 2 is allocated instead.
            code2, out2 = M.worktree(cfg, str(repo), "second", now_fn=lambda: t0 + 31 * 60)
            self.assertEqual(code2, 0, out2)
            slot2 = pathlib.Path(out2)
            self.assertEqual(slot2.name, "repo-muster-2")
            self.assertEqual(g("rev-parse", "HEAD", cwd=slot1).stdout.strip(), detached_sha)

            # With slot 2 leased and slot 1 detached+unmerged, the pool is full and reports slot 1 unmerged.
            code_full, err_full = M.worktree(cfg, str(repo), "third", now_fn=lambda: t0 + 31 * 60 + 5)
            self.assertEqual(code_full, 4)
            self.assertRegex(err_full, r"repo-muster-1: unmerged \(1 commits not in main\)")

            # Cherry-pick the detached commit into local main (ahead of origin/main); slot 1 is now merged and reused.
            (repo / "advance.txt").write_text("a\n")
            g("add", "advance.txt")
            g("commit", "-qm", "advance local main")
            g("cherry-pick", detached_sha)
            code3, out3 = M.worktree(cfg, str(repo), "third", now_fn=lambda: t0 + 31 * 60 + 10)
            self.assertEqual(code3, 0, out3)
            self.assertEqual(pathlib.Path(out3), slot1)
            self.assertEqual(g("symbolic-ref", "--short", "HEAD", cwd=slot1).stdout.strip(), "muster/third")

            # A detached slot at a merged ancestor commit (origin/main) is also reused.
            g("checkout", "-q", "--detach", "origin/main", cwd=slot1)
            code4, out4 = M.worktree(cfg, str(repo), "fourth", now_fn=lambda: t0 + 65 * 60)
            self.assertEqual(code4, 0, out4)
            self.assertEqual(pathlib.Path(out4), slot1)
            self.assertEqual(g("symbolic-ref", "--short", "HEAD", cwd=slot1).stdout.strip(), "muster/fourth")


class AutoMode(unittest.TestCase):
    def _env_cli(self, cfg, *args, session="sess-auto-1", extra_env=None):
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td, "config.json")
            p.write_text(json.dumps(cfg))
            env = dict(os.environ, MUSTER_CONFIG=str(p))
            if session is None:
                env.pop("CLAUDE_CODE_SESSION_ID", None)
            else:
                env["CLAUDE_CODE_SESSION_ID"] = session
            if extra_env:
                env.update(extra_env)
            return subprocess.run(
                [sys.executable, str(ROOT / "skills/muster/muster.py"), *args],
                env=env, capture_output=True, text=True,
            )

    def _popen_cli(self, cfg_path, *args, session="sess-auto-1"):
        import subprocess
        env = dict(os.environ, MUSTER_CONFIG=str(cfg_path))
        if session is None:
            env.pop("CLAUDE_CODE_SESSION_ID", None)
        else:
            env["CLAUDE_CODE_SESSION_ID"] = session
        return subprocess.Popen(
            [sys.executable, str(ROOT / "skills/muster/muster.py"), *args],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )

    def _base_cfg(self, d, worker_body="cat >/dev/null\necho '{\"type\":\"result\",\"result\":\"Status: DONE\"}'\n",
                  caps=None, extra_cfg=None):
        runs = pathlib.Path(d, "runs")
        runs.mkdir(exist_ok=True)
        fake = fake_cli(d, "fake-claude", worker_body)
        cfg = {
            "runsDir": str(runs),
            "events": str(pathlib.Path(d, "events.jsonl")),
            "ledger": str(pathlib.Path(d, "ledger.db")),
            "workers": {"w": {"type": "claude", "command": fake}},
        }
        if caps is not None:
            cfg["caps"] = caps
        if extra_cfg:
            cfg.update(extra_cfg)
        return runs, cfg

    def _make_goal(self, d, text="# Ship auto mode\n\n1. All tests pass.\n", name="goal-src.md"):
        p = pathlib.Path(d, name)
        p.write_text(text)
        return p

    def _make_task(self, runs, tid, run_name="20261215-2200-auto"):
        t = pathlib.Path(runs, run_name, tid)
        t.mkdir(parents=True, exist_ok=True)
        (t / "prompt.md").write_text(f"# {tid}\n")
        return t

    def _parse_goal_id(self, stdout):
        m = re.search(r"^goal_id=(\S+)$", stdout, re.M)
        self.assertIsNotNone(m, stdout)
        return m.group(1)

    def test_auto_start_validation_state_fields_and_active_refusal(self):
        with tempfile.TemporaryDirectory() as d:
            runs, cfg = self._base_cfg(d)
            goal_src = self._make_goal(d)
            off_file = runs / ".off-sess-1"
            off_file.write_text("off\n")

            # Reject empty and path-unsafe session ids.
            for bad_sess in ("", " ", ".", "..", "a/b", "a\\b", "foo..bar"):
                r = self._env_cli(cfg, "auto", "start", bad_sess, "--goal-file", str(goal_src))
                self.assertNotEqual(r.returncode, 0, bad_sess)
            self.assertTrue(off_file.exists())

            # Reject invalid limits, bad goal file, non-future deadline, and conflicting time flags.
            empty_goal = pathlib.Path(d, "empty.md")
            empty_goal.write_text("   \n")
            past = (datetime.datetime.now() - datetime.timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
            future = (datetime.datetime.now() + datetime.timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
            for bad_args in (
                ("--goal-file", str(empty_goal)),
                ("--goal-file", str(pathlib.Path(d, "nope.md"))),
                ("--goal-file", str(goal_src), "--max-tasks", "0"),
                ("--goal-file", str(goal_src), "--max-tasks", "-3"),
                ("--goal-file", str(goal_src), "--hours", "0"),
                ("--goal-file", str(goal_src), "--hours", "-1"),
                ("--goal-file", str(goal_src), "--budget-tokens", "0"),
                ("--goal-file", str(goal_src), "--acceptance-total", "-1"),
                ("--goal-file", str(goal_src), "--until", past),
                ("--goal-file", str(goal_src), "--until", "7am"),
                ("--goal-file", str(goal_src), "--hours", "1", "--until", future),
            ):
                r = self._env_cli(cfg, "auto", "start", "sess-1", *bad_args)
                self.assertNotEqual(r.returncode, 0, f"{bad_args}: {r.stdout} {r.stderr}")

            # Valid start installs goal.md and state.json, removes .off-<session>, prints deadline and goal id.
            r = self._env_cli(cfg, "auto", "start", "sess-1", "--goal-file", str(goal_src),
                              "--until", future, "--max-tasks", "12", "--budget-tokens", "50000",
                              "--acceptance-total", "3")
            self.assertEqual(r.returncode, 0, r.stderr)
            gid = self._parse_goal_id(r.stdout)
            self.assertRegex(gid, r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{4}$")
            self.assertIn(f"deadline={future}", r.stdout)
            self.assertFalse(off_file.exists())

            state_dir = runs / ".auto-sess-1"
            self.assertEqual((state_dir / "goal.md").read_text(), goal_src.read_text())
            state = json.loads((state_dir / "state.json").read_text())
            expected_keys = {
                "version", "id", "session_id", "status", "started", "started_at", "deadline", "deadline_at",
                "max_tasks", "budget_tokens", "tasks_started", "attempts_started", "last_cycle_kind", "cycle_at",
                "acceptance_done", "acceptance_total", "blocker_key", "blocker_streak", "no_progress",
                "ended", "ended_at", "end_reason",
            }
            self.assertEqual(set(state.keys()), expected_keys)
            self.assertEqual(state["version"], 1)
            self.assertEqual(state["id"], gid)
            self.assertEqual(state["session_id"], "sess-1")
            self.assertEqual(state["status"], "active")
            self.assertEqual(state["max_tasks"], 12)
            self.assertEqual(state["budget_tokens"], 50000)
            self.assertEqual((state["acceptance_done"], state["acceptance_total"]), (0, 3))
            self.assertEqual((state["tasks_started"], state["attempts_started"], state["cycle_at"]), (0, 0, 0))

            # Second start while active is refused.
            r2 = self._env_cli(cfg, "auto", "start", "sess-1", "--goal-file", str(goal_src))
            self.assertNotEqual(r2.returncode, 0)
            self.assertIn(gid, r2.stderr)

    def test_auto_archive_and_corrupt_state_refusal(self):
        with tempfile.TemporaryDirectory() as d:
            runs, cfg = self._base_cfg(d)
            g1 = self._make_goal(d, "# First goal\n", "g1.md")
            g2 = self._make_goal(d, "# Second goal\n", "g2.md")
            s1 = pathlib.Path(d, "s1.md")
            s1.write_text("# Summary 1\nDone.\n")

            r = self._env_cli(cfg, "auto", "start", "sess-a", "--goal-file", str(g1))
            self.assertEqual(r.returncode, 0, r.stderr)
            gid1 = self._parse_goal_id(r.stdout)
            self.assertEqual(
                self._env_cli(cfg, "auto", "decide", "sess-a", "--question", "q", "--choice", "c", "--why", "w").returncode,
                0,
            )
            self.assertEqual(
                self._env_cli(cfg, "auto", "end", "sess-a", "stopped", "--reason", "user stop",
                              "--summary-file", str(s1)).returncode,
                0,
            )

            # Starting a new goal archives the previous one under history/<old id>/.
            r2 = self._env_cli(cfg, "auto", "start", "sess-a", "--goal-file", str(g2))
            self.assertEqual(r2.returncode, 0, r2.stderr)
            gid2 = self._parse_goal_id(r2.stdout)
            self.assertNotEqual(gid1, gid2)
            arch = runs / ".auto-sess-a" / "history" / gid1
            for fn in ("goal.md", "state.json", "decisions.jsonl", "summary.md"):
                self.assertTrue((arch / fn).is_file(), fn)
            self.assertEqual((arch / "goal.md").read_text(), "# First goal\n")
            self.assertEqual((runs / ".auto-sess-a" / "goal.md").read_text(), "# Second goal\n")
            self.assertFalse((runs / ".auto-sess-a" / "decisions.jsonl").exists())
            self.assertFalse((runs / ".auto-sess-a" / "summary.md").exists())

            # Launching with the replaced goal id is refused forever.
            t_old = self._make_task(runs, "old-goal-task")
            r_old = self._env_cli(cfg, "run", "w", str(t_old), d, "--goal-id", gid1, session="sess-a")
            self.assertEqual(r_old.returncode, 3)
            self.assertIn("MUSTER_AUTO_REFUSED status=stopped", r_old.stderr)

            # Corrupt state.json, unknown version, missing state.json, or missing goal.md never count as active.
            state_dir = runs / ".auto-sess-a"
            orig_state = (state_dir / "state.json").read_text()
            orig_goal = (state_dir / "goal.md").read_text()
            for label, corrupt in (
                ("bad-json", lambda: (state_dir / "state.json").write_text("{broken")),
                ("bad-version", lambda: (state_dir / "state.json").write_text(
                    json.dumps({**json.loads(orig_state), "version": 99}))),
                ("missing-state", lambda: (state_dir / "state.json").unlink()),
                ("missing-goal", lambda: (state_dir / "goal.md").unlink()),
            ):
                with self.subTest(case=label):
                    (state_dir / "state.json").write_text(orig_state)
                    (state_dir / "goal.md").write_text(orig_goal)
                    corrupt()
                    t_bad = self._make_task(runs, f"corrupt-{label}")
                    r_run = self._env_cli(cfg, "run", "w", str(t_bad), d, "--goal-id", gid2, session="sess-a")
                    self.assertEqual(r_run.returncode, 3)
                    self.assertIn("MUSTER_AUTO_REFUSED status=invalid", r_run.stderr)
                    r_st = self._env_cli(cfg, "auto", "status", "sess-a")
                    self.assertNotEqual(r_st.returncode, 0)

    def test_auto_cycle_streaks_and_acceptance_validation(self):
        with tempfile.TemporaryDirectory() as d:
            runs, cfg = self._base_cfg(d)
            g = self._make_goal(d)
            r = self._env_cli(cfg, "auto", "start", "sess-c", "--goal-file", str(g), "--acceptance-total", "3")
            self.assertEqual(r.returncode, 0, r.stderr)
            sp = runs / ".auto-sess-c" / "state.json"

            # Two consecutive no_progress with the same blocker.
            for expected in (1, 2):
                rc = self._env_cli(cfg, "auto", "cycle", "sess-c", "no_progress", "--blocker", "ci-red")
                self.assertEqual(rc.returncode, 0, rc.stderr)
                st = json.loads(sp.read_text())
                self.assertEqual((st["last_cycle_kind"], st["no_progress"], st["blocker_key"], st["blocker_streak"]),
                                 ("no_progress", expected, "ci-red", expected))
                self.assertGreater(st["cycle_at"], 0)

            # verified_wait touches neither no_progress nor blocker streak.
            rc = self._env_cli(cfg, "auto", "cycle", "sess-c", "verified_wait")
            self.assertEqual(rc.returncode, 0, rc.stderr)
            st = json.loads(sp.read_text())
            self.assertEqual((st["last_cycle_kind"], st["no_progress"], st["blocker_key"], st["blocker_streak"]),
                             ("verified_wait", 2, "ci-red", 2))

            # Switching blocker resets blocker_streak to 1 but never resets no_progress.
            rc = self._env_cli(cfg, "auto", "cycle", "sess-c", "no_progress", "--blocker", "quota-out")
            self.assertEqual(rc.returncode, 0, rc.stderr)
            st = json.loads(sp.read_text())
            self.assertEqual((st["no_progress"], st["blocker_key"], st["blocker_streak"]), (3, "quota-out", 1))

            # Out-of-range --acceptance is refused without mutating state.
            for bad in ("-1", "4", "abc"):
                rc = self._env_cli(cfg, "auto", "cycle", "sess-c", "progress", "--acceptance", bad)
                self.assertNotEqual(rc.returncode, 0, bad)
            st = json.loads(sp.read_text())
            self.assertEqual((st["no_progress"], st["acceptance_done"]), (3, 0))

            # progress resets no_progress, clears blocker streak, and updates acceptance_done.
            rc = self._env_cli(cfg, "auto", "cycle", "sess-c", "progress", "--acceptance", "2")
            self.assertEqual(rc.returncode, 0, rc.stderr)
            st = json.loads(sp.read_text())
            self.assertEqual((st["last_cycle_kind"], st["no_progress"], st["blocker_key"], st["blocker_streak"],
                              st["acceptance_done"]),
                             ("progress", 0, "", 0, 2))

    def test_auto_decide_append_and_malformed_line_tolerance(self):
        with tempfile.TemporaryDirectory() as d:
            runs, cfg = self._base_cfg(d)
            g = self._make_goal(d)
            r = self._env_cli(cfg, "auto", "start", "sess-d", "--goal-file", str(g))
            self.assertEqual(r.returncode, 0, r.stderr)
            gid = self._parse_goal_id(r.stdout)

            # Missing or empty --why is refused.
            self.assertNotEqual(
                self._env_cli(cfg, "auto", "decide", "sess-d", "--question", "q", "--choice", "c").returncode, 0)
            self.assertNotEqual(
                self._env_cli(cfg, "auto", "decide", "sess-d", "--why", "   ").returncode, 0)

            # Full decision and minimal decision (optional fields omitted).
            r1 = self._env_cli(cfg, "auto", "decide", "sess-d", "--task", "run1/fix-a",
                               "--question", "which parser", "--choice", "stdlib",
                               "--why", "no deps allowed", "--alternatives", "regex", "--risk", "low")
            self.assertEqual(r1.returncode, 0, r1.stderr)
            dec_path = runs / ".auto-sess-d" / "decisions.jsonl"
            # Inject a malformed line between two valid appends.
            with open(dec_path, "a", encoding="utf-8") as f:
                f.write("{corrupt-json-line\n")
            r2 = self._env_cli(cfg, "auto", "decide", "sess-d", "--choice", "skip cache", "--why", "simpler")
            self.assertEqual(r2.returncode, 0, r2.stderr)

            entries = M.read_auto_decisions(str(runs), "sess-d")
            self.assertEqual(len(entries), 3)
            self.assertEqual(entries[0]["kind"], "decision")
            self.assertEqual(entries[0]["goal_id"], gid)
            self.assertEqual(entries[0]["task"], "run1/fix-a")
            self.assertRegex(entries[0]["at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")
            self.assertEqual(entries[1]["kind"], "corrupt")
            self.assertEqual(entries[2]["kind"], "decision")
            self.assertEqual((entries[2]["task"], entries[2]["why"]), ("", "simpler"))

            st_res = self._env_cli(cfg, "auto", "status", "sess-d", "--json")
            self.assertEqual(st_res.returncode, 0, st_res.stderr)
            st_json = json.loads(st_res.stdout)
            self.assertEqual((st_json["decisions"], st_json["decisions_corrupt"]), (2, 1))
            self.assertEqual(st_json["pending_decisions"], [])
            self.assertNotIn("by", entries[0])

    def test_auto_outcomes_link_once_to_an_active_goal_and_keep_status_private(self):
        with tempfile.TemporaryDirectory() as d:
            runs, cfg = self._base_cfg(d)
            goal = self._make_goal(d)
            start = self._env_cli(cfg, "auto", "start", "s", "--goal-file", str(goal))
            gid = self._parse_goal_id(start.stdout)
            decide = ("auto", "decide", "s", "--why", "Private reason", "--goal-id", gid)
            for args in [("--by", "other"), ("--by", "agent", "--choice", "switch"),
                         ("--by", "user", "--question", "switch?", "--choice", " ")]:
                self.assertNotEqual(self._env_cli(cfg, *decide, *args).returncode, 0)
            ids = []
            for actor in ("agent", "user"):
                r = self._env_cli(cfg, *decide, "--by", actor, "--question", "Private question",
                                  "--choice", "Private choice")
                self.assertEqual(r.returncode, 0, r.stderr)
                ids.append(re.search(r"^decision_id=(\S+)$", r.stdout, re.M).group(1))
            self.assertNotEqual(*ids)
            outcome = ("auto", "outcome", "s", ids[0], "--action", "Private action", "--result", "Private result")
            for args in [outcome[:-2], (*outcome[:-1], "  "), (*outcome[:3], "unknown", *outcome[4:])]:
                self.assertNotEqual(self._env_cli(cfg, *args).returncode, 0)
            r = self._env_cli(cfg, *outcome)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotEqual(self._env_cli(cfg, *outcome).returncode, 0)
            first, second, recorded = M.read_auto_decisions(str(runs), "s")
            self.assertEqual((first["by"], second["by"]), ("agent", "user"))
            self.assertEqual((recorded["kind"], recorded["decision_id"], recorded["goal_id"]),
                             ("outcome", ids[0], gid))
            self.assertEqual((recorded["action"], recorded["result"]), ("Private action", "Private result"))
            status = self._env_cli(cfg, "auto", "status", "s", "--json")
            self.assertNotIn("Private", status.stdout)
            data = json.loads(status.stdout)
            self.assertEqual((data["decisions"], data["pending_decisions"]), (2, [ids[1]]))
            self.assertIn("pending decisions: 1", self._env_cli(cfg, "auto", "status", "s").stdout)
            self.assertNotEqual(self._env_cli(cfg, "auto", "end", "s", "complete", "--reason", "done").returncode, 0)
            self.assertEqual(self._env_cli(cfg, "auto", "end", "s", "blocked", "--reason", "blocked").returncode, 0)
            late = (*outcome[:3], ids[1], *outcome[4:])
            self.assertNotEqual(self._env_cli(cfg, *late).returncode, 0)
            self.assertEqual(self._env_cli(cfg, "auto", "start", "s", "--goal-file", str(goal)).returncode, 0)
            self.assertNotEqual(self._env_cli(cfg, *late).returncode, 0)
            self.assertEqual(M.read_auto_decisions(str(runs), "s"), [])

    def test_auto_writes_check_goal_and_decision_task_before_mutating(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            runs, cfg = self._base_cfg(d)
            self.assertEqual(M.auto_start(cfg, "s", self._make_goal(d)), 0)
            state = runs / ".auto-s" / "state.json"
            original = state.read_bytes()
            gid = json.loads(original)["id"]
            choose = ["decide", "s", "--by", "agent", "--why", "stall", "--question", "retry?", "--choice", "switch"]
            self.assertEqual(M._auto_cli(cfg, choose), 1)
            task = self._make_task(runs, "a", "run")
            for bad in ("../secret", "run/../a", "run", "/run/a", ".auto-s/a", "run\\a/a"):
                self.assertEqual(M._auto_cli(cfg, choose + ["--goal-id", gid, "--task", bad]), 1)
            (runs / "link").symlink_to(runs / "run")
            self.assertEqual(M._auto_cli(cfg, choose + ["--goal-id", gid, "--task", "link/a"]), 1)
            for session, goal in (("s", "other"), ("other", gid)):
                (task / "meta").write_text(f"session={session}\ngoal_id={goal}\n")
                self.assertEqual(M._auto_cli(cfg, choose + ["--goal-id", gid, "--task", "run/a"]), 1)
            self.assertEqual(M.read_auto_decisions(str(runs), "s"), [])
            (task / "meta").write_text(f"session=s\ngoal_id={gid}\n")
            self.assertEqual(M._auto_cli(cfg, choose + ["--goal-id", gid, "--task", "run/a"]), 0)
            entry, = M.read_auto_decisions(str(runs), "s")
            outcome = ["outcome", "s", entry["decision_id"], "--action", "switch", "--result", "passed"]
            (runs / ".off-s").touch()
            for args in (choose, outcome, ["cycle", "s", "progress"], ["end", "s", "stopped", "--reason", "stop"]):
                self.assertEqual(M._auto_cli(cfg, args + ["--goal-id", "old"]), 1)
                self.assertEqual(state.read_bytes(), original)
            (runs / ".off-s").unlink()
            self.assertEqual(M._auto_cli(cfg, ["cycle", "s", "progress", "--goal-id", gid]), 0)
            for extra in (["--status", "other"], ["--status", "failed"], ["--status", "succeeded", "--evidence", " "]):
                self.assertEqual(M._auto_cli(cfg, outcome + extra), 1)
            self.assertEqual(M._auto_cli(cfg, outcome + ["--goal-id", gid, "--status", "succeeded", "--evidence", "check.txt"]), 0)
            record = M.read_auto_decisions(str(runs), "s")[-1]
            self.assertEqual((record["status"], record["evidence"]), ("succeeded", "check.txt"))
            self.assertEqual(M._auto_cli(cfg, ["end", "s", "complete", "--reason", "done", "--goal-id", gid]), 0)

    def test_auto_invalid_outcomes_and_partial_tail_do_not_close_decisions(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            runs, cfg = self._base_cfg(d)
            self.assertEqual(M.auto_start(cfg, "s", self._make_goal(d)), 0)
            gid = M.load_auto_state(str(runs), "s")[0]["id"]
            path = runs / ".auto-s" / "decisions.jsonl"
            choice = dict(kind="decision", goal_id=gid, at="12:30", decision_id="one", by="agent",
                          question="retry?", choice="switch", why="stall")
            outcome = dict(kind="outcome", goal_id=gid, at="12:31", decision_id="one", action="switched", result="ok")
            rows = [outcome, {**choice, "goal_id": "other"}, {**choice, "why": ""}, {**choice, "by": "other"},
                    {**choice, "task": []}, choice, choice, {**outcome, "goal_id": "other"},
                    {**outcome, "status": "failed"}, {**outcome, "result": " "}, {**outcome, "at": ""},
                    {**outcome, "status": "invalid"}, outcome]
            path.write_text("\n".join(map(json.dumps, rows)))
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(M.auto_status(cfg, "s", as_json=True), 0)
            data = json.loads(out.getvalue())
            self.assertEqual((data["decisions"], data["decisions_corrupt"], data["pending_decisions"]),
                             (1, len(rows) - 2, ["one"]))
            self.assertEqual(M.auto_end(cfg, "s", "complete", reason="done"), 1)
            self.assertEqual(M.auto_outcome(cfg, "s", "one", action="checked", result="unknown", status="unverified"), 0)
            records = M.read_auto_decisions(str(runs), "s")
            self.assertEqual([e["kind"] for e in records if e["kind"] != "corrupt"], ["decision", "outcome"])
            self.assertEqual(records[-1]["status"], "unverified")
            self.assertEqual(M.auto_end(cfg, "s", "complete", reason="done"), 0)
            self.assertEqual(Ledger.goal_rows(cfg["ledger"])[gid][3]["decisions"], 1)

    def test_auto_unreadable_log_refuses_writes_but_can_stop(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            runs, cfg = self._base_cfg(d)
            self.assertEqual(M.auto_start(cfg, "s", self._make_goal(d)), 0)
            (runs / ".auto-s" / "decisions.jsonl").mkdir()
            self.assertEqual(M.auto_decide(cfg, "s", why="test"), 1)
            self.assertEqual(M.auto_end(cfg, "s", "complete", reason="done"), 1)
            self.assertEqual(M.auto_end(cfg, "s", "stopped", reason="stop"), 0)

    def test_auto_end_guards_summary_and_goal_scoped_cancel(self):
        with tempfile.TemporaryDirectory() as d:
            started_a = pathlib.Path(d, "started-a")
            started_other = pathlib.Path(d, "started-other")
            release = pathlib.Path(d, "release")
            body = (
                f'cat >/dev/null\n'
                f'touch "$MARKER"\n'
                f'i=0; while [ ! -f "{release}" ] && [ "$i" -lt 400 ]; do sleep 0.05; i=$((i+1)); done\n'
                f'echo \'{{"type":"result","result":"Status: DONE"}}\'\n'
            )
            runs, cfg = self._base_cfg(d, worker_body=body, caps={"w": 5})
            g = self._make_goal(d)
            r = self._env_cli(cfg, "auto", "start", "sess-e", "--goal-file", str(g), "--acceptance-total", "2")
            self.assertEqual(r.returncode, 0, r.stderr)
            gid = self._parse_goal_id(r.stdout)

            # Limit statuses are runner-owned and rejected by auto end.
            for bad in ("time_limited", "task_limited", "budget_limited", "active", "bogus"):
                res = self._env_cli(cfg, "auto", "end", "sess-e", bad, "--reason", "nope")
                self.assertNotEqual(res.returncode, 0, bad)

            # auto end complete refuses while acceptance is incomplete.
            res = self._env_cli(cfg, "auto", "end", "sess-e", "complete", "--reason", "all done")
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("0/2", res.stderr)

            # Update acceptance to 2/2, launch one task in this goal and one ordinary non-auto task.
            self.assertEqual(
                self._env_cli(cfg, "auto", "cycle", "sess-e", "progress", "--acceptance", "2").returncode, 0)
            cfg_path = pathlib.Path(d, "cfg.json")
            cfg_path.write_text(json.dumps(cfg))
            t_goal = self._make_task(runs, "in-goal")
            t_other = self._make_task(runs, "other-task")

            import subprocess
            env_goal = dict(os.environ, MUSTER_CONFIG=str(cfg_path), CLAUDE_CODE_SESSION_ID="sess-e",
                            MARKER=str(started_a))
            env_other = dict(os.environ, MUSTER_CONFIG=str(cfg_path), MARKER=str(started_other))
            env_other.pop("CLAUDE_CODE_SESSION_ID", None)
            p_goal = subprocess.Popen(
                [sys.executable, str(ROOT / "skills/muster/muster.py"), "run", "w", str(t_goal), d, "--goal-id", gid],
                env=env_goal, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            p_other = subprocess.Popen(
                [sys.executable, str(ROOT / "skills/muster/muster.py"), "run", "w", str(t_other), d],
                env=env_other, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                self.assertTrue(DetachAndWait.wait_until(lambda: started_a.exists() and started_other.exists(), timeout=15))
                summary_src = pathlib.Path(d, "sum.md")
                summary_src.write_text("# Done\nAll 2 items verified.\n")
                r_end = self._env_cli(cfg, "auto", "end", "sess-e", "complete", "--reason", "verified",
                                      "--summary-file", str(summary_src))
                self.assertEqual(r_end.returncode, 0, r_end.stderr)
                p_goal.wait(timeout=15)
                # Goal task was canceled and left running; non-auto task is still running untouched.
                self.assertTrue((t_goal / "status").read_text().startswith("canceled:"))
                self.assertIn("finished", M.read_meta(str(t_goal)))
                self.assertEqual((t_other / "status").read_text().strip(), "running")
                self.assertEqual((runs / ".auto-sess-e" / "summary.md").read_text(), summary_src.read_text())
                st = json.loads((runs / ".auto-sess-e" / "state.json").read_text())
                self.assertEqual(st["status"], "complete")
                self.assertEqual(st["end_reason"], "verified")
                self.assertGreater(st["ended_at"], 0)
            finally:
                release.write_text("go\n")
                for p in (p_goal, p_other):
                    try:
                        p.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()
                    p.stdout.close()
                    p.stderr.close()
            self.assertEqual((t_other / "status").read_text().strip(), "done")

            # Runner-owned *_limited states can never be overwritten by auto end.
            g2 = self._make_goal(d, "# Goal 2\n", "g2.md")
            r2 = self._env_cli(cfg, "auto", "start", "sess-e", "--goal-file", str(g2), "--max-tasks", "1")
            self.assertEqual(r2.returncode, 0, r2.stderr)
            gid2 = self._parse_goal_id(r2.stdout)
            t1 = self._make_task(runs, "g2-one")
            t2 = self._make_task(runs, "g2-two")
            self.assertEqual(self._env_cli(cfg, "run", "w", str(t1), d, "--goal-id", gid2, session="sess-e").returncode, 0)
            r_lim = self._env_cli(cfg, "run", "w", str(t2), d, "--goal-id", gid2, session="sess-e")
            self.assertEqual(r_lim.returncode, 3)
            self.assertEqual(json.loads((runs / ".auto-sess-e" / "state.json").read_text())["status"], "task_limited")
            for end_st in ("complete", "blocked", "stopped"):
                r_ow = self._env_cli(cfg, "auto", "end", "sess-e", end_st, "--reason", "overwrite")
                self.assertNotEqual(r_ow.returncode, 0)
            self.assertEqual(json.loads((runs / ".auto-sess-e" / "state.json").read_text())["status"], "task_limited")

    def test_auto_binding_persistent_refusal_and_ordinary_muster_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            runs, cfg = self._base_cfg(d)
            g = self._make_goal(d)
            # Ordinary muster with no auto goal behaves as today.
            t_ord = self._make_task(runs, "ordinary-one")
            r_ord = self._env_cli(cfg, "run", "w", str(t_ord), d, session="sess-b")
            self.assertEqual(r_ord.returncode, 0, r_ord.stderr)
            self.assertNotIn("goal_id", M.read_meta(str(t_ord)))

            # Start auto goal: launch without --goal-id is refused with status=active goal_id=<id>.
            r = self._env_cli(cfg, "auto", "start", "sess-b", "--goal-file", str(g))
            self.assertEqual(r.returncode, 0, r.stderr)
            gid = self._parse_goal_id(r.stdout)

            t_missing = self._make_task(runs, "missing-id")
            r_miss = self._env_cli(cfg, "run", "w", str(t_missing), d, session="sess-b")
            self.assertEqual(r_miss.returncode, 3)
            self.assertIn(f"MUSTER_AUTO_REFUSED status=active goal_id={gid}", r_miss.stderr)
            self.assertEqual((t_missing / "status").read_text().strip(), "failed: refused, auto active")
            m_miss = M.read_meta(str(t_missing))
            self.assertEqual((m_miss["failure"], m_miss["auto_status"], m_miss["exit"]), ("auto_limit", "active", "3"))
            self.assertIn("finished", m_miss)
            # Goal itself stays active.
            self.assertEqual(json.loads((runs / ".auto-sess-b" / "state.json").read_text())["status"], "active")

            # Launch with --goal-id succeeds and fails check so we can test recheck before & after end.
            t_chk = self._make_task(runs, "check-task")
            r_chk = self._env_cli(cfg, "run", "w", str(t_chk), d, "--goal-id", gid, "--check", "exit 2",
                                  session="sess-b")
            self.assertEqual(r_chk.returncode, 2)
            self.assertEqual(M.read_meta(str(t_chk))["goal_id"], gid)
            # Recheck while active is allowed and does not increment tasks_started or attempts_started.
            r_rc_ok = self._env_cli(cfg, "recheck", str(t_chk), "--check", "echo ok", session="sess-b")
            self.assertEqual(r_rc_ok.returncode, 0, r_rc_ok.stderr)
            st_now = json.loads((runs / ".auto-sess-b" / "state.json").read_text())
            self.assertEqual((st_now["tasks_started"], st_now["attempts_started"]), (1, 1))

            # End the goal; every later run, wait, and recheck bound to it is refused forever (exit 3).
            self.assertEqual(
                self._env_cli(cfg, "auto", "end", "sess-b", "stopped", "--reason", "done for now").returncode, 0)
            t_after = self._make_task(runs, "after-stop")
            r_after = self._env_cli(cfg, "run", "w", str(t_after), d, "--goal-id", gid, session="sess-b")
            self.assertEqual(r_after.returncode, 3)
            self.assertIn("MUSTER_AUTO_REFUSED status=stopped tasks=1/60", r_after.stderr)
            self.assertEqual((t_after / "status").read_text().strip(), "failed: refused, auto stopped")
            m_after = M.read_meta(str(t_after))
            self.assertEqual((m_after["failure"], m_after["goal_id"], m_after["auto_status"], m_after["exit"]),
                             ("auto_limit", gid, "stopped", "3"))
            self.assertIn("finished", m_after)

            r_wait = self._env_cli(cfg, "wait", str(t_chk), session="sess-b")
            self.assertEqual(r_wait.returncode, 3)
            self.assertIn("MUSTER_AUTO_REFUSED status=stopped", r_wait.stderr)

            r_recheck = self._env_cli(cfg, "recheck", str(t_chk), "--check", "echo ok", session="sess-b")
            self.assertEqual(r_recheck.returncode, 3)
            self.assertIn("MUSTER_AUTO_REFUSED status=stopped", r_recheck.stderr)

            # Ordinary muster without --goal-id works again after the goal stopped.
            t_ord2 = self._make_task(runs, "ordinary-two")
            self.assertEqual(self._env_cli(cfg, "run", "w", str(t_ord2), d, session="sess-b").returncode, 0)

    def test_five_concurrent_runners_race_last_slot_exactly_one_wins(self):
        with tempfile.TemporaryDirectory() as d:
            runs, cfg = self._base_cfg(
                d,
                worker_body='cat >/dev/null\nsleep 0.2\necho \'{"type":"result","result":"Status: DONE"}\'\n',
                caps={"w": 5},
            )
            g = self._make_goal(d)
            r = self._env_cli(cfg, "auto", "start", "sess-race", "--goal-file", str(g), "--max-tasks", "1")
            self.assertEqual(r.returncode, 0, r.stderr)
            gid = self._parse_goal_id(r.stdout)

            cfg_path = pathlib.Path(d, "cfg.json")
            cfg_path.write_text(json.dumps(cfg))
            tasks = [self._make_task(runs, f"racer-{i}") for i in range(5)]
            procs = [self._popen_cli(cfg_path, "run", "w", str(t), d, "--goal-id", gid, session="sess-race")
                     for t in tasks]
            results = []
            for p in procs:
                out, err = p.communicate(timeout=30)
                results.append((p.returncode, out, err))

            winners = [i for i, (rc, _, _) in enumerate(results) if rc == 0]
            refused = [i for i, (rc, _, _) in enumerate(results) if rc == 3]
            self.assertEqual(len(winners), 1, results)
            self.assertEqual(len(refused), 4, results)
            for i in refused:
                self.assertIn("MUSTER_AUTO_REFUSED status=task_limited tasks=1/1", results[i][2])
                self.assertEqual((tasks[i] / "status").read_text().strip(), "failed: refused, auto task_limited")
                m = M.read_meta(str(tasks[i]))
                self.assertEqual((m["failure"], m["goal_id"], m["auto_status"], m["exit"]),
                                 ("auto_limit", gid, "task_limited", "3"))
                self.assertIn("finished", m)
                self.assertNotIn("started", m)
            st = json.loads((runs / ".auto-sess-race" / "state.json").read_text())
            self.assertEqual((st["tasks_started"], st["attempts_started"], st["status"]), (1, 1, "task_limited"))

    def test_retry_of_validation_and_attempt_cap(self):
        with tempfile.TemporaryDirectory() as d:
            runs, cfg = self._base_cfg(d, caps={"w": 5})
            g = self._make_goal(d)
            r = self._env_cli(cfg, "auto", "start", "sess-r", "--goal-file", str(g), "--max-tasks", "1")
            self.assertEqual(r.returncode, 0, r.stderr)
            gid = self._parse_goal_id(r.stdout)

            # First task runs and completes -> tasks_started=1, attempts_started=1, state stays active.
            t1 = self._make_task(runs, "piece-1")
            self.assertEqual(self._env_cli(cfg, "run", "w", str(t1), d, "--goal-id", gid, session="sess-r").returncode, 0)
            st = json.loads((runs / ".auto-sess-r" / "state.json").read_text())
            self.assertEqual((st["tasks_started"], st["attempts_started"], st["status"]), (1, 1, "active"))

            # Invalid --retry-of predecessors are rejected: different session, no goal_id, never started, still running.
            t_other_sess = self._make_task(runs, "other-sess")
            (t_other_sess / "meta").write_text(f"session=other\ngoal_id={gid}\nstarted=2026-12-15 10:00:00\nfinished=2026-12-15 10:01:00\n")
            (t_other_sess / "status").write_text("failed: exit 1\n")

            t_no_goal = self._make_task(runs, "no-goal")
            (t_no_goal / "meta").write_text("session=sess-r\nstarted=2026-12-15 10:00:00\nfinished=2026-12-15 10:01:00\n")
            (t_no_goal / "status").write_text("failed: exit 1\n")

            t_unstarted = self._make_task(runs, "unstarted")
            (t_unstarted / "meta").write_text(f"session=sess-r\ngoal_id={gid}\nfinished=2026-12-15 10:01:00\n")
            (t_unstarted / "status").write_text("canceled: dropped\n")

            t_running = self._make_task(runs, "still-running")
            (t_running / "meta").write_text(f"session=sess-r\ngoal_id={gid}\npid={os.getpid()}\nstarted=2026-12-15 10:00:00\n")
            (t_running / "status").write_text("running\n")

            for bad_pred in (t_other_sess, t_no_goal, t_unstarted, t_running):
                t_try = self._make_task(runs, f"try-{bad_pred.name}")
                res = self._env_cli(cfg, "run", "w", str(t_try), d, "--goal-id", gid,
                                    "--retry-of", str(bad_pred), session="sess-r")
                self.assertNotEqual(res.returncode, 0, bad_pred.name)
                self.assertFalse((t_try / "meta").exists())

            # Valid retry #1 (attempts_started=2, tasks_started still 1).
            t2 = self._make_task(runs, "piece-1-r2")
            r2 = self._env_cli(cfg, "run", "w", str(t2), d, "--goal-id", gid, "--retry-of", str(t1), session="sess-r")
            self.assertEqual(r2.returncode, 0, r2.stderr)
            st = json.loads((runs / ".auto-sess-r" / "state.json").read_text())
            self.assertEqual((st["tasks_started"], st["attempts_started"]), (1, 2))

            # Parallel branching off t1 (which already has retry t2) is refused.
            t_branch = self._make_task(runs, "piece-1-branch")
            r_br = self._env_cli(cfg, "run", "w", str(t_branch), d, "--goal-id", gid,
                                 "--retry-of", str(t1), session="sess-r")
            self.assertNotEqual(r_br.returncode, 0)
            self.assertIn("parallel branching", r_br.stderr)

            # Valid chained retry #2 (attempts_started=3 == max_attempts=3*1).
            t3 = self._make_task(runs, "piece-1-r3")
            r3 = self._env_cli(cfg, "run", "w", str(t3), d, "--goal-id", gid, "--retry-of", str(t2), session="sess-r")
            self.assertEqual(r3.returncode, 0, r3.stderr)
            st = json.loads((runs / ".auto-sess-r" / "state.json").read_text())
            self.assertEqual((st["tasks_started"], st["attempts_started"]), (1, 3))

            # Retry #3 exceeds max_attempts (3) and flips state to task_limited.
            t4 = self._make_task(runs, "piece-1-r4")
            r4 = self._env_cli(cfg, "run", "w", str(t4), d, "--goal-id", gid, "--retry-of", str(t3), session="sess-r")
            self.assertEqual(r4.returncode, 3)
            self.assertIn("MUSTER_AUTO_REFUSED status=task_limited tasks=1/1", r4.stderr)
            st = json.loads((runs / ".auto-sess-r" / "state.json").read_text())
            self.assertEqual(st["status"], "task_limited")
            status, _, _, data = Ledger.goal_rows(cfg["ledger"])[gid]
            self.assertEqual((status, data["new_tasks"], data["retries"], data["attempts"]),
                             ("task_limited", 1, 2, 3))

    def test_budget_tokens_prelaunch_gate_and_incomplete_usage(self):
        with tempfile.TemporaryDirectory() as d:
            body = (
                'cat >/dev/null\n'
                'echo \'{"type":"result","result":"Status: DONE","modelUsage":{"unpriced-model":'
                '{"inputTokens":300,"outputTokens":100,"cacheReadInputTokens":50}}}\'\n'
            )
            runs, cfg = self._base_cfg(d, worker_body=body)
            g = self._make_goal(d)
            r = self._env_cli(cfg, "auto", "start", "sess-tok", "--goal-file", str(g), "--budget-tokens", "500")
            self.assertEqual(r.returncode, 0, r.stderr)
            gid = self._parse_goal_id(r.stdout)

            # Attempt 1 uses 350 input (incl. 50 cached) + 100 output = 450 tokens (usd: null still counts; cached not double-counted).
            t1 = self._make_task(runs, "tok-1")
            self.assertEqual(self._env_cli(cfg, "run", "w", str(t1), d, "--goal-id", gid, session="sess-tok").returncode, 0)
            u1 = json.loads((t1 / "usage").read_text())
            self.assertIsNone(u1["usd"])
            self.assertEqual((u1["input"], u1["cached"], u1["output"]), (350, 50, 100))
            st_json = json.loads(self._env_cli(cfg, "auto", "status", "sess-tok", "--json").stdout)
            self.assertEqual((st_json["tokens_used"], st_json["budget_remaining"], st_json["usage_complete"]),
                             (450, 50, True))
            st_txt = self._env_cli(cfg, "auto", "status", "sess-tok").stdout
            self.assertIn("worker tokens recorded:", st_txt)
            self.assertIn("not an absolute ceiling", st_txt)

            # Attempt 2 is allowed (400 < 500 pre-launch) and brings total to 800 >= 500.
            t2 = self._make_task(runs, "tok-2")
            self.assertEqual(self._env_cli(cfg, "run", "w", str(t2), d, "--goal-id", gid, session="sess-tok").returncode, 0)

            # Attempt 3 is refused as budget_limited.
            t3 = self._make_task(runs, "tok-3")
            r3 = self._env_cli(cfg, "run", "w", str(t3), d, "--goal-id", gid, session="sess-tok")
            self.assertEqual(r3.returncode, 3)
            self.assertIn("MUSTER_AUTO_REFUSED status=budget_limited tasks=2/60", r3.stderr)
            self.assertEqual(json.loads((runs / ".auto-sess-tok" / "state.json").read_text())["status"], "budget_limited")
            status, _, _, data = Ledger.goal_rows(cfg["ledger"])[gid]
            self.assertEqual((status, data["tokens_in"], data["tokens_out"], data["usd"]),
                             ("budget_limited", 700, 200, None))

            # Missing/corrupt usage on a finished attempt sets usage_complete=False and blocks launches when budget set.
            r_new = self._env_cli(cfg, "auto", "start", "sess-tok", "--goal-file", str(g), "--budget-tokens", "10000")
            self.assertEqual(r_new.returncode, 0, r_new.stderr)
            gid2 = self._parse_goal_id(r_new.stdout)
            t4 = self._make_task(runs, "tok-corrupt")
            self.assertEqual(self._env_cli(cfg, "run", "w", str(t4), d, "--goal-id", gid2, session="sess-tok").returncode, 0)
            (t4 / "usage").write_text("{corrupt")
            st_inc = json.loads(self._env_cli(cfg, "auto", "status", "sess-tok", "--json").stdout)
            self.assertFalse(st_inc["usage_complete"])
            t5 = self._make_task(runs, "tok-after-corrupt")
            r5 = self._env_cli(cfg, "run", "w", str(t5), d, "--goal-id", gid2, session="sess-tok")
            self.assertEqual(r5.returncode, 3)
            self.assertIn("MUSTER_AUTO_REFUSED status=budget_limited", r5.stderr)
            self.assertFalse(Ledger.goal_rows(cfg["ledger"])[gid2][3]["usage_complete"])

    def test_deadline_cancels_inflight_worker_and_waiting_or_running_check(self):
        # Case A: in-flight worker killed on deadline expiry.
        with tempfile.TemporaryDirectory() as d:
            started = pathlib.Path(d, "started")
            body = f'cat >/dev/null\ntouch "{started}"\nsleep 30\n'
            runs, cfg = self._base_cfg(d, worker_body=body)
            g = self._make_goal(d)
            until = (datetime.datetime.now() + datetime.timedelta(seconds=2)).strftime("%Y-%m-%d %H:%M:%S")
            r = self._env_cli(cfg, "auto", "start", "sess-dl1", "--goal-file", str(g), "--until", until)
            self.assertEqual(r.returncode, 0, r.stderr)
            gid = self._parse_goal_id(r.stdout)

            t1 = self._make_task(runs, "slow-worker")
            t0 = time.monotonic()
            r1 = self._env_cli(cfg, "run", "w", str(t1), d, "--goal-id", gid, session="sess-dl1")
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 12.0, "worker was not stopped on deadline")
            self.assertNotEqual(r1.returncode, 0)
            self.assertEqual((t1 / "status").read_text().strip(), "canceled: auto deadline")
            self.assertEqual(json.loads((runs / ".auto-sess-dl1" / "state.json").read_text())["status"], "time_limited")
            status, _, _, data = Ledger.goal_rows(cfg["ledger"])[gid]
            self.assertEqual((status, data["new_tasks"], data["settled"], data["open"]), ("time_limited", 1, 0, 0))

            # Subsequent launch is refused as time_limited.
            t2 = self._make_task(runs, "after-dl")
            r2 = self._env_cli(cfg, "run", "w", str(t2), d, "--goal-id", gid, session="sess-dl1")
            self.assertEqual(r2.returncode, 3)
            self.assertIn("MUSTER_AUTO_REFUSED status=time_limited", r2.stderr)

        # Case B: check waiting on .check.lock is canceled on deadline expiry.
        with tempfile.TemporaryDirectory() as d:
            runs, cfg = self._base_cfg(d)
            g = self._make_goal(d)
            until = (datetime.datetime.now() + datetime.timedelta(seconds=2)).strftime("%Y-%m-%d %H:%M:%S")
            r = self._env_cli(cfg, "auto", "start", "sess-dl2", "--goal-file", str(g), "--until", until)
            self.assertEqual(r.returncode, 0, r.stderr)
            gid = self._parse_goal_id(r.stdout)

            t_wait_chk = self._make_task(runs, "waiting-check")
            with open(runs / ".check.lock", "a") as lock:
                M.fcntl.flock(lock, M.fcntl.LOCK_EX)
                t0 = time.monotonic()
                r_chk = self._env_cli(cfg, "run", "w", str(t_wait_chk), d, "--goal-id", gid,
                                      "--check", "echo ok", session="sess-dl2")
                elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 12.0, "waiting check did not exit on deadline")
            self.assertNotEqual(r_chk.returncode, 0)
            self.assertEqual((t_wait_chk / "status").read_text().strip(), "canceled: auto deadline")
            self.assertEqual(M.read_meta(t_wait_chk)["check_timing"], "")
            self.assertEqual(json.loads((runs / ".auto-sess-dl2" / "state.json").read_text())["status"], "time_limited")

        # Case C: running check process tree is killed on deadline expiry.
        with tempfile.TemporaryDirectory() as d:
            runs, cfg = self._base_cfg(d)
            g = self._make_goal(d)
            until = (datetime.datetime.now() + datetime.timedelta(seconds=2)).strftime("%Y-%m-%d %H:%M:%S")
            r = self._env_cli(cfg, "auto", "start", "sess-dl3", "--goal-file", str(g), "--until", until)
            self.assertEqual(r.returncode, 0, r.stderr)
            gid = self._parse_goal_id(r.stdout)

            t_run_chk = self._make_task(runs, "running-check")
            t0 = time.monotonic()
            r_chk = self._env_cli(cfg, "run", "w", str(t_run_chk), d, "--goal-id", gid,
                                  "--check", "sleep 30", session="sess-dl3")
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 12.0, "running check was not stopped on deadline")
            self.assertNotEqual(r_chk.returncode, 0)
            self.assertEqual((t_run_chk / "status").read_text().strip(), "canceled: auto deadline")
            self.assertEqual(M.read_meta(t_run_chk)["check_timing"], "")
            self.assertEqual(json.loads((runs / ".auto-sess-dl3" / "state.json").read_text())["status"], "time_limited")

    def test_queued_and_disk_wait_obey_deadline_and_off(self):
        # Subtest A: queued task waiting on worker cap obeys deadline expiry without consuming a slot.
        with tempfile.TemporaryDirectory() as d:
            runs, cfg = self._base_cfg(d, caps={"w": 1})
            busy = self._make_task(runs, "busy-blocker")
            (busy / "meta").write_text(f"worker=w\npid={os.getpid()}\nstarted=2026-12-15 10:00:00\n")
            (busy / "status").write_text("running\n")
            g = self._make_goal(d)
            until = (datetime.datetime.now() + datetime.timedelta(seconds=2)).strftime("%Y-%m-%d %H:%M:%S")
            r = self._env_cli(cfg, "auto", "start", "sess-q1", "--goal-file", str(g), "--until", until)
            self.assertEqual(r.returncode, 0, r.stderr)
            gid = self._parse_goal_id(r.stdout)

            t_q = self._make_task(runs, "queued-dl")
            r_q = self._env_cli(cfg, "run", "w", str(t_q), d, "--goal-id", gid, session="sess-q1")
            self.assertEqual(r_q.returncode, 3)
            self.assertIn("MUSTER_AUTO_REFUSED status=time_limited tasks=0/60", r_q.stderr)
            st = json.loads((runs / ".auto-sess-q1" / "state.json").read_text())
            self.assertEqual((st["status"], st["tasks_started"], st["attempts_started"]), ("time_limited", 0, 0))

        # Subtest B: disk-waiting task obeys .off-<session>.
        with tempfile.TemporaryDirectory() as d:
            runs, cfg = self._base_cfg(d, extra_cfg={"minFreeGB": 999_999_999})
            g = self._make_goal(d)
            r = self._env_cli(cfg, "auto", "start", "sess-q2", "--goal-file", str(g), "--hours", "1")
            self.assertEqual(r.returncode, 0, r.stderr)
            gid = self._parse_goal_id(r.stdout)
            cfg_path = pathlib.Path(d, "cfg.json")
            cfg_path.write_text(json.dumps(cfg))
            t_disk = self._make_task(runs, "disk-off")
            p = self._popen_cli(cfg_path, "run", "w", str(t_disk), d, "--goal-id", gid, session="sess-q2")
            try:
                self.assertTrue(DetachAndWait.wait_until(
                    lambda: (t_disk / "status").exists() and "waiting for disk" in (t_disk / "status").read_text(),
                    timeout=10,
                ))
                (runs / ".off-sess-q2").write_text("off\n")
                out, err = p.communicate(timeout=15)
                self.assertEqual(p.returncode, 3, out + err)
                self.assertIn("MUSTER_AUTO_REFUSED status=stopped tasks=0/60", err)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
            st = json.loads((runs / ".auto-sess-q2" / "state.json").read_text())
            self.assertEqual((st["status"], st["tasks_started"]), ("stopped", 0))

        # Subtest C: disk-waiting task obeys deadline expiry.
        with tempfile.TemporaryDirectory() as d:
            runs, cfg = self._base_cfg(d, extra_cfg={"minFreeGB": 999_999_999})
            g = self._make_goal(d)
            until = (datetime.datetime.now() + datetime.timedelta(seconds=2)).strftime("%Y-%m-%d %H:%M:%S")
            r = self._env_cli(cfg, "auto", "start", "sess-q3", "--goal-file", str(g), "--until", until)
            self.assertEqual(r.returncode, 0, r.stderr)
            gid = self._parse_goal_id(r.stdout)
            t_disk_dl = self._make_task(runs, "disk-dl")
            r_dl = self._env_cli(cfg, "run", "w", str(t_disk_dl), d, "--goal-id", gid, session="sess-q3")
            self.assertEqual(r_dl.returncode, 3)
            self.assertIn("MUSTER_AUTO_REFUSED status=time_limited tasks=0/60", r_dl.stderr)
            st = json.loads((runs / ".auto-sess-q3" / "state.json").read_text())
            self.assertEqual((st["status"], st["tasks_started"]), ("time_limited", 0))

    def test_auto_status_is_read_only_even_after_deadline(self):
        with tempfile.TemporaryDirectory() as d:
            runs, cfg = self._base_cfg(d)
            g = self._make_goal(d)
            r = self._env_cli(cfg, "auto", "start", "sess-ro", "--goal-file", str(g), "--hours", "1")
            self.assertEqual(r.returncode, 0, r.stderr)
            sp = runs / ".auto-sess-ro" / "state.json"
            # Set deadline_at in the past to verify auto status computes live expiry without mutating state.json.
            st = json.loads(sp.read_text())
            st["deadline_at"] = int(time.time()) - 10
            raw = json.dumps(st, indent=2) + "\n"
            sp.write_text(raw)

            r_st = self._env_cli(cfg, "auto", "status", "sess-ro", "--json")
            self.assertEqual(r_st.returncode, 0, r_st.stderr)
            data = json.loads(r_st.stdout)
            self.assertEqual((data["status"], data["stored_status"], data["expired"], data["remaining_seconds"]),
                             ("time_limited", "active", True, 0))
            self.assertEqual(sp.read_text(), raw)

    def test_canceled_before_start_does_not_count_and_started_cancel_does_not_refund(self):
        with tempfile.TemporaryDirectory() as d:
            started = pathlib.Path(d, "started")
            release = pathlib.Path(d, "release")
            body = (
                f'cat >/dev/null\n'
                f'touch "{started}"\n'
                f'i=0; while [ ! -f "{release}" ] && [ "$i" -lt 400 ]; do sleep 0.05; i=$((i+1)); done\n'
                f'echo \'{{"type":"result","result":"Status: DONE"}}\'\n'
            )
            runs, cfg = self._base_cfg(d, worker_body=body, caps={"w": 1})
            cfg_path = pathlib.Path(d, "cfg.json")
            cfg_path.write_text(json.dumps(cfg))
            g = self._make_goal(d)
            r = self._env_cli(cfg, "auto", "start", "sess-cnt", "--goal-file", str(g), "--max-tasks", "2")
            self.assertEqual(r.returncode, 0, r.stderr)
            gid = self._parse_goal_id(r.stdout)

            t_run = self._make_task(runs, "starts-then-canceled")
            t_q = self._make_task(runs, "queued-then-canceled")
            p_run = self._popen_cli(cfg_path, "run", "w", str(t_run), d, "--goal-id", gid, session="sess-cnt")
            p_q = None
            try:
                self.assertTrue(DetachAndWait.wait_until(started.exists, timeout=15))
                p_q = self._popen_cli(cfg_path, "run", "w", str(t_q), d, "--goal-id", gid, session="sess-cnt")
                self.assertTrue(DetachAndWait.wait_until(
                    lambda: (t_q / "status").exists() and (t_q / "status").read_text().startswith("queued, w runs 1 of 1"),
                    timeout=10,
                ))
                # Cancel queued task before it starts -> must NOT increment tasks_started / attempts_started.
                self.assertEqual(self._env_cli(cfg, "cancel", str(t_q), "not needed").returncode, 0)
                p_q.communicate(timeout=15)
                st = json.loads((runs / ".auto-sess-cnt" / "state.json").read_text())
                self.assertEqual((st["tasks_started"], st["attempts_started"]), (1, 1))

                # Cancel running task after it started -> must NOT refund its slot.
                self.assertEqual(self._env_cli(cfg, "cancel", str(t_run), "superseded").returncode, 0)
                p_run.communicate(timeout=15)
                st = json.loads((runs / ".auto-sess-cnt" / "state.json").read_text())
                self.assertEqual((st["tasks_started"], st["attempts_started"]), (1, 1))
            finally:
                release.write_text("go\n")
                for p in (p_run, p_q):
                    if p is None:
                        continue
                    if p.poll() is None:
                        p.kill()
                        p.wait()
                    if p.stdout:
                        p.stdout.close()
                    if p.stderr:
                        p.stderr.close()


class WatchdogRun(unittest.TestCase):
    def launch(self, root, events=(), watchdog=None, tail="", check=None):
        task = make_task(root)
        stream = "\n".join(json.dumps(event) for event in events)
        worker = fake_cli(root, "watchdog-worker", "cat >/dev/null\nprintf partial > partial.json\n"
                          "cat <<'WATCHDOG_EVENTS'\n" + stream + "\nWATCHDOG_EVENTS\n" + tail)
        spec = {"type": "claude", "command": worker}
        if watchdog is not None:
            spec["watchdog"] = watchdog
        cfg = {"runsDir": root, "workers": {"w": spec}}
        with unittest.mock.patch.object(M, "WATCHDOG_POLL_S", 0.05):
            rc = M.run(cfg, "w", str(task), root, check=check)
        return rc, task

    def call(self, ident, result="no matches", name="Bash", command="search fixture", error=False):
        return [{"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "id": ident, "name": name, "input": {"command": command}}]}},
                {"type": "user", "message": {"content": [
                    {"type": "tool_result", "tool_use_id": ident, "content": result, "is_error": error}]}}]

    def assert_watchdog_failure(self, rc, task):
        self.assertNotEqual(rc, 0)
        self.assertTrue((task / "status").read_text().startswith("failed: watchdog"))
        self.assertEqual(M.read_meta(str(task))["failure"], "task")

    def test_incremental_scan_waits_for_complete_lines_and_handles_empty_results(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d, "stream.jsonl")
            watch = M.ToolWatch({"maxRepeatedCommands": 2})
            events = self.call("a", result="") + self.call("b", result="")
            data = "\n".join(map(json.dumps, events))
            path.write_text("malformed\n" + data[:-3])
            self.assertIsNone(watch.scan(path))
            self.assertIsNone(watch.scan(path))
            with path.open("a") as stream:
                stream.write(data[-3:] + "\n")
            self.assertIn("maxRepeatedCommands", watch.scan(path))

    def test_tool_limits_require_claude_but_timeout_does_not(self):
        worker = {"type": "codex", "command": sys.executable, "watchdog": {"timeoutSeconds": 1}}
        self.assertIsNone(M.watchdog_error(worker))
        worker["watchdog"]["maxToolCalls"] = 2
        self.assertIn("claude", M.watchdog_error(worker))

    def test_timeout_stops_worker_before_it_finishes(self):
        with tempfile.TemporaryDirectory() as d:
            rc, task = self.launch(d, watchdog={"timeoutSeconds": 1},
                                   tail="sleep 3\ntouch completed\n")
            self.assert_watchdog_failure(rc, task)
            self.assertFalse(pathlib.Path(d, "completed").exists())
            self.assertEqual(pathlib.Path(d, "partial.json").read_text(), "partial")

    def test_tool_call_budget_fails_only_after_the_limit(self):
        for count, failed in ((2, False), (3, True)):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as d:
                events = sum((self.call(str(i), name="Read") for i in range(count)), [])
                rc, task = self.launch(d, events, {"maxToolCalls": 2})
                if failed:
                    self.assert_watchdog_failure(rc, task)
                else:
                    self.assertEqual(rc, 0)

    def test_repeated_commands_fail_at_the_limit_including_error_results(self):
        for error in (False, True):
            with self.subTest(error=error), tempfile.TemporaryDirectory() as d:
                events = sum((self.call(str(i), error=error) for i in range(3)), [])
                rc, task = self.launch(d, events, {"maxRepeatedCommands": 3})
                self.assert_watchdog_failure(rc, task)
                self.assertIn('"tool_use"', (task / "stream.jsonl").read_text())

    def test_repeated_commands_stop_a_worker_that_is_still_running(self):
        with tempfile.TemporaryDirectory() as d:
            events = self.call("one") + self.call("two")
            rc, task = self.launch(d, events, {"maxRepeatedCommands": 2},
                                   tail="sleep 3\ntouch completed\n")
            self.assert_watchdog_failure(rc, task)
            self.assertFalse(pathlib.Path(d, "completed").exists())

    def test_repeated_commands_with_changed_results_are_allowed(self):
        with tempfile.TemporaryDirectory() as d:
            events = sum((self.call(str(i), result=str(i)) for i in range(4)), [])
            rc, task = self.launch(d, events, {"maxRepeatedCommands": 2})
            self.assertEqual((rc, (task / "status").read_text().strip()), (0, "done"))

    def test_another_tool_breaks_the_repeated_command_sequence(self):
        with tempfile.TemporaryDirectory() as d:
            events = self.call("one") + self.call("two", name="Read") + self.call("three")
            rc, task = self.launch(d, events, {"maxRepeatedCommands": 2})
            self.assertEqual((rc, (task / "status").read_text().strip()), (0, "done"))

    def test_duplicate_stream_events_do_not_spend_the_tool_budget_twice(self):
        with tempfile.TemporaryDirectory() as d:
            events = self.call("one") * 3
            rc, task = self.launch(d, events, {"maxToolCalls": 1, "maxRepeatedCommands": 2})
            self.assertEqual((rc, (task / "status").read_text().strip()), (0, "done"))

    def test_unconfigured_watchdog_allows_repeated_commands(self):
        with tempfile.TemporaryDirectory() as d:
            events = sum((self.call(str(i)) for i in range(8)), [])
            rc, task = self.launch(d, events)
            self.assertEqual((rc, (task / "status").read_text().strip()), (0, "done"))

    def test_watchdog_failure_skips_the_done_check(self):
        with tempfile.TemporaryDirectory() as d:
            rc, task = self.launch(d, self.call("one") + self.call("two"),
                                   {"maxRepeatedCommands": 2}, check="touch check-ran")
            self.assert_watchdog_failure(rc, task)
            self.assertFalse(pathlib.Path(d, "check-ran").exists())
            self.assertTrue(M.read_meta(str(task))["check"].startswith("skipped:"))

    def test_doctor_accepts_positive_watchdog_limits(self):
        cfg = {"workers": {"w": {"type": "claude", "command": sys.executable,
               "watchdog": {"timeoutSeconds": 10, "maxToolCalls": 60, "maxRepeatedCommands": 5}}}}
        self.assertEqual(M.doctor(cfg), [])

    def test_doctor_rejects_invalid_watchdog_limits(self):
        invalid = [None, [], {"unknownLimit": 1}]
        invalid.extend({key: value} for key in ("timeoutSeconds", "maxToolCalls", "maxRepeatedCommands")
                       for value in (0, -1, True, 1.5, "5"))
        for watchdog in invalid:
            with self.subTest(watchdog=watchdog):
                cfg = {"workers": {"w": {"type": "claude", "command": sys.executable, "watchdog": watchdog}}}
                self.assertTrue(any("watchdog" in problem for problem in M.doctor(cfg)))
