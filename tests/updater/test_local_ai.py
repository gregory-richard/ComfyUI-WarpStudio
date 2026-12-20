"""Naming with a server on this PC or with llama.cpp."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

from comfy_updater import local_ai
from comfy_updater.comfy_queue import CLIENT_ID, LOCAL_AI_NODE, NamingModelError
from comfy_updater.local_ai import LLAMA, SERVER, LlamaKeeper, LocalAIError, LocalAIGenerator


class Stopped(BaseException):
    """As ComfyUI's InterruptProcessingException: no Exception."""


def nothing() -> None:
    pass


class FakeAI:
    """An OpenAI-compatible server: ``reply(path, body)`` gives ``(status, answer)``."""

    def __init__(self, reply) -> None:
        self.asked: list = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(size)) if size else None
                outer.asked.append((self.path, body))
                status, answer = reply(self.path, body)
                raw = json.dumps(answer).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                except OSError:
                    pass  # the caller hung up

            do_GET = do_POST = _answer

            def log_message(self, *args):
                pass

        self.http = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}/v1"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.http.shutdown()
        self.http.server_close()


def says(text):
    return 200, {"choices": [{"message": {"content": text}}]}


class ServerTests(unittest.TestCase):
    def serve(self, reply) -> FakeAI:
        ai = FakeAI(reply)
        self.addCleanup(ai.close)
        return ai

    def ask(self, config, model="m", messages=("a",), check=nothing):
        return local_ai.answer(
            {"namingModel": SERVER, **config}, model, "SYS", list(messages), [160] * len(messages),
            data_dir="", check=check, make_room=self.fail, others_wait=self.fail,
        )  # fmt: skip

    def test_only_an_address_on_this_pc_is_taken(self) -> None:
        self.assertEqual(("127.0.0.1", 1234, "/v1"), local_ai.parse_address(""))
        self.assertEqual(("127.0.0.1", 11434, "/v1"), local_ai.parse_address("http://localhost:11434/"))
        self.assertEqual(("::1", 80, "/api/v1"), local_ai.parse_address("http://[::1]/api/v1/"))
        for url in (
            "http://192.168.1.5:1234/v1",
            "https://example.com/v1",
            "http://127.0.0.1@example.com/v1",
            "http://127.0.0.1.example.com/v1",
            "http://me:pw@127.0.0.1/v1",
            "file:///etc/passwd",
            "http://127.0.0.1:99999/v1",
            "http://127.0.0.1/v1?x=1",
            "http://127.0.0.1\\@example.com/",
            "http://127.0.0.1/a b",
        ):
            with self.assertRaises(LocalAIError, msg=url):
                local_ai.parse_address(url)

    def test_every_message_is_asked_without_thinking_and_the_graphics_card_is_left_alone(self) -> None:
        ai = self.serve(lambda path, body: says(f"<think>hm</think>\n{body['messages'][1]['content']}!"))
        self.assertEqual(["a!", "b!"], self.ask({"namingServerUrl": ai.url}, messages=("a", "b")))
        path, body = ai.asked[0]
        self.assertEqual("/v1/chat/completions", path)
        self.assertEqual(("m", 0, False), (body["model"], body["temperature"], body["stream"]))
        self.assertEqual({"role": "system", "content": "SYS"}, body["messages"][0])
        self.assertEqual({"enable_thinking": False}, body["chat_template_kwargs"])
        self.assertGreater(body["max_tokens"], 160)

    def test_a_server_that_refuses_the_thinking_switches_is_asked_without_them(self) -> None:
        def reply(path, body):
            return (400, {"error": {"message": "unknown field"}}) if "reasoning_effort" in body else says("ok")

        ai = self.serve(reply)
        self.assertEqual(["ok", "ok"], self.ask({"namingServerUrl": ai.url}, messages=("a", "b")))
        self.assertEqual(3, len(ai.asked))  # refused once, then known

    def test_an_answer_cut_off_while_thinking_is_no_answer(self) -> None:
        ai = self.serve(lambda path, body: says("<think>the title could be"))
        self.assertEqual([""], self.ask({"namingServerUrl": ai.url}))

    def test_a_stop_ends_the_wait_for_a_hanging_server(self) -> None:
        release = threading.Event()
        self.addCleanup(release.set)
        ai = self.serve(lambda path, body: (release.wait(20), says("late"))[1])
        started = time.monotonic()

        def check():
            if time.monotonic() - started > 0.5:
                raise Stopped

        with self.assertRaises(Stopped):
            self.ask({"namingServerUrl": ai.url}, check=check)
        self.assertLess(time.monotonic() - started, 5)
        release.set()

    def test_errors_say_what_is_wrong(self) -> None:
        ai = self.serve(lambda path, body: (404, {"error": {"message": "model 'm' not found"}}))
        with self.assertRaisesRegex(LocalAIError, r"HTTP 404\): model 'm' not found"):
            self.ask({"namingServerUrl": ai.url})
        with self.assertRaisesRegex(LocalAIError, "can't be reached at 127.0.0.1:9. Is it running"):
            self.ask({"namingServerUrl": "http://127.0.0.1:9/v1"})

    def test_without_a_model_the_servers_first_text_model_is_taken(self) -> None:
        offered = {"data": [{"id": "text-embedding-nomic"}, {"id": "qwen4"}, {"id": "other"}]}
        ai = self.serve(lambda path, body: (200, offered))
        config = {"namingModel": SERVER, "namingServerUrl": ai.url}
        self.assertEqual(("qwen4", ""), local_ai.find_model(config))
        self.assertEqual("/v1/models", ai.asked[0][0])
        self.assertEqual(("mine", ""), local_ai.find_model({**config, "namingServerModel": "mine"}))
        offered["data"] = []
        self.assertIn("offers no text model", local_ai.find_model(config)[1])

    def test_a_workflow_can_ask_only_text(self) -> None:
        # The hidden node takes what a shared workflow holds. In a message with parts, a picture
        # is an address the AI server fetches: the router's page, or a file on this PC.
        ai = self.serve(lambda path, body: says("what the picture shows"))
        picture = [{"type": "image_url", "image_url": {"url": "http://192.168.1.1/"}}]
        for messages in ([picture], ["a", picture[0]], [None], {"a": 1}, "a"):
            with self.assertRaisesRegex(LocalAIError, "only text"):
                local_ai.answer(
                    {"namingModel": SERVER, "namingServerUrl": ai.url}, "m", "SYS", messages, [160, 160],
                    data_dir="", check=nothing, make_room=self.fail, others_wait=self.fail,
                )  # fmt: skip
        self.assertEqual([], ai.asked)

    def test_a_job_queued_for_another_model_is_refused(self) -> None:
        with self.assertRaisesRegex(LocalAIError, "was changed"):
            self.ask({"namingServerModel": "new"}, model="old")
        with self.assertRaisesRegex(LocalAIError, "No local AI"):
            self.ask({"namingModel": "q.safetensors"})


