"""One local controller per canonical database path, enforced before startup recovery."""

import os
from pathlib import Path


class ControllerAlreadyRunning(RuntimeError):
    pass


class ControllerLock:
    def __init__(self, database: str):
        self.path = (
            None
            if database == ":memory:"
            else Path(str(Path(database).resolve()) + ".controller.lock")
        )
        self.fd: int | None = None

    def __enter__(self):
        if self.path is None:
            return self  # Each :memory: store is an independent isolated database.
        if self.fd is not None:
            raise RuntimeError("Controller guard is already acquired")
        try:
            import fcntl
        except ImportError:
            raise RuntimeError("The local controller guard requires Linux or macOS") from None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise ControllerAlreadyRunning(
                "Another NEXUS controller owns this database. Stop the other controller; "
                "use one worker and do not delete the guard file."
            ) from None
        except BaseException:
            os.close(fd)
            raise
        self.fd = fd
        return self

    def __exit__(self, *exc):
        if self.fd is not None:
            # Closing releases the kernel lock, including after a process crash. The file
            # stays in place so a new inode cannot bypass another process's live lock.
            os.close(self.fd)
            self.fd = None
