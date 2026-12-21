"""Run real browser regressions against disposable Python labs; no Docker required."""

import argparse
import importlib.metadata
import json
import os
import signal
import sys
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from uuid import uuid4

from common import ROOT

from nexus import __version__
from scripts.compose_smoke import execute


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight-only", action="store_true")
    args = parser.parse_args()
    directory = ROOT / "reports" / ("browser-" + uuid4().hex)
    directory.mkdir(parents=True)
    report = {
        "version": __version__,
        "run_at": datetime.now(UTC).isoformat(),
        "scope": "real Chromium; isolated local Python services; mock ITSM",
        "status": "blocked",
        "runtime": "not_run",
        "preflight_only": args.preflight_only,
        "credentials": "public fixture values; ordinary .env excluded",
    }

    def stop(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        try:
            from playwright.sync_api import sync_playwright
        except ModuleNotFoundError:
            report["reason"] = "BrowserLibraryUnavailable"
            return 2
        try:
            with sync_playwright() as runtime:
                browser = runtime.chromium.launch(headless=True, chromium_sandbox=True)
                report["browser_version"] = browser.version
                report["playwright_version"] = importlib.metadata.version("playwright")
                browser.close()
        except Exception as exc:
            report["reason"] = "BrowserLaunchUnavailable"
            report["error_class"] = type(exc).__name__
            # Preflight launches without app credentials; quote diagnostics for safe CI logs.
            print(json.dumps({"browser_launch_error": str(exc)[-8000:]}), flush=True)
            return 2
        if args.preflight_only:
            report["status"] = "ready"
            return 0
        report["runtime"] = "running"
        env = {
            **os.environ,
            "NEXUS_SKIP_ENV_FILE": "true",
            "NEXUS_BROWSER_REPORT_DIR": str(directory),
        }
        code, output = execute(
            [
                sys.executable,
                "-m",
                "pytest",
                "browser_tests",
                "-q",
                "--junitxml=" + str(directory / "pytest.xml"),
            ],
            env,
            timeout=480,
        )
        (directory / "pytest.log").write_text(output)
        suites = ET.parse(directory / "pytest.xml").getroot()
        counts = {
            key: sum(int(s.get(key, 0)) for s in suites.findall("testsuite"))
            for key in ["tests", "failures", "errors", "skipped"]
        }
        report["tests"] = counts
        passed = (
            code == 0
            and counts["tests"] == 10
            and all(counts[key] == 0 for key in ["failures", "errors", "skipped"])
        )
        report["status"] = report["runtime"] = "passed" if passed else "failed"
        print(output, end="", flush=True)
        return 0 if passed else 1
    except BaseException as exc:
        report["status"] = "failed"
        report["runtime"] = "failed" if report["runtime"] == "running" else "not_run"
        report["reason"] = (
            "Interrupted" if isinstance(exc, KeyboardInterrupt) else type(exc).__name__
        )
        return 1
    finally:
        (directory / "browser.json").write_text(json.dumps(report, indent=2) + "\n")
        print(
            json.dumps(
                {
                    key: report[key]
                    for key in [
                        "status",
                        "runtime",
                        "reason",
                        "error_class",
                        "browser_version",
                        "playwright_version",
                        "tests",
                    ]
                    if key in report
                }
            ),
            flush=True,
        )
        print(
            f"Browser verification: {report['status']}. Evidence: {directory / 'browser.json'}",
            flush=True,
        )


if __name__ == "__main__":
    raise SystemExit(main())