class FakeLlama:
    made: list = []

    def __init__(self, program, model, log_path) -> None:
        self.program, self.model, self.running, self.server = program, model, True, None
        FakeLlama.made.append(self)

    def wait_until_loaded(self, check) -> None:
        check()

    def alive(self) -> bool:
        return self.running

    def stop(self) -> None:
        self.running = False


class LlamaKeeperTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeLlama.made = []
        self.rooms = 0

    def keeper(self, linger=30.0) -> LlamaKeeper:
        keeper = LlamaKeeper(FakeLlama, linger)
        self.addCleanup(keeper.release)
        return keeper

    def take(self, keeper, model="q.gguf", check=nothing):
        def make_room():
            self.rooms += 1

        return keeper.take(Path("llama-server"), Path(model), Path("log"), check, make_room)

    def test_the_next_naming_job_finds_it_loaded(self) -> None:
        keeper = self.keeper()
        first = self.take(keeper)
        keeper.give_back(first, others_wait=False)
        self.assertEqual({"client_id": CLIENT_ID}, keeper.on_prompt({"client_id": CLIENT_ID}))
        self.assertIs(first, self.take(keeper))
        self.assertEqual((1, 1), (len(FakeLlama.made), self.rooms))

    def test_a_workflow_gets_the_graphics_card_back(self) -> None:
        keeper = self.keeper()
        # One that already waits, one that comes while it is kept, one that comes while it works.
        waiting = self.take(keeper)
        keeper.give_back(waiting, others_wait=True)
        kept = self.take(keeper)
        keeper.give_back(kept, others_wait=False)
        self.assertTrue(kept.running)
        keeper.on_prompt({"client_id": "the page"})
        busy = self.take(keeper)
        keeper.on_prompt({})
        self.assertTrue(busy.running)
        keeper.give_back(busy, others_wait=False)
        self.assertEqual([False, False, False], [llama.running for llama in FakeLlama.made])

    def test_it_ends_by_itself_and_another_model_replaces_it(self) -> None:
        keeper = self.keeper(linger=0.05)
        kept = self.take(keeper)
        keeper.give_back(kept, others_wait=False)
        deadline = time.monotonic() + 5
        while kept.running and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(kept.running)
        keeper = self.keeper()
        one = self.take(keeper, "one.gguf")
        keeper.give_back(one, others_wait=False)
        two = self.take(keeper, "two.gguf")
        self.assertEqual((False, True), (one.running, two.running))

    def test_a_stop_while_it_loads_ends_it(self) -> None:
        def stop():
            raise Stopped

        with self.assertRaises(Stopped):
            self.take(self.keeper(), check=stop)
        self.assertFalse(FakeLlama.made[0].running)


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for name in ("llama-server", "llama-server.exe", "other.exe", "q.gguf", "q.safetensors"):
            (self.tmp / name).write_bytes(b"x")

    def problem(self, program, model) -> str:
        return local_ai.settings_problem(
            {"namingModel": LLAMA, "llamaServerPath": str(program), "llamaModelPath": str(model)}
        )

    def test_only_llama_server_is_ever_started(self) -> None:
        for name in ("llama-server", "llama-server.exe"):
            self.assertEqual("", self.problem(self.tmp / name, self.tmp / "q.gguf"))
        self.assertEqual("", self.problem(f'"{self.tmp / "llama-server.exe"}"', self.tmp / "q.gguf"))
        for program in ("", "llama-server.exe", self.tmp / "other.exe", self.tmp, self.tmp / "gone" / "llama-server"):
            self.assertIn("llama-server program", self.problem(program, self.tmp / "q.gguf"), program)
        for model in ("", "q.gguf", self.tmp / "q.safetensors", self.tmp / "gone.gguf"):
            self.assertIn(".gguf model", self.problem(self.tmp / "llama-server.exe", model), model)

    def test_llama_server_is_started_for_this_pc_only_behind_a_key(self) -> None:
        with (
            mock.patch.object(local_ai.subprocess, "Popen") as popen,
            mock.patch.object(local_ai, "_end_with_this_process"),
            mock.patch.dict("os.environ", {"LLAMA_ARG_HOST": "0.0.0.0", "LLAMA_ARG_CONNECT": "1"}),
        ):
            started = local_ai.LlamaProcess(self.tmp / "llama-server.exe", self.tmp / "q.gguf", self.tmp / "log" / "l.log")
        command, env = popen.call_args.args[0], popen.call_args.kwargs["env"]
        self.assertEqual("127.0.0.1", command[command.index("--host") + 1])
        self.assertEqual(str(started.server.port), command[command.index("--port") + 1])
        self.assertEqual(["LLAMA_API_KEY"], [name for name in env if name.upper().startswith("LLAMA_")])
        self.assertEqual(env["LLAMA_API_KEY"], started.server.key)
        self.assertNotIn(env["LLAMA_API_KEY"], command)
        self.assertNotIn("shell", popen.call_args.kwargs)


