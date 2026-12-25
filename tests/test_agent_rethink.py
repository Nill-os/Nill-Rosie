import agent


def turn(text, **kw):
    return agent.Turn([{"role": "system", "content": "s"}, {"role": "user", "content": text}], [], text, set(), {"num_predict": 800, "tier": "simple"}, False, **kw)


def sent(monkeypatch, t):
    seen = {}

    class R:
        def json(self):
            return {"message": {"role": "assistant", "content": "ok"}}

    monkeypatch.setattr(agent.httpx, "post", lambda *a, **k: seen.update(k["json"]) or R())
    agent._call_model(t)
    return seen


def test_thinks_only_on_the_step_after_being_sent_back(monkeypatch):
    t = turn("Add a task to buy stamps")
    first = sent(monkeypatch, t)
    assert first["think"] is False and first["options"]["num_predict"] == 800
    assert agent._answer(t, {"content": "Added task: Buy stamps."}) is None
    again = sent(monkeypatch, t)
    assert again["think"] is True and again["options"]["num_predict"] == agent.RETHINK_TOKENS
    after = sent(monkeypatch, t)
    assert after["think"] is False and after["options"]["num_predict"] == 800
    print("PASS: thinks on the retry only")


def test_a_repeated_false_claim_ends_honestly():
    t = turn("Add a task to buy stamps")
    said = {"content": "Added task: Buy stamps."}
    assert agent._answer(t, said) is None and "Call the right tool now" in t.msgs[-1]["content"]
    assert "did NOT happen" in agent._answer(t, said)[0]
    print("PASS: false claims end honestly")


def test_device_heat_is_not_weather():
    hot = agent.Reply("The GPU temperature is 52°C.", False)
    assert agent._nudge_weather(turn("How hot is my GPU right now?"), hot) is None
    assert agent._nudge_weather(turn("What is the CPU temperature?"), hot) is None
    for q in ("What is the temperature outside?", "Will it rain, and how hot is my GPU?", "How hot is it?"):
        assert agent._nudge_weather(turn(q), hot) == agent.WEATHER_NUDGE
    print("PASS: device heat is not weather")


def test_waiting_for_a_yes_already_given_is_a_stall():
    t = turn("Add a one hour laundry block tomorrow at 10 AM")
    t.tried.add("find_free_time")
    assert agent._answer(t, {"content": "I found open slots. I am waiting for your confirmation to add the laundry block."}) is None
    assert t.msgs[-1]["content"] == agent.STALL_NUDGE
    held = turn("Text Sam that I am late", pending=[{"token": "x", "summary": "Send a text to Sam"}])
    assert agent._answer(held, {"content": "It is awaiting your approval."}) is not None
    print("PASS: waiting is a stall unless something is held for approval")
