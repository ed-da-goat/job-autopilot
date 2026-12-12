from __future__ import annotations

from jobhunt.apply_assist import bgpage


class _Session:
    def __init__(self, log, target_id=None, product="Chrome/130"):
        self.log, self.target_id, self.product = log, target_id, product

    def send(self, method, params=None):
        self.log.append((method, params))
        if method == "Browser.getVersion":
            return {"product": self.product}
        if method == "Target.createTarget":
            return {"targetId": "T-new"}
        if method == "Target.getTargetInfo":
            return {"targetInfo": {"targetId": self.target_id}}
        return {}

    def detach(self):
        pass


class _Page:
    def __init__(self, target_id):
        self.target_id = target_id


class _Browser:
    def __init__(self, log, product="Chrome/130", fail=False):
        self.log, self.product, self.fail = log, product, fail

    def new_browser_cdp_session(self):
        if self.fail:
            raise RuntimeError("no cdp")
        return _Session(self.log, product=self.product)


class _Context:
    def __init__(self, browser, log):
        self.browser = browser
        self.log = log
        self.pages = [_Page("T-old")]
        self.new_page_calls = 0

    def new_cdp_session(self, page):
        return _Session(self.log, target_id=page.target_id)

    def new_page(self):
        self.new_page_calls += 1
        page = _Page("T-plain")
        self.pages.append(page)
        return page


class _Log(list):
    """Records calls; once createTarget is sent, an unrelated tab and ours appear."""

    ctx = None

    def append(self, item):
        super().append(item)
        if item[0] == "Target.createTarget" and self.ctx is not None:
            self.ctx.pages.append(_Page("T-other"))
            self.ctx.pages.append(_Page("T-new"))


def test_cdp_headed_opens_a_background_target_and_matches_by_target_id():
    log = _Log()
    ctx = _Context(_Browser(log), log)
    log.ctx = ctx
    page = bgpage.open_background_page(ctx)

    assert page.target_id == "T-new"  # not the last page, not the unrelated one
    assert ctx.new_page_calls == 0
    create = [p for m, p in log if m == "Target.createTarget"]
    assert create == [{"url": "about:blank", "background": True}]


def test_headless_falls_back_to_new_page():
    log: list = []
    ctx = _Context(_Browser(log, product="HeadlessChrome/130"), log)
    page = bgpage.open_background_page(ctx)
    assert page.target_id == "T-plain" and ctx.new_page_calls == 1
    assert not any(m == "Target.createTarget" for m, _ in log)


def test_no_browser_or_cdp_error_falls_back_to_new_page():
    ctx = _Context(None, [])
    bgpage.open_background_page(ctx)
    assert ctx.new_page_calls == 1
    ctx2 = _Context(_Browser([], fail=True), [])
    bgpage.open_background_page(ctx2)
    assert ctx2.new_page_calls == 1


def test_target_that_never_appears_falls_back_and_closes_the_target(monkeypatch):
    monkeypatch.setattr(bgpage, "_WAIT_S", 0.0)
    log: list = []
    ctx = _Context(_Browser(log), log)
    bgpage.open_background_page(ctx)
    assert ctx.new_page_calls == 1
    assert ("Target.closeTarget", {"targetId": "T-new"}) in log
