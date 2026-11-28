"""Smoke-test the running planner with real providers, local geometry and Microsoft Edge."""
import argparse
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def check(url, output):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", args=["--enable-unsafe-swiftshader"])
        page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)
        expect(page.get_by_role("button", name="Show option 1 on map", exact=True)).to_be_visible(timeout=20000)
        expect(page.locator(".origin-pin")).to_be_visible(timeout=30000)
        # MapLibre's canvas renders asynchronously after its controls and markers.
        for name, width, height in [("desktop", 1440, 900), ("laptop", 1366, 768),
                                     ("tablet", 820, 1180), ("mobile", 390, 844)]:
            page.set_viewport_size({"width": width, "height": height})
            page.get_by_role("button", name="Fit journey to map").click()
            page.wait_for_timeout(1700)
            assert page.evaluate("document.documentElement.scrollWidth") == width
            rect = page.locator(".map-canvas").bounding_box()
            assert rect["height"] >= 200 and rect["width"] >= 300
            expect(page.get_by_role("button", name="Find journeys")).to_be_in_viewport()
            if name == "mobile":
                page.screenshot(path=output / f"planner-{name}.png")
            print(f"{name} {width}x{height}: map {int(rect['width'])}x{int(rect['height'])}")

        page.get_by_role("button", name="Map key").click()
        expect(page.get_by_text("Purple Line", exact=True).first).to_be_visible()
        page.get_by_role("button", name="Map key").click()
        page.get_by_role("button", name="Pick origin on map").click()
        expect(page.get_by_role("button", name="Cancel map selection")).to_be_visible()
        page.locator(".maplibregl-canvas").click(position={"x": 130, "y": 180})
        origin = page.get_by_role("combobox", name="Origin", exact=True)
        dest = page.get_by_role("combobox", name="Destination", exact=True)
        assert origin.input_value().startswith("Map pin")
        old_destination = dest.input_value()
        page.get_by_role("button", name="Swap origin and destination").click()
        expect(origin).to_have_value(old_destination)
        assert dest.input_value().startswith("Map pin")

        page.set_viewport_size({"width": 1440, "height": 900})
        origin.fill("Indiranagar")
        expect(page.get_by_role("option").first).to_be_visible(timeout=18000)
        origin.press("ArrowDown")
        origin.press("Enter")
        expect(origin).to_have_attribute("aria-expanded", "false")
        assert page.locator(".credits").count() >= 1
        page.get_by_text("Examples", exact=True).click()
        page.get_by_role("button", name="Banashankari ➔ MG Road (Metro Transfer)").click()
        choice = page.get_by_role("combobox", name="Journey priority")
        for priority in ("lowest_cost", "least_walking", "fewest_transfers", "balanced", "fastest"):
            with page.expect_response(lambda r: r.url.endswith("/plan") and r.request.method == "POST"
                                      and r.request.post_data_json.get("objective") == priority) as response:
                choice.select_option(priority)
            assert response.value.json()["routing_metadata"]["objective"] == priority
            expect(page.get_by_role("button", name="Find journeys")).to_be_enabled()
        # Capture a rail-to-rail interchange on desktop and the default road journey on mobile.
        expect(page.locator(".transfer").first).to_be_visible()
        page.get_by_role("button", name="Map key").click()
        page.get_by_role("button", name="Fit journey to map").click()
        page.wait_for_timeout(1800)
        page.screenshot(path=output / "planner-desktop.png")
        option = page.get_by_role("button", name="Show option 2 on map", exact=True)
        option.click()
        expect(option).to_have_attribute("aria-pressed", "true")
        page.get_by_role("button", name="Journey steps").click()
        expect(page.locator(".steps li").first).to_be_visible()
        page.get_by_role("button", name="Network tools").click()
        expect(page.get_by_role("dialog")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog")).not_to_be_visible()
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:3000")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    check(args.url, args.output)
