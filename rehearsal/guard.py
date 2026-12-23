"""The guard of a rehearsal: run.py installs this file as ``sitecustomize.py`` in the rehearsal's own Python, so it is
loaded before any program, whatever starts it. It must not be imported by anything else.

* Calls to the two Alpaca paper/market-data addresses go to the fake broker on 127.0.0.1. Every other connection is
  refused below the libraries (an audit hook), and so is curl_cffi, whose connections Python does not see.
* Nothing can be written in the live folder, and only the rehearsal's own Python, git and PowerShell can be started.
* The date and the clock are the rehearsal's, and they run faster than real time.
If anything here fails, the program does not start (exit code 97): a rehearsal without its guard must not run."""
import os
import sys


def _install() -> None:
    import datetime as dt
    import time
    import urllib.error
    import urllib.request

    try:
        # pandas must be built on the real datetime: compiled on top of a Python subclass, its Timestamp crashes Python
        # ("stack overflow" at the next garbage collection). Its own Timestamp.now() therefore keeps the real time.
        import pandas  # noqa: F401
    except ImportError:
        pass

    root, live = (os.path.normcase(os.path.abspath(os.environ[k])) for k in ("REHEARSAL_ROOT", "REHEARSAL_LIVE"))
    port = int(os.environ["REHEARSAL_PORT"])
    real0, virtual0, speed = (float(x) for x in os.environ["REHEARSAL_CLOCK"].split(","))
    log = os.path.join(root, "guard.log")
    real_time, real_sleep = time.time, time.sleep

    for name in [k for k in os.environ if k.upper().startswith(("ALPACA", "APCA"))]:
        del os.environ[name]
    os.environ.update(ALPACA_API_KEY_ID="REHEARSAL", ALPACA_API_SECRET_KEY="REHEARSAL", HTTP_PROXY="http://127.0.0.1:9",
                      HTTPS_PROXY="http://127.0.0.1:9", ALL_PROXY="http://127.0.0.1:9", NO_PROXY="127.0.0.1")

    def refuse(what: str, error: type = PermissionError) -> None:
        with open(log, "a", encoding="utf-8") as out:
            out.write(f"{os.path.basename(sys.argv[0] if getattr(sys, 'argv', None) else '?')}\t{what}\n")
        raise error(f"rehearsal guard: {what}")

    def inside_live(path: object) -> bool:
        if not isinstance(path, (str, bytes, os.PathLike)):
            return False
        text = os.fsdecode(path)
        if text.lower().startswith("file:"):  # sqlite's address form
            text = urllib.request.url2pathname(text[5:].split("?")[0])
        if text.startswith(("\\\\?\\", "\\\\.\\")):  # Windows' long form of the same path
            text = text[4:]
        full = os.path.normcase(os.path.abspath(text))
        return (full == live or full.startswith(live + os.sep)) and not full.startswith(root + os.sep)

    writes = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
    changes = {"os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.truncate", "os.link", "os.symlink", "os.chmod",
               "os.utime", "shutil.rmtree", "shutil.move", "sqlite3.connect"}

    def hook(event: str, args: tuple) -> None:
        if event == "socket.connect":
            address = args[1]
            if not (isinstance(address, tuple) and tuple(address[:2]) == ("127.0.0.1", port)):
                refuse(f"network: {address}", ConnectionRefusedError)
        elif event == "socket.getaddrinfo":
            if args[0] not in ("127.0.0.1", b"127.0.0.1"):
                refuse(f"network: {args[0]}", ConnectionRefusedError)
        elif event in ("socket.sendto", "socket.sendmsg", "socket.gethostbyname", "socket.gethostbyaddr"):
            refuse(f"network: {event} {args[-1]}", ConnectionRefusedError)
        elif event == "_winapi.CopyFile2":  # shutil.copy2 on Windows; copying from the live folder is fine
            if inside_live(args[1]):
                refuse(f"write in the live folder: {args[1]}")
        elif event == "import" and args[0].split(".")[0] == "curl_cffi":
            refuse("network library: curl_cffi", ImportError)
        elif event == "open":
            if isinstance(args[0], (str, bytes, os.PathLike)) and os.path.basename(os.fsdecode(args[0])).lower() == ".env" \
                    and inside_live(args[0]):
                refuse(f"read the live folder's keys: {args[0]}")
            mode, flags = args[1], args[2] if isinstance(args[2], int) else 0
            if ((isinstance(mode, str) and set(mode) & set("wax+")) or flags & writes) and inside_live(args[0]):
                refuse(f"write in the live folder: {args[0]}")
        elif event in changes:
            if any(inside_live(a) for a in args):
                # a read-only database of the live folder is still refused: the rehearsal reads its own copies
                refuse(f"{event} in the live folder: {args[0]}")
        elif event in ("subprocess.Popen", "os.system", "os.startfile", "os.exec", "os.spawn"):
            command = args[1] if event == "subprocess.Popen" and args[1] else args[0]
            first = str(command[0] if isinstance(command, (list, tuple)) else command).strip('"')
            name = os.path.basename(first).lower()
            # a bare name is looked up on the PATH, so only a full path can be one of the rehearsal's own programs
            own = os.path.isabs(first) and os.path.normcase(os.path.abspath(first)).startswith(root + os.sep)
            words = command if isinstance(command, (list, tuple)) else str(command).split()
            flags = [str(w) for w in words[1:]]
            flags = flags[:next((k for k, w in enumerate(flags) if w in ("-c", "-m") or w.endswith(".py")), len(flags))]
            # -S, alone or joined to other letters (-BS), would leave this guard out
            bare = own and any(w[:1] == "-" and w[:2] != "--" and "S" in w for w in flags)
            if event != "subprocess.Popen" or bare or not (own or name in ("git", "git.exe", "powershell", "powershell.exe")):
                refuse(f"program: {first[:120]}")

    sys.addaudithook(hook)

    # -------- Alpaca's two addresses -> the fake broker
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    hosts = ("https://paper-api.alpaca.markets/", "https://data.alpaca.markets/")

    def urlopen(url, data=None, timeout=60, **_):
        request = url if isinstance(url, urllib.request.Request) else urllib.request.Request(url, data=data)
        host = next((h for h in hosts if request.full_url.startswith(h)), None)
        if host is None:
            try:
                refuse(f"network: {request.full_url.split('?')[0][:120]}")
            except PermissionError as exc:
                raise urllib.error.URLError(exc) from None
        fake = urllib.request.Request(f"http://127.0.0.1:{port}/{request.full_url[len(host):]}", data=request.data,
                                      method=request.get_method(), headers=dict(request.header_items()))
        return opener.open(fake, timeout=timeout)

    urllib.request.urlopen = urlopen

    # -------- the rehearsal's clock
    def now() -> float:
        return virtual0 + (real_time() - real0) * speed

    real_date, real_datetime = dt.date, dt.datetime

    class AnyDate(type):  # a real date counts as one; a subclass of it (pandas' Timestamp) keeps its own check
        def __instancecheck__(cls, value):
            return isinstance(value, real_date) if cls is date else type.__instancecheck__(cls, value)

    class AnyDatetime(type):  # a real datetime counts as one; a subclass of it (pandas' Timestamp) keeps its own check
        def __instancecheck__(cls, value):
            return isinstance(value, real_datetime) if cls is datetime else type.__instancecheck__(cls, value)

    class date(real_date, metaclass=AnyDate):  # noqa: N801 - it stands in for datetime.date
        @classmethod
        def today(cls):
            return real_date.fromtimestamp(now())

    class datetime(real_datetime, metaclass=AnyDatetime):  # noqa: N801
        @classmethod
        def now(cls, tz=None):
            return real_datetime.fromtimestamp(now(), tz)

        @classmethod
        def utcnow(cls):
            return real_datetime.fromtimestamp(now(), dt.timezone.utc).replace(tzinfo=None)

        @classmethod
        def today(cls):
            return real_datetime.fromtimestamp(now())

    dt.date, dt.datetime = date, datetime
    # time.time() stays real: programs compare it with file times (positions_registry's lock looked 30 seconds old at
    # once, and two monitors wrote the registry together; first rehearsal, 2026-12-16)
    time.sleep = lambda seconds: real_sleep(max(0.0, seconds) / speed)


try:
    _install()
except BaseException as exc:  # noqa: BLE001 - Python itself would only print this and go on
    sys.stderr.write(f"rehearsal guard could not start: {type(exc).__name__}: {exc}\n")
    sys.stderr.flush()
    os._exit(97)
