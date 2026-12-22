"""The contract of the design system's form and detail parts (sfactory/ui/form.py, sfactory/ui/detail.py): what each
writes, that a state always comes with its shape and word, and that every class they write is styled by a sheet."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(ROOT / "plugins" / "factory"))

from sfactory import status  # noqa: E402
from sfactory.ui import detail, form, html as ui  # noqa: E402

CLASS = re.compile(r'class="([^"]+)"')


def declared(css: str, selector: str) -> str:
    """The declarations of every rule with exactly this selector."""
    found = re.findall(r"(?:^|[}\n{])" + re.escape(selector) + r"\{([^}]*)\}", css)
    if not found:
        raise AssertionError(f"no rule for {selector}")
    return ";".join(found)


def unstyled(html: str, sheets: str) -> set[str]:
    """The classes `html` writes that no rule of `sheets` names."""
    return {name for classes in CLASS.findall(html) for name in classes.split()
            if not re.search(rf"\.{re.escape(name)}(?![\w-])", sheets)}


class CalloutTest(unittest.TestCase):
    def test_a_callout_shows_its_states_shape_and_the_given_word(self):
        for key in ("failed", "waiting", "unknown"):
            out = detail.callout(key, "<b>why</b>", "Why it ended")
            self.assertIn(f'data-state="{key}"', out)
            self.assertIn(status.STATUSES[key].icon, out)
            self.assertIn("<span>Why it ended</span>", out)
            self.assertIn(f"tone-{status.STATUSES[key].tone}", out)
            self.assertIn("<b>why</b>", out)  # the body is HTML as given

    def test_an_unknown_state_is_a_build_time_mistake(self):
        with self.assertRaises(ValueError):
            detail.callout("nope", "x", "y")

    def test_the_result_of_an_action_is_announced(self):
        self.assertIn('role="status"', detail.callout("done", "Started", "Started", live=True))
        self.assertIn('role="note"', detail.callout("done", "Saved", "Saved"))


class MeterTest(unittest.TestCase):
    def test_no_whole_draws_no_bar_and_says_the_label(self):
        out = detail.meter(3, 0, "No limit set")
        self.assertNotIn('class="meter"', out)
        self.assertIn("No limit set", out)

    def test_a_share_reads_in_steps_of_five_and_in_words(self):
        quarter = detail.meter(1, 4, "$1 of $4")
        self.assertIn('aria-valuenow="25"', quarter)
        self.assertIn("data-pct=\"25\"", quarter)
        third = detail.meter(1, 3, "$1 of $3")
        self.assertIn('aria-valuenow="33"', third)
        self.assertIn('data-pct="35"', third)  # 0.333 × 20 = 6.67, rounds to 7 steps of five
        over = detail.meter(5, 4, "$5 of $4", "over")
        self.assertIn('aria-valuenow="100"', over)
        self.assertIn("Over limit", over)
        self.assertIn('data-state="over"', over)
        self.assertNotIn("style=", over)

    def test_each_budget_state_has_its_mark_and_an_unknown_one_raises(self):
        for state in detail.BUDGET_STATES:
            out = detail.meter(1, 2, "x", state)
            self.assertIn(f'data-state="{state}"', out)
            self.assertIn(status.STATUSES[state].word, out)
        self.assertIn("Near the cap", detail.meter(1, 2, "x", "near", "Near the cap"))
        with self.assertRaises(ValueError):
            detail.meter(1, 2, "x", "done")


class TimelineTest(unittest.TestCase):
    def test_a_job_that_waited_and_ran_draws_both_and_says_so(self):
        out = detail.timeline([detail.Bar("build", 0.0, 0.2, 0.6, "4 min", "3 min")])
        self.assertIn("seg wait", out)
        self.assertIn("seg run", out)
        self.assertEqual(out.count("waited 3 min, took 4 min"), 2)  # its figure and the track's name
        self.assertIn('aria-label="waited 3 min, took 4 min"', out)
        self.assertNotIn("style=", out)

    def test_a_job_at_the_very_end_still_shows(self):
        out = detail.timeline([detail.Bar("deploy", 1.0, 1.0, 1.0, "1 s")])
        self.assertIn("at-95 span-5", out)
        self.assertNotIn("seg wait", out)
        self.assertIn(".at-95{left:95%}", detail.DETAIL_CSS)
        self.assertIn(".span-5{width:5%}", detail.DETAIL_CSS)

    def test_a_plain_list_keeps_its_items_html(self):
        self.assertEqual(detail.plain_list(["<b>a</b>", "c"]), '<ul class="plain"><li><b>a</b></li><li>c</li></ul>')


class DetailClassesTest(unittest.TestCase):
    def test_every_class_detail_writes_is_styled(self):
        sheets = detail.DETAIL_CSS + ui.CSS + status.MARK_CSS
        written = (detail.callout("waiting", "b", "t") + detail.info("x") + detail.codeblock("x", small=True, tall=True)
                   + detail.tags(["a"]) + detail.kept_page("/k", "Report") + detail.artifact("a", "/a")
                   + detail.plain_list(["x"]) + detail.meter(1, 2, "x", "near")
                   + detail.timeline([detail.Bar("b", 0.0, 0.1, 0.5, "1 min", "1 min")]))
        self.assertEqual(unstyled(re.sub(r"tone-\w+", "", written), sheets), set())

    def test_text_is_escaped(self):
        self.assertIn("&lt;x&gt;", detail.codeblock("<x>"))
        self.assertIn("<code>&lt;t&gt;</code>", detail.tags(["<t>"]))
        self.assertIn('href="/a?b=1&amp;c=2"', detail.artifact("a", "/a?b=1&c=2"))

    def test_a_kept_page_runs_nothing_unless_told_and_opens_whole_in_a_new_tab(self):
        self.assertIn('sandbox=""', detail.kept_page("/k", "Report"))
        told = detail.kept_page("/k", "Report", "allow-popups", "Open the page full size")
        self.assertIn('sandbox="allow-popups"', told)
        self.assertIn('target="_blank" rel="noopener">Open the page full size</a>', told)


class FieldTest(unittest.TestCase):
    def test_a_label_is_tied_to_its_control(self):
        out = form.field("Model <x>", '<select id="f-model"></select>', help="Which model", for_id="f-model")
        self.assertIn('<label for="f-model">Model &lt;x&gt;</label>', out)
        self.assertIn('<span class="help">Which model</span>', out)
        self.assertIn('<div class="setting">', out)
        self.assertIn('<div class="setting wide"><div>Boxes</div>', form.field("Boxes", "<i></i>", wide=True))

    def test_a_post_form_carries_its_token(self):
        out = form.form_grid([form.field("A", "<i></i>")], "/confirm?x=1&y=2", '<input type="hidden" name="t" value="1">',
                             form.sticky_actions("<button>Save</button>"))
        self.assertIn('<form class="settings-form" method="post" action="/confirm?x=1&amp;y=2">', out)
        self.assertIn('<input type="hidden" name="t" value="1"><div class="settings">', out)
        self.assertIn('<div class="sticky-actions"><button>Save</button></div>', out)
        self.assertTrue(form.form_grid(["<i></i>"]).startswith('<div class="settings">'))


class ChoiceAndChecksTest(unittest.TestCase):
    CHOICES = [form.Choice("design", "Design", "Designs a task."), form.Choice("build", "Build", "Builds it.")]

    def test_radios_share_a_name_and_only_the_picked_is_checked(self):
        out = form.choice_grid("block", "Steps", self.CHOICES, picked="build")
        self.assertEqual(out.count('name="block"'), 2)
        self.assertEqual(out.count(" checked"), 1)
        self.assertIn('value="build" checked', out)
        self.assertNotIn("data-filter", out)

    def test_find_adds_the_filter_box_and_hidden_choices_stay_hidden(self):
        out = form.choice_grid("block", "Steps", self.CHOICES, find="Find a step")
        self.assertIn('data-filter="label.choice"', out)
        self.assertIn('aria-label="Find a step"', out)
        self.assertIn("label.choice[hidden]{display:none}", form.FORM_CSS)

    def test_checks_and_inline_controls_are_tap_high(self):
        out = form.checks("tick", "What to keep", [("a", "A <1>", True), ("b", "B", False)])
        self.assertEqual(out.count('<label class="check">'), 2)
        self.assertEqual(out.count(" checked"), 1)
        self.assertIn("A &lt;1&gt;", out)
        each = form.checks("", "Tick each", [("box-0", "Tests", False), ("box-1", "Notes", False)], named=True)
        self.assertIn('<input type="checkbox" name="box-0">Tests', each)  # each box its own field: all must be ticked
        self.assertNotIn("value=", each)
        self.assertIn("min-height:var(--tap)", declared(form.FORM_CSS, "label.check"))
        self.assertIn("width:20px;height:20px", declared(form.FORM_CSS, "label.check input"))
        self.assertIn("min-height:var(--tap)", declared(form.FORM_CSS, "form.inline select,form.inline button"))

    def test_a_submit_shows_its_busy_state(self):
        self.assertIn('button[aria-busy="true"]::before', form.FORM_CSS)
        self.assertIn("prefers-reduced-motion", form.FORM_CSS)

    def test_what_a_finger_taps_is_tap_high(self):
        self.assertIn("min-height:var(--tap)", declared(form.FORM_CSS, "label.choice"))
        self.assertIn("min-height:var(--tap)", declared(form.FORM_CSS, "a.add"))
        self.assertIn("min-height:var(--tap)", declared(detail.DETAIL_CSS, ".full-page a"))
        self.assertIn("min-height:var(--control)", declared(detail.DETAIL_CSS, "details.info>summary"))

    def test_every_class_form_writes_is_styled(self):
        sheets = form.FORM_CSS + detail.DETAIL_CSS + ui.CSS
        written = (form.form_grid([form.field("A", "<i></i>", help="h", wide=True)], "/a", "", form.sticky_actions())
                   + form.choice_grid("g", "L", self.CHOICES, "design", "Find") + form.checks("c", "L", [("a", "A", True)])
                   + form.inline_form("/a", "", "<select></select>") + form.add_link("/a", "Add a step")
                   + form.danger_zone("<button>Remove</button>")
                   + form.pending_changes("<strong>2 changes</strong>", ["<li>a</li>"], "<button>Review</button>"))
        self.assertEqual(unstyled(written, sheets), set())

    def test_a_changed_step_in_a_draft_reads_as_the_draft_says(self):
        out = ui.pill("draft", "changed")
        self.assertIn('data-state="draft"', out)
        self.assertIn(status.STATUSES["draft"].icon, out)
        self.assertIn("<span>changed</span>", out)
        self.assertNotIn("Unknown", out)
        self.assertEqual(status.STATUSES["draft"].tone, status.NEUTRAL)


if __name__ == "__main__":
    unittest.main()
