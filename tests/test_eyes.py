import base64
import json

import httpx
import pytest

import agent
import chats
import corner_browse
import eyes
import phone_pod
import vector_pod


@pytest.fixture
def shows(monkeypatch):
    monkeypatch.setattr(eyes, "_sees", {})

    def use(caps, status=200):
        monkeypatch.setattr(eyes.httpx, "post", lambda url, **k: httpx.Response(status, json={"capabilities": caps}))
    return use


def test_a_chat_model_that_sees_keeps_the_picture(shows):
    shows(["completion", "vision"])
    assert eyes.pick("m")[0] == "m"


def test_a_blind_chat_model_hands_the_picture_to_the_vision_model(shows):
    shows(["completion", "tools"])
    assert eyes.pick("m") == (corner_browse.VISION_MODEL, corner_browse.VISION_OPTIONS)


def test_a_failed_check_is_not_remembered(shows):
    shows([], 500)
    assert not eyes.sees("m")
    shows(["vision"])
    assert eyes.sees("m")


def _reply(seen, text):
    def post(url, json=None, **k):
        if url.endswith("/api/show"):
            return httpx.Response(200, json={"capabilities": ["completion"]})
        seen.append(json)
        return httpx.Response(200, json={"message": {"content": text}}, request=httpx.Request("POST", url))
    return post


def test_vector_and_the_phone_watch_use_the_vision_model(monkeypatch):
    seen = []
    monkeypatch.setattr(eyes, "_sees", {})
    monkeypatch.setattr(httpx, "post", _reply(seen, "SEEN: a mug\nSAY: NONE"))
    assert "mug" in vector_pod._vision(b"x", "s", "q")
    assert phone_pod.watch_look(b"x", "the door", "a desk") == ("a mug", None)
    assert [b["model"] for b in seen] == [corner_browse.VISION_MODEL] * 2
    assert all(b["options"]["num_gpu"] == 0 for b in seen)


@pytest.mark.parametrize("photo,blind", [(b"x", True), (None, False)])
def test_a_phone_question_uses_the_vision_model_only_with_a_photo(monkeypatch, photo, blind):
    seen = []
    monkeypatch.setattr(eyes, "sees", lambda m: False)
    monkeypatch.setattr(phone_pod, "quick_context", lambda t: "")
    monkeypatch.setattr(chats, "history", lambda *a, **k: [])

    class R:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def iter_lines(self):
            yield json.dumps({"message": {"content": "hi"}, "done": True})
    monkeypatch.setattr(httpx, "stream", lambda m, u, json=None, **k: (seen.append(json), R())[1])
    assert list(phone_pod.llm_pieces("what is this", 1, photo)) == ["hi"]
    assert (seen[0]["model"] == corner_browse.VISION_MODEL) is blind
    if photo:
        assert seen[0]["messages"][-1]["images"] == [base64.b64encode(photo).decode()]
