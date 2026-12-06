"""Delivery control's one activity (workflows/delivery.py): engine/delivery.py's turn, with the engine's client to
start rollouts. Settings are read each turn: a repo added or a policy merged applies from the next minute."""

from __future__ import annotations

from collections.abc import Callable

from temporalio import activity
from temporalio.client import Client

from engine import delivery
from engine import settings as settings_mod
from engine.models import DeliveryResult
from engine.readings import Readings
from engine.settings import EngineSettings


class DeliveryActivities:
    def __init__(self, client: Client, load: Callable[[], EngineSettings] = settings_mod.load) -> None:
        self.client, self.load = client, load
        self.readings = Readings(background=False)  # kept between turns: each read refreshed by its own reader

    @activity.defn(name="delivery_control")
    async def control(self) -> DeliveryResult:
        said = await delivery.deliver(self.client, self.load(), self.readings)
        for line in said:
            activity.logger.info(f"delivery: {line}")
        return DeliveryResult(said=said)
