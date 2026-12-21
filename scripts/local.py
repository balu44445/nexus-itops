import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

from common import ROOT, environment, local_ports


def main():
    env = environment()
    ports = local_ports(env)
    required = ["DEMO_ADMIN_TOKEN"]
    if env.get("NEXUS_AUTH_MODE", "local") == "local":
        required += ["NEXUS_OPERATOR_TOKEN", "NEXUS_APPROVER_TOKEN"]
    if not all(env.get(key) for key in required):
        raise SystemExit("Run python scripts/init_env.py first.")
    # This launcher always targets the local demo, regardless of Compose settings.
    env["DEMO_URL"] = f"http://127.0.0.1:{ports['demo']}"
    env["INVENTORY_URL"] = f"http://127.0.0.1:{ports['inventory']}"
    children = []

    def stop(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        for module, port in [
            ("demo_service.inventory:app", str(ports["inventory"])),
            ("demo_service.app:app", str(ports["demo"])),
            ("nexus.app:app", str(ports["nexus"])),
        ]:
            children.append(
                subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "uvicorn",
                        module,
                        "--host",
                        "127.0.0.1",
                        "--port",
                        port,
                        "--no-access-log",
                    ],
                    cwd=ROOT,
                    env=env,
                )
            )
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            deadline = time.monotonic() + 15
            while children[-1].poll() is None and time.monotonic() < deadline:
                try:
                    with opener.open(f"http://127.0.0.1:{port}/metrics", timeout=0.5):
                        break
                except (urllib.error.URLError, TimeoutError):
                    time.sleep(0.1)
            else:
                raise SystemExit(f"{module} did not become ready on loopback port {port}")
        print(
            f"NEXUS :{ports['nexus']} | Orders :{ports['demo']} | "
            f"Inventory :{ports['inventory']} (all loopback)",
            flush=True,
        )
        while all(child.poll() is None for child in children):
            time.sleep(0.25)
        raise SystemExit("A service stopped. Check startup output and whether ports are in use.")
    except KeyboardInterrupt:
        print("Stopping local services.", flush=True)
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    main()
