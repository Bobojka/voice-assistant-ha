"""Приймання: a delivery said item by item, then written to Комора in one go."""

from custom_components.voice_assistant_ha import intake
from custom_components.voice_assistant_ha.const import FOLLOW_UP_SILENCE

from test_agent import auto_enable_custom_integrations, converse, setup  # noqa: F401
from test_komora import fake_komora, match


def items(aioclient_mock, *found):
    match(aioclient_mock, intake.ITEM, {})
    aioclient_mock.clear_requests()
    from test_agent import URL
    aioclient_mock.post(f"{URL}/v1/match", json={"matches": [
        {"intent": intake.ITEM, "slots": slots, "confidence": 0.9, "warnings": []}
        for slots in found]})


def speech(result):
    return result.response.speech["plain"]["speech"]


async def test_whole_delivery(hass, setup, aioclient_mock):
    _, agent_id = setup
    calls = fake_komora(hass)
    match(aioclient_mock, intake.START, {})
    r = await converse(hass, agent_id, "приймання")
    assert r.continue_conversation is True
    assert speech(r).startswith("Приймання.")
    conv = r.conversation_id

    items(aioclient_mock, {"item": "молоко", "qty": 2, "unit": "pack"},
          {"item": "гречка", "qty": 1, "unit": "kg"})
    r = await converse(hass, agent_id, "молоко дві пачки і гречка кілограм", conv)
    assert speech(r) == "Молоко — 2 пач., Гречка — 1 кг."
    assert r.continue_conversation is True

    # nobody spoke: listen on without a word
    r = await converse(hass, agent_id, FOLLOW_UP_SILENCE, conv)
    assert speech(r) == "" and r.continue_conversation is True

    # talk that is not about goods is ignored
    items(aioclient_mock)
    r = await converse(hass, agent_id, "ти бачив мої ключі", conv)
    assert speech(r) == "" and r.continue_conversation is True

    items(aioclient_mock, {"item": "кефір"})
    r = await converse(hass, agent_id, "ні, кефір", conv)
    assert speech(r) == "Виправила: Кефір."

    items(aioclient_mock, {"item": "хліб"})
    await converse(hass, agent_id, "хліб", conv)
    r = await converse(hass, agent_id, "прибери останнє", conv)
    assert speech(r) == "Прибрала: Хліб."

    r = await converse(hass, agent_id, "все", conv)
    assert speech(r) == "2 поз.: Молоко, Кефір. Записати?"
    assert calls == []

    r = await converse(hass, agent_id, "так", conv)
    assert [c.service for c in calls] == ["receive", "receive"]
    assert calls[0].data == {"item": "Молоко", "qty": 2.0, "unit": "pack"}
    assert calls[1].data == {"item": "Кефір"}
    assert speech(r) == "Записала в Комору: 2 поз."
    assert r.continue_conversation is False


async def test_cancel_writes_nothing(hass, setup, aioclient_mock):
    _, agent_id = setup
    calls = fake_komora(hass)
    match(aioclient_mock, intake.START, {})
    conv = (await converse(hass, agent_id, "приймання")).conversation_id
    items(aioclient_mock, {"item": "сир"})
    await converse(hass, agent_id, "сир", conv)
    r = await converse(hass, agent_id, "скасуй приймання", conv)
    assert speech(r).startswith("Приймання скасовано")
    assert calls == []


async def test_draft_on_the_sensor(hass, setup, aioclient_mock):
    _, agent_id = setup
    fake_komora(hass)
    sensor = next(s.entity_id for s in hass.states.async_all("sensor")
                  if s.entity_id.endswith("pryimannia") or "intake" in s.entity_id
                  or s.attributes.get("icon") == "mdi:package-variant-closed")
    assert hass.states.get(sensor).attributes["status"] == "idle"
    match(aioclient_mock, intake.START, {})
    conv = (await converse(hass, agent_id, "приймання")).conversation_id
    items(aioclient_mock, {"item": "молоко", "qty": 2})
    await converse(hass, agent_id, "молоко дві", conv)
    state = hass.states.get(sensor)
    assert state.state == "слухаю"
    assert state.attributes["count"] == 1
    assert "1. Молоко — 2" in state.attributes["markdown"]
    await converse(hass, agent_id, "все", conv)
    assert hass.states.get(sensor).state == "записати?"
    await converse(hass, agent_id, "так", conv)
    assert hass.states.get(sensor).state == "записано"
