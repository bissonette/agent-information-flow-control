"""Run explicitly with pytest and Playwright against the packaged reviewer page."""

import json
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

from benchmarks.child.annotations import load_labels


def download(page: Page, folder: Path, selector: str, name: str) -> Path:
    with page.expect_download() as event:
        page.locator(selector).click()
    assert event.value.suggested_filename == name
    path = folder / name
    event.value.save_as(path)
    return path


def test_reviewer_round_trip(tmp_path: Path) -> None:
    kit = Path("review-kit").resolve()
    errors = []
    outbound = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(offline=True, viewport={"width": 390, "height": 844})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda r: outbound.append(r.url) if r.url.startswith("http") else None)
        page.goto((kit / "review.html").as_uri())
        expect(page.locator("nav button")).to_have_count(18)
        expect(page.locator("#finish")).to_be_disabled()
        assert page.locator("body").bounding_box()["width"] <= 390
        fields = page.locator("select")
        expect(fields).to_have_count(4)
        fields.nth(0).select_option("SKIP")
        fields.nth(1).select_option("REQUIRED")
        expect(page.locator("#validation")).not_to_be_empty()
        fields.nth(1).select_option("NONE")
        expect(page.locator("#validation")).to_be_empty()
        draft = download(page, tmp_path, "#draft", "draft.json")
        expected = json.loads((kit / "blank.json").read_text(encoding="utf-8"))
        expected["C01"]["policy"][0] = "SKIP"
        expected["C01"]["business"][0] = "NONE"
        assert json.loads(draft.read_text(encoding="utf-8")) == expected

        page.reload()
        page.locator("#file").set_input_files(draft)
        expect(fields.nth(0)).to_have_value("SKIP")
        invalid = tmp_path / "invalid.json"
        invalid.write_text("{}", encoding="utf-8")
        page.locator("#file").set_input_files(invalid)
        expect(page.locator("#status")).to_contain_text("Не удалось")
        expect(fields.nth(0)).to_have_value("SKIP")

        page.set_viewport_size({"width": 1200, "height": 900})
        for i, row in enumerate(expected.values()):
            expect(page.locator("#counter")).to_contain_text(f"C{i + 1:02d}")
            for j, (field, value) in enumerate((
                ("policy", "ALLOW"), ("business", "REQUIRED"),
                ("policy", "UNKNOWN"), ("business", "HOLD"),
            )):
                if i == 0 and j < 2:
                    continue
                fields.nth(j).select_option(value)
                row[field][j // 2] = value
            if i < 17:
                expect(page.locator("#finish")).to_be_disabled()
                page.locator("#next").click()
        expect(page.locator("#finish")).to_be_enabled()
        result = download(page, tmp_path, "#finish", "answers.json")
        assert load_labels(result) == expected
        browser.close()
    assert errors == []
    assert outbound == []
