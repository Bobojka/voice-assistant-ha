"""Приймання: a whole delivery said item by item, without the wake word.

«приймання» -> the satellite keeps listening; every phrase that names goods goes to a
draft («молоко дві пачки», «гречка кілограм»), other talk is ignored. «ні, кефір»
fixes the last line, «прибери останнє» drops it, «все» -> «N позицій, записати?» ->
«так» -> every line goes to Комора as a receipt (unknown items are created there).
The draft is shown by the «Приймання» sensor, for a screen at the unpacking place.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from . import komora

_LOGGER = logging.getLogger(__name__)

SIGNAL = "voice_assistant_ha_intake"
START = f"{komora.PREFIX}intake"
ITEM = "intake.item"

LISTEN_S = 180  # quiet this long -> stop listening (the draft stays)
KEEP_S = 30 * 60  # an unfinished draft is kept this long for «продовжимо приймання»

END = {"все", "усе", "готово", "закінчили", "кінець", "це все", "на цьому все", "все записуй",
       "записуй", "запиши все", "закінчуй"}
CANCEL = {"скасуй приймання", "скасувати приймання", "відміна приймання", "скасуй все",
          "скасувати все", "нічого не записуй"}
DROP_LAST = {"прибери останнє", "видали останнє", "скасуй останнє", "останнє не треба",
             "прибери останню", "видали останню"}

START_INTENT: dict[str, Any] = {
    "name": START,
    "description": "Почати приймання товару в Комору: людина розбирає покупки чи замовлення "
                   "і далі називатиме позиції одну за одною без слова-тригера.",
    "slots": [],
    "examples": ["приймання", "режим приймання", "розбираю замовлення", "прийшло замовлення",
                 "продовжимо приймання"],
}

ITEM_INTENT: dict[str, Any] = {
    "name": ITEM,
    "description": "Людина називає товар, що надійшов (і, можливо, скільки). Кілька товарів "
                   "в одній фразі — окремий збіг на кожен. Розмова не про товари — жодного збігу.",
    "slots": [
        {"name": "item", "type": "string", "required": True,
         "description": "Товар у називному відмінку однини, як назва («молока» -> «молоко»), "
                        "з моделлю чи маркою, якщо назвали"},
        {"name": "qty", "type": "number", "description": "Скільки, якщо назвали (пара -> 2, пів -> 0.5)"},
        {"name": "unit", "type": "enum", "values": list(komora.UNITS), "stt_hint": False,
         "description": "Одиниця, лише якщо назвали: штук -> pcs, грам -> g, кілограм -> kg, "
                        "мілілітр -> ml, літр -> l, пачка -> pack"},
    ],
    "examples": ["молоко дві пачки", "гречка кілограм", "оптопари EL817 десять штук",
                 "ще три банки тушонки і хліб"],
}


@dataclass
class Line:
    item: str
    qty: float | None = None
    unit: str | None = None

    def text(self) -> str:
        if self.qty is None:
            return self.item
        return f"{self.item} — {self.qty:g}" + (f" {komora.UNITS.get(self.unit or '', self.unit)}"
                                                 if self.unit else "")


@dataclass
class Session:
    who: str
    lines: list[Line] = field(default_factory=list)
    heard: float = field(default_factory=time.monotonic)  # last phrase
    confirming: bool = False

    @property
    def listening(self) -> bool:
        return time.monotonic() - self.heard < LISTEN_S

    def markdown(self, status: str) -> str:
        lines = "\n".join(f"{i}. {line.text()}" for i, line in enumerate(self.lines, 1))
        head = {"listening": "📦 **Приймання**", "confirming": "📦 **Приймання — записати?**",
                "done": "✅ **Записано в Комору**", "cancelled": "✖️ **Приймання скасовано**"}
        tail = {"listening": "Називай, що прийшло. «Все» — записати.",
                "confirming": "«Так» — записати, «ні» — продовжити."}
        return "\n\n".join(x for x in (head.get(status, "📦 **Приймання**"),
                                        lines or "_(поки порожньо)_", tail.get(status, "")) if x)


def norm(text: str) -> str:
    return " ".join("".join(c if c.isalnum() or c.isspace() else " " for c in text.casefold()).split())


def lines_from(matches: list[dict[str, Any]]) -> list[Line]:
    out: list[Line] = []
    for m in matches:
        slots = m.get("slots") or {}
        item = str(slots.get("item") or "").strip()
        if m.get("intent") != ITEM or not item:
            continue
        try:
            qty = float(slots["qty"]) if slots.get("qty") is not None else None
        except (TypeError, ValueError):
            qty = None
        unit = slots.get("unit") if slots.get("unit") in komora.UNITS else None
        out.append(Line(item[:1].upper() + item[1:], qty, unit))
    return out


async def commit(hass: HomeAssistant, session: Session, context: Context) -> str:
    """Every line -> komora.receive (it creates unknown items). Returns what to say."""
    done: list[str] = []
    failed: list[str] = []
    for line in session.lines:
        data: dict[str, Any] = {"item": line.item}
        if line.qty is not None:
            data["qty"] = line.qty
        if line.unit:
            data["unit"] = line.unit
        try:
            res = await hass.services.async_call(komora.DOMAIN, "receive", data, blocking=True,
                                                 context=context, return_response=True)
            done.append(str((res or {}).get("name") or line.item))
        except HomeAssistantError as err:
            _LOGGER.warning("intake: %s: %s", line.item, err)
            failed.append(line.item)
    speech = f"Записала {len(done)} з {len(session.lines)}." if failed else \
        f"Записала в Комору: {len(done)} поз."
    if failed:
        speech += " Не вийшло: " + ", ".join(failed) + "."
    return speech