class GeneratorTests(unittest.TestCase):
    def generator(self, texts, **options) -> LocalAIGenerator:
        generator = LocalAIGenerator("http://127.0.0.1:8188", "qwen4", "SYS", **options)
        generator._queue = mock.Mock(return_value="p")
        generator._wait = mock.Mock(return_value={"outputs": {"1": {"text": texts}}})
        return generator

    def test_one_hidden_node_asks_all_messages(self) -> None:
        generator = self.generator(["x", "y"])
        self.assertEqual(["x", "y"], generator.generate(["a", "b"], [160, 480]))
        node = generator._queue.call_args.args[0]["1"]
        self.assertEqual(LOCAL_AI_NODE, node["class_type"])
        self.assertEqual(
            {"model": "qwen4", "system_prompt": "SYS", "messages": '["a", "b"]', "max_lengths": "[160, 480]"},
            node["inputs"],
        )

    def test_a_model_that_never_answers_is_an_error_a_missing_answer_is_not(self) -> None:
        with self.assertRaisesRegex(NamingModelError, "turn its thinking off"):
            self.generator([""]).generate(["a"])
        generator = self.generator(["x", ""])
        self.assertEqual(["x", ""], generator.generate(["a", "b"]))
        generator._wait.return_value = {"outputs": {"1": {"text": [""]}}}
        self.assertEqual([""], generator.generate(["a"]))

    def test_why_it_cannot_answer_is_said_at_the_first_question(self) -> None:
        generator = self.generator([], problem="Is it running?")
        with self.assertRaisesRegex(NamingModelError, "Is it running"):
            generator.generate(["a"])
        generator._queue.assert_not_called()


if __name__ == "__main__":
    unittest.main()
