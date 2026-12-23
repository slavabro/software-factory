"""Time Desk.handle in-process, page by page, once and with 8 requests at once, on whatever checkout it runs in.

Run it on main and on the branch, from the engine's folder, and put both tables in the PR:

    cd engine && python3 ../docs/designs/479-*/timing.py

The engine read (`Desk._read`, the Temporal snapshot) is a stand-in that costs what the real one costs (READ_SECONDS,
about 0.15 s here), so the table needs no Temporal; everything else (the run log, the repos' git, the files) is read
for real from this machine's engine.toml. Each cell is the median of REPEATS looks, in seconds, after one look that
warms what a page keeps; a page answering with anything but 200 says its status instead of a time."""
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
sys.path.insert(0, str(Path.cwd() / "tests"))

from engine.factory import install  # noqa: E402
from engine.desk import pages, server  # noqa: E402
from test_desk import snapshot  # noqa: E402

READ_SECONDS = 0.15
REPEATS = 5
PARALLEL = 8
PAGES = ["/", "/projects", "/engine", "/flows", "/inbox", "/costs", "/production"]


async def stand_in(self, settings):
    time.sleep(READ_SECONDS)  # the real snapshot runs git inside the coroutine: it holds the Desk's one loop this long
    return pages.Live(snapshot(settings=settings))


server.Desk._read = stand_in
desk = server.Desk(background=False)
port = 8765


def look(path, cookie):
    started = time.perf_counter()
    got = desk.handle(server.Request("GET", path, f"localhost:{port}", cookie, port))
    return got.status, time.perf_counter() - started


token = install.desk_token()
signed = desk.handle(server.Request("GET", f"/?token={token}", f"localhost:{port}", "", port))
cookie = signed.headers.get("Set-Cookie", "").split(";")[0] if signed.status == 303 else ""

print(f"stand-in engine read {READ_SECONDS} s; median of {REPEATS} looks; {PARALLEL} at once = slowest of {PARALLEL}\n")
print(f"{'page':<13}{'once':>8}{'8 at once':>12}")
for path in PAGES:
    look(path, cookie)  # warm
    once = [look(path, cookie) for _ in range(REPEATS)]
    with ThreadPoolExecutor(PARALLEL) as pool:
        many = list(pool.map(lambda _: look(path, cookie), range(PARALLEL)))
    bad = {s for s, _ in once + many if s != 200}
    if bad:
        print(f"{path:<13}status {sorted(bad)}")
        continue
    print(f"{path:<13}{statistics.median(t for _, t in once):>8.3f}{max(t for _, t in many):>12.3f}")
desk.close()
