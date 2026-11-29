"""Run against a local Playoff Machine server with Playwright installed."""
from argparse import ArgumentParser
from copy import deepcopy
from datetime import datetime, timezone, timedelta
from pathlib import Path
from struct import unpack

from playwright.sync_api import expect, sync_playwright


def smoke(browser, site, artifacts=None):
    context = browser.new_context(
        viewport={"width": 360, "height": 800}, device_scale_factor=2, is_mobile=True,
        has_touch=True, accept_downloads=True,
    )
    context.add_init_script("""const RealWorker = Worker;
        window.workersStarted = 0;
        window.Worker = class extends RealWorker {
            constructor(...args) { super(...args); window.workersStarted++; }
        };
        window.allowFileShare = true;
        navigator.canShare = data => window.allowFileShare && data.files?.[0]?.type === 'image/png';
        navigator.share = data => { window.shared = data; return Promise.resolve(); };""")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    feed = None
    context.route("**/league.json", lambda route: route.fulfill(
        status=503 if feed is None else 200, json=feed or {}))
    page.goto(site)
    expect(page.locator(".display-number")).to_have_text("23.2%")
    expect(page.locator("#live")).to_contain_text("feed unavailable")
    assert page.evaluate("window.workersStarted") >= 1
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    expect(page.locator("#rooting > .root-grid > .root-card")).to_have_count(3)
    expect(page.locator("#qualification-body")).to_contain_text("one set of results that guarantees a spot")
    expect(page.locator("#cut-source")).to_contain_text("Week 11 baseline")
    expect(page.locator('[data-cut="live"]')).to_be_disabled()
    if artifacts:
        page.screenshot(path=artifacts / "playoffs-mobile.png")

    page.locator('.section-nav [data-jump="qualification"]').tap()
    expect(page.locator("#qualification h2")).to_be_focused()
    page.locator("#route-help summary").tap()
    expect(page.locator("#route-help li")).to_have_count(3)
    page.get_by_role("button", name="Try this path").tap()
    expect(page.locator("#qualification-body")).to_contain_text("Playoff spot secured")
    expect(page.locator("#qualification-body")).to_contain_text("Uses your matchup picks")
    page.locator("#reset").tap()
    expect(page.locator(".display-number")).to_have_text("23.2%")
    page.locator('[data-watch="week"]').tap()
    expect(page.locator("#rooting .root-card .row small")).to_have_text(["Week 12"] * 5)
    page.locator("#rooting .match-jump").first.tap()
    assert page.evaluate("document.activeElement.id.startsWith('game')")

    pick = page.locator("#game0 [data-p='0,0']")
    pick.tap()
    expect(pick).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#share")).to_be_enabled()
    page.locator("#share").tap()
    link = page.evaluate(r"window.shared.text.split('\n').at(-1)")
    restored = browser.new_page()
    restored.route("**/league.json", lambda route: route.fulfill(status=503, json={}))
    restored.goto(link)
    expect(restored.locator("#game0 [data-p='0,0']")).to_have_attribute("aria-pressed", "true")
    restored.close()

    page.locator("#shareGraphic").tap()
    expect(page.locator("#sendGraphic")).to_be_visible()
    page.locator("#sendGraphic").tap()
    assert page.evaluate("window.shared.files[0].type") == "image/png"
    page.get_by_role("button", name="Close", exact=True).tap()
    page.evaluate("window.allowFileShare = false")
    page.locator("#shareGraphic").tap()
    expect(page.locator("#downloadGraphic")).to_be_visible()
    expect(page.locator("#sendGraphic")).to_be_hidden()
    with page.expect_download() as event:
        page.locator("#downloadGraphic").tap()
    png = Path(event.value.path()).read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert unpack(">II", png[16:24]) == (1200, 675)
    if artifacts:
        (artifacts / "swad-playoff-outlook.png").write_bytes(png)
    page.get_by_role("button", name="Close", exact=True).tap()

    page.locator('[data-graphic="bubble"]').tap()
    expect(page.locator('[data-format="bubble"]')).to_have_attribute("aria-pressed", "true")
    for kind, name in [
        ("bubble", "bubble-race"), ("bracket", "projected-bracket"), ("rooting", "rooting-guide")
    ]:
        selector = page.locator(f'[data-format="{kind}"]')
        selector.tap()
        expect(selector).to_have_attribute("aria-pressed", "true")
        with page.expect_download() as event:
            page.locator("#downloadGraphic").tap()
        filename = f"swad-{name}.png"
        assert event.value.suggested_filename == filename
        graphic = Path(event.value.path()).read_bytes()
        assert graphic[:8] == b"\x89PNG\r\n\x1a\n"
        assert unpack(">II", graphic[16:24]) == (1200, 675)
        assert graphic != png
        if artifacts:
            (artifacts / filename).write_bytes(graphic)
    assert page.evaluate("graphicSnapshot.rootingWeek") == 12
    page.get_by_role("button", name="Close", exact=True).tap()

    page.locator("#game1 summary").tap()
    page.locator("#a1").fill("88.25")
    games = page.evaluate("""G.map(g => ({week:g.w, homeId:T[g.a].id, awayId:T[g.b].id,
                             final:false, scores:[null,null], projected:[null,null]}))""")
    now = datetime.now(timezone.utc)
    feed = dict(currentWeek=13, updatedAt=now.isoformat(), season=2026,
                leagueId=1358009922, games=deepcopy(games))
    feed["games"][0].update(final=True, scores=[99, 101])
    feed["games"][7].update(scores=[75, 125])
    page.evaluate("syncFeed()")
    expect(page.locator("#info0")).to_contain_text("ESPN final")
    expect(page.locator("#a1")).to_be_focused()
    expect(page.locator("#a1")).to_have_value("88.25")
    expect(page.locator('[data-cut="live"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#cut-content .is-selected")).to_contain_text("Last in · 5–7")
    expect(page.locator("#cut-content .is-selected")).to_contain_text("1398.72")
    expect(page.locator("#cut-source")).to_contain_text("1 in-progress matchup")
    page.locator('[data-cut="official"]').tap()
    expect(page.locator("#cut-content .is-selected")).to_contain_text("Below cut · 4–7")
    expect(page.locator("#cut-content .is-selected")).not_to_contain_text("1398.72")
    page.locator('[data-cut="live"]').tap()
    expect(page.locator("#cut-content .is-selected")).to_contain_text("Last in · 5–7")
    page.locator('#game7 [data-p="7,0"]').tap()
    expect(page.locator('#game7 [data-p="7,0"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#cut-content .is-selected")).to_contain_text("Last in · 5–7")
    if artifacts:
        page.locator("#playoff-cut").screenshot(path=artifacts / "cutline-live-360.png")

    previous = feed
    feed = dict(previous, updatedAt=(now + timedelta(seconds=1)).isoformat(), games=games)
    page.evaluate("syncFeed()")
    expect(pick).to_have_attribute("aria-pressed", "true")
    expect(pick).to_be_enabled()
    expect(page.locator('[data-cut="live"]')).to_be_disabled()
    feed = previous
    page.evaluate("syncFeed()")
    expect(pick).to_be_enabled()

    page.locator("#sim").tap()
    expect(page.locator("#modelnote")).to_contain_text("simulations", timeout=20000)
    assert not errors, errors
    context.close()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080/")
    parser.add_argument("--browser", choices=["chromium", "webkit"], default="chromium")
    parser.add_argument("--executable")
    parser.add_argument("--artifacts", type=Path)
    args = parser.parse_args()
    if args.artifacts:
        args.artifacts.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = getattr(p, args.browser).launch(executable_path=args.executable)
        smoke(browser, args.url, args.artifacts)
        browser.close()
    print(f"{args.browser} mobile smoke passed")
