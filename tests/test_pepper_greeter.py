"""Pepper greeter: who it greets and when, what it never does, a Stop, and the built package."""

from __future__ import annotations

import logging

import pytest
from conftest import SpecRobot, built_manifest, make_app, run_ticks

VERSION = "0.1.0"
RATE_HZ = 10
NEVER = {"move_base", "navigate_to", "move_joints", "move_to_pose", "gripper_open", "gripper_close",
         "capture_image", "track_face", "move_head"}


def person(pid: int, distance: float, zone1: bool) -> dict:
    return {"id": pid, "distance_m": distance, "yaw_rad": 0.0, "pitch_rad": 0.0, "looking": True, "in_zone1": zone1}


class Room:
    """``get_people()`` answers from a script: ``{from_call: people}``, the latest entry at or before each call."""

    def __init__(self, script: dict[int, list[dict]]) -> None:
        self.script = script
        self.asked = 0

    def __call__(self) -> list[dict]:
        at = max(k for k in self.script if k <= self.asked)
        self.asked += 1
        return self.script[at]


def run(main, room: Room, ticks: int):
    pepper = SpecRobot("softbank_pepper", answers={"get_people": room})
    app = make_app(main, pepper, "softbank_pepper")
    run_ticks(app, ticks, before_tick=lambda a: a.mover.join(5.0))
    return app, pepper


def said(pepper: SpecRobot) -> list[str]:
    return [args[0] for name, args, kwargs in pepper.calls if name == "say"]


def test_greets_someone_who_comes_close_once(main, caplog):
    caplog.set_level(logging.INFO, logger="pepper-greeter")
    room = Room({0: [], 4: [person(7, 2.5, False)], 8: [person(7, 1.0, True)]})
    app, pepper = run(main, room, 600)
    assert said(pepper) == [main.GREETINGS[0]]
    assert [c for c in pepper.calls if c[0] == "say"][0][2] == {"gesture": "hello"}
    assert app.greetings == 1
    app.on_shutdown()
    assert pepper.calls[-1] == ("watch_people", (False,), {})
    assert pepper.calls[0] == ("watch_people", (True,), {})
    lines = [r.getMessage() for r in caplog.records if r.name == "pepper-greeter"]
    assert lines == ["Watching for people.", "Someone is 1.0 m away: saying hello.", "Greeted 1 person."]


@pytest.mark.parametrize("distance", [0.5, 0.79])
def test_someone_very_close_gets_the_words_without_the_arm_gesture(main, distance, caplog):
    caplog.set_level(logging.INFO, logger="pepper-greeter")
    app, pepper = run(main, Room({0: [person(3, distance, True)]}), 100)
    says = [c for c in pepper.calls if c[0] == "say"]
    assert says == [("say", (main.GREETINGS[0],), {})]
    assert any("arms still" in r.getMessage() for r in caplog.records)


def test_someone_further_than_zone_one_is_left_alone(main):
    app, pepper = run(main, Room({0: [person(1, 1.5, False), person(2, 3.0, False)]}), 400)
    assert said(pepper) == []


def test_two_people_get_two_greetings_at_least_the_cooldown_apart(main):
    room = Room({0: [person(1, 0.9, True), person(2, 1.1, True)]})
    app, pepper = run(main, room, 600)
    assert said(pepper) == [main.GREETINGS[0], main.GREETINGS[1]]
    ticks = [i for i, (name, *_) in enumerate(pepper.calls) if name == "say"]
    assert len(ticks) == 2
    assert app.last_greeting_tick >= main.COOLDOWN_S * RATE_HZ


def test_never_drives_or_moves_an_arm_by_angle(main):
    room = Room({0: [person(1, 0.9, True)], 30: [person(2, 0.8, True)], 100: [person(3, 0.7, True)]})
    app, pepper = run(main, room, 1000)
    assert not NEVER & set(pepper.names())
    assert app.greetings == 3


def test_eyes_go_green_while_speaking_then_back_to_blue(main):
    app, pepper = run(main, Room({0: [person(1, 0.9, True)]}), 100)
    eyes = [args[0] for name, args, _ in pepper.calls if name == "set_eyes"]
    assert eyes == ["blue", "green", "blue"]


def test_does_not_ask_who_is_there_while_speaking(main):
    """With its driver in its own process, a read waits behind a sentence: none is sent while Pepper speaks."""
    import threading

    gate = threading.Event()
    room = Room({0: [person(1, 0.9, True)]})
    pepper = SpecRobot("softbank_pepper", answers={"get_people": room, "say": lambda *a, **k: gate.wait(5.0)})
    app = make_app(main, pepper, "softbank_pepper")
    app.setup()
    for _ in range(50):
        app.loop()
        app.tick += 1
    assert room.asked == 1 and app.mover.busy
    gate.set()
    app.mover.join(5.0)


def test_a_pepper_whose_perception_does_not_start_is_refused(main):
    pepper = SpecRobot("softbank_pepper", answers={"watch_people": False})
    app = make_app(main, pepper, "softbank_pepper")
    with pytest.raises(RuntimeError, match="people perception didn't start"):
        app.setup()


def test_without_animated_speech_it_just_says_hello(main):
    def say(text, gesture=None):
        if gesture:
            raise RuntimeError("Pepper has no ALAnimatedSpeech service, so this can't be done on this robot")
        return True

    pepper = SpecRobot("softbank_pepper", answers={"get_people": Room({0: [person(1, 0.9, True)]}), "say": say})
    app = make_app(main, pepper, "softbank_pepper")
    run_ticks(app, 50, before_tick=lambda a: a.mover.join(5.0))
    assert [c for c in pepper.calls if c[0] == "say"][-1] == ("say", (main.GREETINGS[0],), {})


def test_a_stop_while_speaking_reaches_the_sdk(main):
    from monorobot.hal.rpc_protocol import StoppedByUser

    pepper = SpecRobot("softbank_pepper", answers={"get_people": Room({0: [person(1, 0.9, True)]})},
                      raises={"say": StoppedByUser("not run: stopped by the user")})
    app = make_app(main, pepper, "softbank_pepper")
    with pytest.raises(StoppedByUser):
        run_ticks(app, 50, before_tick=lambda a: a.mover.join(5.0))


def test_runs_only_on_pepper(main):
    app = make_app(main, SpecRobot("aldebaran_nao6"), "aldebaran_nao6")
    with pytest.raises(RuntimeError, match="runs on Pepper"):
        app.setup()
    app.on_shutdown()


def test_the_greeted_list_stays_small(main):
    app = make_app(main, SpecRobot("softbank_pepper"), "softbank_pepper")
    app.setup()
    app.speaking = False
    for pid in range(main.GREETED_MAX + 50):
        app.mover.join(5.0)
        app._greet(person(pid, 1.0, True))
        app.mover.join(5.0)
    assert len(app.greeted) == main.GREETED_MAX


def test_built_manifest(tmp_path):
    manifest, names = built_manifest(tmp_path)
    assert manifest["name"] == "pepper-greeter"
    assert manifest["version"] == VERSION
    assert manifest["author"] == {"handle": "grand-wizard-create"}
    assert manifest["compat"]["robots"] == ["softbank_pepper"]
    assert manifest["devices"] == {"required": [], "optional": []}
    assert manifest["permissions"]["network"] is False
    assert sorted(names) == [".gitignore", "LICENSE", "NOTICE", "README.md", "main.py", "manifest.json",
                             "pyproject.toml", "robot.yaml"]
