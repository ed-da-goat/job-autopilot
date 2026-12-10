"""Same-name checkboxes: each box gets a selector that finds exactly that box.

The old selector, `[name=x]:nth-of-type(n)`, counted siblings inside each box's own
wrapper, so boxes in separate wrappers (Lever's language list) matched nothing and the
fill reported "did not stick". Local HTML only; nothing is submitted."""

from __future__ import annotations

import pytest

from jobhunt.apply_assist import fill, submit_guard
from jobhunt.apply_assist.solve import Resolution
from tests import test_fill_browser as _fixtures

page = _fixtures.page
browser = _fixtures.browser
fast_waits = _fixtures.fast_waits

SEPARATE = """
<form onsubmit="return false">
  <ul><li><label><input type="checkbox" name="languages" value="eng"> English (ENG)</label></li>
  <li><label><input type="checkbox" name="languages" value="spa"> Spanish (SPA)</label></li>
  <li><label><input type="checkbox" name="languages" value="fra"> French (FRA)</label></li></ul>
</form>"""

ONE_WRAPPER = """
<form onsubmit="return false"><div>
  <label><input type="checkbox" name="languages" value="eng"> English (ENG)</label>
  <label><input type="checkbox" name="languages" value="spa"> Spanish (SPA)</label>
  <label><input type="checkbox" name="languages" value="fra"> French (FRA)</label>
</div></form>"""


def _checked(page) -> list[str]:
    return page.evaluate(
        "() => Array.from(document.querySelectorAll('input[name=languages]'))"
        ".filter((b) => b.checked).map((b) => b.value)"
    )


@pytest.mark.parametrize("html", [SEPARATE, ONE_WRAPPER], ids=["separate", "one-wrapper"])
def test_the_right_box_of_a_same_name_group_is_ticked_and_no_other(page, fast_waits, html):
    page.set_content(html)
    submit_guard.install(page)
    specs = [s for s in fill.scan_fields(page, autoapply=True) if s.kind == "checkbox"]
    assert len(specs) == 3
    assert len({s.selector for s in specs}) == 3
    for spec in specs:
        assert page.locator(spec.selector).count() == 1
    spanish = next(s for s in specs if "Spanish" in s.label)
    [outcome] = fill.apply_resolutions(
        page, [Resolution(field=spanish, semantic_key="x", action="check", value=None)],
        autoapply=True,
    )
    assert outcome.error == ""
    assert outcome.committed is True
    assert _checked(page) == ["spa"]
