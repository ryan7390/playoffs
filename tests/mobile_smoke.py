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
        navigator.share = data => { window.shared = data; return Promise.resolve(); };
        window.canvasText = [];
        window.canvasSizes = [];
        const realFillText = CanvasRenderingContext2D.prototype.fillText;
        CanvasRenderingContext2D.prototype.fillText = function(text, ...rest) {
            window.canvasText.push(String(text));
            window.canvasSizes.push(Number(/([0-9.]+)px/.exec(this.font)[1]));
            return realFillText.call(this, text, ...rest);
        };""")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    feed = None
    feed_requests = []

    def serve_feed(route):
        feed_requests.append(route.request.url)
        route.fulfill(status=503 if feed is None else 200, json=feed or {})
    context.route("**/league.json", serve_feed)
    vendor_requests = []
    page.on("request", lambda request: vendor_requests.append(request.url) if "/vendor/" in request.url else None)
    page.goto(site)
    expect(page.locator(".display-number")).to_have_text("23.2%")
    expect(page.locator("#live")).to_contain_text("feed unavailable")
    expect(page.locator("#syncstamp")).to_have_text("ESPN offline")
    expect(page.locator("#syncstamp")).to_have_attribute("data-state", "offline")
    assert page.evaluate("document.getElementById('info3').textContent") == ""
    assert page.evaluate("window.workersStarted") >= 1
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    assert page.evaluate("""async () =>
        (await document.fonts.load('900 80px "SWAD Display"')).some(font => font.status === 'loaded')""")
    nav = page.locator(".section-nav")
    expect(nav).to_have_css("position", "fixed")
    assert abs(nav.bounding_box()["y"] + nav.bounding_box()["height"] - 800) < 1
    expect(page.locator("#next-game")).to_be_in_viewport()
    expect(page.locator("#score-source")).to_contain_text("Week 11 baseline")
    expect(page.locator("#score-team")).to_have_text("Team I")
    expect(page.locator("#team option:checked")).to_have_text("Team I")
    expect(page.locator("#next-game .next-lean")).to_have_text("Team I vs. Moore Bears")
    expect(page.locator("#next-game .next-out small")).to_have_text(["Win", "Loss"])
    expect(page.locator("#next-game .next-out b")).to_have_text(["41.9%", "4.4%"])
    expect(page.locator("#score-now")).to_have_text("#8 · 4–7")
    page.locator("#team").select_option("6")
    expect(page.locator("#score-team")).to_have_text("Team Jim")
    page.locator("#team").select_option("7")
    expect(page.locator("#score-team")).to_have_text("Team I")
    expect(page.locator(".display-number")).to_have_text("23.2%")
    expect(page.locator("#score-detail")).to_have_text("7,600 of 32,768 equally weighted outcomes")
    expect(page.locator("#tag3")).to_have_text("Biggest swing · Week 12")
    expect(page.locator("#odds3-0")).to_have_text("41.9%")
    expect(page.locator("#odds3-1")).to_have_text("4.4%")
    expect(page.locator("#odds3-0")).to_have_class("pick-odds is-good")
    expect(page.locator("#games-help")).to_contain_text("Team I's playoff share")
    assert page.evaluate("document.querySelector('#week12 .game').id") == "game3"
    expect(page.locator("#qualification-body")).to_contain_text("one set of results that guarantees a spot")
    expect(page.locator("#qualification-body .week-lines")).to_contain_text("This week · Week 12")
    expect(page.locator("#qualification-body .week-lines")).to_contain_text("No Week 12 result settles Team I’s spot")
    expect(page.locator("#cut-source")).to_contain_text("Week 11 baseline")
    expect(page.locator("#cut-source")).to_contain_text("Live scores unavailable")
    expect(page.locator('[data-cut="live"]')).to_be_disabled()
    if artifacts:
        page.screenshot(path=artifacts / "playoffs-mobile.png")

    # Outcome galaxy: nothing computed or downloaded until it nears the screen, then its star
    # counts match the exact model and a game chip splits the stars into its two winners.
    assert page.evaluate("galaxy.seen") is False
    assert not any("vendor/three" in url for url in vendor_requests)
    page.locator("#galaxy").scroll_into_view_if_needed()
    expect(page.locator("#galaxy-lede")).to_contain_text("23.2% of 32,768 outcomes put Team I in")
    assert page.evaluate("JSON.stringify(galaxyTally(7)) === JSON.stringify([result.play[7], result.playMax[7], result.count])")
    expect(page.locator("#galaxy-facts li")).to_have_count(8)
    page.locator("[data-galaxy-split]").first.tap()
    expect(page.locator("[data-galaxy-split]").first).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#galaxy-facts li")).to_have_count(2)
    expect(page.locator("#galaxy-facts")).to_contain_text("41.9%")
    page.locator("[data-galaxy-split]").first.tap()
    expect(page.locator("#galaxy-facts li")).to_have_count(8)
    page.wait_for_function("galaxy.loading")
    page.evaluate("galaxy.loading")
    assert any("vendor/three-0.160.0" in url for url in vendor_requests)
    assert page.evaluate("document.documentElement.scrollWidth") <= 360

    cut_nav = nav.get_by_role("button", name="Cut line")
    cut_nav.tap()
    expect(cut_nav).to_have_attribute("aria-current", "location")
    expect(page.locator("#playoff-cut h2")).to_be_focused()
    outlook_nav = nav.get_by_role("button", name="Outlook")
    outlook_nav.tap()
    expect(outlook_nav).to_have_attribute("aria-current", "location")
    expect(page.locator("#score-team")).to_be_focused()
    page.locator("#route-help summary").tap()
    expect(page.locator("#route-help li")).to_have_count(3)
    before_path = page.evaluate("S.p")
    page.get_by_role("button", name="Try this path").tap()
    expect(page.locator("#qualification-body")).to_contain_text("Playoff spot secured")
    expect(page.locator("#qualification-body")).to_contain_text("Uses your matchup picks")
    undo = page.get_by_role("button", name="Undo", exact=True)
    expect(undo).to_be_focused()
    expect(page.locator("#score-source")).to_contain_text("Your picks")
    expect(page.locator("#score-change")).to_contain_text("+76.8 pp")
    expect(page.locator("#path-message")).to_have_text("Path applied · 6 matchup picks · 23.2% → 100.0%")
    expect(page.locator("#scenario-text")).to_have_text("Your picks are on · 6 games")
    expect(page.locator("#scenario-bar")).to_be_in_viewport()
    undo.tap()
    expect(page.locator("#path-message")).to_contain_text("previous picks restored")
    expect(page.locator(".display-number")).to_have_text("23.2%")
    expect(page.locator("#score-change")).to_contain_text("−76.8 pp")
    assert page.evaluate("S.p") == before_path
    expect(page.locator("#scenario-bar")).to_be_hidden()

    # Undo stays available after an unrelated pick and reverts only the path's games.
    page.get_by_role("button", name="Try this path").tap()
    expect(page.locator("#qualification-body")).to_contain_text("Playoff spot secured")
    path_games = page.evaluate("pathUndo.map(([i]) => i)")
    other = next(i for i in range(15) if i not in path_games)
    other_pick = page.locator(f"#game{other} [data-p='{other},0']")
    other_pick.tap()
    expect(page.locator("#path-message")).to_have_text("Path applied · 6 matchup picks")
    expect(undo).to_be_visible()
    undo.tap()
    expect(page.locator("#path-message")).to_contain_text("previous picks restored")
    after_undo = page.evaluate("S.p")
    assert after_undo[other] == 0
    assert [v for i, v in enumerate(after_undo) if i != other] == [v for i, v in enumerate(before_path) if i != other]
    other_pick.tap()
    assert page.evaluate("S.p") == before_path
    expect(page.locator("#scenario-bar")).to_be_hidden()
    expect(page.locator("#share")).to_be_enabled()
    page.locator('[data-watch="week"]').tap()
    expect(page.locator("#week12")).to_be_visible()
    expect(page.locator("#week13")).to_be_hidden()
    expect(page.locator("#week14")).to_be_hidden()
    page.locator("#next-game").tap()
    assert page.evaluate("document.activeElement.id") == "game3"
    week12_order = "[...document.querySelectorAll('#week12 .game')].map(g => g.id)"
    order_before = page.evaluate(week12_order)

    pick = page.locator("#game0 [data-p='0,0']")
    pick.tap()
    expect(pick).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#share")).to_be_enabled()
    expect(page.locator("#score-change")).to_be_visible()
    expect(page.locator("#info0")).to_contain_text("Your pick")
    expect(page.locator("#share")).to_be_enabled()
    # A pick never reorders rows; a team change re-sorts with locked games last.
    assert page.evaluate(week12_order) == order_before
    page.locator("#team").focus()
    page.locator("#team").select_option("6")
    expect(page.locator("#score-team")).to_have_text("Team Jim")
    page.locator("#team").select_option("7")
    expect(page.locator("#score-team")).to_have_text("Team I")
    expect(page.locator("#share")).to_be_enabled()
    assert page.evaluate(week12_order)[-1] == "game0"
    previous_picks = page.evaluate("S.p")
    page.get_by_role("button", name="Try this path").tap()
    expect(page.locator("#qualification-body")).to_contain_text("Playoff spot secured")
    undo.tap()
    expect(page.locator("#share")).to_be_enabled()
    assert page.evaluate("S.p") == previous_picks
    expect(page.locator("#scenario-text")).to_have_text("Your picks are on · 1 game")
    # Start over clears picks, ratings and filters but keeps the viewed team and model.
    expect(page.locator("#startOver")).to_be_enabled()
    page.locator("#dataedit [data-rating='0']").fill("140")
    page.locator("#dataedit [data-rating='0']").dispatch_event("change")
    expect(page.locator("#scenario-text")).to_have_text("Your picks are on · 1 game · custom model")
    page.locator("#start-over-bar").tap()
    expect(page.locator("#scenario-text")).to_have_text("Back to actual results")
    expect(page.locator("#actual-undo")).to_be_focused()
    expect(page.locator(".display-number")).to_have_text("23.2%")
    expect(page.locator("#score-change")).to_be_hidden()
    assert page.evaluate("S.p.every(v => v === -1) && S.ratings[0] === baseRatings[0] && watchScope === 'all'")
    assert page.evaluate("S.team") == 7
    page.locator("#actual-undo").tap()
    expect(page.locator("#scenario-text")).to_have_text("Your picks are on · 1 game · custom model")
    assert page.evaluate("S.p") == previous_picks
    assert page.evaluate("S.ratings[0]") == 140
    assert page.evaluate("watchScope") == "week"
    page.locator("#resetRatings").tap()
    expect(page.locator("#scenario-text")).to_have_text("Your picks are on · 1 game")
    # The header button does the same, and its Undo disappears after three seconds.
    page.locator("#startOver").tap()
    expect(page.locator("#scenario-text")).to_have_text("Back to actual results")
    expect(page.locator("#scenario-bar")).to_be_hidden(timeout=5000)
    expect(page.locator("#startOver")).to_be_disabled()
    page.locator('[data-watch="week"]').tap()
    expect(page.locator("#startOver")).to_be_enabled()
    page.locator(f"#game0 [data-p='0,0']").tap()
    assert page.evaluate("S.p") == previous_picks
    page.locator("#shareGraphic").tap()
    page.locator("#share").tap()
    assert "Scenario with my picks (1 game), not actual results." in page.evaluate("window.shared.text")
    page.get_by_role("button", name="Close", exact=True).tap()
    link = page.evaluate(r"window.shared.text.split('\n').at(-1)")
    restored = browser.new_page()
    restored.route("**/league.json", lambda route: route.fulfill(status=503, json={}))
    restored.goto(link)
    expect(restored.locator("#game0 [data-p='0,0']")).to_have_attribute("aria-pressed", "true")
    expect(restored.locator("#scenario-text")).to_have_text("Shared scenario is on · 1 game")
    # Start over drops the shared link, so a reload opens on actual results.
    restored.locator("#start-over-bar").click()
    assert "#s=" not in restored.url
    restored.reload()
    expect(restored.locator("#scenario-bar")).to_be_hidden()
    restored.close()
    # A return visit opens on actual results for the team and model last viewed.
    page.locator("#team").select_option("6")
    expect(page.locator("#score-team")).to_have_text("Team Jim")
    saved = context.new_page()
    saved.goto(site)
    expect(saved.locator("#score-team")).to_have_text("Team Jim")
    expect(saved.locator("#scenario-bar")).to_be_hidden()
    assert saved.evaluate("S.p.every(v => v === -1)")
    saved.close()
    page.locator("#team").select_option("7")
    expect(page.locator("#score-team")).to_have_text("Team I")

    page.locator("#shareGraphic").tap()
    expect(page.locator("#sendGraphic")).to_be_visible()
    assert page.evaluate("window.canvasText.includes('SCENARIO · 1 PICK')")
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
    # Every card in every style: a 1200×675 PNG, the scenario tag, and no text below 38 px.
    seen = set()
    for style in ["broadcast", "whiteboard", "swiss"]:
        page.locator(f'[data-style="{style}"]').tap()
        expect(page.locator(f'[data-style="{style}"]')).to_have_attribute("aria-pressed", "true")
        for kind, name in [
            ("outlook", "playoff-outlook"), ("matchup", "matchup"), ("board", "league-odds"),
            ("clinch", "clinch-watch"), ("bubble", "bubble-race"), ("path", "path-to-playoffs"),
            ("stakes", "stakes-this-week"), ("bracket", "projected-bracket"), ("luck", "luck-check"),
        ]:
            selector = page.locator(f'[data-format="{kind}"]')
            page.evaluate("window.canvasText = []; window.canvasSizes = []")
            selector.tap()
            expect(selector).to_have_attribute("aria-pressed", "true")
            with page.expect_download() as event:
                page.locator("#downloadGraphic").tap()
            filename = f"swad-{name}.png"
            assert event.value.suggested_filename == filename
            graphic = Path(event.value.path()).read_bytes()
            assert graphic[:8] == b"\x89PNG\r\n\x1a\n"
            width, height = unpack(">II", graphic[16:24])
            # Path to the playoffs grows with its content; every other card is 1200×675.
            assert width == 1200 and (675 <= height <= 1400 if kind == "path" else height == 675), (style, kind, height)
            assert graphic not in seen, (style, kind)
            seen.add(graphic)
            assert page.evaluate("window.canvasText.includes('SCENARIO · 1 PICK')") == (kind not in ("bubble", "luck")), (style, kind)
            # Every card text stays legible at Discord's preview size.
            assert page.evaluate("Math.min(...window.canvasSizes)") >= 38, (style, kind)
            if artifacts:
                (artifacts / f"{style}-{filename}").write_bytes(graphic)
    # Path to the playoffs: the verdict comes from the best route, and path results that only help
    # in combination are listed apart from "Root for", which holds results that help on their own.
    path = page.evaluate("graphicSnapshot.path")
    assert path["verdict"] == "Win out + 3 results = guaranteed spot", path["verdict"]
    assert [row["i"] for row in path["own"]] == [3, 7, 11]
    assert all(row["good"][1] / row["good"][0] > row["bad"][2] / row["bad"][0] for row in path["root"])
    assert len(path["root"]) == 5 and sum(row["inPath"] for row in path["root"]) == 1
    assert path["also"] == ["McConkey Kong beats Jess’s Scary Team (W13) · Team Jim beats Lyle’s Loud Team (W14)"]
    # The matchup card leads with the selected team's game and its real conditional shares.
    assert page.evaluate("graphicSnapshot.matchup.focus && graphicSnapshot.matchup.sides[0].t") == 7
    fonts = page.evaluate("""Promise.all(['anton', 'permanent-marker', 'archivo-black'].map(name =>
        fetch('fonts/' + name + '.woff2').then(r => [r.status, r.headers.get('content-type')])))""")
    assert fonts == [[200, "font/woff2"]] * 3, fonts
    page.get_by_role("button", name="Close", exact=True).tap()
    # The chosen style is remembered for the next share.
    assert page.evaluate("localStorage.getItem('swad2026-card-style')") == "swiss"
    page.locator("#shareGraphic").tap()
    expect(page.locator('[data-style="swiss"]')).to_have_attribute("aria-pressed", "true")
    page.locator('[data-style="broadcast"]').tap()
    page.get_by_role("button", name="Close", exact=True).tap()
    page.locator('[data-watch="all"]').tap()
    expect(page.locator("#week13")).to_be_visible()

    page.locator("#game1 summary").tap()
    page.locator("#a1").fill("88.25")
    games = page.evaluate("""G.map(g => ({week:g.w, homeId:T[g.a].id, awayId:T[g.b].id,
                             final:false, scores:[null,null], projected:[null,null]}))""")
    now = datetime.now(timezone.utc)
    feed = dict(currentWeek=13, updatedAt=now.isoformat(), season=2026,
                leagueId=1358009922, games=deepcopy(games))
    feed["games"][0].update(final=True, scores=[99, 101])
    # Optional season history: valid rows load, a malformed row is dropped without rejecting the feed.
    feed["history"] = [{"week": 1, "homeId": 5, "awayId": 1, "scores": [120.5, 99.1], "projected": [118.2, None]},
                       {"week": 1, "homeId": 5, "awayId": 5, "scores": [1, 2], "projected": [None, None]}]
    feed["games"][7].update(scores=[75, 125])
    page.evaluate("syncFeed()")
    expect(page.locator("#info0")).to_contain_text("ESPN final")
    assert page.evaluate("feed.history") == [{"week": 1, "homeId": 5, "awayId": 1, "scores": [120.5, 99.1], "projected": [118.2, None]}]
    # Luck uses only completed weeks; Team I has none in this fixture, so its section stays hidden.
    expect(page.locator("#luck")).to_be_hidden()
    luck = page.evaluate("(({teams}) => [teams[0], teams[9]].map(t => [t.w, t.l, t.aw, t.al, +t.luck.toFixed(2), t.vsProj == null ? null : +t.vsProj.toFixed(2)]))(luckData())")
    assert luck == [[1, 0, 1, 0, 0, 2.3], [0, 1, 0, 1, 0, None]], luck
    page.locator("#team").select_option("0")
    expect(page.locator("#luck")).to_be_visible()
    expect(page.locator("#luck-body")).to_contain_text("+2.3/wk")
    page.locator("#team").select_option("7")
    expect(page.locator("#syncstamp")).to_have_attribute("data-state", "live")
    expect(page.locator("#syncstamp")).to_contain_text("Live · ")
    expect(page.locator("#score-live")).to_be_visible()
    expect(page.locator("#score-live")).to_contain_text("If live scores hold: ")
    expect(page.locator("#cut-content .cut-context")).to_contain_text("Live: you lead")
    expect(page.locator("#a1")).to_be_focused()
    expect(page.locator("#a1")).to_have_value("88.25")
    expect(page.locator('[data-cut="live"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#cut-content .is-selected")).to_contain_text("Last in · 5–7")
    expect(page.locator("#cut-content .is-selected")).to_contain_text("1398.72")
    expect(page.locator("#cut-source")).to_contain_text("1 in-progress matchup")
    page.locator('[data-cut="official"]').tap()
    expect(page.locator("#cut-content .is-selected")).to_contain_text("Below cut · 4–7")
    expect(page.locator("#cut-content .is-selected")).not_to_contain_text("1398.72")
    expect(page.locator("#cut-content [data-crossing]")).to_have_count(0)
    page.locator('[data-cut="live"]').tap()
    expect(page.locator("#cut-content .is-selected")).to_contain_text("Last in · 5–7")
    page.locator('#game7 [data-p="7,0"]').tap()
    expect(page.locator('#game7 [data-p="7,0"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#score-live")).to_be_hidden()
    expect(page.locator("#cut-content .is-selected")).to_contain_text("Last in · 5–7")
    if artifacts:
        page.locator("#playoff-cut").screenshot(path=artifacts / "cutline-live-360.png")

    winning = feed
    feed = deepcopy(winning)
    feed["updatedAt"] = (now + timedelta(seconds=1)).isoformat()
    feed["games"][7].update(scores=[125, 75])
    page.evaluate("syncFeed()")
    crossing = page.locator("#cut-content .is-selected")
    expect(crossing).to_have_attribute("data-crossing", "out")
    expect(crossing).to_have_css("animation-name", "cut-crossing")
    expect(page.locator("#cut-announcement")).to_contain_text("I moved below")

    page.emulate_media(reduced_motion="reduce")
    feed = dict(winning, updatedAt=(now + timedelta(seconds=2)).isoformat())
    page.evaluate("syncFeed()")
    expect(crossing).to_have_attribute("data-crossing", "in")
    expect(crossing).to_have_css("animation-name", "none")
    expect(page.locator("#score-change")).to_be_hidden()

    previous = feed
    feed = dict(previous, updatedAt=(now + timedelta(seconds=3)).isoformat(), games=games)
    page.evaluate("syncFeed()")
    expect(pick).to_have_attribute("aria-pressed", "true")
    expect(pick).to_be_enabled()
    expect(page.locator('[data-cut="live"]')).to_be_disabled()
    feed = previous
    page.evaluate("syncFeed()")
    expect(pick).to_be_enabled()

    # A failed refresh keeps the last update and marks it delayed everywhere.
    feed = None
    page.evaluate("syncFeed()")
    expect(page.locator("#syncstamp")).to_have_attribute("data-state", "delayed")
    expect(page.locator("#syncstamp")).to_contain_text("Delayed · ")
    expect(page.locator("#cut-source")).to_contain_text("ESPN delayed · as of")
    expect(page.locator("#score-source")).to_contain_text("ESPN as of")
    page.evaluate("window.canvasText = []")
    page.locator("#shareGraphic").tap()
    expect(page.locator("#downloadGraphic")).to_be_visible()
    assert page.evaluate("window.canvasText.some(t => t.includes('ESPN delayed · last update'))")
    page.get_by_role("button", name="Close", exact=True).tap()
    feed = previous
    page.evaluate("syncFeed()")
    expect(page.locator("#syncstamp")).to_have_attribute("data-state", "current")

    # Tapping the pill or returning to the page checks ESPN again.
    requests_before = len(feed_requests)
    page.locator("#syncstamp").tap()
    expect(page.locator("#syncstamp")).to_have_attribute("data-state", "current")
    assert len(feed_requests) == requests_before + 1
    page.evaluate("lastSync = 0; document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_function("!syncing")
    assert len(feed_requests) == requests_before + 2

    page.locator("#sim").tap()
    expect(page.locator("#modelnote")).to_contain_text("simulations", timeout=20000)
    assert not errors, errors
    context.close()


def check_since_visit(browser, site):
    context = browser.new_context(viewport={"width": 360, "height": 800})
    context.add_init_script("""if (!sessionStorage.getItem('seeded')) {
        sessionStorage.setItem('seeded', '1');
        localStorage.setItem('swad2026-visit', JSON.stringify({at: Date.now() - 3 * 3600e3, team: 7,
            bounds: [10000, 10000, 32768], finals: 0}));
    }""")
    context.route("**/league.json", lambda route: route.fulfill(status=503, json={}))
    page = context.new_page()
    page.goto(site)
    note = page.locator("#since-visit")
    expect(note).to_be_visible()
    expect(note).to_contain_text("30.5% → 23.2%")
    assert page.evaluate("JSON.parse(localStorage.getItem('swad2026-visit')).bounds") == [7600, 7600, 32768]
    note.get_by_role("button", name="Dismiss").click()
    expect(note).to_be_hidden()
    page.reload()
    expect(page.locator(".display-number")).to_have_text("23.2%")
    expect(page.locator("#since-visit")).to_be_hidden()
    context.close()


def check_championship(browser, site, artifacts=None):
    """The finalists' section: projected, live and final states, pickups, and bad data."""
    now = datetime.now(timezone.utc)
    kickoff, past = (now + timedelta(days=3)).isoformat(), (now - timedelta(hours=1)).isoformat()

    def player(slot, name, position, nfl, projected, **extra):
        return dict(slot=slot, name=name, position=position, nfl=nfl, injury="ACTIVE", projected=projected, average=9, **extra)

    def lineup(tag, shift):
        slots = [("QB", "QB", "CHI"), ("RB", "RB", "LV"), ("RB", "RB", "TEN"), ("WR", "WR", "CHI"), ("WR", "WR", "DAL"), ("WR", "WR", "BUF"),
                 ("TE", "TE", "CHI"), ("FLEX", "RB", "TB"), ("D/ST", "D/ST", "TB"), ("K", "K", "LV"), ("BE", "WR", "PIT")]
        return [player(slot, f"{tag} Featherstonehaugh-Montgomery {i}", position, nfl, 10 + shift) for i, (slot, position, nfl) in enumerate(slots)]
    schedule = {}
    for home, away in (("CHI", "DET"), ("LV", "ARI"), ("TEN", "PIT"), ("DAL", "NYG"), ("BUF", "MIA"), ("TB", "LAR"), ("KC", "LAC")):
        schedule[home] = {"opponent": away, "home": True, "kickoff": past if home == "KC" else kickoff}
        schedule[away] = {"opponent": home, "home": False, "kickoff": past if home == "KC" else kickoff}
    lineups = {"2": lineup("Moore", 1), "9": lineup("Lyle", 0)}
    lineups["2"][5].update(injury="QUESTIONABLE", name="<b>Bold</b> Name")
    lineups["2"].append({"slot": "WR", "name": None})
    page = browser.new_page()
    page.route("**/league.json", lambda route: route.fulfill(status=503, json={}))
    page.goto(site)
    expect(page.locator("#championship")).to_be_hidden()
    games = page.evaluate("G.map(g => ({week:g.w, homeId:T[g.a].id, awayId:T[g.b].id, final:false, scores:[null,null], projected:[null,null]}))")
    page.close()
    feed = dict(currentWeek=16, updatedAt=now.isoformat(), season=2026, leagueId=1358009922, history=[],
                games=games, final={"week": 17, "teamIds": [2, 9], "lineups": lineups}, playoffs=[],
                nfl={"schedule": schedule, "weather": {
                    "CHI": {"temp": 28, "wind": 17, "gust": 34, "rain": 60, "snow": True}, "LV": {"roof": True},
                    "TEN": {"temp": 51, "wind": 12, "gust": 20, "rain": 10, "snow": False}, "DAL": {"temp": "x", "wind": 3}}, "ranks": {"QB": {"DET": 1}, "WR": {"MIA": 23, "NYG": 19, "DET": "x"}}},
                available={"D/ST": [player("D/ST", "Bills D/ST", "D/ST", "BUF", 13, status="WAIVERS"),
                                    player("D/ST", "Chiefs D/ST", "D/ST", "KC", 14, status="FREEAGENT")],
                           "QB": [player("QB", "Spare Passer", "QB", "DET", 14.5, status="FREEAGENT")],
                           "K": [player("K", "Low Kicker", "K", "TEN", 5, status="FREEAGENT")]})
    for width in (320, 412, 1280):
        page = browser.new_page(viewport={"width": width, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/league.json", lambda route: route.fulfill(json=feed))
        feed.update(playoffs=[], updatedAt=now.isoformat())
        panel = page.locator("#championship")
        if width == 412:
            # Lineups can reach the feed after the first load without a newer timestamp; the page picks them up itself.
            final = feed.pop("final")
            page.goto(site)
            expect(page.locator("#syncstamp")).not_to_have_attribute("data-state", "checking")
            expect(panel).to_be_hidden()
            feed["final"] = final
            expect(panel).to_be_visible(timeout=12000)
        else:
            page.goto(site)
        expect(panel).to_be_visible()
        expect(page.locator(".final-totals")).to_contain_text("110.0")
        expect(page.locator(".final-totals .is-ahead")).to_contain_text("110.0")
        assert page.locator(".final-table tbody tr").count() == 10
        first = page.locator(".final-table tbody tr").first
        expect(first).to_contain_text("vs DET")
        expect(first.locator(".fit-easy")).to_have_count(2)
        expect(first.locator(".final-weather.is-rough").first).to_have_text("28° · wind 17, gusts 34 · snow 60%")
        expect(page.locator(".final-table tbody tr").nth(1).locator(".final-weather").first).to_have_text("Roof")
        expect(page.locator(".final-table tbody tr").nth(2).locator(".final-weather:not(.is-rough)").first).to_have_text("51° · wind 12, gusts 20")
        assert page.locator(".final-table .final-weather").count() == 12  # a malformed forecast is left out
        # Names are escaped, injuries are tagged, and a rank that isn't a number shows no chip.
        expect(panel).to_contain_text("<b>Bold</b> Name Q")
        assert page.locator(".final-table .fit").count() == 6
        page.locator('[data-part="pickups"] summary').click()
        picks = page.locator('[data-part="pickups"]')
        expect(picks).to_contain_text("on waivers")
        expect(picks).to_contain_text("+2.0")
        expect(picks.locator("h3")).to_have_text(["QB", "D/ST", "K"])
        expect(picks.locator("li", has_text="Spare Passer")).to_contain_text("Upgrade: Moore Bears +3.5, Lyle’s Loud Team +4.5")
        expect(picks).not_to_contain_text("Chiefs D/ST")  # already kicked off
        expect(picks.locator("li", has_text="Low Kicker")).not_to_contain_text("Upgrade")
        assert page.evaluate("document.documentElement.scrollWidth") == width
        assert page.evaluate("[...document.querySelectorAll('.final-table td')].every(c => c.scrollWidth <= c.clientWidth + 1)")
        if artifacts:
            page.screenshot(path=artifacts / f"championship-{width}.png", full_page=False)
        # A later update keeps an opened list open and shows live scores, home and away in the right order.
        game = {"week": 17, "homeId": 9, "awayId": 2, "winnerId": None, "scores": [44.5, 61.25], "projected": [120, 118.4]}
        feed.update(playoffs=[game], updatedAt=(now + timedelta(seconds=30)).isoformat())
        page.evaluate("syncFeed()")
        expect(page.locator(".final-totals div").first).to_contain_text("61.3")
        expect(page.locator(".final-totals div").first).to_contain_text("on pace for 118.4")
        expect(picks).to_have_attribute("open", "")
        game["winnerId"] = 9
        feed.update(updatedAt=(now + timedelta(seconds=60)).isoformat())
        page.evaluate("syncFeed()")
        expect(page.locator(".final-totals div").last).to_contain_text("Champion")
        expect(picks).to_have_count(0)
        assert not errors, errors
        page.close()


def check_layout(browser, site, artifacts=None):
    for width, height in [(320, 680), (1280, 900)]:
        page = browser.new_page(viewport={"width": width, "height": height})
        page.route("**/league.json", lambda route: route.fulfill(status=503, json={}))
        page.goto(site)
        expect(page.locator(".display-number")).to_have_text("23.2%")
        assert page.evaluate("document.documentElement.scrollWidth") == width
        nav = page.locator(".section-nav")
        if width == 320:
            expect(nav).to_have_css("position", "fixed")
            assert page.locator("#next-game").bounding_box()["y"] < nav.bounding_box()["y"]
        else:
            expect(nav).to_have_css("position", "sticky")
            score, cut = page.locator("#kpis").bounding_box(), page.locator("#playoff-cut").bounding_box()
            assert abs(score["y"] - cut["y"]) < 1 and score["x"] + score["width"] < cut["x"]
        if artifacts:
            page.screenshot(path=artifacts / f"playoffs-{width}.png")
        page.close()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080/")
    parser.add_argument("--browser", choices=["chromium", "webkit"], default="chromium")
    parser.add_argument("--executable")
    parser.add_argument("--only", choices=["smoke", "since-visit", "championship", "layout"], help="run one check, so checks can run in parallel")
    parser.add_argument("--artifacts", type=Path)
    args = parser.parse_args()
    if args.artifacts:
        args.artifacts.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = getattr(p, args.browser).launch(executable_path=args.executable)
        checks = {"smoke": smoke, "since-visit": check_since_visit, "championship": check_championship, "layout": check_layout}
        for name, check in checks.items():
            if args.only in (None, name):
                check(browser, args.url, *([] if name == "since-visit" else [args.artifacts]))
        browser.close()
    print(f"{args.browser} mobile smoke and narrow/desktop layouts passed")
