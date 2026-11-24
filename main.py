"""Pepper greeter: Pepper greets each person who comes close with a hello and its own wave.

Pepper's own people perception (NAOqi's people, engagement zone and gaze extractors, on the robot)
finds the people around it. When someone comes into its first engagement zone, within 1.2 m, and
it hasn't greeted them yet this run, Pepper says a short hello with its hello gesture and turns its
eyes green while it speaks. Someone nearer than ``CLOSE_M`` gets the words alone, with no arm
gesture, so the arm never swings at a person standing that close. It waits at least
``COOLDOWN_S`` between two greetings. It never drives its base and never moves an arm by angle:
the gesture is NAOqi's own animation.

The app runs until it is stopped. Each sentence blocks until it is said, so it runs on a thread of
its own and ``loop()`` only checks on it: a Stop lands on any tick. Pepper's camera stays on the
robot; this computer's camera and microphone are never opened.
"""

from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Callable
from typing import Any

from monorobot.hal.rpc_protocol import StoppedByUser
from monorobot.sdk.app import App

log = logging.getLogger("pepper-greeter")

PEPPER = frozenset({"softbank_pepper"})
GREETINGS = (
    "Hello! Welcome.",
    "Hi there! Nice to see you.",
    "Hello! I'm Pepper. Nice to meet you.",
)
CLOSE_M = 0.8                # nearer than this, Pepper greets without moving its arms
LOOK_EVERY_S = 0.5           # how often it asks Pepper who is around
COOLDOWN_S = 10.0            # at least this long between two greetings
GREETED_MAX = 200            # people remembered as greeted; the oldest are forgotten past this
SHUTDOWN_JOIN_S = 30.0


def first_line(exc: BaseException) -> str:
    text = str(exc).strip()
    return text.splitlines()[0] if text else type(exc).__name__


class Mover:
    """Runs one blocking robot call at a time on a thread of its own, so ``loop()`` never waits for it."""

    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self.result: Any = None
        self.error: BaseException | None = None

    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, call: Callable[[], Any]) -> None:
        if self.busy:
            raise RuntimeError("one robot call at a time")
        self.result, self.error = None, None

        def run() -> None:
            try:
                self.result = call()
            except BaseException as exc:  # noqa: BLE001 - handed back to loop(), which raises it
                self.error = exc

        self._thread = threading.Thread(target=run, daemon=True, name="pepper-greeter-call")
        self._thread.start()

    def join(self, timeout_s: float) -> bool:
        """Wait for the call in flight; True when none is left running."""
        if self._thread is not None:
            self._thread.join(timeout_s)
        return not self.busy


def newcomer(people: Any, greeted: Any) -> dict[str, Any] | None:
    """The nearest person in zone 1 not greeted yet, or None. ``people`` as ``get_people()`` gives them."""
    for person in people or []:
        if not isinstance(person, dict):
            continue
        if person.get("in_zone1") and person.get("id") not in greeted:
            return person
    return None


class PepperGreeter(App):
    def setup(self) -> None:
        if self.config.robot.type not in PEPPER:
            raise RuntimeError("Pepper greeter runs on Pepper.")
        self.mover = Mover()
        self.greeted: list[Any] = []
        self.greetings = 0
        self.speaking = False
        self.last_greeting_tick: int | None = None
        self.look_every = max(1, round(LOOK_EVERY_S * self.rate_hz))
        self.cooldown_ticks = round(COOLDOWN_S * self.rate_hz)
        if not self.robot.watch_people(True):
            raise RuntimeError("Pepper's people perception didn't start, so it can't see who comes close.")
        self._eyes("blue")
        log.info("Watching for people.")

    def loop(self) -> None:
        if self.speaking:
            if self.mover.busy:
                return
            self.speaking = False
            self._eyes("blue")
            if self.mover.error is not None:
                raise self.mover.error
        if self.tick % self.look_every:
            return
        if self.last_greeting_tick is not None and self.tick - self.last_greeting_tick < self.cooldown_ticks:
            return
        person = newcomer(self.robot.get_people(), self.greeted)
        if person is None:
            return
        self._greet(person)

    def _greet(self, person: dict[str, Any]) -> None:
        words = GREETINGS[self.greetings % len(GREETINGS)]
        self.greeted.append(person.get("id"))
        del self.greeted[:-GREETED_MAX]
        self.greetings += 1
        self.last_greeting_tick = self.tick
        distance = person.get("distance_m")
        known = isinstance(distance, (int, float))
        # A distance Pepper didn't give counts as close: no gesture.
        gesture = known and distance >= CLOSE_M
        if known:
            log.info("Someone is %.1f m away: saying hello%s.", distance, "" if gesture else ", arms still")
        else:
            log.info("Someone came close: saying hello, arms still.")
        self._eyes("green")
        robot = self.robot

        def say() -> Any:
            if not gesture:
                return robot.say(words)
            try:
                return robot.say(words, gesture="hello")
            except StoppedByUser:
                raise
            except Exception as exc:  # noqa: BLE001 - a Pepper without animated speech still says hello
                log.warning("Pepper's hello gesture didn't play (%s), so it just says hello.", first_line(exc))
                return robot.say(words)

        self.mover.start(say)
        self.speaking = True

    def _eyes(self, color: str) -> None:
        """The eye colour is a nicety: a Pepper that can't change it still greets."""
        try:
            self.robot.set_eyes(color)
        except StoppedByUser:
            raise
        except Exception as exc:  # noqa: BLE001
            log.debug("Pepper's eyes didn't change (%s).", first_line(exc))

    def on_shutdown(self) -> None:
        mover = getattr(self, "mover", None)
        if mover is not None and not mover.join(SHUTDOWN_JOIN_S):
            log.warning("Pepper is still speaking.")
        if mover is not None:
            try:
                self.robot.watch_people(False)
            except StoppedByUser:
                pass
            log.info("Greeted %d %s.", self.greetings, "person" if self.greetings == 1 else "people")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.exit(PepperGreeter.from_config("robot.yaml").run())
