"""Kill and replace a real chat worker at precise persistence boundaries.

Build frontend/dist, install Playwright Chromium, and set E2E_REDIS_URL to
a test Redis 7 instance. Run python -m unittest tests.test_chat_recovery -v.
"""

import json
import multiprocessing
import os
import socket
import tempfile
import threading
import time
import unittest
import uuid
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from api.redis_runs import RedisChatRunBroker, RedisChatRunManager, RedisChatRunWorker
from api.run_dispatcher import RunDispatcher, worker_process_lock
from tests.browser import launch_chromium


def make_agent(directory, url):
    from agent.service import ResearchAgent
    from infra.config import Config

    return ResearchAgent(Config(data_dir=directory, api_url=url + "/model", deepseek_key="fixture",
                                rag_enabled=False, api_max_retries=0))


def serve(directory, url, listener, prefix, calls, release):
    import uvicorn
    from fastapi.responses import Response
    from api.app import create_app, mount_react_frontend

    agent = make_agent(directory, url)
    broker = RedisChatRunBroker(os.environ["E2E_REDIS_URL"], prefix=prefix)
    app = create_app(agent=agent, chat_run_manager=RedisChatRunManager(agent, broker))

    @app.post("/model")
    def model():
        with calls.get_lock():
            calls.value += 1
            answer = f"recovery-reply-{calls.value}"
        if not release.wait(30):
            raise RuntimeError("browser did not subscribe")
        chunk = json.dumps({"choices": [{"delta": {"content": answer}}]})
        return Response(f"data: {chunk}\n\ndata: [DONE]\n\n", media_type="text/event-stream")

    if not mount_react_frontend(app, Path(__file__).resolve().parents[1] / "frontend/dist"):
        raise RuntimeError("Build frontend/dist before running the browser test")
    uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[listener])


def work(directory, url, prefix, consumer, boundary, reached):
    agent = make_agent(directory, url)
    broker = RedisChatRunBroker(os.environ["E2E_REDIS_URL"], prefix=prefix)
    worker = RedisChatRunWorker(agent, broker, consumer=consumer, claim_idle_ms=300)

    def pause():
        reached.set()
        threading.Event().wait()  # Only the supervising test can kill this process.

    with worker_process_lock(Path(agent.cfg.checkpoint_db).parent / "api-worker.lock"), ExitStack() as stack:
        if boundary == "model":
            persist = agent._persist_chat_event

            def record(session_id, run_id, event, at_ms):
                persist(session_id, run_id, event, at_ms)
                if event["type"] == "llm_request_finished":
                    pause()
            stack.enter_context(patch.object(agent, "_persist_chat_event", record))
        elif boundary == "commit":
            publish = broker.publish

            def send(run_id, event):
                if event["type"] == "done":
                    pause()
                return publish(run_id, event)
            stack.enter_context(patch.object(broker, "publish", send))
        elif consumer == "A":
            acknowledge = broker.acknowledge_owned

            def ack(owner, message_id):
                success = acknowledge(owner, message_id)
                if success:
                    if boundary == "ack":
                        pause()
                    else:
                        reached.set()
                return success
            stack.enter_context(patch.object(broker, "acknowledge_owned", ack))
        else:
            # Signal after this consumer actually polled for reclaimable jobs.
            claim = broker.claim_stale

            def poll(*args, **kwargs):
                job = claim(*args, **kwargs)
                reached.set()
                return job
            stack.enter_context(patch.object(broker, "claim_stale", poll))
        RunDispatcher({"chat": (worker, 1)}).run_forever()


