"""Browser acceptance against the isolated scripted-model HTTP fixture, no user profile."""

import argparse
import json
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:8011")
    parser.add_argument(
        "--chrome", default="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    )
    parser.add_argument("--output-dir", type=Path, default=Path("data/browser-check"))
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    errors, whole_evidence_requests = [], []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=args.chrome, headless=True)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on(
                "request",
                lambda request: (
                    whole_evidence_requests.append(request.url)
                    if request.url.endswith("/evidence")
                    else None
                ),
            )
            page.goto(args.base_url)
            page.wait_for_load_state("networkidle")
            assert page.locator("#paper-urls").count() == 1
            page.screenshot(path=str(args.output_dir / "new-research-desktop.png"), full_page=True)
            expect(page.locator("#links-panel")).to_be_hidden()
            page.get_by_role("button", name="论文链接", exact=True).click()
            page.locator(".preferences > summary").click()
            page.locator("#memory-key").fill("browser_style_check")
            page.locator("#memory-content").fill("保留英文术语")
            page.get_by_role("button", name="保存偏好", exact=True).click()
            expect(page.locator("#memories")).to_contain_text("保留英文术语")
            page.locator("#memories").get_by_role("button", name="删除", exact=True).click()
            expect(page.locator("#memories")).to_be_empty()
            page.locator(".preferences > summary").click()
            expect(page.locator("#paper-urls")).to_be_visible()
            page.get_by_role("button", name="论文链接", exact=True).click()
            page.locator("#topic").fill("浏览器验收：读取输入 PDF 的方法和实验")
            page.locator("#pdf-files").set_input_files(str(args.pdf.resolve()))
            expect(page.locator("#selected-files")).to_contain_text(args.pdf.name)
            page.get_by_role("button", name="移除 " + args.pdf.name, exact=True).click()
            expect(page.locator("#selected-files")).to_be_empty()
            page.locator("#pdf-files").set_input_files(str(args.pdf.resolve()))
            page.get_by_role("button", name="开始研究", exact=True).click()
            expect(page.locator("#task-status")).to_contain_text("研究中", timeout=20000)
            expect(page.locator("#draft-text")).to_contain_text("脚本模型管线验收", timeout=20000)
            page.get_by_role("heading", name="研究报告", exact=True).wait_for(timeout=30000)
            expect(page.locator("#new-view")).to_be_hidden()
            expect(page.locator(".runtime-details")).not_to_have_attribute("open", "")
            page.get_by_role("button", name="来源 1", exact=True).click()
            expect(page.locator("#evidence-list .evidence").first).to_have_attribute("open", "")
            page.get_by_role("link", name="打开 PDF 原件").first.wait_for()
            page.get_by_role("button", name="更多原文页").click()
            expect(page.locator("#evidence-list .evidence")).to_have_count(33)
            page.locator(".paper-evidence > summary").first.click()
            page.evaluate("window.scrollTo(0, 0)")
            page.screenshot(path=str(args.output_dir / "workbench.png"), full_page=True)
            page.emulate_media(reduced_motion="reduce")
            page.set_viewport_size({"width": 390, "height": 844})
            page.get_by_role("button", name="打开研究导航").click()
            expect(page.locator("#menu-toggle")).to_have_attribute("aria-expanded", "true")
            page.screenshot(path=str(args.output_dir / "mobile-navigation.png"))
            page.keyboard.press("Escape")
            expect(page.locator("#menu-toggle")).to_have_attribute("aria-expanded", "false")
            page.get_by_role("button", name="打开研究导航").click()
            page.get_by_role("button", name="新建研究", exact=True).click()
            expect(page.locator("#topic")).to_be_focused()
            expect(page.locator("#selected-files")).to_be_empty()
            page.screenshot(path=str(args.output_dir / "new-research-mobile.png"), full_page=True)
            assert page.locator("body").evaluate("node => node.scrollWidth <= innerWidth")
            page.set_viewport_size({"width": 320, "height": 740})
            assert page.locator("body").evaluate("node => node.scrollWidth <= innerWidth")
            assert not errors and not whole_evidence_requests, (errors, whole_evidence_requests)
            report = {
                "status": "passed",
                "model": "scripted_fixture",
                "running_status_observed": True,
                "incremental_draft_observed": True,
                "verified_report_observed": True,
                "pdf_download_link": True,
                "evidence_directory_count": 33,
                "whole_evidence_requests": whole_evidence_requests,
                "page_errors": errors,
                "progressive_source_controls": True,
                "source_citation_navigation": True,
                "mobile_navigation_and_focus": True,
                "mobile_no_overflow_at_320": True,
                "attachment_removal": True,
                "papers_grouped_by_source": True,
                "preferences_crud": True,
            }
            (args.output_dir / "result.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n"
            )
            print(json.dumps(report, ensure_ascii=False))
        finally:
            browser.close()


if __name__ == "__main__":
    main()
