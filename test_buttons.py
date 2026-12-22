"""What each button does on each screen, and which keys macOS keeps. No speaker, Mac keys or browser involved."""
import json
import threading
import time
import unittest
from unittest import mock

import buttons
import desk

NOW = 1_800_000_000.0
IDLE = {"state": "idle"}


def chat(name, where="DESKTOP", since=NOW - 60, **more):
    return dict({"id": name, "title": name.upper(), "where": where, "since": since}, **more)


def busy(*chats):
    return dict(chats[0], state="busy", **({"threads": list(chats), "more": len(chats) - 1} if len(chats) > 1 else {}))


def asking(card):
    return dict(card, state="waiting", ask="QUESTION")


class Screen:
    """The watcher's own order of work: view, plan, dress, with presses acting on what was last drawn."""

    def __init__(self, eve=IDLE, friday=IDLE, notice=None):
        self.states, self.notice, self.remote, self.now, self.spec = {"eve": eve, "friday": friday}, notice, buttons.Remote(), NOW, None
        self.draw()

    def draw(self, turn=0):
        visible, place = self.remote.view(self.states, self.now)
        with mock.patch.object(desk, "sky_now", return_value={}), mock.patch.object(desk, "occasion_today", return_value=None):
            self.spec = desk.plan(visible, self.notice, self.now, turn if place is None else place)
        self.remote.dress(self.spec, self.now)
        return [self.spec["scene"]] + [self.spec[a]["chat"] for a in buttons.SEATS if self.spec.get(a)]

    def press(self, key):
        return self.remote.press(key, self.states, self.notice, self.spec, self.now)

    def push(self, key):
        self.press(key)
        return self.draw()

    def claims(self, playing=False):
        return "".join(sorted(k[0] for k in self.remote.claims(self.states, self.notice, playing)))  # n(ext) p(lay) p(rev)


class ClaimTests(unittest.TestCase):
    def test_the_agreed_table(self):
        one, two = busy(chat("a")), busy(chat("a"), chat("b"))
        done = dict(chat("a"), state="done")
        for screen, quiet, playing in ((Screen(notice={"title": "Doorbell"}), "npp", "npp"),
                                       (Screen(asking(chat("a"))), "p", "p"),
                                       (Screen(asking(chat("a")), asking(chat("f"))), "npp", "p"),
                                       (Screen(one), "p", ""), (Screen(two), "npp", ""),
                                       (Screen(one, busy(chat("f"))), "npp", ""),
                                       (Screen(done), "npp", ""), (Screen(), "np", ""),
                                       (Screen({"state": "unknown"}), "", "")):
            with self.subTest(scene=screen.spec["scene"]):
                self.assertEqual((screen.claims(), screen.claims(True)), (quiet, playing))


class PressTests(unittest.TestCase):
    def test_play_opens_the_chat_on_screen(self):
        with mock.patch.object(buttons, "CONNECTIONS") as path:
            path.read_text.return_value = json.dumps({"primary": "nas"})
            self.assertEqual(Screen(busy(chat("a"))).press("play"), "hermes://open/a?connection=nas&profile=default")
            self.assertEqual(Screen(busy(chat("a")), asking(chat("f"))).press("play"),
                             "hermes://open/f?connection=nas&profile=friday")
            path.read_text.side_effect = OSError
            self.assertEqual(Screen(busy(chat("a"))).press("play"), "hermes://open/a?profile=default")
        self.assertEqual(Screen(friday=busy(chat("t", "CODEX"), chat("u", "CODEX"))).press("play"), "codex://threads/t")
        self.assertEqual(Screen(dict(chat("a"), state="done")).press("play")[:15], "hermes://open/a")
        self.assertIsNone(Screen().press("play"))
        self.assertIsNone(Screen(busy({"title": "No id"})).press("play"))

    def test_two_questions_open_the_newer_unless_one_is_picked(self):
        screen = Screen(asking(chat("a", since=NOW - 90)), asking(chat("f", since=NOW - 10)))
        self.assertIn("/f?", screen.press("play"))
        self.assertEqual(screen.push("next"), ["eve-wait", "a"])
        self.assertIn("/a?", screen.press("play"))

    def test_a_notice_is_dismissed_by_any_key(self):
        for key in buttons.USAGE:
            self.assertEqual(Screen(asking(chat("a")), notice={"title": "Package"}).press(key), "clear")

    def test_the_joystick_leans_towards_a_side_then_goes_round(self):
        screen = Screen(busy(chat("a"), chat("b")), busy(chat("f")))
        self.assertEqual(screen.draw(), ["both", "f", "a"])
        self.assertEqual(screen.push("prev"), ["friday", "f"])
        self.assertEqual([screen.push("next")[1] for _ in range(3)], ["a", "b", "f"])
        self.assertEqual(screen.push("prev"), ["eve", "b"])
        self.assertEqual(screen.spec["eve"]["where"], "DESKTOP 2/2")

    def test_one_agent_steps_on_from_the_chat_on_screen(self):
        screen = Screen(busy(chat("a"), chat("b"), chat("c")))
        self.assertEqual(screen.draw(turn=1), ["eve", "b"])
        self.assertEqual(screen.push("next"), ["eve", "c"])
        self.assertEqual(screen.draw(turn=9), ["eve", "c"])     # the rotation waits

    def test_the_room_comes_back(self):
        for change in ("time", "question", "finished"):
            screen = Screen(busy(chat("a")), busy(chat("f")))
            self.assertEqual(screen.push("next"), ["eve", "a"])
            if change == "time":
                screen.now += buttons.FOCUS
            elif change == "question":
                screen.states["friday"] = asking(chat("f"))
            else:
                screen.states["eve"] = busy(chat("z"))
            with self.subTest(change):
                self.assertEqual(screen.draw()[0], "both")

    def test_a_finished_turn_is_waved_away_once(self):
        screen = Screen(dict(chat("a"), state="done"))
        self.assertEqual(screen.push("next"), ["idle"])
        self.assertEqual(screen.claims(), "np")
        screen.states["eve"] = dict(chat("a", since=NOW), state="done")
        self.assertEqual(screen.draw(), ["eve-done", "a"])

    def test_breaks_step_from_the_one_showing_and_lapse(self):
        screen = Screen()
        self.assertNotIn("pick", screen.spec)
        screen.push("next"), screen.push("next"), screen.push("prev")
        self.assertEqual(screen.spec["pick"], [NOW, 1])
        screen.now += buttons.CHOSEN
        screen.draw()
        self.assertNotIn("pick", screen.spec)
        screen.push("prev")
        self.assertEqual(screen.spec["pick"], [screen.now, -1])