@unittest.skipUnless(os.getenv("E2E_REDIS_URL"), "requires a real Redis and Playwright Chromium")
class TestChatRecovery(unittest.TestCase):
    def launch(self, target, *args):
        process = self.ctx.Process(target=target, args=args, daemon=True)
        process.start()
        self.addCleanup(self.stop, process)
        return process

    @staticmethod
    def stop(process):
        if process.is_alive():
            process.kill()
        process.join(10)
        if process.is_alive():
            raise RuntimeError(f"process {process.pid} failed to exit")

    def setUp(self):
        from playwright.sync_api import sync_playwright
        import requests

        self.ctx = multiprocessing.get_context("spawn")
        self.calls = self.ctx.Value("i", 0)
        self.release = self.ctx.Event()
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.prefix = "chat-recovery-" + uuid.uuid4().hex
        self.broker = RedisChatRunBroker(os.environ["E2E_REDIS_URL"], prefix=self.prefix)
        self.broker.ping()
        self.addCleanup(self.clean_redis)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            self.url = f"http://127.0.0.1:{listener.getsockname()[1]}"
            server = self.launch(serve, self.directory, self.url, listener, self.prefix, self.calls, self.release)
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline and server.is_alive():
                try:
                    if requests.get(self.url + "/api/v1/health", timeout=0.5).ok:
                        break
                except requests.RequestException:
                    pass
            else:
                self.fail(f"API did not start, exit code {server.exitcode}")
        playwright = self.enterContext(sync_playwright())
        browser = launch_chromium(playwright)
        self.addCleanup(browser.close)
        self.page = browser.new_page()
        self.page.goto(self.url)

    def clean_redis(self):
        client = self.broker._redis
        keys = list(client.scan_iter(match=self.prefix + ":*"))
        if keys:
            client.delete(*keys)
        client.close()

    def check_page(self, answer):
        from playwright.sync_api import expect

        assistants = self.page.locator(".message-assistant")
        expect(assistants).to_have_count(1)
        expect(assistants.get_by_text(answer, exact=True)).to_be_visible()
        expect(self.page.locator(".composer").get_by_role("button", name="发送", exact=True)).to_be_visible()

    def scenario(self, boundary):
        reached = self.ctx.Event()
        worker = self.launch(work, self.directory, self.url, self.prefix, "A", boundary, reached)
        composer = self.page.locator(".composer")
        question = "hello recovery"
        composer.get_by_label("消息", exact=True).fill(question)
        with (
            self.page.expect_response(lambda r: r.url.endswith("/events") and
                                      "text/event-stream" in r.headers.get("content-type", "")),
            self.page.expect_response(lambda r: r.url.endswith("/runs") and r.status == 202) as submitted,
        ):
            composer.get_by_role("button", name="发送", exact=True).click()
        started = submitted.value.json()
        run_url = self.url + "/api/v1/runs/" + started["run_id"]
        history_url = self.url + "/api/v1/sessions/" + started["session_id"] + "/messages"
        self.release.set()
        self.assertTrue(reached.wait(30), f"worker never reached {boundary!r}")
        if boundary:
            self.stop(worker)
        self.assertEqual(self.calls.value, 1)
        before_commit = boundary == "model"
        pending = self.broker._redis.xpending(self.broker.queue_key, self.broker.group_name)
        self.assertEqual(pending["pending"], int(boundary in {"model", "commit"}))
        run = self.page.request.get(run_url).json()
        self.assertEqual(run["status"], "running" if before_commit else "completed")
        self.assertEqual(run["answer"], "" if before_commit else "recovery-reply-1")
        if boundary == "commit":
            # An independent SSE subscriber must finish even while both workers are down.
            replay = self.page.request.get(self.url + started["stream_url"], timeout=5000)
            self.assertTrue(replay.ok)
            data = [json.loads(line[6:]) for line in replay.text().splitlines() if line.startswith("data: ")]
            self.assertEqual([(e["status"], e["answer"]) for e in data if e["type"] == "done"],
                             [("completed", "recovery-reply-1")])
        if not before_commit:
            self.check_page("recovery-reply-1")
        self.page.reload(wait_until="domcontentloaded")
        if not before_commit:
            self.check_page("recovery-reply-1")
        if boundary:
            polled = self.ctx.Event()
            self.launch(work, self.directory, self.url, self.prefix, "B", None, polled)
            self.assertTrue(polled.wait(30), "replacement never polled Redis")

        deadline = time.monotonic() + 15
        while self.broker.queue_depth() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(self.broker.queue_depth(), 0)
        self.assertEqual(self.broker._redis.xpending(self.broker.queue_key, self.broker.group_name)["pending"], 0)
        self.assertEqual(self.calls.value, 2 if before_commit else 1)
        answer = f"recovery-reply-{self.calls.value}"
        self.check_page(answer)
        self.page.reload(wait_until="domcontentloaded")
        self.check_page(answer)
        run = self.page.request.get(run_url).json()
        self.assertEqual((run["status"], run["answer"]), ("completed", answer))
        history = self.page.request.get(history_url).json()
        self.assertEqual([(m["role"], m["content"]) for m in history], [("user", question), ("assistant", answer)])
        events, _ = self.broker.events(started["run_id"])
        self.assertEqual([e["answer"] for e in events if e["type"] == "done"], [] if boundary == "commit" else [answer])
        return started

    def test_commit_before_done(self):
        self.scenario("commit")

    def test_after_model(self):
        self.scenario("model")

    def test_after_ack(self):
        self.scenario("ack")

    def test_no_crash(self):
        from playwright.sync_api import expect

        started = self.scenario(None)
        composer = self.page.locator(".composer")
        composer.get_by_label("消息", exact=True).fill("hello recovery")
        with self.page.expect_response(lambda r: r.url.endswith("/runs") and r.status == 202) as second:
            composer.get_by_role("button", name="发送", exact=True).click()
        self.assertNotEqual(second.value.json()["run_id"], started["run_id"])
        expect(self.page.locator(".message-assistant").get_by_text("recovery-reply-2", exact=True)).to_be_visible()
        expect(composer.get_by_role("button", name="发送", exact=True)).to_be_visible()
        self.page.reload(wait_until="domcontentloaded")
        expect(self.page.locator(".message-assistant")).to_have_count(2)
        expect(self.page.locator(".message-user").get_by_text("hello recovery", exact=True)).to_have_count(2)
        self.assertEqual(self.calls.value, 2)
