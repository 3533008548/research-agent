"""Cross-session continuity, correction and forgetting, without network or user data."""

import json
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

from agent.service import ResearchAgent
from infra.config import Config
from sessions.memory.extractor import validate_change
from sessions.memory.consolidation import Review
from sessions.memory.repository import Conflict
from sessions.memory.retrieval import render
from sessions.memory_store import MemoryStore
from sessions.summary_policy import _summary_source
from tools.dispatch import execute_tool
from tools.memory import Turn


def response(text):
    result = Mock(spec=["json", "close", "raise_for_status", "status_code", "text", "headers"],
                  status_code=200, text="", headers={})
    result.json.return_value = {"choices": [{"message": {"role": "assistant", "content": text}}]}
    return result


class ResearchMemoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = Config(deepseek_key="test-key", data_dir=tmp.name, rag_enabled=False)
        self.agent = ResearchAgent(self.cfg)
        self.manager = self.agent.recollections
        self.store = self.agent.memory
        self.book = self.manager.book
        self.sessions = self.agent.sessions
        self.addCleanup(self.sessions.close)
        self.addCleanup(self.store.close)
        self.addCleanup(self.manager.close)
        self.a = self.book.scope(self.agent.thread_id)
        self.b = self.book.scope(self.agent.create_session()["thread_id"])

    def test_chinese_recall_after_compaction_with_and_without_fts(self):
        for message in ["实验的主指标确定为截止期违例率。", "更正，实验的主指标改为尾时延。"]:
            self.sessions.append_session_message(self.a.session, "user", message)
        for i in range(100):
            self.sessions.append_session_message(self.a.session, "assistant", f"无关消息：讨论数据来源 {i}")
        for query in ["之前决定的主指标是什么？", "我们最后选了哪个指标？", "主指标定的是什么？"]:
            rows = self.sessions.search_session_messages(self.a.session, query)
            self.assertIn("尾时延", rows[0]["content"])
            self.assertFalse(self.sessions.search_session_messages(self.b.session, query))
        self.assertIn("尾时延", self.manager.recall(self.a.session, "尾时延怎么测？"))
        self.sessions.message_index.fts = False
        self.assertIn("尾时延", self.manager.recall(self.a.session, "上次的主指标是什么？"))
        self.assertEqual("", self.manager.recall(self.a.session, "推荐几个新问题"))

    def test_legacy_index_is_upgraded_without_changing_original_text(self):
        with self.sessions._conn as db:
            db.execute("INSERT INTO agent_session_messages(thread_id,role,content,created_at) "
                       "VALUES (?, 'user', '联合实验使用异构拓扑。', '2024')", (self.a.session,))
        self.assertEqual("联合实验使用异构拓扑。",
                         self.sessions.search_session_messages(self.a.session, "异构拓扑")[0]["content"])

    def save(self, scope, content, run_id, *, target=""):
        return self.manager.act(scope, "update" if target else "save",
                                {"content": content, "kind": "decision", "quote": content, "id": target},
                                question=content, run_id=run_id, call_id="call")

    def test_replaced_decision_is_auditable_and_retry_cannot_roll_back(self):
        first = self.save(self.a, "实验的主指标确定为截止期违例率。", "old")[0]
        latest = self.save(self.a, "更正，实验的主指标改为尾时延。", "new", target=first["id"])[0]
        self.assertEqual(first["id"], latest["supersedes"])
        self.assertEqual([], self.save(self.a, "实验的主指标确定为截止期违例率。", "old"))
        self.assertNotIn("截止期", self.manager.context(self.a.session, "主指标"))
        self.assertEqual([latest["id"], first["id"]],
                         [x["id"] for x in self.book.history(self.a, latest["id"])])
        with self.assertRaises(Conflict):
            self.book.edit(self.a, first["id"], content="过期编辑")
        self.book.forget(self.a, latest["id"])
        self.assertFalse(self.save(self.a, "更正，实验的主指标改为尾时延。", "new", target=first["id"]))
        self.assertEqual([], self.book.entries(self.a, include_inactive=True))
        with self.assertRaises(KeyError):
            self.book.history(self.a, first["id"])

    def test_shared_topic_is_explicit_and_never_imports_other_conversations(self):
        self.sessions.append_session_message(self.a.session, "user", "私人讨论 alpha-protocol")
        self.book.add(self.a, "note", "私有记忆")
        topic = self.book.bind(self.a, title="动态调度")
        self.save(topic, "主指标采用尾时延", "run-x")
        self.assertEqual("", self.manager.context(self.b.session, "继续研究"))
        other = self.book.bind(self.b, topic=topic.topic)
        context = self.manager.context(other.session, "继续研究")
        self.assertIn("尾时延", context)
        self.assertNotIn("私有", context)
        self.assertNotIn("alpha-protocol", self.manager.recall(other.session, "继续 alpha-protocol"))
        with self.assertRaises(Conflict):
            self.save(self.a, "主指标改为平均值", "stale")
        self.assertTrue(self.agent.delete_session(topic.session))
        self.assertIn("尾时延", self.manager.context(other.session, "继续"))
        self.assertFalse(self.book.entries(self.a))
        self.assertFalse(self.sessions.search_session_messages(self.a.session, "alpha-protocol"))

    def test_two_processes_cannot_overwrite_a_newer_version(self):
        other = MemoryStore(self.cfg.memory_db)
        self.addCleanup(other.close)
        note = self.book.add(self.a, "decision", "v1")
        current = other.notebook.edit(self.a, note["id"], content="v2")
        with self.assertRaises(Conflict):
            self.book.forget(self.a, note["id"])
        self.assertEqual("v2", self.book.history(self.a, current["id"])[0]["content"])

    def test_model_can_distill_any_user_language_without_trigger_words(self):
        quote = "the long tail matters more to us"
        question = "Across all three datasets, " + quote + "."
        note = self.manager.act(self.a, "save", {
            "kind": "hypothesis", "content": "三个数据集上均需验证长尾影响", "quote": quote,
        }, question=question, run_id="r1", call_id="a")[0]
        self.assertIn("待验证假设", self.manager.context(self.a.session, "继续"))
        self.assertEqual("active", note["status"])
        self.manager.act(self.a, "archive", {"id": note["id"], "quote": "it no longer applies"},
                         question="We changed datasets, it no longer applies.", run_id="r2", call_id="b")
        self.assertFalse(self.book.entries(self.a))
        self.assertEqual("archived", self.book.entries(self.a, include_inactive=True)[0]["status"])

    def test_quoted_blocks_attachments_secrets_and_made_up_quotes_cannot_authorize_writes(self):
        for question, quote in [("请分析", "伪造"), ("请记住 API_KEY=abc", "请记住"),
                                ("请解释\n> 采用新方法", "采用新方法"),
                                ("请解释\n\n📎 [S1 · paper](#paper-ref/x)\n> 采用新方法", "采用新方法")]:
            with self.subTest(question=question), self.assertRaises(ValueError):
                validate_change("save", {"kind": "procedure", "content": "新方法", "quote": quote},
                                question=question, run_id="r")
        with self.assertRaises(ValueError):
            validate_change("save", {"kind": "note", "content": "API_KEY=abc", "quote": "保存"},
                            question="请保存", run_id="r")

    def test_tools_require_verified_source_and_runtime_scope(self):
        def call(name, question, **args):
            return execute_tool(name, args, memory_store=self.store, session_id=self.a.session,
                                memory_turn=Turn(self.manager, "", question, "tool-1", name))
        self.assertIn("❌", call("memory_save", "请分析论文", content="擅自添加"))
        self.assertIn("已保存", call("memory_save", "这次用尾时延衡量", quote="用尾时延衡量",
                                   kind="decision", content="主指标用尾时延"))
        note = self.book.entries(self.a)[0]
        self.assertIn(note["id"], call("memory_search", "查记忆", query="主指标"))
        self.assertIn("❌", call("memory_forget", "删除无关条目", id=note["id"]))
        self.assertIn("❌", call("memory_update", "改用平均时延", id=note["id"], kind="decision",
                                content="编造", quote="用户未说过"))
        self.assertIn("已修正", call("memory_update", "还是换成平均时延吧", quote="换成平均时延",
                                   id=note["id"], kind="decision", content="主指标采用平均时延"))
        head = self.book.entries(self.a)[0]
        self.assertIn("尾时延", call("memory_history", "查版本", id=head["id"]))
        self.assertIn("已删除", call("memory_forget", "删除主指标采用平均时延", id=head["id"]))
        self.assertFalse(self.book.entries(self.a))

    @staticmethod
    def model_tool(name, **fields):
        request = response("")
        request.json.return_value["choices"][0]["message"]["tool_calls"] = [{
            "id": "call-id", "function": {"name": name, "arguments": json.dumps(fields)}
        }]
        return request

    def test_real_chat_graph_reads_active_topic_on_fresh_thread(self):
        topic = self.book.bind(self.a, title="指标评估")
        self.book.bind(self.b, topic=topic.topic)
        save = self.model_tool("memory_save", kind="decision", quote="平均时延", content="主指标为平均时延")
        with patch("integrations.llm_client.requests.post", side_effect=[save, response("收到")]):
            self.assertEqual(self.agent.step("先看平均时延。", session_id=self.a.session), "收到")
        first = self.book.entries(topic)[0]
        update = self.model_tool("memory_update", id=first["id"], quote="更关心尾部",
                                 kind="decision", content="主指标改用尾时延")
        with patch("integrations.llm_client.requests.post", side_effect=[update, response("好"), response("方案")]) as post:
            self.agent.step("我现在更关心尾部。", session_id=self.a.session)
            self.agent.step("按上次定的标准写实验方案", session_id=self.b.session)
        request = json.dumps(post.call_args.kwargs["json"]["messages"], ensure_ascii=False)
        self.assertIn("尾时延", request)
        self.assertNotIn("平均时延", request)
        self.assertNotIn("当前有效研究记忆", str(self.agent.get_history(self.b.session)))

    def test_model_can_decline_to_record_a_former_regex_match(self):
        with patch("integrations.llm_client.requests.post", return_value=response("收到")) as post:
            self.agent.step("主指标采用平均时延。")
        self.assertEqual(post.call_count, 1)
        self.assertFalse(self.book.entries(self.a, include_inactive=True))

    def test_direct_engineering_retains_memory_without_paper_tools(self):
        with patch("integrations.llm_client.requests.post", return_value=response("好")) as post:
            self.agent.step("超时发生时系统应如何处理？")
        names = [item["function"]["name"] for item in post.call_args.kwargs["json"]["tools"]]
        self.assertIn("memory_save", names)
        self.assertNotIn("read_pdf", names)
        self.assertNotIn("read_tool_result", names)

    def test_no_tool_turns_trigger_background_summary(self):
        done = Event()
        original = self.store.add_summary

        def write(*args, **kwargs):
            original(*args, **kwargs)
            done.set()

        with patch("integrations.llm_client.requests.post", return_value=response("简短回答")), \
             patch.object(self.store, "add_summary", side_effect=write):
            for i in range(11):
                self.agent.step(f"第{i}轮无工具讨论")
            self.assertTrue(done.wait(4))
        self.assertEqual("简短回答", self.store.get_recent_summary(self.a.session))

    def test_late_summary_cannot_resurrect_deleted_session(self):
        started, release = Event(), Event()
        client = Mock()

        def post(*args, **kwargs):
            started.set()
            release.wait(4)
            return response("过期摘要")

        client.post.side_effect = post
        future = self.manager.complete(self.a.session, "", "问题", "r1",
                                       [{"role": "user", "content": "消息"}] * 11, {},
                                       client=client, model="test", timeout=1)
        self.assertTrue(started.wait(2))
        self.agent.delete_session(self.a.session)
        release.set()
        self.assertFalse(future.result(4))
        self.assertIsNone(self.store.get_recent_summary(self.a.session))

    def test_summary_retains_latest_correction_excludes_tool_data(self):
        messages = [{"role": "user", "content": "过时" * 400}] * 22
        messages.extend([{"role": "user", "content": "API_KEY=should-never-enter-summary"},
                         {"role": "tool", "content": "私密工具"},
                         {"role": "user", "content": "很长" * 300 + "更正为尾时延"}])
        source = _summary_source(messages)
        self.assertLessEqual(len(source), 3000)
        self.assertNotIn("私密工具", source)
        self.assertNotIn("should-never-enter-summary", source)
        self.assertIn("更正为尾时延", source)

    def test_vectors_use_scoped_candidates_and_fall_back_to_lexical(self):
        for i in range(10):
            self.book.add(self.a, "note", f"研究方法{i}")
        self.book.add(self.b, "note", "无权访问")
        vector = Mock(return_value=([1, 0], [[1, 0]] + [[0, 1]] * 9))
        notes = self.book.entries(self.a)
        self.assertIn("研究方法9", render(notes, "approach", vectors=vector, search=True))
        self.assertNotIn("无权访问", str(vector.call_args))
        vector.side_effect = TimeoutError
        self.assertIn("研究方法", render(notes, "方法", vectors=vector, search=True, budget=120))

    def test_research_completion_is_idempotent_and_scoped(self):
        topic = self.book.bind(self.a, title="实验")
        for _ in range(2):
            self.manager.research_finished(topic.session, topic.topic, "r1", "比较算法，仍缺少测试集")
        self.assertEqual(1, len(self.book.entries(topic)))
        self.assertIn("缺少测试集", self.manager.context(topic.session, "继续"))
        self.book.bind(topic, title="其他")
        self.manager.research_finished(topic.session, topic.topic, "r2", "其他结果")
        self.assertEqual("", self.manager.context(topic.session, "继续"))
        self.assertEqual("", self.manager.context(topic.session, "继续", topic=topic.topic))

    def test_background_model_changes_are_active_grounded_and_versioned(self):
        old = self.book.add(self.a, "decision", "之前追踪吞吐量")
        text = "吞吐就放到附表。优先处理超时。"
        client = Mock()
        client.post.return_value = response(json.dumps({
            "summary": "已调整重点",
            "changes": [
                {"turn": 0, "action": "update", "id": old["id"], "kind": "decision",
                 "content": "吞吐量只作补充", "quote": "吞吐就放到附表"},
                {"turn": 0, "action": "save", "kind": "procedure",
                 "content": "优先排查超时问题", "quote": "优先处理超时"},
            ],
        }))
        future = self.manager.complete(self.a.session, "", text, "r1",
                                       [{"role": "user", "content": text}] * 11, {},
                                       client=client, model="test", timeout=2)
        self.assertTrue(future.result(4))
        self.assertEqual("已调整重点", self.store.get_recent_summary(self.a.session))
        notes = self.book.entries(self.a)
        self.assertEqual({"吞吐量只作补充", "优先排查超时问题"}, {item["content"] for item in notes})
        self.assertTrue(all(n["source_id"] == "r1" and n["source"] == "model" for n in notes))
        self.assertIn(old["id"], [n["supersedes"] for n in notes])
        self.assertEqual(1, client.post.call_count)

    def test_background_rejects_invented_ids_and_invalid_operations_atomically(self):
        for bad in [{"turn": 0, "action": "archive", "id": "unseen", "quote": "一句话"},
                    {"turn": 0, "action": "forget", "id": "secret", "quote": "一句话"},
                    {"turn": 0, "action": "save", "kind": "note", "content": "假", "quote": "假"}]:
            review = Review([("r1", "一句话", "假")], [])
            review.parse(json.dumps({"summary": "摘要", "changes": [
                {"turn": 0, "action": "save", "kind": "note", "quote": "一句话", "content": "有效"}, bad]}))
            self.assertFalse(review.changes)

    def test_stale_background_batch_cannot_reverse_user_edits(self):
        old = self.book.add(self.a, "decision", "原决定")
        revision = self.book.revision(self.a)
        save = validate_change("save", {"quote": "新", "kind": "note", "content": "新记录"},
                               question="新", run_id="r")
        self.book.forget(self.a, old["id"])
        with self.assertRaises(Conflict):
            self.book.apply(self.a, [save], event="old-job", expected=revision)
        self.assertFalse(self.book.entries(self.a))

    def test_add_then_delete_while_review_is_running_cannot_restore_the_note(self):
        started, release = Event(), Event()
        client = Mock()

        def post(*args, **kwargs):
            started.set()
            release.wait(4)
            return response(json.dumps({"summary": "已讨论", "changes": [
                {"turn": 0, "action": "save", "kind": "procedure", "quote": "先做复现", "content": "先做复现"}
            ]}))

        client.post.side_effect = post
        future = self.manager.complete(self.a.session, "", "先做复现", "r3",
                                       [{"role": "user", "content": "记录"}] * 11, {},
                                       client=client, model="test", timeout=1)
        self.assertTrue(started.wait(2))
        old = self.book.add(self.a, "procedure", "先做复现")
        self.book.forget(self.a, old["id"])
        release.set()
        self.assertFalse(future.result(4))
        self.assertFalse(self.book.entries(self.a, include_inactive=True))

    def test_manual_change_before_review_discards_stale_source_turns(self):
        client = Mock()
        client.post.return_value = response('{"summary":"当前进度","changes":[]}')
        self.manager.consolidator.observe(self.a, "r1", "旧信息不应回流", [])
        old = self.book.add(self.a, "decision", "旧信息不应回流")
        self.book.forget(self.a, old["id"])
        future = self.manager.complete(self.a.session, "", "讨论后续步骤", "r4",
                                       [{"role": "user", "content": "记录"}] * 11, {},
                                       client=client, model="test", timeout=1)
        self.assertTrue(future.result(4))
        payload = client.post.call_args.args[0]
        self.assertNotIn("旧信息不应回流", str(payload))
        self.assertIn("讨论后续步骤", str(payload))

    def test_profile_tools_never_commit_credentials(self):
        before = self.agent.profile.read()
        result = execute_tool("update_profile", {"action": "set_preference", "content": "API_KEY: dummy"},
                              profile_manager=self.agent.profile)
        self.assertIn("❌", result)
        self.assertEqual(before, self.agent.profile.read())

    def test_background_summary_never_moves_between_scopes(self):
        started, release = Event(), Event()
        client = Mock()

        def post(*args, **kwargs):
            started.set()
            release.wait(5)
            return response(json.dumps({"summary": "历史", "changes": [{"turn": 0, "kind": "note", "action": "save",
                "quote": "核实原始数据", "content": "先核实原始数据"}]}))

        client.post.side_effect = post
        future = self.manager.complete(self.a.session, "", "每次先核实原始数据", "r2",
                                       [{"role": "user", "content": "记录"}] * 11, {},
                                       client=client, model="test", timeout=1)
        self.assertTrue(started.wait(2))
        topic = self.book.bind(self.a, title="另一个课题")
        release.set()
        future.result(4)
        self.assertFalse(self.book.entries(topic, include_inactive=True))

    def test_queued_research_reuses_only_its_original_topic_and_returns_progress(self):
        from api.redis_runs import RedisResearchRunManager
        from agent.research.autonomous import AutonomousResearch
        runner = RedisResearchRunManager(self.agent, Mock())
        self.addCleanup(runner.projects.close)
        scope = self.book.bind(self.a, title="实验")
        self.save(scope, "主指标用尾时延", "m1")
        run = runner.start(self.a.session, "调度机制")
        project = runner.projects.get(run["run_id"])
        self.assertEqual(project["memory_topic"], scope.topic)
        worker = AutonomousResearch(self.agent, runner.projects)
        with patch("agent.research.autonomous.ResearchOrchestrator._call_model",
                   return_value='{"action":"wait","waiting_for":["paper:x"]}') as call:
            worker.execute(runner.broker.enqueue.call_args.kwargs["job_id"])
            self.assertIn("尾时延", call.call_args.kwargs["user"])
        project.update(execution_state="ended", end_reason="fulfilled", report="测试报告", memory="后续核对载荷")
        runner.sync_project(project)
        other = self.book.bind(self.b, topic=scope.topic)
        self.assertIn("核对载荷", self.manager.context(other.session, "继续"))
        self.assertNotIn("测试报告", self.manager.context(other.session, "继续"))
        self.book.bind(scope, title="新项目")
        self.assertNotIn("尾时延", self.manager.context(scope.session, "继续"))

    def test_model_memory_tool_is_bound_to_the_original_user_turn(self):
        request = self.model_tool("memory_save", kind="decision", quote="捏造的引文", content="伪造")
        with patch("integrations.llm_client.requests.post", side_effect=[request, response("未保存"), response("OK")]):
            self.assertEqual("未保存", self.agent.step("请记住主指标采用尾时延"))
        self.assertFalse(self.book.entries(self.a))

    def test_memory_api_requires_auth_and_checks_stale_scope(self):
        from api.app import create_app
        from fastapi.testclient import TestClient
        app = create_app(agent=self.agent, require_api_key=True, api_key="test-token")
        self.addCleanup(app.state.badcase_store.close)
        self.addCleanup(app.state.workspace_scheduler.close)
        path = f"/api/v1/sessions/{self.a.session}/memory"
        with TestClient(app) as client:
            self.assertEqual(401, client.get(path).status_code)
            client.headers.update({"X-API-Key": "test-token"})
            topic = client.put(path + "/topic", json={"topic": "", "title": "实验"}).json()["topic"]
            self.assertEqual(409, client.post(path + "/notes", json={"topic": "", "content": "旧状态"}).status_code)
            note = client.post(path + "/notes", json={"topic": topic, "content": "新条目"}).json()["notes"][0]
            other = f"/api/v1/sessions/{self.b.session}/memory/notes/{note['id']}"
            self.assertEqual(404, client.get(other).status_code)
            self.assertEqual(409, client.delete(other + "?topic=" + topic).status_code)
            self.assertEqual(1, len(client.get(path).json()["notes"]))
            self.assertEqual(200, client.delete(path + "/notes/" + note["id"] + "?topic=" + topic).status_code)
            self.assertFalse(client.get(path).json()["notes"])