class ButtonTests(unittest.TestCase):
    def setUp(self):
        self.wake = threading.Event()
        helper = mock.patch.object(buttons.subprocess, "Popen", return_value=mock.Mock(stdout=[]))
        run = mock.patch.object(buttons.subprocess, "run")
        helper.start(), self.addCleanup(helper.stop)
        self.run, _ = run.start(), self.addCleanup(run.stop)
        with mock.patch("sys.stderr"):
            self.buttons = buttons.Buttons(self.wake)
            time.sleep(.05)

    def mapping(self):
        return json.loads(self.run.call_args.args[0][-1])["UserKeyMapping"]

    def test_only_claimed_keys_reach_us_and_the_mapping_is_set_once(self):
        self.buttons.heard("play")
        self.buttons.claim({"play"})
        self.buttons.claim({"play"})
        self.assertEqual(self.run.call_count, 1)
        self.assertEqual([m["HIDKeyboardModifierMappingSrc"] for m in self.mapping()], [0xC000000CD])
        self.buttons.heard("play"), self.buttons.heard("next")
        self.assertEqual((self.buttons.take(), self.buttons.take(), self.wake.is_set()), (["play"], [], True))

    def test_a_replug_is_mapped_again_and_closing_gives_the_keys_back(self):
        self.buttons.claim({"next"})
        self.buttons.heard("attached")
        self.buttons.claim({"next"})
        self.assertEqual(self.run.call_count, 2)
        self.buttons.close()
        self.assertEqual(self.mapping(), [])

    def test_sound(self):
        self.buttons.heard("audio 1")
        self.assertTrue(self.buttons.playing)


class WatcherTests(unittest.TestCase):
    def test_a_press_is_drawn_at_once(self):
        """Within the 30 s that a scene normally stays put, a push still changes the picture."""
        states = {"eve": busy(chat("a"), chat("b")), "friday": IDLE}
        drawn, notices = [], desk.Notices()
        control = mock.Mock(playing=False)
        control.take.side_effect = lambda: ["next"] if len(drawn) == 1 else []

        def updates():
            while True:
                yield states

        def update(spec, now, send):
            drawn.append(spec["eve"]["chat"])
            notices.wake.set()
            return "MiniToo acknowledged scene.gif: 1 frames, 1 blocks"
        with mock.patch.multiple(desk, update_scene=update, display=mock.Mock(), helper_available=lambda: True,
                                 write_chime=mock.Mock(), sky_now=lambda now=None: {}, occasion_today=lambda now=None: None,
                                 resident_settings=lambda address: (None, {})):
            desk.show_updates(updates(), time.monotonic() + 1, "send", None, notices, control)
        self.assertEqual(drawn, ["a", "b"])
        control.claim.assert_called_with({"play", "prev", "next"})
        control.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
