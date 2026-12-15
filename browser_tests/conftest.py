import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import sync_playwright

from scripts.browser_lab import browser_lab


@pytest.fixture(scope="session")
def chromium():
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True, chromium_sandbox=True)
        yield browser
        browser.close()


@pytest.fixture
def console(request, chromium):
    name = re.sub(r"[^a-zA-Z0-9_-]", "-", request.node.name)
    directory = Path(os.environ["NEXUS_BROWSER_REPORT_DIR"]) / name
    directory.mkdir(parents=True)
    with browser_lab(directory) as lab:
        viewport = {"width": 1440, "height": 1000}
        if (
            getattr(request.node, "callspec", None)
            and request.node.callspec.params.get("viewport") == "mobile"
        ):
            viewport = {"width": 390, "height": 844}
        context = chromium.new_context(
            viewport=viewport,
            service_workers="block",
            accept_downloads=True,
            record_video_dir=str(directory),
            record_video_size=viewport,
        )
        page = context.new_page()
        errors, external = [], []
        allowed = urlsplit(lab.origin).netloc

        def local_only(route):
            url = urlsplit(route.request.url)
            if url.scheme == "http" and url.netloc == allowed:
                route.continue_()
            else:
                external.append({"scheme": url.scheme, "host": url.hostname})
                route.abort()

        context.route("**/*", local_only)
        page.on("pageerror", lambda error: errors.append(type(error).__name__))
        page.goto(lab.origin + "/console")
        try:
            yield {
                "page": page,
                "context": context,
                "lab": lab,
                "directory": directory,
                "errors": errors,
                "external": external,
            }
        finally:
            page.screenshot(path=str(directory / "final.png"), full_page=True)
            context.close()  # Finalizes the video before its temporary browser is closed.
            (directory / "browser.json").write_text(
                json.dumps(
                    {
                        "viewport": viewport,
                        "page_error_classes": errors,
                        "unexpected_external_requests": external,
                        "scope": "real Chromium; isolated local HTTP; public fixture credentials",
                    },
                    indent=2,
                )
                + "\n"
            )
