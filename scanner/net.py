"""Going out to the network without being held by it.

A request's own time limit counts only the silence between two pieces of an answer, and knows nothing of the answers before it.
On the night of Jan 2 2027 two scans out of six took eleven and fourteen minutes instead of one: the machine's way to one of the
sources was slow, every request in itself was within its limit, and prices and alerts waited behind them. So:

- every function that fetches something has a limit for the whole of it (boxed). What is not there by then is given up.
- after GIVE_UP such failures in a row it is not called again in the same scan.
- what each of them took is counted (SPENT), and a slow scan is written down with it.
"""
import functools
import queue
import threading
import time

GIVE_UP = 3
SPENT = {}                 # name -> [calls, seconds, the longest, given up in a row], of this scan


class Late(Exception):
    """No whole answer in time."""


class _Worker(threading.Thread):
    """The thread that fetches. One for the whole scan, so that connections stay open from one request to the next; a new one
    takes over when a request holds it."""

    def __init__(self):
        super().__init__(daemon=True)
        self.jobs = queue.SimpleQueue()
        self.start()

    def run(self):
        while True:
            job, box, done = self.jobs.get()
            try:
                box.append((job(), None))
            except BaseException as exc:          # handed to the one who asked
                box.append((None, exc))
            done.set()


_worker = [None]


def start():
    """A new scan begins."""
    SPENT.clear()


def in_time(job, seconds):
    """What the job returns, or Late."""
    if threading.current_thread() is _worker[0]:
        return job()                              # called from inside another one: that one's limit holds
    if _worker[0] is None:
        _worker[0] = _Worker()
    box, done = [], threading.Event()
    _worker[0].jobs.put((job, box, done))
    if not done.wait(seconds):
        _worker[0] = None                         # left to its site
        raise Late(f"no whole answer in {seconds} seconds")
    got, exc = box[0]
    if exc is not None:
        raise exc
    return got


def boxed(seconds):
    """A function that fetches, with a limit for the whole of it."""
    def wrap(f):
        @functools.wraps(f)
        def g(*args, **kw):
            rec = SPENT.setdefault(f.__name__, [0, 0.0, 0.0, 0])
            if rec[3] >= GIVE_UP:
                raise Late("given up for this scan")
            t = time.monotonic()
            late = 1
            try:
                got = in_time(lambda: f(*args, **kw), seconds)
                late = 0
                return got
            except Late:
                raise
            except Exception:
                late = 0
                raise
            finally:
                took = time.monotonic() - t
                rec[:] = [rec[0] + 1, rec[1] + took, max(rec[2], took), rec[3] + 1 if late else 0]
        return g
    return wrap


def dropped():
    """The names that were given up in this scan: too late too many times in a row."""
    return sorted(k for k, v in SPENT.items() if v[3] >= GIVE_UP)


def spent(n=6):
    """Where the time of this scan went: {name: [calls, seconds, the longest]}, the longest first."""
    return {k: [v[0], round(v[1], 1), round(v[2], 1)] for k, v in sorted(SPENT.items(), key=lambda kv: -kv[1][1])[:n]}
